"""Localize only the selected caption words, preserving their timed slots."""
import hashlib
import json
import unicodedata
from pathlib import Path

from .select_clips import ask_claude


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
        labels = ask_claude(prompt, schema, "haiku")["labels"]
        if len(labels) != len(words) or not all(isinstance(t, str) for t in labels):
            raise ValueError("Caption label count or type does not match the transcript")
        pending = path.with_suffix(".tmp")
        pending.write_text(json.dumps(labels))
        pending.replace(path)
    return [{**w, "text": label} for w, label in zip(words, labels, strict=True)]
