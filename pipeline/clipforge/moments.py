"""Local transcript section indexing, ranking and selection snapshots."""
import json
import math
from pathlib import Path
from tempfile import NamedTemporaryFile

TALK_VIBES = ("auto", "funny", "emotional", "motivational", "philosophy",
         "controversial", "educational", "storytelling")
GAMING_VIBES = ("auto", "action", "funny", "fail", "clutch", "rage", "wholesome", "drama")
VIBES = tuple(dict.fromkeys((*TALK_VIBES, *GAMING_VIBES)))
PAGE_SIZE = 10
POOL_SIZE = 25

def section_schema(gaming: bool = False) -> dict:
    vibes = GAMING_VIBES if gaming else TALK_VIBES
    return {
        "type": "array", "items": {"type": "object", "required": ["start", "scores", "summary"],
        "properties": {
            "start": {"type": "number"}, "summary": {"type": "string"},
            "scores": {"type": "object", "required": list(vibes[1:]), "properties": {
                vibe: {"type": "integer", "minimum": 0, "maximum": 100} for vibe in vibes[1:]}},
        }},
    }


def json_default(value):
    """numpy scalars/arrays (from audio signals) -> plain Python for JSON."""
    if hasattr(value, "tolist"):
        return value.tolist()
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


def save_json(path: Path, data: dict | list[dict]) -> None:
    with NamedTemporaryFile("w", dir=path.parent, delete=False) as pending:
        json.dump(data, pending, indent=2, default=json_default)
    Path(pending.name).replace(path)


def sections(words: list[dict], duration: float | None = None) -> list[dict]:
    if duration is not None:
        return [{"start": start, "end": min(start + 90, duration)} for start in range(0, math.ceil(duration), 90)]
    duration = max(w["end"] for w in words)
    starts = sorted({90 * int(w["start"] // 90) for w in words})
    return [{"start": start, "end": min(start + 90, duration)} for start in starts]


def map_request(bounds: list[dict]) -> str:
    return ("Score each of these transcript sections for every vibe from 0 to 100. "
            "Copy its exact start time and summarize it in at most 12 words.\n"
            + json.dumps(bounds))


def scored_sections(bounds: list[dict], rows: list[dict], gaming: bool = False) -> list[dict]:
    indexed = {row["start"]: row for row in rows}
    if set(indexed) != {s["start"] for s in bounds} or len(rows) != len(bounds):
        raise ValueError("The moment map did not cover the requested sections.")
    result = []
    for section in bounds:
        row = indexed[section["start"]]
        scores = {v: row["scores"][v] for v in (GAMING_VIBES if gaming else TALK_VIBES)[1:]}
        if any(type(score) is not int or not 0 <= score <= 100 for score in scores.values()):
            raise ValueError("Invalid moment map score.")
        result.append({**section, "scores": scores, "summary": " ".join(row["summary"].split()[:12])})
    return result


def overlaps(clip: dict, other: dict) -> bool:
    return clip["start"] < other["end"] and other["start"] < clip["end"]


def rank_sections(moment_map: list[dict], vibes: list[str], shown: list[dict]) -> list[dict]:
    budget = min(20, max(6, math.ceil(len(moment_map) / 10)))
    eligible = [s for s in moment_map if not any(overlaps(s, clip) for clip in shown)]

    def score(section: dict) -> int:
        scores = section["scores"]
        return sum(scores.get(v, 0) for v in vibes) if vibes else max(scores.values())

    ranked = sorted(eligible, key=lambda s: (-score(s), s["start"]))
    return sorted(ranked[:budget], key=lambda s: s["start"])


def append_clips(selection: dict, additions: list[dict]) -> None:
    shown = selection["clips"]
    for clip in additions:
        shown.append({**clip, "index": len(shown) + 1, "duration": round(clip["end"] - clip["start"], 3)})


def reveal_page(selection: dict) -> int:
    reserve = selection.get("reserve", [])
    page = reserve[:PAGE_SIZE]
    append_clips(selection, page)
    selection["reserve"] = reserve[len(page):]
    return len(page)
