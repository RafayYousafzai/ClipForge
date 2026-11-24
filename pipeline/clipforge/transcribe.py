"""Local transcription with word timestamps (MLX Whisper, runs on Apple Silicon GPU)."""
import json
import re
from collections.abc import Callable
from contextlib import nullcontext, redirect_stdout
from io import TextIOBase
import wave
from pathlib import Path
from tempfile import NamedTemporaryFile

import numpy as np

MODEL = "mlx-community/whisper-large-v3-turbo"


def decode_score(samples: np.ndarray, language: str) -> float:
    """Mean log-probability of a forced-language decode, heavily penalised when the
    output is hallucinated (repetition loops, wrong script) — e.g. English speech
    forced into Hindi yields 'पर पर पर…', which Whisper scores deceptively high."""
    import mlx_whisper

    result = mlx_whisper.transcribe(
        samples, path_or_hf_repo=MODEL, language=language, task="transcribe",
        word_timestamps=False, verbose=None, condition_on_previous_text=False,
    )
    segments = result["segments"]
    if not segments:
        return float("-inf")
    score = sum(s["avg_logprob"] for s in segments) / len(segments)
    has_text = any("text" in s for s in segments)
    words = " ".join(s.get("text", "") for s in segments).split()
    if has_text and language != "en":
        # Forced non-English decodes of English speech / game audio / music come out as
        # loops ("इसकी इसकी इसकी…") or a word or two. That is no evidence for the language.
        if len(words) < 3 or len(set(words)) / len(words) < 0.5:
            return float("-inf")
    if len(words) >= 8 and len(set(words)) / len(words) < 0.45:
        score -= 2.0  # repetition loop = hallucination
    if any(s.get("compression_ratio", 0) > 2.4 for s in segments):
        score -= 1.0
    if language == "hi":
        text = "".join(words)
        devanagari = sum("\u0900" <= ch <= "\u097f" for ch in text)
        if text and devanagari / len(text) < 0.3:
            score -= 1.0  # "Hindi" decode came out mostly Latin: it is really English
    return score


def resolve_language(audio: Path | Callable[[], Path], cache: Path) -> tuple[str, bool]:
    if cache.exists():
        decision = json.loads(cache.read_text())
        # Old (v1) caches are trusted except "hi", which v1 often got wrong on English speech.
        if decision.get("v") == 2 or decision["language"] != "hi" or "audio_samples_unavailable" in decision:
            return decision["language"], decision["mixed"]

    window = 30 * 16000
    hi_wins = informative = en_clean = 0
    with wave.open(str(audio() if callable(audio) else audio), "rb") as wav:
        if (wav.getframerate(), wav.getnchannels(), wav.getsampwidth()) != (16000, 1, 2):
            raise ValueError("Expected 16 kHz mono PCM16 audio")
        length = wav.getnframes()
        for quarter in (1, 2, 3):
            start = length * quarter // 4 - window // 2
            wav.setpos(max(0, min(start, length - window)))
            samples = np.frombuffer(wav.readframes(window), dtype="<i2").astype(np.float32) / 32768
            english = decode_score(samples, "en")
            hindi = decode_score(samples, "hi")
            if hindi == float("-inf"):
                if english >= -0.45:
                    en_clean += 1
            else:
                informative += 1
                # Hindi must clearly beat English; ties and near-ties go to English.
                if hindi > english + 0.15:
                    hi_wins += 1
            # After 2 windows, if English won both decisively, quarter 3 cannot flip the vote.
            if quarter == 2 and hi_wins == 0 and (informative == 2 or en_clean == 2):
                break

    language = "hi" if informative and hi_wins * 2 >= informative else "en"
    mixed = language == "hi" and hi_wins < informative
    with NamedTemporaryFile("w", dir=cache.parent, delete=False) as pending:
        json.dump({"language": language, "mixed": mixed, "v": 2}, pending)
    Path(pending.name).replace(cache)
    return language, mixed


class SegmentSamples(TextIOBase):
    """Whisper prints each timestamped segment as it is decoded in verbose mode."""
    def __init__(self, report: Callable[[str], None]) -> None:
        self.report = report
        self.segments = 0
        self.buffer = ""

    def write(self, text: str) -> int:
        self.buffer += text
        while "\n" in self.buffer:
            line, self.buffer = self.buffer.split("\n", 1)
            match = re.match(r"^\[[\d:.]+ --> [\d:.]+\]\s*(.+)", line)
            if match:
                if self.segments < 3 or self.segments % 20 == 0:
                    self.report(match[1].strip()[:240])
                self.segments += 1
        return len(text)


def transcribe(audio: Path, cache: Path, language: str, on_sample: Callable[[str], None] | None = None,
               *, gaming: bool = False) -> list[dict]:
    """Returns a flat list of words: {text, start, end, probability?}. Cached to disk."""
    if cache.exists():
        words = json.loads(cache.read_text())
        if on_sample and words:
            on_sample(" ".join(w["text"] for w in words[:18])[:240])
        return words

    import mlx_whisper

    model = MODEL if language == "en" and not gaming else "mlx-community/whisper-large-v3-mlx"
    prompt = "GTA, chat, bro, let's go, cops, chase, clip it, clutch, GG." if gaming and language == "en" else None
    with redirect_stdout(SegmentSamples(on_sample)) if on_sample else nullcontext():
        result = mlx_whisper.transcribe(str(audio), path_or_hf_repo=model, word_timestamps=True, verbose=bool(on_sample),
                                        language=language, task="transcribe", initial_prompt=prompt, condition_on_previous_text=False)
    words = []
    for seg in result["segments"]:
        for w in seg.get("words", []):
            text = w["word"].strip()
            if text:
                words.append({"text": text, "start": round(w["start"], 3), "end": round(w["end"], 3),
                              **({"probability": float(w["probability"])} if w.get("probability") is not None else {})})
    pending = cache.with_suffix(".tmp")
    pending.write_text(json.dumps(words))
    pending.replace(cache)
    return words


def to_timed_lines(words: list[dict], max_chars: int = 200) -> str:
    """Compact transcript for the LLM: '[123.4] sentence...' per line."""
    lines: list[str] = []
    buf: list[str] = []
    start = 0.
    speaker = None

    def flush() -> None:
        if buf:
            label = f"S{speaker}: " if speaker is not None else ""
            lines.append(f"[{start:.1f}] {label}{' '.join(buf)}")
            buf.clear()

    for word in words:
        if word.get("speaker") != speaker:
            flush()
        if not buf:
            start, speaker = word["start"], word.get("speaker")
        buf.append(word["text"])
        if word["text"].endswith((".", "?", "!")) or sum(len(t) + 1 for t in buf) > max_chars:
            flush()
    flush()
    return "\n".join(lines)
