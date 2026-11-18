"""Track the speaker's face so the 9:16 crop follows them like a camera operator would."""
import urllib.request
from pathlib import Path

import cv2
import numpy as np

YUNET_URL = "https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx"
MODEL_PATH = Path(__file__).resolve().parent.parent / "models" / "face_detection_yunet_2023mar.onnx"


def _detector(w: int, h: int):
    if not MODEL_PATH.exists():
        MODEL_PATH.parent.mkdir(parents=True, exist_ok=True)
        urllib.request.urlretrieve(YUNET_URL, MODEL_PATH)
    return cv2.FaceDetectorYN.create(str(MODEL_PATH), "", (w, h), score_threshold=0.7)


def track(clip_path: Path, sample_fps: float = 4.0) -> list[dict]:
    """Returns keyframes [{t, x}] where x is the normalized horizontal center (0..1) of the subject."""
    cap = cv2.VideoCapture(str(clip_path))
    fps = cap.get(cv2.CAP_PROP_FPS) or 30
    step = max(1, round(fps / sample_fps))
    # Detect on a downscaled frame for speed
    W = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    H = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    scale = 640 / W
    dw, dh = 640, int(H * scale)
    det = _detector(dw, dh)

    raw: list[tuple[float, float | None]] = []
    i = 0
    while True:
        ok = cap.grab()
        if not ok:
            break
        if i % step == 0:
            _, frame = cap.retrieve()
            small = cv2.resize(frame, (dw, dh))
            _, faces = det.detect(small)
            x = None
            if faces is not None and len(faces):
                # biggest face = most likely the speaker
                f = max(faces, key=lambda f: f[2] * f[3])
                x = (f[0] + f[2] / 2) / dw
            raw.append((i / fps, x))
        i += 1
    cap.release()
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
