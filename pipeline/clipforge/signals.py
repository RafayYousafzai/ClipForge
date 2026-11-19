"""Find likely audience reactions in the mono PCM16 Whisper audio."""
import math
import wave
from pathlib import Path
from statistics import median

import numpy as np

Reaction = tuple[float, float]


def detect_reactions(audio: Path, words: list[dict]) -> list[Reaction]:
    levels = []
    with wave.open(str(audio), "rb") as wav:
        if wav.getnchannels() != 1 or wav.getsampwidth() != 2:
            raise ValueError("Expected mono PCM16 audio")
        rate = wav.getframerate()
        block = round(rate * 0.25)
        duration = wav.getnframes() / rate
        while raw := wav.readframes(block):
            samples = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768
            levels.append(math.sqrt(np.mean(samples * samples)))

    step = block / rate
    speech = sorted((w["start"], w["end"]) for w in words)
    index = 0
    reactions = []
    onset = None
    for i, rms in enumerate(levels):
        start = i * step
        while index < len(speech) and speech[index][1] <= start:
            index += 1
        talking = index < len(speech) and speech[index][0] < start + step
        baseline = median(levels[max(0, i - 20):i + 21])
        # -30 dBFS for wordless audio; a lower noise floor for relative peaks.
        loud = (not talking and rms >= 0.032) or rms >= max(0.01, 1.8 * baseline)
        if loud and onset is None:
            onset = start
        elif not loud and onset is not None:
            if start - onset >= 0.6:
                reactions.append((onset, start))
            onset = None
    if onset is not None and duration - onset >= 0.6:
        reactions.append((onset, duration))
    return reactions
