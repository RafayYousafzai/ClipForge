"""Sample stream footage for persistent webcams and plan layouts on the edited timeline."""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from itertools import groupby, product
from pathlib import Path
from statistics import median

import cv2
import numpy as np

from . import media
from .moments import save_json
from .reframe import YUNET

GAME_TERMS = re.compile(r"\b(gta\s*[v\d]*|valorant|fortnite|minecraft|cod|call of duty|warzone|"
                        r"gameplay|gaming|(?:live\s*)?stream(?:ing)?|twitch|apex legends|"
                        r"league of legends|counter strike|cs2|dota\s*2)\b", re.I)
# Left, top, width and height, normalized to the displayed source frame.
Box = tuple[float, float, float, float]


@dataclass
class Sample:
    time: float
    faces: list[Box]
    gray: np.ndarray
    motion: np.ndarray


def detect_faces(frame: np.ndarray, detector: cv2.FaceDetectorYN) -> list[Box]:
    h, w = frame.shape[:2]
    scale = min(960 / max(w, h), 2.)
    view = cv2.resize(frame, None, fx=scale, fy=scale)
    vh, vw = view.shape[:2]
    detector.setInputSize((vw, vh))
    _, rows = detector.detect(view)
    faces = []
    for row in rows if rows is not None else ():
        x, y, bw, bh = row[:4]
        left, top = max(0., float(x / vw)), max(0., float(y / vh))
        right, bottom = min(1., float((x + bw) / vw)), min(1., float((y + bh) / vh))
        if right > left and bottom > top:
            faces.append((left, top, right - left, bottom - top))
    return faces


def opening_faces(path: Path, cache: Path, frames: int, hook_frame: int) -> dict:
    """Sample displayed hook frames at ~10 Hz (plus exact hook_frame) and fill intermediate frames."""
    if cache.is_file():
        return json.loads(cache.read_text())
    detector = cv2.FaceDetectorYN.create(str(YUNET), "", (320, 320), score_threshold=.65)
    cap = cv2.VideoCapture(str(path))
    boxes: dict[str, list[Box]] = {}
    try:
        fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
        stride = max(1, round(fps / 10))
        sampled = list(range(0, frames, stride))
        targets = sorted(set(sampled) | {hook_frame})
        cursor = 0
        for idx in targets:
            if idx < cursor or idx - cursor > stride + 2:
                cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
                cursor = idx
            while cursor < idx:
                if not cap.grab():
                    raise ValueError(f"Cannot skip to hook frame {idx}")
                cursor += 1
            ok, frame = cap.read()
            if not ok:
                raise ValueError(f"Cannot read hook frame {idx}")
            cursor = idx + 1
            faces = detect_faces(frame, detector)
            if faces:
                if idx < frames and idx % stride == 0:
                    for f in range(idx, min(frames, idx + stride)):
                        boxes[str(f)] = faces
                else:
                    boxes[str(idx)] = faces
    finally:
        cap.release()
    save_json(cache, boxes)
    return boxes


def sample_video(path: Path, count: int) -> list[Sample]:
    detector = cv2.FaceDetectorYN.create(str(YUNET), "", (320, 320), score_threshold=.65)
    cap = cv2.VideoCapture(str(path))
    samples = []
    try:
        frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        fps = cap.get(cv2.CAP_PROP_FPS)
        if frames < 1 or not math.isfinite(fps) or fps <= 0:
            raise ValueError("unreadable video timing")
        requested = min(count, frames)
        for index in np.linspace(0, frames - 1, requested, dtype=int):
            cap.set(cv2.CAP_PROP_POS_FRAMES, int(index))
            ok, frame = cap.read()
            if not ok:
                continue
            h, w = frame.shape[:2]
            faces = detect_faces(frame, detector)
            # A short baseline also catches motion in frames duplicated during 30 fps editing.
            size = (max(1, round(w * 384 / max(w, h))), max(1, round(h * 384 / max(w, h))))
            gray = cv2.cvtColor(cv2.resize(frame, size, interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
            for _ in range(min(5, round(fps * .1)) - 1):
                cap.grab()
            ok, after = cap.read()
            motion = np.zeros_like(gray)
            if ok:
                after = cv2.cvtColor(cv2.resize(after, size, interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
                motion = cv2.absdiff(gray, after)
            samples.append(Sample(float(index / fps), faces, gray, motion))
        if len(samples) < .6 * requested:
            raise ValueError("too few decodable video samples")
    finally:
        cap.release()
    return samples


def center(box: Box) -> tuple[float, float]:
    x, y, w, h = box
    return x + w / 2, y + h / 2


def cam_candidate(box: Box) -> bool:
    x, y = center(box)
    return box[2] * box[3] < .12 and min(x, y, 1 - x, 1 - y) < .3


def cluster(samples: list[Sample]) -> list[dict[int, Box]]:
    """Each cluster gets at most one vote per sampled frame."""
    groups: list[dict[int, Box]] = []
    centers: list[tuple[float, float]] = []
    for i, sample in enumerate(samples):
        for face in sorted(filter(cam_candidate, sample.faces), key=lambda b: -b[2] * b[3]):
            xy = center(face)
            matches = [(math.dist(xy, c), j) for j, c in enumerate(centers) if i not in groups[j]]
            distance, j = min(matches, default=(math.inf, 0))
            if distance > .065:
                groups.append({i: face})
                centers.append(xy)
            else:
                groups[j][i] = face
                n = len(groups[j])
                centers[j] = tuple(a + (b - a) / n for a, b in zip(centers[j], xy))
    return groups


def outside_motion(sample: Sample, box: Box | None) -> np.ndarray:
    motion = sample.motion.copy()
    if box:
        x, y, w, h = box
        rows, cols = motion.shape
        motion[int(y * rows):math.ceil((y + h) * rows), int(x * cols):math.ceil((x + w) * cols)] = 0
    return motion


def camera_labels(samples: list[Sample]) -> tuple[list[int], list[dict[int, Box]]]:
    """Require 60% local support for each camera appearance, bridging brief missed detections."""
    labels = [-1] * len(samples)
    groups = sorted(cluster(samples), key=len, reverse=True)
    for j, group in enumerate(groups):
        hits = list(group)
        start = 0
        for end in range(1, len(hits) + 1):
            if end < len(hits) and hits[end] - hits[end - 1] <= 3:
                continue
            a, b = hits[start], hits[end - 1] + 1
            if end - start >= max(min(3, len(samples)), .6 * (b - a)):
                for i in range(a, b):
                    if labels[i] == -1:
                        labels[i] = j
            start = end
    return labels, groups


def classify(samples: list[Sample]) -> tuple[str, str]:
    labels, groups = camera_labels(samples)
    active = clean = 0
    for i, (sample, label) in enumerate(zip(samples, labels)):
        if label < 0 or i not in groups[label] or any(w * h >= .12 for _, _, w, h in sample.faces):
            continue
        clean += 1
        motion = outside_motion(sample, webcam_box(groups[label][i], sample.gray.shape))
        active += np.mean(motion > 8) >= .018
    if clean and clean >= .6 * len(samples) and active >= .5 * clean:
        return "gaming", f"stable edge face in {clean}/{len(samples)} samples with gameplay motion"
    return "talk", "no persistent edge face with surrounding motion"


def content_type(path: Path, work: Path, requested: str) -> tuple[str, str]:
    if requested != "auto":
        return requested, "selected with --content"
    cache = work / "content-v1.json"
    try:
        saved = json.loads(cache.read_text())
        if saved["content"] in ("gaming", "talk") and isinstance(saved["reason"], str):
            return saved["content"], saved["reason"]
    except (OSError, ValueError, TypeError, KeyError):
        pass
    try:
        title = path.stem
        match = GAME_TERMS.search(re.sub(r"[_-]+", " ", title))
        if not match:
            title = media.probe(path).get("title", "")
            match = GAME_TERMS.search(re.sub(r"[_-]+", " ", title))
        result = ("gaming", f"game term '{match[0]}' in filename/title") if match else classify(sample_video(path, 20))
    except Exception as exc:
        return "talk", f"source analysis unavailable ({exc})"
    try:
        save_json(cache, {"content": result[0], "reason": result[1]})
    except OSError:
        pass
    return result


def webcam_box(face: Box, shape: tuple[int, ...]) -> Box:
    rows, cols = shape
    cx, cy = center(face)
    w = min(1., max(2.2 * face[2], 2.6 * face[3] * rows / cols * 4 / 3))
    h = min(1., max(2.6 * face[3], w * cols / rows * 3 / 4))
    return max(0., min(1 - w, cx - w / 2)), max(0., min(1 - h, cy - h / 2)), w, h


def refine(face: Box, gray: np.ndarray) -> Box:
    """Snap to long, continuous borders on the temporal median. Require both axes."""
    h, w = gray.shape
    x, y, bw, bh = webcam_box(face, gray.shape)
    fx, fy, fw, fh = face

    # Score all four sides together. A strong game HUD line can cross the face's
    # row without joining the top and bottom of the webcam.
    def axis(img: np.ndarray, lo: float, hi: float, inner: tuple[float, float],
             cross: tuple[float, float]) -> tuple[list[int], list[int], np.ndarray]:
        rows, cols = img.shape
        edges = np.abs(cv2.Sobel(img, cv2.CV_32F, 1, 0)) > 75
        # Prefix sums give line coverage between arbitrary candidate corners in O(1).
        sums = np.pad(edges.cumsum(axis=0), ((1, 0), (0, 0)))
        a, b = int(rows * cross[0]), min(rows, math.ceil(rows * cross[1]))
        scores = (sums[b] - sums[a]) / max(1, b - a)
        sides = []
        for target, inside, side in ((lo, inner[0], -1), (hi, inner[1], 1)):
            radius = (hi - lo) * .42
            nearby = [i for i in range(max(1, int((target - radius) * cols)),
                                       min(cols - 1, math.ceil((target + radius) * cols)))
                      if side * (i / cols - inside) >= 0 and scores[i] >= .65]
            # Adjacent Sobel responses from the same border need only one candidate.
            peaks = []
            for _, group in groupby(enumerate(nearby), key=lambda item: item[1] - item[0]):
                peaks.append(max((i for _, i in group), key=lambda i: scores[i]))
            sides.append(sorted(peaks, key=lambda i: -scores[i])[:10])
            if target <= 1 / cols or target >= 1 - 1 / cols:
                sides[-1].append(0 if side < 0 else cols - 1)
        return sides[0], sides[1], sums

    left, right, gx = axis(gray, x, x + bw, (fx, fx + fw), (fy, fy + fh))
    top, bottom, gy = axis(gray.T, y, y + bh, (fy, fy + fh), (fx, fx + fw))
    best_score = -math.inf
    best = None
    for l, r, t, b in product(left, right, top, bottom):
        if b <= t or r <= l or not .9 <= (r - l) / (b - t) <= 2.1:
            continue
        coverage = [
            (gx[b, col] - gx[t, col]) / (b - t) if col not in (0, w - 1) else .75
            for col in (l, r)
        ] + [
            (gy[r, row] - gy[l, row]) / (r - l) if row not in (0, h - 1) else .75
            for row in (t, b)
        ]
        if min(coverage) < .65:
            continue
        score = sum(coverage) - .18 * abs(math.log((r - l) / (b - t) * .75))
        if score > best_score:
            best_score = score
            best = l / w, t / h, (r - l) / w, (b - t) / h
    if best:
        return best
    return x, y, bw, bh


def action_crop(samples: list[Sample], box: Box | None) -> dict:
    points = []
    run_side = 0
    run_start = 0.
    central = []
    for sample in samples:
        motion = outside_motion(sample, box)
        # Follow the most active vertical strip, ignoring tiny shifts and static frames.
        weights = np.array([np.sum(b, dtype=float) for b in np.array_split(
            np.where(motion > 8, motion, 0), min(9, motion.shape[1]), axis=1)])
        side = 0
        if weights.sum() > .15 * motion.size:
            peak_x = (int(weights.argmax()) + .5) / len(weights)
            if weights.max() > 2.5 * weights.mean() and abs(peak_x - .5) > .12:
                side = 1 if peak_x > .5 else -1
            third = len(weights) // 3
            central.append(weights[third:len(weights) - third].sum() / weights.sum())
        if side != run_side:
            run_start, run_side = sample.time, side
        # Require a full second on the same side, then ease in over another second.
        focus = .5 + side * .08 * min(1., max(0., sample.time - run_start - 1.))
        points.append({"t": sample.time, "cropX": round(focus, 5)})
    return {"positions": points, "fit": "crop" if central and median(central) >= .65 else "contain"}


def plan(samples: list[Sample], duration: float) -> list[dict]:
    labels, groups = camera_labels(samples)
    # A large face, or a prominent central face with no webcam, signals a chatting shot.
    speakers = [max(s.faces, key=lambda f: f[2] * f[3], default=None) for s in samples]
    for i, face in enumerate(speakers):
        visible_cam = labels[i] >= 0 and i in groups[labels[i]]
        if face and not visible_cam and (face[2] * face[3] >= .12 or
                                         (not cam_candidate(face) and face[3] >= .23)):
            labels[i] = -2

    result = []
    start = 0
    for label, run in groupby(labels):
        end = start + sum(1 for _ in run)
        begin = (samples[start - 1].time + samples[start].time) / 2 if start else 0.
        finish = (samples[end - 1].time + samples[end].time) / 2 if end < len(samples) else duration
        segment = {"start": begin, "end": finish, "layout": "gameplay"}
        box = None
        if label == -2:
            face = speakers[start]
            segment.update(layout="talk", cropX=center(face)[0], cropY=center(face)[1], cropHeight=face[3])
        elif label >= 0:
            hits = [groups[label][i] for i in range(start, end) if i in groups[label]]
            if hits:
                face = tuple(np.median(hits, axis=0).tolist())
                gray = np.median([s.gray for s in samples[start:end]], axis=0).astype(np.uint8)
                box = refine(face, gray)
                # Protect the full observed face range when the streamer leans or turns.
                l, t = min(f[0] for f in hits), min(f[1] for f in hits)
                r, b = max(f[0] + f[2] for f in hits), max(f[1] + f[3] for f in hits)
                segment.update(layout="stack", facecam=box, face=(l, t, r - l, b - t))
        if label != -2:
            segment.update(action_crop(samples[start:end], box))
        result.append(segment)
        start = end
    return result


def clip_plan(path: Path, cache: Path, duration: float) -> list[dict]:
    try:
        data = json.loads(cache.read_text())
        scenes = data["scenes"]
        if (data["duration"] == duration and scenes and scenes[0]["start"] == 0
                and scenes[-1]["end"] == duration and all(valid_scene(s) for s in scenes)
                and all(a["end"] == b["start"] for a, b in zip(scenes, scenes[1:]))):
            return scenes
    except (OSError, ValueError, TypeError, KeyError, IndexError):
        pass
    scenes = plan(sample_video(path, 40), duration)
    if not scenes:
        raise ValueError("no decodable clip samples")
    try:
        save_json(cache, {"duration": duration, "scenes": scenes})
    except OSError:
        pass
    return scenes


def detect_burned_captions(path: Path, sample_count: int = 12) -> tuple[float, float] | None:
    """Detect persistent burned-in subtitles in the middle/lower band of the source video.

    Returns normalized vertical bounds (y_lo, y_hi) when strong rhythmic subtitle edges
    appear repeatedly in a localized horizontal text band, else None.
    """
    cap = cv2.VideoCapture(str(path))
    try:
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        if total < 4:
            return None
        row_scores = []
        for index in np.linspace(0, total - 1, min(sample_count, total), dtype=int):
            cap.set(cv2.CAP_PROP_POS_FRAMES, int(index))
            ok, frame = cap.read()
            if not ok:
                continue
            gray = cv2.cvtColor(cv2.resize(frame, (320, 180), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
            # Focus on the center horizontal 68% where subtitles live, ignoring UI sidebars.
            band = gray[:, 51:269]
            bright = (band > 215).astype(np.float32)
            edges = (np.abs(cv2.Sobel(band, cv2.CV_32F, 1, 0)) > 110).astype(np.float32)
            # Text rows have crisp high-contrast bright pixels adjacent to vertical strokes.
            text_like = np.minimum(1.0, cv2.dilate(bright, np.ones((3, 5), np.uint8)) * edges)
            row_scores.append(text_like.mean(axis=1))
        if len(row_scores) < 4:
            return None
        matrix = np.stack(row_scores)
        # Only inspect middle-to-bottom area (35%..90%) where burned subtitles appear.
        lo_row, hi_row = int(180 * 0.35), int(180 * 0.90)
        # Require text edges to appear in >=35% of frames AND change across frames (not static logos).
        active = (matrix[:, lo_row:hi_row] > 0.045).mean(axis=0)
        temporal_var = matrix[:, lo_row:hi_row].std(axis=0)
        hits = np.where((active >= 0.35) & (temporal_var >= 0.015))[0]
        if len(hits) < 6:
            return None
        y_lo = max(0.0, (lo_row + int(hits.min()) - 4) / 180.0)
        y_hi = min(1.0, (lo_row + int(hits.max()) + 4) / 180.0)
        if y_hi - y_lo > 0.38:
            return None
        return round(y_lo, 4), round(y_hi, 4)
    finally:
        cap.release()


def valid_scene(scene: dict) -> bool:
    if not 0 <= scene["start"] < scene["end"]:
        return False
    if scene["layout"] == "talk":
        return all(0 <= scene[k] <= 1 for k in ("cropX", "cropY", "cropHeight"))
    if scene["layout"] == "stack":
        for key in ("facecam", "face"):
            x, y, w, h = scene[key]
            if not (0 <= x < 1 and 0 <= y < 1 and 0 < w <= 1 and 0 < h <= 1
                    and x + w <= 1.00001 and y + h <= 1.00001):
                return False
    return (scene["layout"] in ("stack", "gameplay") and scene["fit"] in ("contain", "crop")
            and all(math.isfinite(p["t"]) and 0 <= p["cropX"] <= 1 for p in scene["positions"]))
