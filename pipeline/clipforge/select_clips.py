"""Ask Claude (via the local Claude Code CLI, headless) to pick the best moments."""
import json
import math
import subprocess
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed

from .edit import FPS
from .moments import PAGE_SIZE, POOL_SIZE, SECTION_SCHEMA, VIBES, map_request, overlaps, scored_sections, sections
from .signals import Reaction
from .transcribe import to_timed_lines

SUGGESTION = {
    "type": "object", "required": ["count", "vibe", "why"],
    "properties": {"count": {"type": "integer", "minimum": 1, "maximum": 10},
                   "vibe": {"type": "string", "enum": list(VIBES[1:])},
                   "why": {"type": "string"}},
}

SCHEMA = {
    "type": "object",
    "properties": {
        "suggested": SUGGESTION,
        "clips": {
            "type": "array", "maxItems": POOL_SIZE,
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
    "required": ["clips", "suggested"],
}

def hard_max(max_len: int) -> float:
    return min(120, 1.5 * max_len)


def length_guidance(min_len: int, max_len: int) -> str:
    return (f"Target about {min_len}–{max_len} s, but natural boundaries win: start where the "
            "topic/story begins, end right after the payoff. Never pad to reach a length. "
            "Never cut a thought to stay under it. Skip stories whose natural duration "
            f"falls outside 10–{hard_max(max_len):g} s.")


PROMPT = """You are a world-class short-form video editor (TikTok / Reels / Shorts).
Below is a timestamped transcript of a long video. Each line starts with [seconds].

Pick {count} to turn into standalone vertical clips. Quality over quantity:
if only fewer moments are genuinely great, return fewer.

Rules for a great clip:
- {length_guidance}
- The first 3 seconds must hook: a bold claim, a question, a surprising fact, tension or a story opening.
- Fully self-contained: a viewer with zero context understands it. No dangling "as I said earlier".
- Has a payoff: an insight, punchline, answer or emotional peak. End right after the payoff.
- Start at the beginning of a sentence; end at the end of a sentence.
- Audience markers are inferred from audio. Laughs and applause are strong evidence of a great moment.
  Aim to end 0.5–1.5 seconds into the reaction after a payoff.
- Prefer laughter, punchlines in comedy, controversy, and strong reactions.
- Clips must not overlap. Mark the 2-4 strongest beats with one literal source word and one emoji each.
- In reaction_moments give absolute source timestamps in seconds for punchlines or laughter
  where a listener reaction would fit. Return an empty array if there are none.
{language_guidance}
{vibe_guidance}
{preference}
Independently recommend the ideal number of clips and strongest vibe for this material
in suggested, and explain why in one short sentence.

For each clip give: start, end (seconds, taken from the transcript timing), a short title,
an on-screen hook (max 7 words, can rephrase for punch), 5-12 emphasis words that literally
appear in the clip, a virality score 1-100, and a one-line reason.

TRANSCRIPT:
{transcript}
"""


def ask_claude(prompt: str, schema: dict, model: str, *, timeout: int = 900) -> dict:
    proc = subprocess.run(
        [
            "claude", "-p",
            "--model", model,
            "--output-format", "json",
            "--json-schema", json.dumps(schema),
            "--tools", "",  # pure reasoning, no tools needed
        ],
        input=prompt, capture_output=True, text=True, timeout=timeout,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"claude CLI failed:\n{proc.stderr or proc.stdout}")

    envelope = json.loads(proc.stdout)
    data = envelope.get("structured_output")
    if data is None:  # fall back to parsing the text result
        text = envelope.get("result", "")
        data = json.loads(text[text.find("{"): text.rfind("}") + 1])
    return data


def build_moment_map(words: list[dict]) -> list[dict]:
    bounds = sections(words)
    schema = {"type": "object", "properties": {"moment_map": SECTION_SCHEMA}, "required": ["moment_map"]}
    result = ask_claude(map_request(bounds) + "\n" + to_timed_lines(words), schema, "sonnet")
    return scored_sections(bounds, result["moment_map"])


def marked_transcript(words: list[dict], reactions: list[Reaction], lo: float, hi: float) -> str:
    lines = []
    index = 0
    # Detection ranks by strength. Insert the strongest markers in transcript order.
    for start, end in sorted(reactions[:60]):
        if end <= lo or start >= hi:
            continue
        start, end = max(lo, start), min(hi, end)
        first = index
        while index < len(words) and words[index]["start"] < start:
            index += 1
        if first < index:
            lines.append(to_timed_lines(words[first:index]))
        lines.append(f"[{start:.1f}] (LIKELY AUDIENCE REACTION {end - start:.1f}s)")
    if index < len(words):
        lines.append(to_timed_lines(words[index:]))
    return "\n".join(lines)


def review_clips(candidates: list[dict], words: list[dict], reactions: list[Reaction],
                 model: str, cold_open: bool, min_len: int, max_len: int,
                 on_progress: Callable[[int, int], None] | None = None) -> list[dict]:
    number = {"type": "number"}
    bounds = {"start": number, "end": number}
    properties = {**bounds, "keep": {"type": "boolean"}, "boundary_reason": {"type": "string", "minLength": 1}}
    teaser_request = ""
    if cold_open:
        properties["teaser"] = {"anyOf": [{"type": "null"}, {"type": "object",
            "properties": bounds, "required": list(bounds)}]}
        teaser_request = ("For a strong punchline, return teaser with the absolute start and end "
                          "of a complete 1.5–2.5s payoff line within the tightened story. Otherwise return null.")
    schema = {"type": "object", "properties": properties, "required": list(properties)}

    def review(pick: dict) -> dict | None:
        lo, hi = max(0, pick["start"] - 20), pick["end"] + 20
        context = [w for w in words if lo <= w["start"] < hi]
        prompt = (f"Tighten this candidate ({pick['start']} to {pick['end']} seconds): {pick['title']}. "
                  "Start on the first line that hooks. Drop setup the viewer doesn't need. "
                  "End right after the payoff, about 0.5–1.5s into any audience reaction. "
                  f"{length_guidance(min_len, max_len)} Explain why the story starts and ends there in boundary_reason. "
                  "Return absolute source seconds for start and end, "
                  f"and keep=true only if the clip is genuinely great. {teaser_request}\n"
                  + marked_transcript(context, reactions, lo, hi))
        for attempt in range(2):
            try:
                edit = ask_claude(prompt, schema, model, timeout=180)
                reason = edit["boundary_reason"].strip()
                if not reason:
                    raise ValueError("Missing boundary reason")
                if edit["keep"] is False:
                    print(f"{pick['title']} rejected, boundary_reason: {reason}", flush=True)
                    return None
                if edit["keep"] is not True or not lo <= edit["start"] < edit["end"] <= hi:
                    raise ValueError("Invalid editor response")
                teaser = edit.get("teaser") if cold_open else None
                if teaser is not None and not edit["start"] <= teaser["start"] < teaser["end"] <= edit["end"]:
                    raise ValueError("Invalid teaser interval")
                print(f"{pick['title']} [{edit['start']:g}–{edit['end']:g}s] boundary_reason: {reason}", flush=True)
                return {**pick, "boundary_reason": reason, "start": edit["start"], "end": edit["end"], "teaser": teaser}
            except (OSError, subprocess.SubprocessError, RuntimeError, ValueError, KeyError, TypeError, AttributeError):
                if attempt:
                    reason = "Editor unavailable. Kept the original selection boundaries."
                    print(f"{pick['title']} boundary_reason: {reason}", flush=True)
                    return {**pick, "boundary_reason": reason}

    total = len(candidates)
    reviewed: list[dict | None] = [None] * total
    with ThreadPoolExecutor(max_workers=5) as pool:
        if total and on_progress:
            on_progress(1, total)
        pending = {pool.submit(review, pick): i for i, pick in enumerate(candidates)}
        for done, future in enumerate(as_completed(pending), 1):
            reviewed[pending[future]] = future.result()
            if done < total and on_progress:
                on_progress(done + 1, total)
    return [pick for pick in reviewed if pick is not None]


def select_clips(words: list[dict], n: int | None, min_len: int, max_len: int,
                 model: str, instructions: str, *, hinglish: bool = False,
                 reactions: list[Reaction] | None = None, vibe: str = "auto",
                 suggested: dict | None = None, moment_map: list[dict] | None = None,
                 excerpts: list[dict] | None = None) -> list[dict]:
    end = max(w["end"] for w in words)
    windows = [(words, 0, math.inf)]
    if excerpts is None and end > 3600:
        overlap = max(90, hard_max(max_len) + 5)
        width = max(1200, 2 * overlap)
        windows = []
        start = 0
        while start < end:
            windows.append(([w for w in words if start <= w["start"] < start + width], start, start + width))
            if start + width >= end:
                break
            start += width - overlap
    picks = []
    recommendations = []
    unmapped = sections(words) if moment_map is not None else []
    for window, lo, hi in windows:
        if not window:
            continue
        if excerpts is None:
            transcript = marked_transcript(window, reactions or [], lo, hi)
        else:
            transcript = "\n".join(
                f"SECTION [{s['start']}–{s['end']}]\n" + marked_transcript(
                    [w for w in window if s["start"] <= w["start"] < s["end"]], reactions or [], s["start"], s["end"])
                for s in excerpts)
        prompt = PROMPT.format(count=f"up to {n or POOL_SIZE} ranked candidates",
                               length_guidance=length_guidance(min_len, max_len), transcript=transcript,
                               vibe_guidance=("Pick whatever moments are strongest." if vibe == "auto"
                                              else f"User wants {vibe} moments."),
                               language_guidance=("This is Hindi/Hinglish. Write hooks and titles in Hinglish Roman script."
                                                  if hinglish else ""),
                               preference=f"User preference, follow if reasonable: {instructions}" if instructions else "")
        bounds = [s for s in unmapped if lo <= s["start"] and s["end"] <= hi]
        schema = SCHEMA
        if bounds:
            schema = {**SCHEMA, "properties": {**SCHEMA["properties"], "moment_map": SECTION_SCHEMA},
                      "required": [*SCHEMA["required"], "moment_map"]}
            prompt += "\n" + map_request(bounds)
        if excerpts is not None:
            prompt += "\nEach clip must fit within a single supplied SECTION. Return [] if none fit."
        result = ask_claude(prompt, schema, model)
        if bounds and moment_map is not None:
            moment_map.extend(scored_sections(bounds, result["moment_map"]))
            unmapped = [s for s in unmapped if s not in bounds]
        picks.extend(result["clips"])
        if suggested is not None:
            recommendations.append(result["suggested"])
    if unmapped:
        raise ValueError("Incomplete moment map.")
    if suggested is not None:
        if len(recommendations) == 1:
            suggested.update(recommendations[0])
        else:
            summary = [{"start": p["start"], "end": p["end"], "title": p["title"], "score": p["score"]}
                       for p in picks]
            prompt = ("Recommend one ideal count and vibe for this whole video. Account for "
                      "overlapping candidates from adjacent windows. Give a one-sentence reason.\n"
                      + json.dumps({"windows": recommendations, "candidates": summary}))
            suggested.update(ask_claude(prompt, SUGGESTION, model))
    return picks


def snap_to_words(clip: dict, words: list[dict], duration: float) -> dict:
    """Snap the selected boundaries to complete speech intervals."""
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
    return {**clip, "start": start, "end": end}


def prepare_clips(picks: list[dict], words: list[dict], duration: float, limit: int | None,
                  reactions: list[Reaction] | None = None, *, max_len: int = 45, cap: int = PAGE_SIZE,
                  excluded: list[dict] | None = None, within: list[dict] | None = None) -> list[dict]:
    selected: list[dict] = []
    for pick in sorted(picks, key=lambda c: -c["score"]):
        if limit is None and selected and pick["score"] < 75:
            break
        clip = snap_to_words(pick, words, duration)
        # Keep the editor's endpoint inside wordless applause, even across a long gap.
        target = pick["end"]
        if any(lo <= target <= hi for lo, hi in reactions or ()):
            crossing = [w["end"] for w in words if w["start"] < target < w["end"]]
            clip["end"] = min(duration, max([target, *crossing]))
        if not 10 <= clip["end"] - clip["start"] <= hard_max(max_len):
            continue
        if teaser := clip.get("teaser"):
            line = [w for w in words if w["start"] < teaser["end"] and w["end"] > teaser["start"]]
            clip["teaser"] = None
            if line:
                lo, hi = min(w["start"] for w in line), max(w["end"] for w in line)
                frames = math.ceil(hi * FPS) - math.floor(lo * FPS)
                if clip["start"] < lo < hi <= clip["end"] and 1.5 * FPS <= frames <= 2.5 * FPS:
                    clip["teaser"] = {"start": lo, "end": hi}
        if within is not None and not any(s["start"] <= clip["start"] < clip["end"] <= s["end"] for s in within):
            continue
        if any(overlaps(clip, other) for other in (excluded or [])) or any(overlaps(clip, other) for other in selected):
            continue
        selected.append(clip)
        if len(selected) >= min(limit or cap, cap):
            break
    return selected
