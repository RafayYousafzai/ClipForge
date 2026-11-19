"""Build frame-aligned source intervals and map captions onto their joined timeline."""
import math
import unicodedata

FPS = 30
Span = tuple[int, int]


def token(text: str) -> str:
    return "".join(c for c in text.casefold() if unicodedata.category(c)[0] in "LMN")


def edit_words(words: list[dict], start: float, end: float) -> tuple[list[Span], list[dict]]:
    spoken = sorted((w for w in words if start <= w["start"] < w["end"] <= end),
                    key=lambda w: w["start"])
    kept = []
    previous = ""
    spans: list[Span] = []
    previous_end = start
    for i, w in enumerate(spoken):
        key = token(w["text"])
        repeated = key in {"matlab", "मतलब", "मतलव"} and previous in {"matlab", "मतलब", "मतलव"}
        previous = key
        if key not in {"um", "umm", "uh", "uhh", "hmm", "hmmm", "हम्म", "उम्म"} and not repeated:
            kept.append(w)
            # Pad into nearby silence, without crossing the adjacent word.
            a, b = w["start"], w["end"]
            next_start = spoken[i + 1]["start"] if i + 1 < len(spoken) else end
            gap = a - previous_end
            left = previous_end if gap <= 0.35 else a - 0.05
            lo = math.floor(min(a, left) * FPS)
            hi = math.ceil((b + min(0.075, max(0, next_start - b))) * FPS)
            if spans and lo <= spans[-1][1]:
                spans[-1] = spans[-1][0], max(spans[-1][1], hi)
            else:
                spans.append((lo, hi))
        previous_end = w["end"]
    mapped = []
    index = offset = 0
    for w in kept:
        while index + 1 < len(spans) and w["start"] >= spans[index][1] / FPS:
            offset += spans[index][1] - spans[index][0]
            index += 1
        delta = (offset - spans[index][0]) / FPS
        mapped.append({**w, "start": round(w["start"] + delta, 6), "end": round(w["end"] + delta, 6)})
    return spans, mapped
