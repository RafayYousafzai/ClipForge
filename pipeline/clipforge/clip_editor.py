"""Manual edits use source seconds and indices into the selection's cached transcript."""
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from .edit import FPS
from .music import Effects

CaptionStyle = Literal["bold", "clean", "pill", "kinetic", "neon"]
HookStyle = Literal["auto", "editorial", "glass", "pill", "off"]


class EditFields(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class WordEdit(EditFields):
    i: Annotated[int, Field(ge=0)]
    text: Annotated[str, Field(max_length=250)]
    hidden: bool


class EditOptions(EditFields):
    captions: bool
    music: bool
    effects: Effects
    style: CaptionStyle | None = None
    hook_style: HookStyle | None = None


class ClipEdit(EditFields):
    start: float
    end: float
    hook: Annotated[str, Field(max_length=500)]
    words: list[WordEdit]
    options: EditOptions

    def validate_window(self, editor: dict) -> None:
        if not (editor["min"] <= self.start <= editor["originalStart"] + 15
                and editor["originalEnd"] - 15 <= self.end <= editor["max"]
                and self.end - self.start >= 1 / FPS - 1e-9):
            raise ValueError("Choose trim points within 15 seconds of the original and at least one frame apart.")
        allowed = {word["i"] for word in editor["words"]}
        for word in self.words:
            if word.i not in allowed:
                raise ValueError("Choose distinct words from this clip's transcript window.")
            if not word.hidden and not word.text.strip():
                raise ValueError("Enter caption text or hide the word.")
            allowed.remove(word.i)


@dataclass
class EditorSource:
    draft: dict
    variant: str
    render: dict
    previous: dict
    selection: dict


def editor_draft(original: dict, hook: str, duration: float, words: list[dict],
                 metadata: dict, previous: dict, render: dict) -> dict:
    lo, hi = max(0, original["start"] - 15), min(duration, original["end"] + 15)
    start, end = previous.get("start", original["start"]), previous.get("end", original["end"])
    changes = {w["i"]: w for w in previous.get("words", [])}
    labels = metadata.get("labels", {})
    transcript = []
    for i, word in enumerate(words):
        if word["start"] < hi and word["end"] > lo:
            hidden = bool(metadata and word["start"] < end and word["end"] > start and str(i) not in labels)
            change = changes.get(i, {})
            transcript.append({"start": word["start"], "end": word["end"], "i": i,
                               "text": change.get("text") or labels.get(str(i), word["text"]),
                               "hidden": change.get("hidden", hidden)})
    options = previous.get("options") or {
        "captions": True,
        "effects": render.get("effects", "balanced"),
        "music": render.get("music", "off") != "off",
        "style": render.get("style", "bold"),
        "hook_style": render.get("hook_style", "auto"),
    }
    return {"start": start, "end": end, "originalStart": original["start"], "originalEnd": original["end"],
            "min": lo, "max": hi, "hook": hook, "words": transcript, "options": options}


def words_path(work: Path, selection: dict) -> Path:
    if "words_file" in selection:
        return work / selection["words_file"]
    language = selection["settings"][2]
    localized = work / language / "words.json"
    return localized if localized.is_file() else work / "words.json"


def caption_overrides(original: list[dict], captions: list[dict], edits: list[dict]) -> list[dict]:
    """Apply labels after cuts and localization, including repeated teaser words."""
    changes = {word["i"]: word for word in edits}
    labels = {(w["sourceIndex"], w["start"]): w for w in captions}
    result = []
    new_chunk = False
    for word in original:
        label = labels.get((word["sourceIndex"], word["start"]))
        change = changes.get(word["sourceIndex"])
        if change:
            if change["hidden"]:
                new_chunk = True
                continue
            if label is None:
                label = {k: v for k, v in word.items() if not k.startswith("_")}
                new_chunk = True
            label = {**label, "text": change["text"]}
        if label is not None:
            result.append(label | {"chunkStart": True} if new_chunk else label)
            new_chunk = False
    return result
