"""Build frame-aligned source intervals and map captions onto their joined timeline."""
import math
import unicodedata

FPS = 30
REPLAY_SPEED = 0.6
REPLAY_SOURCE_FRAMES = round(1.2 * FPS)
Span = tuple[int, int]


def token(text: str) -> str:
    return "".join(c for c in text.casefold() if unicodedata.category(c)[0] in "LMN")


def edit_words(words: list[dict], start: float, end: float, silence: list[tuple[float, float]],
               *, english: bool, teaser: dict | None = None) -> tuple[list[Span], list[dict]]:
    spoken = sorted(({**w, "start": max(start, w["start"]), "end": min(end, w["end"])}
                     for w in words if max(start, w["start"]) < min(end, w["end"])),
                    key=lambda w: w["start"])
    pad = 0.15
    candidates = list(silence)
    kept = []
    for w in spoken:
        a, b = w["start"], w["end"]
        if english and token(w["text"]) in {"um", "umm", "uh", "uhh", "hmm", "hmmm"}:
            # Require measured silence touching both word edges and clear of other words.
            left = math.floor(a * FPS) / FPS - pad
            right = math.ceil(b * FPS) / FPS + pad
            before = any(max(start, lo) <= left and a <= hi for lo, hi in silence)
            after = any(lo <= b and right <= min(end, hi) for lo, hi in silence)
            isolated = not any(other is not w and other["start"] < right and other["end"] > left
                               for other in spoken)
            if before and after and isolated:
                candidates.append((a, b))
                continue
        kept.append(w)

    merged: list[tuple[float, float]] = []
    for lo, hi in sorted(candidates):
        if merged and lo <= merged[-1][1]:
            merged[-1] = merged[-1][0], max(merged[-1][1], hi)
        else:
            merged.append((lo, hi))

    spans: list[Span] = []
    cursor = math.floor(start * FPS)

    def remove_gap(lo: float, hi: float) -> None:
        nonlocal cursor
        first, last = math.ceil((lo + pad) * FPS), math.floor((hi - pad) * FPS)
        if last - first >= FPS * 0.5:
            spans.append((cursor, first))
            cursor = last

    for lo, hi in merged:
        lo, hi = max(lo, start), min(hi, end)
        for w in kept:
            if w["start"] >= hi:
                break
            if w["end"] > lo:
                remove_gap(lo, w["start"])
                lo = max(lo, w["end"])
        remove_gap(lo, hi)
    spans.append((cursor, math.ceil(end * FPS)))

    # A short candidate may survive padding or the minimum cut length.
    kept = [w for w in spoken if any(w["start"] < hi / FPS and w["end"] > lo / FPS
                                     for lo, hi in spans)]
    mapped = []
    index = offset = 0
    for w in kept:
        while index + 1 < len(spans) and w["start"] >= spans[index][1] / FPS:
            offset += spans[index][1] - spans[index][0]
            index += 1
        delta = (offset - spans[index][0]) / FPS
        mapped.append({**w, "start": round(w["start"] + delta, 6), "end": round(w["end"] + delta, 6)})
    if teaser:
        intro, captions = edit_words(words, teaser["start"], teaser["end"], [], english=False)
        shift = (intro[0][1] - intro[0][0]) / FPS
        for w in mapped:
            for edge in ("start", "end"):
                w[edge] = round(w[edge] + shift, 6)
        return intro + spans, captions + mapped
    return spans, mapped


def insert_replay(spans: list[Span], words: list[dict], peak: float,
                  has_teaser: bool) -> tuple[list[Span], list[dict], int | None]:
    """Insert one replay around the peak and leave its caption interval empty."""
    offset = 0
    frame = math.floor(peak * FPS)
    for i, (lo, hi) in enumerate(spans):
        if (i or not has_teaser) and lo <= frame < hi and hi - lo >= REPLAY_SOURCE_FRAMES:
            finish = min(hi, max(lo + REPLAY_SOURCE_FRAMES, frame + FPS // 2))
            begin = finish - REPLAY_SOURCE_FRAMES
            before = spans[:i] + [(lo, finish)]
            after = ([(finish, hi)] if finish < hi else []) + spans[i+1:]
            stop = (offset + finish - lo) / FPS
            mapped = []
            duration = round(REPLAY_SOURCE_FRAMES / REPLAY_SPEED) / FPS
            for w in words:
                a, b = w["start"], w["end"]
                # Keep a word crossing the splice on the side with more speech.
                if a < stop and stop - a >= b - stop:
                    mapped.append({**w, "end": min(b, stop)})
                else:
                    mapped.append({**w, "start": round(max(a, stop) + duration, 6),
                                   "end": round(b + duration, 6)})
            return before + [(begin, finish)] + after, mapped, len(before)
        offset += hi - lo
    return spans, words, None
