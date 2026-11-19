"""Local transcription with word timestamps (MLX Whisper, runs on Apple Silicon GPU)."""
import json
import wave
from pathlib import Path
from tempfile import NamedTemporaryFile

import numpy as np

MODEL = "mlx-community/whisper-large-v3-turbo"


def decode_score(samples: np.ndarray, language: str) -> float:
    import mlx_whisper

    result = mlx_whisper.transcribe(
        samples, path_or_hf_repo=MODEL, language=language, task="transcribe",
        word_timestamps=False, verbose=None, condition_on_previous_text=False,
    )
    scores = [segment["avg_logprob"] for segment in result["segments"]]
    return sum(scores) / len(scores) if scores else float("-inf")


def resolve_language(audio: Path, cache: Path) -> tuple[str, bool]:
    if cache.exists():
        decision = json.loads(cache.read_text())
        return decision["language"], decision["mixed"]

    window = 30 * 16000
    hi_wins = 0
    with wave.open(str(audio), "rb") as wav:
        if (wav.getframerate(), wav.getnchannels(), wav.getsampwidth()) != (16000, 1, 2):
            raise ValueError("Expected 16 kHz mono PCM16 audio")
        length = wav.getnframes()
        for quarter in (1, 2, 3):
            start = length * quarter // 4 - window // 2
            wav.setpos(max(0, min(start, length - window)))
            samples = np.frombuffer(wav.readframes(window), dtype="<i2").astype(np.float32) / 32768
            english = decode_score(samples, "en")
            if decode_score(samples, "hi") > english:
                hi_wins += 1

    language = "hi" if hi_wins >= 2 else "en"
    mixed = hi_wins == 2
    with NamedTemporaryFile("w", dir=cache.parent, delete=False) as pending:
        json.dump({"language": language, "mixed": mixed}, pending)
    Path(pending.name).replace(cache)
    return language, mixed


def transcribe(audio: Path, cache: Path, language: str) -> list[dict]:
    """Returns a flat list of words: {text, start, end}. Cached to disk."""
    if cache.exists():
        return json.loads(cache.read_text())

    import mlx_whisper

    # turbo is weak on non-English; use full large-v3 there
    model = MODEL if language == "en" else "mlx-community/whisper-large-v3-mlx"
    result = mlx_whisper.transcribe(str(audio), path_or_hf_repo=model, word_timestamps=True, verbose=False,
                                    language=language, task="transcribe", condition_on_previous_text=False)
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
