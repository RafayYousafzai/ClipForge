"""Ask Claude (via the local Claude Code CLI, headless) to pick the best moments."""
import hashlib
import json
import math
import subprocess
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed

from pathlib import Path

from .edit import FPS
from .moments import (GAMING_VIBES, PAGE_SIZE, POOL_SIZE, TALK_VIBES, map_request, overlaps,
                      save_json, scored_sections, section_schema, sections)
from .signals import Reaction
from .transcribe import to_timed_lines

SUGGESTION = {
    "type": "object", "required": ["count", "vibe", "why"],
    "properties": {"count": {"type": "integer", "minimum": 1, "maximum": 10},
                   "vibe": {"type": "string", "enum": list(TALK_VIBES[1:])},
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
                    "start": {"type": "number", "description": "absolute source seconds at the beginning of the clip"},
                    "end": {"type": "number", "description": "absolute source seconds at the end of the clip"},
                    "title": {"type": "string", "description": "short file-friendly title"},
                    "hook": {"type": "string", "description": "curiosity-gap on-screen hook text, max 7 words, NEVER spoil the punchline"},
                    "hook_highlight": {
                        "type": "array", "items": {"type": "string"}, "maxItems": 2,
                        "description": "1-2 literal power words from hook to highlight in accent color",
                    },
                    "emphasis": {
                        "type": "array", "items": {"type": "string"},
                        "description": "single literal words from the clip worth visually emphasising",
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
- The first 3 seconds must hook immediately: a bold claim, tension, provocative question, surprising fact, or action in progress. Avoid slow preambles.
- Hook text MUST create a curiosity gap (open loop) — NEVER spoil the punchline, twist, or outcome in the hook!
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
a curiosity-gap on-screen hook (max 7 words, never spoil the ending), hook_highlight (1-2 literal power words from the hook to highlight),
5-12 single emphasis words that literally appear in the clip, a virality score 1-100, and a one-line reason.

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


GAMING_PROMPT = """Pick {count} standalone gaming highlights. Look for action payoffs, chaos, fails,
clutch plays, funny reactions, rage, unexpected events and GTA roleplay drama.
A mostly non-verbal clip can be excellent when hype is high. Use the timed evidence and chat
to find the action. Start a few seconds before it builds, end right after the reaction.
Suggested context windows are guides. Avoid overlapping clips.
{length_guidance}
Use absolute source seconds, a short title, a curiosity-gap hook of at most seven words (never spoil the ending),
hook_highlight (1-2 power words from the hook), a score (1–100) and a one-line reason.
Give single literal emphasis words and emoji beats only when present.
Give absolute reaction_moments or an empty list. Recommend a count and gaming vibe.
{language_guidance}
{vibe_guidance}
{preference}
TIMED TRANSCRIPT AND SIGNALS:
{transcript}
"""


def build_moment_map(words: list[dict], *, gaming: bool = False, duration: float | None = None,
                     peaks: list[dict] | None = None) -> list[dict]:
    bounds = sections(words, duration if gaming else None)
    schema = {"type": "object", "properties": {"moment_map": section_schema(gaming)}, "required": ["moment_map"]}
    batch_size = 17 if gaming else max(1, len(bounds))
    batches = [bounds[offset:offset + batch_size] for offset in range(0, len(bounds), batch_size)]

    def map_batch(batch: list[dict]) -> list[dict]:
        lo, hi = batch[0]["start"], batch[-1]["end"]
        excerpt = [w for w in words if lo <= w["start"] < hi]
        request = map_request(batch) + "\n" + marked_transcript(excerpt, [], lo, hi, peaks, 12000 if gaming else None)
        result = ask_claude(request, schema, "sonnet")
        return scored_sections(batch, result["moment_map"], gaming)

    if len(batches) <= 1:
        return [item for batch in batches for item in map_batch(batch)]
    with ThreadPoolExecutor(max_workers=min(5, len(batches))) as pool:
        parts = list(pool.map(map_batch, batches))
    return [item for part in parts for item in part]


def marked_transcript(words: list[dict], reactions: list[Reaction], lo: float, hi: float,
                      peaks: list[dict] | None = None, budget: int | None = None) -> str:
    markers = []
    for start, end in reactions[:60]:
        if end > lo and start < hi:
            markers.append((max(lo, start), f"(LIKELY AUDIENCE REACTION {min(hi, end) - max(lo, start):.1f}s)"))
    local = sorted((p for p in peaks or [] if lo <= p["time"] < hi), key=lambda p: -p["score"])[:60]
    for p in local:
        marker = (f"(HYPE {p['score']:.2f}: {p['reason']}) "
                  f"(context {max(lo, p['start']):.1f}–{min(hi, p['end']):.1f}s)")
        if p["chatRate"]:
            marker += f" (CHAT SPIKE {p['chatRate']:g} msg/s)"
        markers.append((p["time"], marker))
    lines = []
    index = 0
    for t, _ in sorted(markers):
        first = index
        while index < len(words) and words[index]["start"] < t:
            index += 1
        lines.extend(to_timed_lines(words[first:index]).splitlines())
    lines.extend(to_timed_lines(words[index:]).splitlines())
    if budget and sum(len(line) + 1 for line in lines) > budget:
        # Spread half the allowance across the timeline, the rest around peak contexts.
        contexts = sorted((p["start"], p["end"]) for p in local)
        nearby = []
        for i, line in enumerate(lines):
            t = float(line[1:line.index("]")])
            if any(start <= t <= end for start, end in contexts):
                nearby.append(i)
        chosen: set[int] = set()
        for indices, allowance in ((range(len(lines)), budget // 2 if nearby else budget),
                                   (nearby, budget // 2)):
            if not indices:
                continue
            stride = max(1, math.ceil(sum(len(lines[i]) + 1 for i in indices) / allowance))
            for i in indices[::stride]:
                cost = len(lines[i]) + 1
                if cost <= allowance:
                    chosen.add(i)
                    allowance -= cost
        lines = [lines[i] for i in sorted(chosen)]
    timed = [(float(line[1:line.index("]")]), line) for line in lines]
    timed.extend((t, f"[{t:.1f}] {message}") for t, message in markers)
    return "\n".join(line for _, line in sorted(timed, key=lambda item: item[0]))


def gaming_windows(duration: float) -> list[tuple[float, float]]:
    # Align the overlap to the map's 90s sections. Bound the number of requests on very long VODs.
    stride = max(1440, 90 * math.ceil(duration / (20 * 90)))
    return [(lo, min(duration, lo + stride + 90)) for lo in range(0, math.ceil(duration), stride)
            if lo == 0 or lo + 90 < duration]


def review_clips(candidates: list[dict], words: list[dict], reactions: list[Reaction],
                 model: str, cold_open: bool, min_len: int, max_len: int,
                 on_progress: Callable[[int, int], None] | None = None, *, gaming: bool = False,
                 peaks: list[dict] | None = None, cache: Path | None = None) -> list[dict]:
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

    if cache:
        settings = json.dumps([model, cold_open, min_len, max_len, gaming])
        cache = cache / hashlib.sha256(settings.encode()).hexdigest()[:16]
        cache.mkdir(parents=True, exist_ok=True)

    def _validate_edit(pick: dict, edit: dict, lo: float, hi: float, path: Path | None) -> dict | None:
        reason = edit["boundary_reason"].strip()
        if not reason:
            raise ValueError("Missing boundary reason")
        if edit["keep"] is False:
            print(f"{pick['title']} rejected, boundary_reason: {reason}", flush=True)
            if path:
                save_json(path, {})
            return None
        if edit["keep"] is not True or not lo <= edit["start"] < edit["end"] <= hi:
            raise ValueError("Invalid editor response")
        teaser = edit.get("teaser") if cold_open else None
        if teaser is not None and not edit["start"] <= teaser["start"] < teaser["end"] <= edit["end"]:
            raise ValueError("Invalid teaser interval")
        print(f"{pick['title']} [{edit['start']:g}–{edit['end']:g}s] boundary_reason: {reason}", flush=True)
        decision = {"boundary_reason": reason, "start": edit["start"], "end": edit["end"], "teaser": teaser}
        if path:
            save_json(path, decision)
        return {**pick, **decision}

    guidance = ("Keep the action buildup, including non-verbal gameplay. End right after the reaction. "
                if gaming else "Start on the first line that hooks. Drop setup the viewer doesn't need. "
                "End right after the payoff, about 0.5–1.5s into any audience reaction. ")

    def review(pick: dict) -> dict | None:
        path = cache / f"{float(pick['start'])}_{float(pick['end'])}.json" if cache else None
        if path and path.is_file():
            decision = json.loads(path.read_text())
            return {**pick, **decision} if decision else None
        lo, hi = max(0, pick["start"] - 20), pick["end"] + 20
        context = [w for w in words if lo <= w["start"] < hi]
        prompt = (f"Tighten this candidate ({pick['start']} to {pick['end']} seconds): {pick['title']}. "
                  f"{guidance}"
                  f"{length_guidance(min_len, max_len)} Explain why the story starts and ends there in boundary_reason. "
                  "Return absolute source seconds for start and end, "
                  f"and keep=true only if the clip is genuinely great. {teaser_request}\n"
                  + marked_transcript(context, reactions, lo, hi, peaks, 4000 if gaming else None))
        for attempt in range(2):
            try:
                edit = ask_claude(prompt, schema, model, timeout=180)
                return _validate_edit(pick, edit, lo, hi, path)
            except (OSError, subprocess.SubprocessError, RuntimeError, ValueError, KeyError, TypeError, AttributeError):
                if attempt:
                    reason = "Editor unavailable. Kept the original selection boundaries."
                    print(f"{pick['title']} boundary_reason: {reason}", flush=True)
                    return {**pick, "boundary_reason": reason}

    total = len(candidates)
    reviewed: list[dict | None] = [None] * total
    if not total:
        return []

    # Separate disk cache hits first; batch large uncached sets (5/prompt) into 1 concurrent wave.
    uncached: list[tuple[int, dict]] = []
    done = 0
    if on_progress:
        on_progress(1, total)
    for idx, pick in enumerate(candidates):
        path = cache / f"{float(pick['start'])}_{float(pick['end'])}.json" if cache else None
        if path and path.is_file():
            decision = json.loads(path.read_text())
            reviewed[idx] = {**pick, **decision} if decision else None
            done += 1
            if done < total and on_progress:
                on_progress(done + 1, total)
        else:
            uncached.append((idx, pick))

    if len(uncached) < 8:
        with ThreadPoolExecutor(max_workers=5) as pool:
            pending = {pool.submit(review, pick): idx for idx, pick in uncached}
            for future in as_completed(pending):
                reviewed[pending[future]] = future.result()
                done += 1
                if done < total and on_progress:
                    on_progress(done + 1, total)
        return [pick for pick in reviewed if pick is not None]

    batch_item = {"type": "object", "properties": {"id": {"type": "integer"}, **properties},
                  "required": ["id", *properties]}
    batch_schema = {"type": "object", "properties": {"reviews": {"type": "array", "items": batch_item}},
                    "required": ["reviews"]}
    batches = [uncached[i:i + 5] for i in range(0, len(uncached), 5)]

    def review_batch(group: list[tuple[int, dict]]) -> list[tuple[int, dict | None]]:
        sections_txt = []
        bounds_map: dict[int, tuple[int, dict, float, float, Path | None]] = {}
        for local_id, (orig_idx, pick) in enumerate(group):
            lo, hi = max(0, pick["start"] - 20), pick["end"] + 20
            context = [w for w in words if lo <= w["start"] < hi]
            path = cache / f"{float(pick['start'])}_{float(pick['end'])}.json" if cache else None
            bounds_map[local_id] = (orig_idx, pick, lo, hi, path)
            sections_txt.append(
                f"=== CANDIDATE {local_id} ({pick['start']} to {pick['end']} seconds): {pick['title']} ===\n"
                + marked_transcript(context, reactions, lo, hi, peaks, 3500 if gaming else None)
            )
        prompt = (f"Tighten each of the {len(group)} candidates below independently. {guidance}"
                  f"{length_guidance(min_len, max_len)} For every candidate id 0..{len(group) - 1}, explain why the "
                  "story starts and ends there in boundary_reason, return absolute source seconds for start and end, "
                  f"and keep=true only if the clip is genuinely great. {teaser_request}\n\n"
                  + "\n\n".join(sections_txt))
        resolved: dict[int, dict | None] = {}
        try:
            response = ask_claude(prompt, batch_schema, model, timeout=240)
            by_id = {item["id"]: item for item in response.get("reviews", []) if isinstance(item, dict) and "id" in item}
            for local_id, (orig_idx, pick, lo, hi, path) in bounds_map.items():
                if local_id in by_id:
                    try:
                        resolved[orig_idx] = _validate_edit(pick, by_id[local_id], lo, hi, path)
                    except (ValueError, KeyError, TypeError, AttributeError):
                        pass
        except (OSError, subprocess.SubprocessError, RuntimeError, ValueError, KeyError, TypeError, AttributeError):
            pass
        # Fall back to individual review for any candidate that failed batch validation.
        out: list[tuple[int, dict | None]] = []
        for _, (orig_idx, pick, _, _, _) in bounds_map.items():
            if orig_idx in resolved:
                out.append((orig_idx, resolved[orig_idx]))
            else:
                out.append((orig_idx, review(pick)))
        return out

    with ThreadPoolExecutor(max_workers=min(5, len(batches))) as pool:
        pending_batches = [pool.submit(review_batch, group) for group in batches]
        for future in as_completed(pending_batches):
            for orig_idx, item in future.result():
                reviewed[orig_idx] = item
                done += 1
                if done < total and on_progress:
                    on_progress(done + 1, total)
    return [pick for pick in reviewed if pick is not None]


def select_clips(words: list[dict], n: int | None, min_len: int, max_len: int,
                 model: str, instructions: str, *, hinglish: bool = False,
                 reactions: list[Reaction] | None = None, vibe: str = "auto",
                 suggested: dict | None = None, moment_map: list[dict] | None = None,
                 excerpts: list[dict] | None = None, gaming: bool = False,
                 peaks: list[dict] | None = None, duration: float | None = None,
                 preference: str = "") -> list[dict]:
    end = duration or max((w["end"] for w in words), default=0)
    windows = [(words, 0, math.inf)]
    if gaming:
        instructions = instructions[:2000]
    if gaming and excerpts is None:
        windows = [([w for w in words if lo <= w["start"] < hi], lo, hi) for lo, hi in gaming_windows(end)]
    elif excerpts is None and end > 3600:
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
    unmapped = sections(words, end if gaming else None) if moment_map is not None else []
    suggestion_schema = SUGGESTION
    if gaming:
        suggestion_schema = {**SUGGESTION, "properties": {**SUGGESTION["properties"],
                             "vibe": {"type": "string", "enum": list(GAMING_VIBES[1:])}}}
    # Prepare all window prompts deterministically, then execute multi-window Claude calls in parallel.
    tasks: list[tuple[str, dict, list[dict], float, float, int]] = []
    empty_sections: list[dict] = []
    for window, lo, hi in windows:
        if not window and not gaming:
            continue
        if excerpts is None:
            transcript = marked_transcript(window, reactions or [], lo, hi, peaks, 12000 if gaming else None)
        else:
            eligible_peaks = [p for p in peaks or [] if any(s["start"] <= p["time"] < s["end"] for s in excerpts)]
            excerpt_peaks = sorted(eligible_peaks, key=lambda p: -p["score"])[:60]
            transcript = "\n".join(
                f"SECTION [{s['start']}–{s['end']}]\n" + marked_transcript(
                    [w for w in window if s["start"] <= w["start"] < s["end"]], reactions or [], s["start"], s["end"],
                    excerpt_peaks, 12000 // len(excerpts) if gaming else None)
                for s in excerpts)
        per_window = min(n or POOL_SIZE, 8) if gaming and len(windows) > 1 else n or POOL_SIZE
        prompt = (GAMING_PROMPT if gaming else PROMPT).format(count=f"up to {per_window} ranked candidates",
                               length_guidance=length_guidance(min_len, max_len), transcript=transcript,
                               vibe_guidance=("Pick whatever moments are strongest." if vibe == "auto"
                                              else f"User wants {vibe} moments."),
                               language_guidance=("This is Hindi/Hinglish. Write hooks and titles in Hinglish Roman script."
                                                  if hinglish else ""),
                               preference=f"User preference, follow if reasonable: {instructions}" if instructions else "")
        if preference:
            prompt += "\n" + preference
        bounds = [s for s in unmapped if lo <= s["start"] and s["end"] <= hi]
        if bounds:
            unmapped = [s for s in unmapped if s not in bounds]
        if gaming and not transcript.strip():
            if moment_map is not None:
                for b in bounds:
                    empty_sections.append({**b, "scores": dict.fromkeys(GAMING_VIBES[1:], 0),
                                           "summary": "No detected activity"})
            continue
        schema = {**SCHEMA, "properties": {**SCHEMA["properties"], "suggested": suggestion_schema}}
        if bounds:
            schema = {**schema, "properties": {**schema["properties"], "moment_map": section_schema(gaming)},
                      "required": [*SCHEMA["required"], "moment_map"]}
            prompt += "\n" + map_request(bounds)
        if excerpts is not None:
            prompt += "\nEach clip must fit within a single supplied SECTION. Return [] if none fit."
        tasks.append((prompt, schema, bounds, lo, hi, per_window))
    if unmapped:
        raise ValueError("Incomplete moment map.")

    if len(tasks) <= 1:
        responses = [ask_claude(t[0], t[1], model) for t in tasks]
    else:
        with ThreadPoolExecutor(max_workers=min(5, len(tasks))) as pool:
            responses = list(pool.map(lambda t: ask_claude(t[0], t[1], model), tasks))

    if moment_map is not None and empty_sections:
        moment_map.extend(empty_sections)
    for (_, _, bounds, lo, hi, per_window), result in zip(tasks, responses, strict=True):
        if bounds and moment_map is not None:
            moment_map.extend(scored_sections(bounds, result["moment_map"], gaming))
        candidates = result["clips"]
        if gaming:
            candidates = [p for p in candidates if lo <= p["start"] < p["end"] <= min(hi, end)]
            candidates = sorted(candidates, key=lambda p: -p["score"])[:per_window]
        picks.extend(candidates)
        if suggested is not None:
            recommendations.append(result["suggested"])
    if moment_map is not None and len(moment_map) > 1:
        moment_map.sort(key=lambda s: s["start"])
    if gaming and len(windows) > 1 and picks:
        # The final editor sees only compact nominations across all windows.
        rows = [[i, p["start"], p["end"], p["title"][:64], p["reason"][:100], p["score"]]
                for i, p in enumerate(picks)]
        schema = {"type": "object", "properties": {"ranked": {"type": "array", "maxItems": POOL_SIZE,
                  "items": {"type": "integer", "minimum": 0, "maximum": len(rows) - 1}},
                  "suggested": suggestion_schema}, "required": ["ranked", "suggested"]}
        result = ask_claude("Rank the strongest distinct gaming highlights across the stream. "
                            "Return candidate IDs in order and a recommendation. "
                            f"Requested vibe: {vibe}. Preference: {instructions[:1000]}\n{preference}\n"
                            + json.dumps(rows, ensure_ascii=False), schema, model)
        ranked = []
        for i in dict.fromkeys(result["ranked"]):
            if type(i) is int and 0 <= i < len(picks) and not any(overlaps(picks[i], p) for p in ranked):
                ranked.append({**picks[i], "rank": len(ranked)})
        if suggested is not None:
            suggested.update(result["suggested"])
        return ranked
    if suggested is not None:
        if not recommendations:
            suggested.update(count=0, vibe="auto", why="No highlight evidence in these sections.")
        elif len(recommendations) == 1:
            suggested.update(recommendations[0])
        else:
            summary = [{"start": p["start"], "end": p["end"], "title": p["title"], "score": p["score"]}
                       for p in picks]
            prompt = ("Recommend one ideal count and vibe for this whole video. Account for "
                      "overlapping candidates from adjacent windows. Give a one-sentence reason.\n"
                      + json.dumps({"windows": recommendations, "candidates": summary}))
            suggested.update(ask_claude(prompt, suggestion_schema, model))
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
                  excluded: list[dict] | None = None, within: list[dict] | None = None,
                  gaming: bool = False) -> list[dict]:
    selected: list[dict] = []
    for pick in sorted(picks, key=lambda c: (c.get("rank", 999), -c["score"])):
        if limit is None and selected and pick["score"] < 75:
            continue
        clip = ({**pick, "start": max(0., pick["start"]), "end": min(duration, pick["end"])} if gaming
                else snap_to_words(pick, words, duration))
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
