"""Track the speaker's face so the 9:16 crop follows them like a camera operator would."""
import warnings
from pathlib import Path

import cv2
import numpy as np

MODEL_PATH = Path(__file__).resolve().parent.parent / "models" / "face_detection_yunet_2023mar.onnx"


def track(clip_path: Path, sample_fps: float = 4.0) -> list[dict]:
    """Returns keyframes [{t, x}] where x is the normalized horizontal center (0..1) of the subject."""
    if not MODEL_PATH.is_file():
        warnings.warn(f"YuNet model missing at {MODEL_PATH}. Using a centered crop.", stacklevel=2)
        return [{"t": 0.0, "x": 0.5}]
    cap = cv2.VideoCapture(str(clip_path))
    try:
        if not cap.isOpened():
            raise ValueError(f"Could not open video for tracking: {clip_path}")
        return _track_frames(cap, sample_fps)
    finally:
        cap.release()


def _track_frames(cap: cv2.VideoCapture, sample_fps: float) -> list[dict]:
    fps = cap.get(cv2.CAP_PROP_FPS) or 30
    step = max(1, round(fps / sample_fps))
    # Detect on a downscaled frame for speed
    W = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    H = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    scale = 640 / W
    dw, dh = 640, int(H * scale)
    det = cv2.FaceDetectorYN.create(str(MODEL_PATH), "", (dw, dh), score_threshold=0.7)

    raw: list[tuple[float, float | None]] = []
    target = challenger = None
    since = 0.0
    i = 0
    while True:
        ok = cap.grab()
        if not ok:
            break
        if i % step == 0:
            ok, frame = cap.retrieve()
            if not ok:
                raise ValueError(f"Could not decode frame {i} for tracking")
            small = cv2.resize(frame, (dw, dh))
            _, faces = det.detect(small)
            x = None
            if faces is not None and len(faces):
                # Use face area as the dominance signal. Hold a challenger for a full second.
                f = max(faces, key=lambda f: f[2] * f[3])
                centers = [(face[0] + face[2] / 2) / dw for face in faces]
                dominant = (f[0] + f[2] / 2) / dw
                if target is None or abs(dominant - target) < 0.10:
                    target, challenger = dominant, None
                else:
                    nearest = min(centers, key=lambda cx: abs(cx - target))
                    if abs(nearest - target) < 0.10:
                        target = nearest
                    if challenger is None or abs(dominant - challenger) >= 0.10:
                        since = i / fps
                    challenger = dominant
                    if i / fps - since > 1:
                        target, challenger = dominant, None
                x = target
            else:
                challenger = None
            raw.append((i / fps, x))
        i += 1
    return _smooth(raw)


def _smooth(raw: list[tuple[float, float | None]], deadzone: float = 0.06) -> list[dict]:
    if not raw or all(x is None for _, x in raw):
        return [{"t": 0.0, "x": 0.5}]

    ts = np.array([t for t, _ in raw])
    xs = np.array([np.nan if x is None else x for _, x in raw], dtype=float)
    # fill gaps (face turned away / occluded) with nearest known value
    idx = np.arange(len(xs))
    good = ~np.isnan(xs)
    xs = np.interp(idx, idx[good], xs[good])
    # median filter kills single-frame detection jumps
    k = 5
    padded = np.pad(xs, k // 2, mode="edge")
    xs = np.array([np.median(padded[j:j + k]) for j in range(len(xs))])

    # "camera operator" behaviour: hold still, only move when subject leaves the deadzone,
    # then ease toward them. Avoids the nauseating constant-drift look.
    target = xs[0]
    cam = xs[0]
    out = []
    for t, x in zip(ts, xs):
        if abs(x - target) > deadzone:
            target = x
        cam += (target - cam) * 0.35
        out.append({"t": round(float(t), 3), "x": round(float(cam), 4)})
    return out
