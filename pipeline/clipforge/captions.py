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
