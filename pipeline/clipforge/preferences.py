"""Learn a small, local preference model from explicit choices on revealed candidates."""
import fcntl
import hashlib
import json
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .moments import save_json


def features(clip: dict, sections: list[dict], reactions: list[tuple[float, float]]) -> dict:
    start, end = clip["start"], clip["end"]
    scores: Counter = Counter()
    covered = 0.
    for section in sections:
        overlap = min(section["end"], end) - max(section["start"], start)
        if overlap > 0:
            covered += overlap
            scores.update({key: overlap * val for key, val in section["scores"].items()})
    tokens = re.findall(r"[^\W\d_]{3,}", " ".join([*clip.get("emphasis", []), clip.get("title", ""),
                                                 clip.get("hook", "")]).casefold())
    stop = {"the", "and", "that", "with", "this", "for", "from", "what", "was", "you", "your", "how"}
    return {"vibes": {key: round(val / covered, 1) for key, val in scores.items()},
            "length": round(end - start, 2), "hype": max(clip.get("sparkline") or [0]),
            "reactions": sum(a < end and b > start for a, b in reactions),
            "keywords": list(dict.fromkeys(t for t in tokens if t not in stop))[:16]}


def record(path: Path, job: str, shown: list[dict], selected: list[int], *,
           moment_map: Path | None = None, reactions: list[tuple[float, float]] | None = None) -> None:
    """Upsert by source interval. A later pick promotes a skip; retries are idempotent."""
    sections = []
    if any("features" not in clip for clip in shown) and moment_map and moment_map.is_file():
        sections = json.loads(moment_map.read_text()).get("sections", [])
    with path.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        history = json.loads(path.read_text()) if path.exists() else {}
        rows = history.setdefault(job, {})
        for i, clip in enumerate(shown, 1):
            key = f"{clip['start']:.3f}-{clip['end']:.3f}"
            picked = clip.get("index", i) in selected
            if key not in rows or picked:
                rows[key] = {"picked": picked, "features": clip.get("features") or features(clip, sections, reactions or [])}
        save_json(path, history)


def _signals(row: dict) -> dict[str, float]:
    return {"longer clips": min(row["length"] / 90, 1), "higher hype": row["hype"],
            "more audience reactions": min(row["reactions"] / 3, 1),
            **{f"{key} moments": val / 100 for key, val in row["vibes"].items()},
            **{f'keyword “{key}”': 1. for key in row["keywords"]}}


@dataclass
class Profile:
    picks: int
    weights: dict[str, float]
    bias: float

    @classmethod
    def load(cls, path: Path) -> "Profile":
        history = json.loads(path.read_text()) if path.exists() else {}
        rows = [row for job in history.values() for row in job.values()]
        picks = sum(row["picked"] for row in rows)
        if not picks:
            return cls(0, {}, 0.)
        signals = [_signals(row["features"]) for row in rows]
        counts = Counter(key for signal in signals for key in signal if key.startswith("keyword"))
        keys = sorted({key for signal in signals for key in signal if not key.startswith("keyword")})
        keys.extend(key for key, _ in counts.most_common(64))
        x = np.array([[s.get(k, 0.) for k in keys] for s in signals])
        y = np.array([row["picked"] for row in rows], dtype=float)
        # Balance picks and skips so a page with one pick doesn't teach "skip everything".
        importance = np.where(y, 1 / picks, 1 / max(1, len(rows) - picks))
        importance /= importance.sum()
        weights = np.zeros(len(keys))
        bias = 0.
        for _ in range(60):
            predicted = 1 / (1 + np.exp(-np.clip(x @ weights + bias, -30, 30)))
            error = (y - predicted) * importance
            weights += .6 * (x.T @ error - .08 * weights)
            bias += .6 * error.sum()
        return cls(picks, dict(zip(keys, weights.tolist())), float(bias))

    def summary(self) -> str:
        if not self.weights:
            return ""
        ranked = sorted(self.weights, key=lambda k: -abs(self.weights[k]))
        top = [k for k in ranked if abs(self.weights[k]) > .01][:5]
        if not top:
            return ""
        positive = [k for k in top if self.weights[k] > 0]
        negative = [k for k in top if self.weights[k] < 0]
        return (f"This user tends to pick: {', '.join(positive) or 'no clear pattern'}, "
                f"skips: {', '.join(negative) or 'no clear pattern'}.")

    def fingerprint(self) -> str:
        return hashlib.sha256(json.dumps([self.picks, self.weights, self.bias]).encode()).hexdigest()[:16]

    def rank(self, clips: list[dict], sections: list[dict], reactions: list[tuple[float, float]]) -> None:
        for clip in clips:
            row = clip["features"] = clip.get("features") or features(clip, sections, reactions)
            if self.weights:
                logit = self.bias + sum(v * self.weights.get(k, 0) for k, v in _signals(row).items())
                probability = 1 / (1 + np.exp(-logit))
                ai = clip.setdefault("ai_score", clip["score"])
                clip["score"] = round(.7 * ai + 30 * float(probability), 2)
        if self.weights:
            clips.sort(key=lambda c: -c["score"])
