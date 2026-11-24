"""Build frame-aligned source intervals and map captions onto their joined timeline."""
import math
import unicodedata

FPS = 30
REPLAY_SPEED = 0.6
REPLAY_SOURCE_FRAMES = round(1.2 * FPS)
Span = tuple[int, int]


ENGLISH_FILLERS = {"um", "umm", "uh", "uhh", "hmm", "hmmm"}
HINGLISH_FILLERS = ENGLISH_FILLERS | {"matlab"}


def token(text: str) -> str:
    return "".join(c for c in text.casefold() if unicodedata.category(c)[0] in "LMN")


def edit_words(words: list[dict], start: float, end: float, silence: list[tuple[float, float]],
               *, english: bool, teaser: dict | None = None, fps: int = FPS,
               fillers: set[str] | None = None) -> tuple[list[Span], list[dict]]:
    spoken = sorted(({**w, "start": max(start, w["start"]), "end": min(end, w["end"])}
                     for w in words if max(start, w["start"]) < min(end, w["end"])),
                    key=lambda w: w["start"])
    pad = 0.15
    filler_set = fillers if fillers is not None else (ENGLISH_FILLERS if english else set())
    candidates = list(silence)
    kept = []
    for w in spoken:
        a, b = w["start"], w["end"]
        if filler_set and token(w["text"]) in filler_set:
            # Require measured silence touching both word edges and clear of other words.
            left = math.floor(a * fps) / fps - pad
            right = math.ceil(b * fps) / fps + pad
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
    cursor = math.floor(start * fps)

    def remove_gap(lo: float, hi: float) -> None:
        nonlocal cursor
        first, last = math.ceil((lo + pad) * fps), math.floor((hi - pad) * fps)
        if last - first >= fps * 0.5:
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
    spans.append((cursor, math.ceil(end * fps)))

    # A short candidate may survive padding or the minimum cut length.
    kept = [w for w in spoken if any(w["start"] < hi / fps and w["end"] > lo / fps
                                     for lo, hi in spans)]
    mapped = []
    index = offset = 0
    for w in kept:
        while index + 1 < len(spans) and w["start"] >= spans[index][1] / fps:
            offset += spans[index][1] - spans[index][0]
            index += 1
        delta = (offset - spans[index][0]) / fps
        mapped.append({**w, "start": round(w["start"] + delta, 6), "end": round(w["end"] + delta, 6)})
    if teaser:
        intro, captions = edit_words(words, teaser["start"], teaser["end"], [], english=False, fps=fps)
        shift = (intro[0][1] - intro[0][0]) / fps
        for w in mapped:
            for edge in ("start", "end"):
                w[edge] = round(w[edge] + shift, 6)
        return intro + spans, captions + mapped
    return spans, mapped


def insert_replay(spans: list[Span], words: list[dict], peak: float,
                  has_teaser: bool, *, fps: int = FPS) -> tuple[list[Span], list[dict], int | None]:
    """Insert one replay around the peak and leave its caption interval empty."""
    replay_frames = round(1.2 * fps)
    offset = 0
    frame = math.floor(peak * fps)
    for i, (lo, hi) in enumerate(spans):
        if (i or not has_teaser) and lo <= frame < hi and hi - lo >= replay_frames:
            finish = min(hi, max(lo + replay_frames, frame + fps // 2))
            begin = finish - replay_frames
            before = spans[:i] + [(lo, finish)]
            after = ([(finish, hi)] if finish < hi else []) + spans[i+1:]
            stop = (offset + finish - lo) / fps
            mapped = []
            duration = round(replay_frames / REPLAY_SPEED) / fps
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
