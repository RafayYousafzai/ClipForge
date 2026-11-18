"""Local transcription with word timestamps (MLX Whisper, runs on Apple Silicon GPU)."""
import json
from pathlib import Path

MODEL = "mlx-community/whisper-large-v3-turbo"


def transcribe(audio: Path, cache: Path) -> list[dict]:
    """Returns a flat list of words: {text, start, end}. Cached to disk."""
    if cache.exists():
        return json.loads(cache.read_text())

    import mlx_whisper

    result = mlx_whisper.transcribe(str(audio), path_or_hf_repo=MODEL, word_timestamps=True, verbose=False)
    words = []
    for seg in result["segments"]:
        for w in seg.get("words", []):
            text = w["word"].strip()
            if text:
                words.append({"text": text, "start": round(w["start"], 3), "end": round(w["end"], 3)})
    pending = cache.with_suffix(".tmp")
    pending.write_text(json.dumps(words))
    pending.replace(cache)
    return words


def to_timed_lines(words: list[dict], max_chars: int = 200) -> str:
    """Compact transcript for the LLM: '[123.4] sentence...' per line."""
    lines, buf, line_start = [], [], None
    for w in words:
        if line_start is None:
            line_start = w["start"]
        buf.append(w["text"])
        if w["text"][-1:] in ".?!" or sum(len(x) + 1 for x in buf) > max_chars:
            lines.append(f"[{line_start:.1f}] {' '.join(buf)}")
            buf, line_start = [], None
    if buf:
        lines.append(f"[{line_start:.1f}] {' '.join(buf)}")
    return "\n".join(lines)
