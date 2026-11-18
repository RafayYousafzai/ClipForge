"""Ask Claude (via the local Claude Code CLI, headless) to pick the best moments."""
import json
import subprocess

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
                    "score": {"type": "integer", "minimum": 1, "maximum": 100},
                    "reason": {"type": "string"},
                },
                "required": ["start", "end", "title", "hook", "emphasis", "score", "reason"],
            },
        }
    },
    "required": ["clips"],
}

PROMPT = """You are a world-class short-form video editor (TikTok / Reels / Shorts).
Below is a timestamped transcript of a long video. Each line starts with [seconds].

Pick the {n} BEST moments to turn into standalone vertical clips. Quality over quantity:
if only fewer moments are genuinely great, return fewer.

Rules for a great clip:
- {min_len}-{max_len} seconds long.
- The first 3 seconds must hook: a bold claim, a question, a surprising fact, tension or a story opening.
- Fully self-contained: a viewer with zero context understands it. No dangling "as I said earlier".
- Has a payoff: an insight, punchline, answer or emotional peak. End right after the payoff.
- Start at the beginning of a sentence; end at the end of a sentence.
- Clips must not overlap.

For each clip give: start, end (seconds, taken from the transcript timing), a short title,
an on-screen hook (max 7 words, can rephrase for punch), 5-12 emphasis words that literally
appear in the clip, a virality score 1-100, and a one-line reason.

TRANSCRIPT:
{transcript}
"""


def select_clips(transcript: str, n: int = 3, min_len: int = 20, max_len: int = 60,
                 model: str = "opus") -> list[dict]:
    prompt = PROMPT.format(n=n, min_len=min_len, max_len=max_len, transcript=transcript)
    proc = subprocess.run(
        [
            "claude", "-p",
            "--model", model,
            "--output-format", "json",
            "--json-schema", json.dumps(SCHEMA),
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
    clips = sorted(data["clips"], key=lambda c: -c["score"])
    return clips[:n]


def snap_to_words(clip: dict, words: list[dict], pad: float = 0.15) -> dict:
    """Align clip edges to real word boundaries so we never cut mid-word."""
    starts = [w for w in words if w["start"] >= clip["start"] - 1.0]
    first = min(starts, key=lambda w: abs(w["start"] - clip["start"])) if starts else words[0]
    ends = [w for w in words if w["end"] <= clip["end"] + 1.0]
    last = min(ends, key=lambda w: abs(w["end"] - clip["end"])) if ends else words[-1]
    return {**clip, "start": max(0.0, first["start"] - pad), "end": last["end"] + pad + 0.25}
