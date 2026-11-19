"""Ask Claude (via the local Claude Code CLI, headless) to pick the best moments."""
import json
import math
import subprocess

from .transcribe import to_timed_lines

SCHEMA = {
    "type": "object",
    "properties": {
        "clips": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "start": {"type": "number", "description": "seconds, at the start of a sentence"},
                    "end": {"type": "number", "description": "seconds, at the end of a sentence"},
                    "title": {"type": "string", "description": "short file-friendly title"},
                    "hook": {"type": "string", "description": "on-screen hook text, max 7 words, punchy"},
                    "emphasis": {
                        "type": "array", "items": {"type": "string"},
                        "description": "5-12 single words from the clip worth visually emphasising",
                    },
                    "emoji_moments": {"type": "array", "maxItems": 4,
                                     "items": {"type": "object", "properties": {
                                         "word": {"type": "string"}, "emoji": {"type": "string"}},
                                         "required": ["word", "emoji"]}},
                    "reaction_moments": {"type": "array", "items": {"type": "number"}},
                    "score": {"type": "integer", "minimum": 1, "maximum": 100},
                    "reason": {"type": "string"},
                },
                "required": ["start", "end", "title", "hook", "emphasis", "emoji_moments", "reaction_moments", "score", "reason"],
            },
        }
    },
    "required": ["clips"],
}

PROMPT = """You are a world-class short-form video editor (TikTok / Reels / Shorts).
Below is a timestamped transcript of a long video. Each line starts with [seconds].

Pick {count} to turn into standalone vertical clips. Quality over quantity:
if only fewer moments are genuinely great, return fewer.

Rules for a great clip:
- {min_len}-{max_len} seconds long.
- The first 3 seconds must hook: a bold claim, a question, a surprising fact, tension or a story opening.
- Fully self-contained: a viewer with zero context understands it. No dangling "as I said earlier".
- Has a payoff: an insight, punchline, answer or emotional peak. End right after the payoff.
- Start at the beginning of a sentence; end at the end of a sentence.
- Prefer laughter, punchlines in comedy, controversy, and strong reactions.
- Clips must not overlap. Mark the 2-4 strongest beats with one literal source word and one emoji each.
- In reaction_moments give absolute source timestamps in seconds for punchlines or laughter
  where a listener reaction would fit. Return an empty array if there are none.
{language_guidance}
{preference}

For each clip give: start, end (seconds, taken from the transcript timing), a short title,
an on-screen hook (max 7 words, can rephrase for punch), 5-12 emphasis words that literally
appear in the clip, a virality score 1-100, and a one-line reason.

TRANSCRIPT:
{transcript}
"""


def ask_claude(prompt: str, schema: dict, model: str) -> dict:
    proc = subprocess.run(
        [
            "claude", "-p",
            "--model", model,
            "--output-format", "json",
            "--json-schema", json.dumps(schema),
            "--tools", "",  # pure reasoning, no tools needed
        ],
        input=prompt, capture_output=True, text=True, timeout=900,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"claude CLI failed:\n{proc.stderr or proc.stdout}")

    envelope = json.loads(proc.stdout)
    data = envelope.get("structured_output")
    if data is None:  # fall back to parsing the text result
        text = envelope.get("result", "")
        data = json.loads(text[text.find("{"): text.rfind("}") + 1])
    return data


def select_clips(words: list[dict], n: int | None, min_len: int, max_len: int,
                 model: str, instructions: str, *, hinglish: bool = False) -> list[dict]:
    end = max(w["end"] for w in words)
    windows = [words]
    if end > 3600:
        overlap = max(90, max_len + 5)
        width = max(1200, 2 * overlap)
        windows = []
        start = 0
        while start < end:
            windows.append([w for w in words if start <= w["start"] < start + width])
            if start + width >= end:
                break
            start += width - overlap
    picks = []
    for window in windows:
        if not window:
            continue
        prompt = PROMPT.format(count=f"the {n} best moments" if n else "all viable candidates",
                               min_len=min_len, max_len=max_len, transcript=to_timed_lines(window),
                               language_guidance=("This is Hindi/Hinglish. Write hooks and titles in Hinglish Roman script."
                                                  if hinglish else ""),
                               preference=f"User preference, follow if reasonable: {instructions}" if instructions else "")
        picks.extend(ask_claude(prompt, SCHEMA, model)["clips"])
    if not picks:
        raise ValueError("Claude returned no clip candidates. Retry selection.")
    return picks


def snap_to_words(clip: dict, words: list[dict], duration: float, pad: float = 0.15) -> dict:
    """Snap to complete speech intervals, padding only into surrounding silence."""
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError("Video duration must be finite and positive")
    intervals: list[tuple[float, float]] = []
    for start, end in sorted((max(0.0, w["start"]), min(duration, w["end"])) for w in words):
        if end <= start:
            continue
        if intervals and start < intervals[-1][1]:
            intervals[-1] = (intervals[-1][0], max(intervals[-1][1], end))
        else:
            intervals.append((start, end))
    if not intervals:
        raise ValueError("No timed speech within the video")

    first = min(range(len(intervals)), key=lambda i: abs(intervals[i][0] - clip["start"]))
    last = min(range(first, len(intervals)), key=lambda i: abs(intervals[i][1] - clip["end"]))
    start, end = intervals[first][0], intervals[last][1]
    # Share silence between adjacent clips. Re-snapping a cached clip is idempotent.
    left = (intervals[first - 1][1] + start) / 2 if first else 0.0
    right = (end + intervals[last + 1][0]) / 2 if last + 1 < len(intervals) else duration
    return {**clip, "start": max(start - max(0, pad), left),
            "end": min(end + max(0, pad) + 0.25, right)}


def prepare_clips(picks: list[dict], words: list[dict], duration: float, limit: int | None) -> list[dict]:
    selected: list[dict] = []
    for pick in sorted(picks, key=lambda c: -c["score"]):
        if limit is None and selected and pick["score"] < 75:
            break
        clip = snap_to_words(pick, words, duration)
        if any(clip["start"] < other["end"] and other["start"] < clip["end"] for other in selected):
            continue
        selected.append(clip)
        if len(selected) == (limit or 8):
            break
    return selected
