import io
import json
import tempfile
import unittest
import wave
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image
from pydantic import ValidationError

from clipforge import brands, music
from clipforge.cli import MUSIC_DIR
from clipforge.server import create_app, variant_name


class EditingPolishTest(unittest.TestCase):
    def test_brand_props_validation(self) -> None:
        brand = brands.Brand(name=" Studio ", font="Georgia", accent="#AA22Cc", handle="@studio")
        with tempfile.TemporaryDirectory() as folder:
            props = brands.render_props(Path(folder), brand)
        self.assertEqual(props, dict(name="Studio", font="Georgia", primary="#ffffff", accent="#AA22Cc", handle="@studio"))
        for invalid in ({"font": "Remote font"}, {"primary": "red"}, {"accent": "#FFFFFG"}, {"name": " "},
                        {"logo": "../secret.png"}, {"handle": "x" * 65}, {"logoSrc": "https://example.org"}):
            with self.subTest(invalid=invalid), self.assertRaises(ValidationError):
                brands.Brand.model_validate({"name": "Studio", **invalid})

    def test_brand_store_upload_defaults_and_variant_identity(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            work = root / "work"
            with TestClient(create_app(root)) as client:
                png = io.BytesIO()
                Image.new("RGBA", (4, 4), "red").save(png, format="PNG")
                meta = {"name": "Studio", "handle": "@studio", "default": True}
                def submit(template: dict, files: dict | None = None) -> dict:
                    result = client.post("/api/brands", data={"template": json.dumps(template)}, files=files)
                    self.assertEqual(result.status_code, 200, result.text)
                    return result.json()
                item = submit(meta, {"logo": ("mark.png", png.getvalue(), "image/png")})
                original = brands.resolve(work, "default")
                self.assertEqual(original["brand"], item["id"])
                props = brands.render_props(work, brands.Brand(**original["brandProps"]))
                self.assertTrue(props["logoSrc"].startswith("data:image/png;base64,"))
                submit({**meta, "id": item["id"], "accent": "#112233", "default": False})
                self.assertEqual(brands.resolve(work, "default")["brand"], "none")
                base = {"format": "vertical", "style": "bold", "captions": "roman", **original}
                variants = [variant_name(base, opts) for opts in ({}, {"effects": "hype"}, {"music": "chill"},
                            brands.resolve(work, "none"), brands.resolve(work, item["id"]))]
                self.assertEqual(len(set(variants)), len(variants))
                self.assertEqual(variants[0], "")
                self.assertEqual(client.get("/api/brands").json(), json.loads((work / "brands.json").read_text()))
                self.assertEqual(client.post("/api/brands", data={"template": json.dumps({"name": "", "font": "bad"})}).status_code, 422)

    def test_ducking_tracks_splices_and_speech_in_uncaptioned_replay(self) -> None:
        speech = music.speech_intervals([{"start": 2, "end": 3}, {"start": 2.8, "end": 3.5},
                                        {"start": 9, "end": 10}])
        # Teaser, story, slowed replay and the final story segment all carry speech.
        mapped = music.edited_speech(speech, [(270, 300), (60, 120), (60, 96), (270, 300)], replay=2)
        self.assertEqual(mapped, [[0, 1], [1, 2.5], [3, 5], [5, 6]])

    def test_music_library_auto_and_onsets(self) -> None:
        for mood, vibe in (("hype", "clutch"), ("funny", "fail"), ("emotional", "wholesome"), ("chill", "educational")):
            track = music.select_track(MUSIC_DIR, "auto", "auto", {"features": {"vibes": {vibe: 85}}}, 1)
            self.assertEqual(track.parent.name, mood)
            with wave.open(str(track)) as wav:
                self.assertGreater(wav.getnframes() / wav.getframerate(), 7)
            self.assertGreaterEqual(len(music.onset_frames(track, 30)), 8)
        self.assertIsNone(music.select_track(MUSIC_DIR, "off", "auto", {}, 1))
        with tempfile.TemporaryDirectory() as folder:
            mood_dir = Path(folder) / "hype"
            mood_dir.mkdir()
            for name in ("a.wav", "b.MP3", "notes.txt"):
                (mood_dir / name).touch()
            self.assertEqual(music.select_track(Path(folder), "hype", "funny", {}, 2).name, "b.MP3")
