"""Find likely audience reactions in the mono PCM16 Whisper audio."""
import math
import wave
from pathlib import Path
from statistics import median

import numpy as np

Reaction = tuple[float, float]


def detect_reactions(audio: Path, words: list[dict]) -> list[Reaction]:
    """Return accepted intervals strongest first, ranked by peak RMS above baseline."""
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
    groups: list[tuple[float, float, float]] = []
    onset = None
    peak = 0.0
    # Speech between bursts prevents merging across a spoken word.
    last_speech_end = 0.0
    for i in range(len(levels) + 1):
        start = min(i * step, duration)
        while index < len(speech) and speech[index][1] <= start:
            last_speech_end = max(last_speech_end, speech[index][1])
            index += 1
        talking = index < len(speech) and speech[index][0] < start + step
        if i < len(levels) and not talking:
            baseline = median(levels[max(0, i - 60):i + 61])
            rms = levels[i]
            if rms >= max(0.01, 2.2 * baseline):
                if onset is None:
                    onset = start
                peak = max(peak, rms - baseline)
                continue
        if onset is not None and 0.6 <= start - onset <= 8:
            if groups and onset - groups[-1][1] < 2 and last_speech_end <= groups[-1][1]:
                previous, _, previous_peak = groups.pop()
                groups.append((previous, start, max(previous_peak, peak)))
            else:
                groups.append((onset, start, peak))
        onset = None
        peak = 0.0

    groups = [group for group in groups if group[1] - group[0] <= 8]
    if len(groups) * 30 > duration:
        return []
    return [(lo, hi) for lo, hi, _ in sorted(groups, key=lambda group: -group[2])]
