"""Regenerate the four original, four-bar PCM loops with the standard library."""
import math
import random
import struct
import wave
from pathlib import Path

LIBRARY = Path(__file__).resolve().parents[1] / "assets/music"
RATE = 22050


def synthesize(mood: str, bpm: int, chords: list[int], minor: bool) -> None:
    beat = 60 / bpm
    length = round(16 * beat * RATE)
    rng = random.Random(bpm)
    samples = bytearray()
    previous_noise = 0.
    for i in range(length):
        position = i * 16 / length
        tick = int(position)
        t = (position % 1) * beat
        hat_age = (position % .5) * beat
        bar_age = (position % 4) * beat
        root = 440 * 2 ** ((chords[tick // 4] - 69) / 12)
        sine = math.sin
        kick = sine(math.tau * (48 * t + 4 * (1 - math.exp(-40 * t)))) * math.exp(-19 * t)
        noise = rng.uniform(-1, 1)
        hat = (noise - previous_noise) * math.exp(-90 * hat_age)
        previous_noise = noise
        bass = sine(math.tau * root * t) * (1 - math.exp(-80 * t)) * math.exp(-6 * t)
        chord = sum(sine(math.tau * root * 2 ** (n / 12) * bar_age) for n in (12, 15 if minor else 16, 19)) / 3
        pad = chord * min(1, bar_age / .12, (4 * beat - bar_age) / .2)
        groove = 1 if mood == "hype" or tick % 2 == 0 else .38
        mix = .32 * kick * groove + .075 * hat + .24 * bass + .21 * pad
        edge = min(1, i / 96, (length - 1 - i) / 96)
        samples.extend(struct.pack("<h", round(32767 * mix * edge)))
    path = LIBRARY / mood / "studio.wav"
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wav:
        wav.setparams((1, 2, RATE, 0, "NONE", ""))
        wav.writeframes(samples)


if __name__ == "__main__":
    synthesize("hype", 126, [40, 43, 38, 45], True)
    synthesize("funny", 112, [48, 53, 50, 55], False)
    synthesize("emotional", 90, [45, 41, 48, 43], True)
    synthesize("chill", 96, [41, 46, 43, 48], False)
