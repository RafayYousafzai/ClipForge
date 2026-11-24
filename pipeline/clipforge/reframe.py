"""Plan face-aware shots on the edited clip's timeline."""
from __future__ import annotations

import math
import subprocess
import threading
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from itertools import groupby
from pathlib import Path
from typing import TYPE_CHECKING

import cv2
import numpy as np

if TYPE_CHECKING:
    from mediapipe.tasks.python.vision import FaceLandmarker

MODEL = Path(__file__).resolve().parents[1] / "models/face_landmarker.task"
YUNET = MODEL.with_name("face_detection_yunet_2023mar.onnx")
HZ = 10
MAX_DETECT_WIDTH = 960
_TLS = threading.local()


def _models() -> tuple[cv2.FaceDetectorYN, FaceLandmarker]:
    import mediapipe as mp

    detector = getattr(_TLS, "detector", None)
    landmarker = getattr(_TLS, "landmarker", None)
    if detector is None:
        detector = cv2.FaceDetectorYN.create(str(YUNET), "", (320, 320), score_threshold=.6)
        _TLS.detector = detector
    if landmarker is None:
        vision = mp.tasks.vision
        options = vision.FaceLandmarkerOptions(
            base_options=mp.tasks.BaseOptions(model_asset_path=str(MODEL)),
            running_mode=vision.RunningMode.IMAGE, num_faces=1,
            output_face_blendshapes=True,
        )
        landmarker = vision.FaceLandmarker.create_from_options(options)
        _TLS.landmarker = landmarker
    return detector, landmarker


@dataclass(frozen=True)
class Face:
    x: float
    y: float
    width: float
    height: float
    mouth: float | None
    motion: float = 0.
    has_landmarks: bool = True
    expression: float = 0.


MIN_FACE_HEIGHT = 0.06
MIN_FACE_WIDTH = 0.032


def filter_static_avatars(frames: list[dict[int, Face]]) -> list[dict[int, Face]]:
    """Drop tiny static UI/sidebar avatars (e.g. Discord icons) that hijack 9:16 crops."""
    history: dict[int, list[Face]] = defaultdict(list)
    for frame in frames:
        for identity, face in frame.items():
            history[identity].append(face)
    rejected: set[int] = set()
    for identity, samples in history.items():
        avg_x = sum(f.x for f in samples) / len(samples)
        avg_area = sum(f.width * f.height for f in samples) / len(samples)
        pos_span = (max(f.x for f in samples) - min(f.x for f in samples)
                    + max(f.y for f in samples) - min(f.y for f in samples))
        mouths = [f.mouth for f in samples if f.mouth is not None]
        mouth_span = (max(mouths) - min(mouths)) if len(mouths) >= 2 else 0.0
        max_motion = max(f.motion for f in samples)
        landmark_ratio = sum(f.has_landmarks for f in samples) / len(samples)
        in_sidebar = avg_x < 0.12 or avg_x > 0.88
        # Small edge/sidebar avatars that never move or lack real face landmarks are UI chrome.
        if in_sidebar and avg_area < 0.015 and (landmark_ratio < 0.3 or (pos_span < 0.012 and mouth_span < 0.012 and max_motion < 0.012)):
            rejected.add(identity)
        elif avg_area < 0.008 and landmark_ratio < 0.2 and pos_span < 0.008 and max_motion < 0.01:
            rejected.add(identity)
    if not rejected:
        return frames
    return [{k: v for k, v in frame.items() if k not in rejected} for frame in frames]


def detect_scene_cuts(histograms: list[np.ndarray]) -> set[int]:
    """Return tick indices where a genuine camera cut occurs based on HSV color histogram drop."""
    cuts: set[int] = set()
    for i in range(1, len(histograms)):
        corr = cv2.compareHist(histograms[i - 1], histograms[i], cv2.HISTCMP_CORREL)
        if corr < 0.62:
            cuts.add(i)
    return cuts


class Tracker:
    def __init__(self) -> None:
        self.last: dict[int, tuple[int, Face]] = {}
        self.next_id = 1

    def update(self, tick: int, faces: list[Face]) -> dict[int, Face]:
        pairs = []
        for i, face in enumerate(faces):
            for identity, (seen, prev) in self.last.items():
                if tick - seen > 3:
                    continue
                distance = math.hypot((face.x - prev.x) / max(prev.width, .04),
                                      (face.y - prev.y) / max(prev.height, .04))
                if distance < .85:
                    pairs.append((distance, identity, i))
        assigned: dict[int, int] = {}
        used = set()
        for _, identity, i in sorted(pairs):
            if i not in assigned and identity not in used:
                assigned[i] = identity
                used.add(identity)
        result = {}
        for i, face in enumerate(faces):
            if i not in assigned:
                assigned[i] = self.next_id
                self.next_id += 1
            result[assigned[i]] = face
            self.last[assigned[i]] = tick, face
        return result


def rms(path: Path) -> np.ndarray:
    audio = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-vn", "-ac", "1",
                            "-ar", "16000", "-f", "f32le", "-"], capture_output=True, check=True)
    pcm = np.frombuffer(audio.stdout, dtype="<f4")
    pcm = np.pad(pcm, (0, (-len(pcm)) % 1600))
    return np.sqrt(np.mean(pcm.reshape(-1, 1600) ** 2, axis=1))


def winners(frames: list[dict[int, Face]], energy: np.ndarray, words: list[dict]) -> list[int | None]:
    result = []
    reference = max(.004, float(np.percentile(energy, 80))) if len(energy) else .004
    active: list[dict | None] = [None] * len(frames)
    for word in words:
        for tick in range(max(0, math.floor(word["start"] * HZ)), min(len(frames), math.ceil(word["end"] * HZ))):
            active[tick] = word
    evidence: dict[int, Counter[int]] = defaultdict(Counter)
    for i, faces in enumerate(frames):
        scores = []
        if i < len(energy) and energy[i] > .002 and active[i] is not None:
            # A centered six-sample window also gives the opening shot mouth evidence.
            window = range(max(0, i - 2), min(len(energy), len(frames), i + 4))
            for identity in faces:
                ticks = [j for j in window if identity in frames[j]]
                if len(ticks) < 3:
                    continue
                changes = []
                for prev, tick in zip(ticks, ticks[1:]):
                    if tick != prev + 1:
                        continue
                    face = frames[tick][identity]
                    before = frames[prev][identity].mouth
                    delta = face.motion if face.mouth is None or before is None else abs(face.mouth - before)
                    changes.append(delta ** 2 * min(energy[tick] / reference, 2))
                if changes:
                    scores.append((float(np.mean(changes)), identity))
        scores.sort(reverse=True)
        confident = scores and scores[0][0] >= .012 ** 2 and (len(scores) == 1 or scores[0][0] > 1.35 * scores[1][0])
        result.append(scores[0][1] if confident else None)
        if confident and active[i].get("speaker") is not None:
            evidence[active[i]["speaker"]][scores[0][1]] += 1
    # Use confident lip votes to resolve ambiguous frames of the same speaker.
    # Reacquired faces have new track IDs, so consider only currently visible tracks.
    for i, word in enumerate(active):
        if word is None or i >= len(energy) or energy[i] <= .002:
            continue
        votes = evidence.get(word.get("speaker"))
        if votes:
            visible = sorted(((votes[k], k) for k in frames[i]), reverse=True)
            if visible and visible[0][0] >= 3 and (len(visible) == 1 or visible[0][0] > 1.5 * visible[1][0]):
                result[i] = visible[0][1]
    # Bridge short gaps between Whisper words only while the same face stays on screen.
    for start in range(1, len(result)):
        previous = result[start - 1]
        if previous is None or result[start] is not None:
            continue
        end = start
        while end < min(len(result), start + 3) and result[end] is None and previous in frames[end]:
            end += 1
        if end < len(result) and result[end] == previous and not any(
            w["start"] < end / HZ and w["end"] > start / HZ for w in words
        ):
            result[start:end] = [previous] * (end - start)
    return result


def plan_shots(frames: list[dict[int, Face]], votes: list[int | None], energy: np.ndarray,
               reactions: list[float]) -> tuple[list[tuple[int | None, ...]], list[int | None]]:
    """Confirm turns offline, cutting at onset once seven consecutive samples agree."""
    speakers: list[int | None] = []
    current = None
    turns = []
    for candidate, group in groupby(votes):
        length = sum(1 for _ in group)
        required = 3 if current in (None, candidate) else 7
        if candidate is not None and length >= required:
            if candidate != current:
                turns.append((len(speakers), candidate))
            current = candidate
            speakers.extend([current] * length)
        else:
            speakers.extend([None] * length)
    shots: list[tuple[int | None, ...]] = [(s,) if s is not None else () for s in speakers]
    for (a, first), (_, second), (c, third) in zip(turns, turns[1:], turns[2:]):
        if first == third and c - a <= 3 * HZ:
            for i in range(a, min(c + 7, len(frames))):
                if first in frames[i] and second in frames[i] and speakers[i] in (first, second):
                    shots[i] = tuple(sorted((first, second)))

    last_end = 0
    for moment in sorted(reactions):
        center = round(moment * HZ)
        for i in sorted(range(max(last_end, center - 4), min(len(energy), len(frames), center + 5)),
                        key=lambda j: abs(j - center)):
            baseline = energy[max(0, i - HZ):i]
            if not len(baseline) or energy[i] < max(.008, 1.6 * np.median(baseline)):
                continue
            speaker = next((s for s in reversed(speakers[max(0, i - 5):i + 1]) if s is not None), None)
            if speaker not in frames[i] or len(frames[i]) < 2:
                continue
            candidates = list(frames[i].keys() - {speaker})
            def react_rank(cid: int) -> tuple[float, float, int]:
                expr = frames[i][cid].expression
                prev_expr = frames[max(0, i - 3)].get(cid)
                delta = expr - (prev_expr.expression if prev_expr else 0.0)
                center_dist = abs(frames[i][cid].x - 0.5)
                return (-max(expr, delta), center_dist, cid)
            listener = min(candidates, key=react_rank)
            end = i
            while (end < min(i + 9, len(shots) - 1) and listener in frames[end]
                   and speakers[end] in (None, speaker)):
                end += 1
            if end - i >= 6 and speaker in frames[end]:
                shots[i:end] = [(listener,)] * (end - i)
                shots[end] = (speaker,)
                last_end = end + 1
                break
    last_speaker = None
    last_focus = None
    missing = 0
    for i, faces in enumerate(frames):
        if speakers[i] is not None:
            last_speaker = speakers[i]
        if faces:
            missing = 0
            if not shots[i]:
                focus = last_speaker if last_speaker in faces else min(
                    faces, key=lambda k: (math.hypot(faces[k].x - .5, faces[k].y - .5)
                                          / math.sqrt(faces[k].width * faces[k].height),
                                          -faces[k].width * faces[k].height, k))
                shots[i] = (focus,)
            last_focus = last_speaker if last_speaker in shots[i] else shots[i][0]
        else:
            missing += 1
            if missing <= HZ:
                shots[i] = (last_focus,)
    return shots, speakers


def crop_region(frame: np.ndarray, x: float, y: float, rx: float, ry: float) -> np.ndarray:
    h, w = frame.shape[:2]
    return frame[max(0, math.floor(y - ry)):min(h, max(0, math.ceil(y + ry))),
                 max(0, math.floor(x - rx)):min(w, max(0, math.ceil(x + rx)))]


def measure_faces(frame: np.ndarray, detector: cv2.FaceDetectorYN, landmarker: FaceLandmarker,
                  tracker: Tracker,
                  tick: int, previous: dict[int, np.ndarray]) -> dict[int, Face]:
    import mediapipe as mp

    if frame.shape[0] < 720:
        frame = cv2.resize(frame, None, fx=2, fy=2)
    h, w = frame.shape[:2]
    if w > MAX_DETECT_WIDTH:
        det_w = MAX_DETECT_WIDTH
        det_h = max(1, round(h * det_w / w))
        det_frame = cv2.resize(frame, (det_w, det_h), interpolation=cv2.INTER_AREA)
        sx, sy = w / det_w, h / det_h
    else:
        det_frame = frame
        det_w, det_h = w, h
        sx = sy = 1.0
    detector.setInputSize((det_w, det_h))
    _, detections = detector.detect(det_frame)
    faces = []
    patches = []
    for row in detections if detections is not None else ():
        left, top, width, height = float(row[0]) * sx, float(row[1]) * sy, float(row[2]) * sx, float(row[3]) * sy
        x, y = left + width / 2, top + height / 2
        if width <= 0 or height <= 0 or not (0 <= x <= w and 0 <= y <= h):
            continue
        nw, nh = width / w, height / h
        aspect = width / height
        if nh < MIN_FACE_HEIGHT or nw < MIN_FACE_WIDTH or not (0.45 <= aspect <= 2.2):
            continue
        crop = crop_region(frame, x, y, 1.1 * width, 1.1 * height)
        rgb = cv2.cvtColor(cv2.resize(crop, (256, 256)), cv2.COLOR_BGR2RGB)
        detected = landmarker.detect(mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb))
        landmarks = detected.face_landmarks
        gap = None
        if landmarks:
            a, b = landmarks[0][13:15]
            gap = math.hypot((a.x - b.x) * crop.shape[1], (a.y - b.y) * crop.shape[0]) / height
        expression = 0.0
        blendshapes = getattr(detected, "face_blendshapes", None)
        if isinstance(blendshapes, list) and blendshapes:
            scores = {b.category_name: b.score for b in blendshapes[0]}
            smile = 0.5 * (scores.get("mouthSmileLeft", 0.0) + scores.get("mouthSmileRight", 0.0))
            expression = float(min(1.0, smile + 0.65 * scores.get("jawOpen", 0.0) + 0.5 * scores.get("browInnerUp", 0.0)))
        mx, my, nx, ny = float(row[10]) * sx, float(row[11]) * sy, float(row[12]) * sx, float(row[13]) * sy
        patch = crop_region(frame, (mx + nx) / 2, (my + ny) / 2,
                            max(abs(nx - mx) * .75, width * .12), height * .12)
        patches.append(cv2.cvtColor(cv2.resize(patch, (32, 16)), cv2.COLOR_BGR2GRAY) if patch.size else None)
        faces.append(Face(x / w, y / h, nw, nh, gap, has_landmarks=bool(landmarks), expression=expression))
    tracked = tracker.update(tick, faces)
    current = {}
    for identity, patch in zip(tracked, patches, strict=True):
        if patch is not None:
            if identity in previous:
                motion = float(cv2.absdiff(patch, previous[identity]).mean()) / 255
                tracked[identity] = replace(tracked[identity], motion=motion)
            current[identity] = patch
    previous.clear()
    previous.update(current)
    return tracked


def track(path: Path, words: list[dict], reactions: list[float], duration: float,
          debug: Path | None = None, *, single_subject: bool = False) -> dict:
    detector, landmarker = _models()
    cap = cv2.VideoCapture(str(path))
    mouth_patches: dict[int, np.ndarray] = {}
    tracker = Tracker()
    frames: list[dict[int, Face]] = []
    histograms: list[np.ndarray] = []
    indices = []
    try:
        fps = cap.get(cv2.CAP_PROP_FPS)
        if not fps:
            raise ValueError(f"Cannot read {path}")
        index = 0
        while cap.grab():
            if index == round(len(frames) * fps / HZ):
                ok, bgr = cap.retrieve()
                if not ok:
                    raise ValueError(f"Cannot decode frame {index}")
                h, w = bgr.shape[:2]
                hsv = cv2.cvtColor(cv2.resize(bgr, (96, 54), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2HSV)
                hist = cv2.calcHist([hsv], [0, 1], None, [16, 16], [0, 180, 0, 256])
                cv2.normalize(hist, hist)
                histograms.append(hist)
                frames.append(measure_faces(bgr, detector, landmarker, tracker, len(frames), mouth_patches))
                indices.append(index)
            index += 1

        frames = filter_static_avatars(frames)
        scene_cuts = detect_scene_cuts(histograms)
        energy = rms(path)
        shots, speakers = plan_shots(frames, winners(frames, energy, words), energy, reactions)
        if single_subject:
            shots = [(speaker if speaker in shot else shot[0],) if len(shot) > 1 else shot
                     for shot, speaker in zip(shots, speakers)]
        props: dict = {"segments": []}
        # Use a detected face for the first frame even if the clip opens on B-roll.
        first = next((i for i, faces in enumerate(frames) if faces), None)
        opening = None
        if first is not None and first > 0:
            focus = shots[first][0]
            opening = (focus,)
            props["hookFrame"] = indices[first]
            props["hookSec"] = round(indices[first] / fps, 4)
        if debug:
            debug.mkdir(parents=True, exist_ok=True)
            for stale in debug.glob(f"{path.stem}-*.png"):
                stale.unlink()
        runs = []
        start = 0
        for shot, group in groupby(shots):
            end = start + sum(1 for _ in group)
            runs.append((start, end, shot, start / HZ, min(duration, end / HZ)))
            start = end
        if runs:
            start, end, shot, t, _ = runs[-1]
            runs[-1] = (start, end, shot, t, duration)
        if opening and first is not None:
            start, end, shot, _, finish = runs[0]
            hook_end = min(1 / fps, finish)
            runs[0] = (start, end, shot, hook_end, finish)
            runs.insert(0, (first, first + 1, opening, 0., hook_end))
        last_positions: dict[int, Face] = {}
        for number, (start, end, shot, begin, finish) in enumerate(runs):
            if finish <= begin:
                continue
            layout = ("wide", "single", "split")[len(shot)]
            segment = {"start": begin, "end": finish, "layout": layout}
            points = []
            for i in range(start, end):
                last_positions.update(frames[i])
                point: dict = {"t": i / HZ}
                is_cut = i in scene_cuts and i > start
                if is_cut:
                    point["cut"] = True
                for identity, prefix in zip(shot, ("crop",) if len(shot) == 1 else ("top", "bottom")):
                    face = last_positions.get(identity) if identity is not None else None
                    if face:
                        point[prefix + "Height"] = round(face.height, 5)
                    for axis in ("x", "y"):
                        key = prefix + axis.upper()
                        target = getattr(face, axis) if face else .5
                        previous = points[-1][key] if points else target
                        if is_cut or not points:
                            value = target
                        else:
                            delta = target - previous
                            if abs(delta) < .032:
                                value = previous
                            else:
                                step = max(-.045, min(.045, .24 * delta))
                                value = previous + step
                        point[key] = round(value, 5)
                points.append(point)
            if shot:
                segment.update({k: v for k, v in points[0].items() if k != "t"})
                segment["positions"] = points
            props["segments"].append(segment)
            if debug:
                cap.set(cv2.CAP_PROP_POS_FRAMES, indices[start])
                ok, frame = cap.read()
                if not ok:
                    raise ValueError("Cannot decode debug frame")
                for identity, f in frames[start].items():
                    a = int((f.x - f.width / 2) * w), int((f.y - f.height / 2) * h)
                    b = int((f.x + f.width / 2) * w), int((f.y + f.height / 2) * h)
                    color = (0, 240, 80) if identity in shot else (0, 190, 255)
                    cv2.rectangle(frame, a, b, color, 3)
                    cv2.putText(frame, str(identity), a, cv2.FONT_HERSHEY_SIMPLEX, 1, color, 2)
                cv2.putText(frame, f"{layout}  speaker={speakers[start]}  shot={shot}", (12, 36),
                            cv2.FONT_HERSHEY_SIMPLEX, 1, (255, 255, 255), 2)
                if not cv2.imwrite(str(debug / f"{path.stem}-{number:05}.png"), frame):
                    raise OSError("Cannot write debug frame")
        return props
    finally:
        cap.release()
