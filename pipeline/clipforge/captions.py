"""Assess caption quality and localize the retained words in their timed slots."""
import hashlib
import json
import re
from bisect import bisect_right
import unicodedata
from pathlib import Path

from .edit import FPS, token
from .select_clips import ask_claude


PAUSE = 0.35
SENTENCE_END = re.compile(r"""[.!?…。！？]["'”’)]*$""")
CHUNK_END = re.compile(r"""[.,!?;:…。！？]["'”’)]*$""")
STOCK_PHRASES = {"thankyou", "thanksforwatching", "thankyouforwatching", "subscribe",
                 "pleasesubscribe", "music", "applause", "laughter"}


def _mark_run(run: list[dict]) -> None:
    """Check contiguous source speech before any cut, translation or replay."""
    tokens = [token(w["text"]) for w in run]
    rejected: set[int] = set()
    sentence = 0
    for i, word in enumerate(run):
        if i + 1 == len(run) or SENTENCE_END.search(word["text"]):
            if "".join(tokens[sentence:i + 1]) in STOCK_PHRASES:
                rejected.update(range(sentence, i + 1))
            sentence = i + 1

    # Candidate phrase lengths end at another occurrence of the first word.
    positions: dict[str, list[int]] = {}
    for i, key in enumerate(tokens):
        positions.setdefault(key, []).append(i)
    i = 0
    while i < len(run):
        matches = positions[tokens[i]]
        end = i + 1
        for j in range(bisect_right(matches, i), len(matches)):
            width = matches[j] - i
            if i + 3 * width > len(run):
                break
            phrase = tokens[i:i + width]
            if tokens[i + width:i + 2 * width] == phrase == tokens[i + 2 * width:i + 3 * width]:
                end = i + 3 * width
                while tokens[end:end + width] == phrase:
                    end += width
                rejected.update(range(i, end))
                break
        i = end

    for i, w in enumerate(run):
        prob = w.get("probability")
        w["_keep"] = (i not in rejected and bool(tokens[i])
                      and 0 < round(w["end"] - w["start"], 6) <= 1.2
                      and (prob is None or prob >= .45))
        w["_isolated"] = len(run) == 1


def assess_words(words: list[dict]) -> list[dict]:
    assessed = sorted((w.copy() for w in words), key=lambda w: w["start"])
    start = 0
    for i in range(1, len(assessed)):
        if assessed[i]["start"] - assessed[i - 1]["end"] > PAUSE + 1e-6:
            _mark_run(assessed[start:i])
            start = i
    _mark_run(assessed[start:])
    return assessed


def _speech_time(words: list[dict]) -> float:
    """Union of Whisper word intervals on the edited clip's timeline."""
    total = end = 0.
    for w in words:
        total += max(0., w["end"] - max(end, w["start"]))
        end = max(end, w["end"])
    return total


def reliable_captions(words: list[dict], cuts: list[int]) -> tuple[list[dict], str]:
    groups: list[list[dict]] = []
    group: list[dict] = []
    for w in words:
        if not w["_keep"]:
            group = []
            continue
        if group:
            last = group[-1]
            if (CHUNK_END.search(last["text"]) or w["start"] - last["end"] > PAUSE + 1e-6
                    or any(last["start"] < frame / FPS <= w["start"] + 1e-6 for frame in cuts)):
                group = []
        if not group:
            groups.append(group)
        group.append(w)

    kept: list[dict] = []
    for group in groups:
        if len(group) == 1:
            w = group[0]
            if (not w["_isolated"] or (w.get("probability") or 0) < .8
                    or sum(c.isalnum() for c in w["text"]) < 2):
                continue
        # A four-word remainder fits as two pairs without a dangling singleton.
        cursor = 0
        while cursor < len(group):
            size = 2 if len(group) - cursor == 4 else 3
            for offset, w in enumerate(group[cursor:cursor + size]):
                kept.append({k: v for k, v in w.items() if not k.startswith("_")} | {"chunkStart": offset == 0})
            cursor += size

    speech = _speech_time(words)
    coverage = _speech_time(kept) / speech if speech else 0.
    probs = [w["probability"] for w in kept if w.get("probability") is not None]
    mean = sum(probs) / len(probs) if probs else None
    enabled = coverage + 1e-9 >= .35 and (mean is None or mean + 1e-9 >= .6)
    confidence = "unknown" if mean is None else f"{mean:.2f}"
    decision = "on" if enabled else "off"
    message = f"Captions {decision} (speech coverage {coverage:.0%}, mean probability {confidence})"
    return (kept if enabled else []), message


def localize(words: list[dict], mode: str, cache: Path) -> list[dict]:
    texts = [w["text"] for w in words]
    non_latin = any(c.isalpha() and "LATIN" not in unicodedata.name(c, "") for t in texts for c in t)
    if mode == "native" or (mode == "roman" and not non_latin):
        return words
    key = hashlib.sha256(json.dumps([mode, texts]).encode()).hexdigest()[:16]
    path = cache / f"captions-{key}.json"
    if path.exists():
        labels = json.loads(path.read_text())
    else:
        instruction = ("Transliterate into natural Roman script (Hindi as Hinglish). Preserve English."
                       if mode == "roman" else "Translate into conversational English, preserving the meaning in context.")
        schema = {"type": "object", "required": ["labels"], "properties": {
            "labels": {"type": "array", "minItems": len(words), "maxItems": len(words),
                       "items": {"type": "string"}}}}
        prompt = (f"{instruction} Return one short label per source word in the same order. "
                  "Align meaning with each timed slot. Input words: " + json.dumps(texts, ensure_ascii=False))
        labels = ask_claude(prompt, schema, "haiku").get("labels")
    if (not isinstance(labels, list) or len(labels) != len(words)
            or not all(isinstance(t, str) and t.strip() for t in labels)):
        return words
    if not path.exists():
        pending = path.with_suffix(".tmp")
        pending.write_text(json.dumps(labels))
        pending.replace(path)
    return [{**w, "text": w["text"] if mode == "roman" and w["text"].isascii() else label}
            for w, label in zip(words, labels, strict=True)]


def english_text(clips: list[dict], work: Path) -> None:
    """Rewrite hook/title/emphasis of clips into natural English (in place), cached.
    Used when the user asks for English captions on moments that were written in
    Hinglish/Hindi (e.g. after a language mis-detection)."""
    cache = work / "english-text.json"
    known = json.loads(cache.read_text()) if cache.exists() else {}
    todo = [c for c in clips if f"{c['start']:.2f}" not in known]
    if todo:
        schema = {"type": "object", "properties": {"items": {"type": "array", "items": {
            "type": "object", "properties": {"title": {"type": "string"}, "hook": {"type": "string"},
                                             "emphasis": {"type": "array", "items": {"type": "string"}}},
            "required": ["title", "hook", "emphasis"]}}}, "required": ["items"]}
        payload = [{"title": c["title"], "hook": c["hook"], "emphasis": c.get("emphasis", [])} for c in todo]
        prompt = ("Rewrite each item in natural, punchy English for a short-form video. Keep the meaning and "
                  "energy, same item count and order. title: short; hook: max 7 words; emphasis: single English "
                  "words. If already English, keep as is.\n" + json.dumps(payload, ensure_ascii=False))
        try:
            items = ask_claude(prompt, schema, "haiku", timeout=180).get("items", [])
        except Exception:
            items = []
        if len(items) == len(todo):
            for c, item in zip(todo, items):
                known[f"{c['start']:.2f}"] = item
            cache.write_text(json.dumps(known, ensure_ascii=False))
    for c in clips:
        item = known.get(f"{c['start']:.2f}")
        if item:
            c.update(title=item["title"], hook=item["hook"], emphasis=item["emphasis"] or c.get("emphasis", []))
