"""Local transcription with word timestamps (MLX Whisper, runs on Apple Silicon GPU)."""
import json
import math
import wave
from collections import Counter
from pathlib import Path

MODEL = "mlx-community/whisper-large-v3-turbo"


def detect_languages(audio: Path) -> list[str]:
    import mlx.core as mx
    import numpy as np
    from mlx_whisper.audio import N_FRAMES, N_SAMPLES, SAMPLE_RATE, log_mel_spectrogram, pad_or_trim
    from mlx_whisper.transcribe import ModelHolder

    model = ModelHolder.get_model(MODEL, mx.float16)
    votes = []
    with wave.open(str(audio), "rb") as wav:
        if (wav.getframerate(), wav.getnchannels(), wav.getsampwidth()) != (SAMPLE_RATE, 1, 2):
            raise ValueError("Expected 16 kHz mono PCM16 audio")
        length = wav.getnframes()
        count = max(1, min(6, math.ceil(length / N_SAMPLES)))
        for i in range(count):
            wav.setpos(i * max(0, length - N_SAMPLES) // max(1, count - 1))
            samples = np.frombuffer(wav.readframes(N_SAMPLES), dtype="<i2").astype(np.float32) / 32768
            mel = log_mel_spectrogram(pad_or_trim(mx.array(samples), N_SAMPLES), n_mels=model.dims.n_mels)
            _, probabilities = model.detect_language(pad_or_trim(mel, N_FRAMES, axis=-2).astype(mx.float16))
            votes.append(max(probabilities, key=probabilities.get))
    return votes


def resolve_language(audio: Path, cache: Path) -> tuple[str, bool]:
    if cache.exists():
        votes = json.loads(cache.read_text())
    else:
        votes = detect_languages(audio)
        pending = cache.with_suffix(".tmp")
        pending.write_text(json.dumps(votes))
        pending.replace(cache)
    language = Counter(votes).most_common(1)[0][0]
    return language, "hi" in votes and "en" in votes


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
