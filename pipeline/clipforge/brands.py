"""Workspace brand templates and immutable logo assets for queued renders."""
import base64
import hashlib
import io
import json
import threading
import uuid
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Annotated, Literal

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from PIL import Image
from pydantic import BaseModel, ConfigDict, Field, Json

from .moments import save_json

Color = Annotated[str, Field(pattern=r"^#[0-9a-fA-F]{6}$")]
Font = Literal[
    "Montserrat", "Avenir Next", "DIN Condensed", "Futura",
    "Didot", "Baskerville", "Helvetica Neue", "Arial", "Georgia", "Verdana",
]
Logo = Annotated[str, Field(pattern=r"^[0-9a-f]{64}\.png$")]


class Brand(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: Annotated[str, Field(min_length=1, max_length=60)]
    font: Font = "Montserrat"
    primary: Color = "#ffffff"
    accent: Color = "#ffce32"
    handle: Annotated[str, Field(max_length=64)] = ""
    logo: Logo | None = None


class BrandEdit(Brand):
    id: Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")] | None = None
    default: bool = False


def catalog(work: Path) -> dict:
    path = work / "brands.json"
    return json.loads(path.read_text()) if path.exists() else {"default": "none", "templates": {}}


def resolve(work: Path, choice: str) -> dict:
    data = catalog(work)
    key = data["default"] if choice == "default" else choice
    if key == "none":
        return {"brand": key, "brandProps": None}
    if key not in data["templates"]:
        raise ValueError("Unknown brand template.")
    return {"brand": key, "brandProps": Brand.model_validate(data["templates"][key]).model_dump()}


def render_props(work: Path, brand: Brand) -> dict:
    props = brand.model_dump(exclude={"logo"})
    if brand.logo:
        raw = (work / "brand-logos" / brand.logo).read_bytes()
        props["logoSrc"] = "data:image/png;base64," + base64.b64encode(raw).decode("ascii")
    return props


def store_logo(work: Path, file: UploadFile) -> str:
    # The form rasterizes SVGs locally. Only decoded pixels are persisted.
    raw = file.file.read(2_000_001)
    if len(raw) > 2_000_000:
        raise HTTPException(422, "Choose a logo smaller than 2 MB.")
    try:
        with Image.open(io.BytesIO(raw), formats=["PNG"]) as img:
            if max(img.size) > 4096:
                raise ValueError("Image too large")
            img.thumbnail((640, 640))
            output = io.BytesIO()
            img.convert("RGBA").save(output, "PNG")
    except (ValueError, OSError, Image.DecompressionBombError) as exc:
        raise HTTPException(422, "Choose a valid PNG logo up to 4096 pixels per side.") from exc
    pixels = output.getvalue()
    name = hashlib.sha256(pixels).hexdigest() + ".png"
    folder = work / "brand-logos"
    folder.mkdir(exist_ok=True)
    if not (folder / name).exists():
        with NamedTemporaryFile(dir=folder, delete=False) as pending:
            pending.write(pixels)
        Path(pending.name).replace(folder / name)
    return name


def routes(work: Path) -> APIRouter:
    router = APIRouter(prefix="/api/brands")
    lock = threading.Lock()

    @router.get("")
    def list_brands() -> dict:
        return catalog(work)

    @router.post("")
    def save_brand(template: Annotated[Json[BrandEdit], Form()], logo: Annotated[UploadFile | None, File()] = None) -> dict:
        with lock:
            data = catalog(work)
            key = template.id or uuid.uuid4().hex
            if template.id and key not in data["templates"]:
                raise HTTPException(404, "Brand template no longer exists.")
            fields = template.model_dump(exclude={"id", "default"})
            if logo:
                fields["logo"] = store_logo(work, logo)
            elif template.logo and not (work / "brand-logos" / template.logo).is_file():
                raise HTTPException(422, "Logo unavailable.")
            data["templates"][key] = fields
            if template.default:
                data["default"] = key
            elif key == data["default"]:
                data["default"] = "none"
            save_json(work / "brands.json", data)
            return {"id": key, **data}

    return router
