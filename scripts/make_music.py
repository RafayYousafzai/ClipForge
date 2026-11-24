"""Regenerate rich 48 kHz stereo multi-layer background beds with NumPy."""
import math
import wave
from pathlib import Path

import numpy as np

LIBRARY = Path(__file__).resolve().parents[1] / "assets/music"
RATE = 48000


def _midi_hz(note: float) -> float:
    return 440.0 * (2.0 ** ((note - 69.0) / 12.0))


def _lowpass(signal: np.ndarray, cutoff_hz: float) -> np.ndarray:
    rc = 1.0 / (math.tau * cutoff_hz)
    dt = 1.0 / RATE
    alpha = dt / (rc + dt)
    out = np.empty_like(signal)
    acc = 0.0
    for i in range(len(signal)):
        acc += alpha * (signal[i] - acc)
        out[i] = acc
    return out


def _lowpass_fast(signal: np.ndarray, cutoff_hz: float) -> np.ndarray:
    """FFT brickwall-gentle lowpass (fast vectorized warm filter)."""
    spec = np.fft.rfft(signal)
    freqs = np.fft.rfftfreq(len(signal), 1.0 / RATE)
    gain = 1.0 / np.sqrt(1.0 + (freqs / cutoff_hz) ** 4)
    return np.fft.irfft(spec * gain, n=len(signal))


def _stereo_delay(left: np.ndarray, right: np.ndarray, ms_l: float, ms_r: float, mix: float) -> tuple[np.ndarray, np.ndarray]:
    dl = int(RATE * ms_l / 1000.0)
    dr = int(RATE * ms_r / 1000.0)
    wet_l = np.roll(right, dl)
    wet_r = np.roll(left, dr)
    return left + mix * wet_l, right + mix * wet_r


def synthesize(mood: str, filename: str, bpm: int, chords: list[int], minor: bool, *,
               style: str, seed: int) -> None:
    rng = np.random.default_rng(seed)
    beat = 60.0 / bpm
    bars = 8
    total_beats = bars * 4
    length = round(total_beats * beat * RATE)
    t = np.arange(length, dtype=np.float64) / RATE
    beat_pos = t / beat
    bar_idx = (beat_pos.astype(int) // 4) % len(chords)
    step_idx = beat_pos.astype(int) % 16

    left = np.zeros(length, dtype=np.float64)
    right = np.zeros(length, dtype=np.float64)

    # 1. Warm detuned stereo Rhodes/pad chords (8-bar progression with gentle movement)
    bar_len = 4.0 * beat
    bar_t = t % bar_len
    pad_env = np.minimum(1.0, np.minimum(bar_t / 0.14, (bar_len - bar_t) / 0.18))
    intervals = (0, 3, 7, 10) if minor else (0, 4, 7, 11)
    pad_l = np.zeros(length)
    pad_r = np.zeros(length)
    for bar in range(bars):
        lo = round(bar * bar_len * RATE)
        hi = min(length, round((bar + 1) * bar_len * RATE))
        seg_t = t[lo:hi] - bar * bar_len
        root = chords[bar % len(chords)] + 12
        chord_l = np.zeros(hi - lo)
        chord_r = np.zeros(hi - lo)
        for idx, semi in enumerate(intervals):
            f = _midi_hz(root + semi)
            detune = 0.0028 * (idx + 1)
            # Soft electric piano / warm pad harmonics (1st + 2nd + soft 3rd)
            osc_l = (np.sin(math.tau * f * (1.0 - detune) * seg_t)
                     + 0.28 * np.sin(math.tau * 2 * f * (1.0 - detune) * seg_t) * np.exp(-1.5 * seg_t)
                     + 0.10 * np.sin(math.tau * 3 * f * seg_t) * np.exp(-3.0 * seg_t))
            osc_r = (np.sin(math.tau * f * (1.0 + detune) * seg_t)
                     + 0.28 * np.sin(math.tau * 2 * f * (1.0 + detune) * seg_t) * np.exp(-1.5 * seg_t)
                     + 0.10 * np.sin(math.tau * 3 * f * seg_t) * np.exp(-3.0 * seg_t))
            chord_l += osc_l
            chord_r += osc_r
        pad_l[lo:hi] = chord_l / len(intervals)
        pad_r[lo:hi] = chord_r / len(intervals)
    cutoff = {"hype": 2400.0, "funny": 3200.0, "emotional": 1500.0, "chill": 1750.0}[style]
    pad_l = _lowpass_fast(pad_l * pad_env, cutoff)
    pad_r = _lowpass_fast(pad_r * pad_env, cutoff)

    # 2. Plucked top melody / Rhodes texture on sparse rhythmic beats (adds musical polish)
    pluck_l = np.zeros(length)
    pluck_r = np.zeros(length)
    arp_pattern = {
        "hype": [(0, 12), (1.5, 15), (3, 19), (4, 15), (5.5, 19), (7, 22)],
        "funny": [(0, 16), (0.5, 19), (1.5, 24), (2.5, 19), (3.5, 21)],
        "emotional": [(0, 15), (2, 19), (4, 22), (6, 19)],
        "chill": [(0, 14), (1.5, 19), (3.0, 23), (5.0, 19), (6.5, 16)],
    }[style]
    for bar in range(0, bars, 2):
        root = chords[bar % len(chords)] + 12
        for offset_beat, semi in arp_pattern:
            start = round((bar * 4 + offset_beat) * beat * RATE)
            dur = round(min(1.6 * beat, 0.9) * RATE)
            if start >= length:
                continue
            hi = min(length, start + dur)
            nt = np.arange(hi - start) / RATE
            f = _midi_hz(root + semi)
            tone = (np.sin(math.tau * f * nt) + 0.25 * np.sin(math.tau * 2 * f * nt)) * (1.0 - np.exp(-120 * nt)) * np.exp(-5.5 * nt)
            pan = 0.35 if (semi % 2 == 0) else 0.65
            pluck_l[start:hi] += tone * (1.0 - pan)
            pluck_r[start:hi] += tone * pan

    # 3. Sub-808 / warm bass following chord roots
    bass = np.zeros(length)
    bass_beats = {
        "hype": [0, 1.5, 2.5, 3.5],
        "funny": [0, 1, 2, 2.5, 3.5],
        "emotional": [0, 2],
        "chill": [0, 1.5, 3],
    }[style]
    for bar in range(bars):
        f = _midi_hz(chords[bar % len(chords)])
        for b_off in bass_beats:
            start = round((bar * 4 + b_off) * beat * RATE)
            dur = round(1.1 * beat * RATE)
            if start >= length:
                continue
            hi = min(length, start + dur)
            nt = np.arange(hi - start) / RATE
            env = (1.0 - np.exp(-90.0 * nt)) * np.exp(-3.4 * nt)
            sub = np.tanh(1.5 * (np.sin(math.tau * f * nt) + 0.22 * np.sin(math.tau * 2 * f * nt))) * env
            bass[start:hi] += sub
    bass = _lowpass_fast(bass, 280.0)

    # 4. Crisp percussion (punchy kick, snappy snare/clap on 2 & 4, swung hi-hats)
    kick = np.zeros(length)
    snare = np.zeros(length)
    hats = np.zeros(length)
    kick_steps = {
        "hype": [0, 1.5, 2.5, 3.25],
        "funny": [0, 1.5, 2.0, 3.5],
        "emotional": [0, 2.5],
        "chill": [0, 2.5],
    }[style]
    for bar in range(bars):
        for k in kick_steps:
            start = round((bar * 4 + k) * beat * RATE)
            dur = round(0.24 * RATE)
            if start >= length:
                continue
            hi = min(length, start + dur)
            nt = np.arange(hi - start) / RATE
            pitch = 46.0 + 115.0 * np.exp(-48.0 * nt)
            phase = math.tau * np.cumsum(pitch) / RATE
            kick[start:hi] += np.tanh(1.4 * np.sin(phase) * np.exp(-15.0 * nt))
        for s in (1.0, 3.0):
            start = round((bar * 4 + s) * beat * RATE)
            dur = round(0.16 * RATE)
            if start >= length:
                continue
            hi = min(length, start + dur)
            nt = np.arange(hi - start) / RATE
            body = np.sin(math.tau * 185.0 * nt) * np.exp(-26.0 * nt)
            noise = rng.standard_normal(hi - start) * np.exp(-24.0 * nt)
            snare[start:hi] += 0.45 * body + 0.55 * (noise - np.roll(noise, 1))
        for h_idx in range(8):
            swing = 0.04 if h_idx % 2 == 1 else 0.0
            start = round((bar * 4 + h_idx * 0.5 + swing) * beat * RATE)
            dur = round(0.055 * RATE)
            if start >= length:
                continue
            hi = min(length, start + dur)
            nt = np.arange(hi - start) / RATE
            n = rng.standard_normal(hi - start)
            hp = n - np.roll(n, 1)
            accent = 1.0 if h_idx % 2 == 0 else 0.55
            hats[start:hi] += accent * hp * np.exp(-75.0 * nt)
    snare = _lowpass_fast(snare, 5200.0)
    hats = _lowpass_fast(hats, 9500.0)

    # Mix & stereo ambience
    drums_lvl = {"hype": 0.34, "funny": 0.28, "emotional": 0.16, "chill": 0.22}[style]
    pad_lvl = {"hype": 0.26, "funny": 0.24, "emotional": 0.36, "chill": 0.34}[style]
    pluck_lvl = {"hype": 0.16, "funny": 0.22, "emotional": 0.18, "chill": 0.18}[style]
    bass_lvl = {"hype": 0.32, "funny": 0.26, "emotional": 0.26, "chill": 0.28}[style]

    left = pad_lvl * pad_l + pluck_lvl * pluck_l + bass_lvl * bass + drums_lvl * (kick + 0.65 * snare + 0.24 * hats)
    right = pad_lvl * pad_r + pluck_lvl * pluck_r + bass_lvl * bass + drums_lvl * (kick + 0.65 * snare + 0.20 * np.roll(hats, 40))
    left, right = _stereo_delay(left, right, 165.0, 220.0, 0.16)

    # Soft saturation + normalize to ~-16 dBFS RMS (consistent mastered bed level)
    stereo = np.stack([left, right], axis=1)
    rms = float(np.sqrt(np.mean(stereo ** 2)))
    if rms > 1e-6:
        stereo *= 0.16 / rms
    stereo = np.tanh(stereo * 1.15) * 0.88
    # Seamless loop edge taper (3ms)
    edge = min(144, length // 4)
    ramp = np.linspace(0.0, 1.0, edge)[:, None]
    stereo[:edge] *= ramp
    stereo[-edge:] *= ramp[::-1]

    pcm = np.clip(np.round(stereo * 32767.0), -32768, 32767).astype("<i2")
    path = LIBRARY / mood / filename
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wav:
        wav.setparams((2, 2, RATE, 0, "NONE", ""))
        wav.writeframes(pcm.tobytes())


if __name__ == "__main__":
    synthesize("hype", "studio.wav", 124, [40, 43, 38, 45], True, style="hype", seed=101)
    synthesize("hype", "drive.wav", 128, [38, 41, 43, 36], True, style="hype", seed=102)
    synthesize("funny", "studio.wav", 112, [48, 53, 50, 55], False, style="funny", seed=201)
    synthesize("funny", "bounce.wav", 116, [45, 50, 48, 53], False, style="funny", seed=202)
    synthesize("emotional", "studio.wav", 86, [45, 41, 48, 43], True, style="emotional", seed=301)
    synthesize("emotional", "horizon.wav", 82, [43, 40, 45, 38], True, style="emotional", seed=302)
    synthesize("chill", "studio.wav", 94, [41, 46, 43, 48], False, style="chill", seed=401)
    synthesize("chill", "midnight.wav", 90, [45, 48, 43, 41], True, style="chill", seed=402)
