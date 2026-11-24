"""Offline vocal separation and speaker labels on the source timeline."""
from collections.abc import Callable
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING

import numpy as np
import soundfile as sf

if TYPE_CHECKING:
    from demucs.apply import Model
    from speechbrain.inference.speaker import EncoderClassifier

RATE = 16000
WINDOW = int(1.5 * RATE)


class SeparationError(RuntimeError):
    """Vocal separation was explicitly required and could not finish."""


def noisy_mix(audio: Path) -> bool:
    """Estimate non-speech energy on short probes spread across the recording.

    Speech concentrates in the voice band and its spectrum changes with syllables.
    Sustained beds and out-of-band effects contribute to the non-speech estimate.
    """
    total = background = 0.
    with sf.SoundFile(audio) as stream:
        block = 4 * RATE
        count = min(16, max(1, len(stream) // block))
        taper = np.hanning(512)
        for offset in np.linspace(0, max(0, len(stream) - block), count, dtype=int):
            stream.seek(int(offset))
            samples = stream.read(block, dtype="float32")
            if len(samples) < 512:
                continue
            frames = np.lib.stride_tricks.sliding_window_view(samples, 512)[::256]
            power = abs(np.fft.rfft(frames * taper)) ** 2
            energy = power.sum(axis=1)
            if energy.mean() < .0001 * (taper ** 2).sum() * 256:
                continue
            # A persistent spectral floor survives across speech pauses.
            floor = np.quantile(power, .15, axis=0)
            residual = np.maximum(power - floor, 0)
            speech_band = residual[:, 4:116].sum(axis=1)  # ~125–3600 Hz
            total += float(energy.sum())
            background += float((energy - speech_band).sum())
    return total > 0 and background / total > .42


def _load_demucs() -> "Model":
    from demucs.hf import load_safetensors_model
    from huggingface_hub import try_to_load_from_cache

    # The published htdemucs bag contains this single checkpoint.
    weights = try_to_load_from_cache("adefossez/HTDemucs", "955717e8.safetensors")
    if not isinstance(weights, str):
        raise FileNotFoundError("Cached htdemucs weights are missing")
    return load_safetensors_model(weights).eval()


def _vocal_chunk(model: "Model", samples: np.ndarray, device: str) -> np.ndarray:
    import torch
    from demucs.apply import apply_model
    from demucs.audio import convert_audio

    with torch.inference_mode():
        mix = convert_audio(torch.from_numpy(samples)[None], RATE, model.samplerate, model.audio_channels)
        mono = mix.mean(0)
        mean, scale = mono.mean(), mono.std(unbiased=False).clamp_min(1e-8)
        stems = apply_model(model, ((mix - mean) / scale)[None], device=device, split=True, shifts=0)
        vocals = stems[0, model.sources.index("vocals")] * scale + mean
        return convert_audio(vocals, model.samplerate, RATE, 1)[0].cpu().numpy()


def separate(audio: Path, output: Path, report: Callable[[], None]) -> Path:
    if output.is_file():
        return output
    import torch

    report()
    with sf.SoundFile(audio) as source, TemporaryDirectory(dir=output.parent) as tmp:
        model = _load_demucs()
        device = "mps" if torch.backends.mps.is_available() else "cpu"
        if device != "cpu":
            try:
                model.to(device)
            except (RuntimeError, NotImplementedError):
                device = "cpu"
                model.cpu()
        pending = Path(tmp) / output.name
        # Overlapping context protects words on a block boundary. Write only its core.
        block = RATE * 30
        with sf.SoundFile(pending, "w", samplerate=RATE, channels=1, subtype="PCM_16") as sink:
            for start in range(0, len(source), block):
                begin = max(0, start - RATE)
                end = min(start + block, len(source))
                source.seek(begin)
                samples = source.read(end + RATE - begin, dtype="float32")
                # Round resampler input to whole seconds so the round trip preserves every sample.
                samples = np.pad(samples, (0, -len(samples) % RATE))
                try:
                    vocals = _vocal_chunk(model, samples, device)
                except (RuntimeError, NotImplementedError):
                    if device == "cpu":
                        raise
                    device = "cpu"
                    model.cpu()
                    vocals = _vocal_chunk(model, samples, device)
                sink.write(vocals[start - begin:end - begin])
        pending.replace(output)
    return output


def speaker_labels(embeddings: np.ndarray, threshold: float = .55) -> np.ndarray:
    """Average-link cosine clustering, with bounded memory for multi-hour recordings."""
    from scipy.cluster.hierarchy import cut_tree, linkage

    unit = embeddings / np.maximum(np.linalg.norm(embeddings, axis=1, keepdims=True), 1e-8)
    if len(unit) < 2:
        return np.ones(len(unit), dtype=int)
    sample = np.linspace(0, len(unit) - 1, min(1500, len(unit)), dtype=int)
    tree = linkage(unit[sample], method="average", metric="cosine")
    count = min(6, 1 + np.count_nonzero(tree[:, 2] > threshold))
    labels = cut_tree(tree, n_clusters=[count]).ravel()
    if len(sample) < len(unit):
        centers = np.stack([unit[sample[labels == i]].mean(axis=0) for i in range(count)])
        centers /= np.maximum(np.linalg.norm(centers, axis=1, keepdims=True), 1e-8)
        labels = np.argmax(unit @ centers.T, axis=1)
    ids = {label: i for i, label in enumerate(dict.fromkeys(labels), 1)}
    return np.array([ids[label] for label in labels])


def _encoder() -> "EncoderClassifier":
    from speechbrain.inference.speaker import EncoderClassifier
    from speechbrain.utils.fetching import FetchConfig

    return EncoderClassifier.from_hparams(
        source="speechbrain/spkrec-ecapa-voxceleb",
        savedir=str(Path(__file__).resolve().parents[1] / "models/spkrec-ecapa"),
        fetch_config=FetchConfig(allow_network=False),
    )


def diarize(audio: Path, words: list[dict]) -> list[dict]:
    if not words:
        return []
    import torch

    regions: list[tuple[int, int]] = []
    with sf.SoundFile(audio) as source:
        for word in sorted(words, key=lambda w: w["start"]):
            start = max(0, min(round(word["start"] * RATE), len(source) - 1))
            end = min(len(source), max(start + 1, round(word["end"] * RATE)))
            if regions and start - regions[-1][1] <= RATE // 4:
                regions[-1] = regions[-1][0], max(regions[-1][1], end)
            else:
                regions.append((start, end))
        encoder = _encoder()
        device = "mps" if torch.backends.mps.is_available() else "cpu"
        if device != "cpu":
            try:
                encoder.mods.to(device)
                encoder.device = device
            except Exception:  # noqa: BLE001 - fall back to CPU if MPS cannot host the model
                device = "cpu"
        windows = []
        for start, end in regions:
            last = max(start, end - WINDOW)
            for offset in [*range(start, last, WINDOW // 2), last]:
                windows.append((offset, min(end, offset + WINDOW)))
        embeddings = []
        with torch.inference_mode():
            for i in range(0, len(windows), 64):
                batch = []
                for start, end in windows[i:i + 64]:
                    source.seek(start)
                    samples = source.read(end - start, dtype="float32")
                    batch.append(np.pad(samples, (0, WINDOW - len(samples))))
                encoded = encoder.encode_batch(torch.from_numpy(np.stack(batch)).to(device))
                embeddings.extend(encoded.reshape(len(batch), -1).cpu().numpy())
    labels = speaker_labels(np.stack(embeddings))
    centers = np.array([(a + b) / (2 * RATE) for a, b in windows])
    boundaries = (centers[:-1] + centers[1:]) / 2
    for i, ((_, end), (start, _)) in enumerate(zip(windows, windows[1:])):
        if end <= start:
            boundaries[i] = (end + start) / (2 * RATE)
    return [{**w, "speaker": int(labels[np.searchsorted(boundaries, (w["start"] + w["end"]) / 2)])}
            for w in words]
