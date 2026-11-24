import json
import re
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from clipforge import cli, moments
from clipforge.select_clips import prepare_clips


def section(i: int) -> dict:
    return {"start": i * 90, "end": (i + 1) * 90, "summary": f"Topic {i}",
            "scores": {v: (i % 100 if v == "funny" else 0) for v in moments.VIBES[1:]}}


def pick(start: int, score: int = 90) -> dict:
    return {"start": start, "end": start + 11, "title": f"Moment {start}", "score": score,
            "reason": "Payoff", "hook": "Watch this", "emphasis": [], "reaction_moments": [], "emoji_moments": []}


class FindMoreTest(unittest.TestCase):
    def test_local_ranking_combines_vibes_excludes_shown_and_caps_budget(self) -> None:
        rows = [section(i) for i in range(30)]
        rows[3]["scores"]["educational"] = 100
        shown = [{"start": 27 * 90 + 2, "end": 28 * 90}]
        ranked = moments.rank_sections(rows, ["funny", "educational"], shown)
        self.assertEqual([s["start"] // 90 for s in ranked], [3, 24, 25, 26, 28, 29])
        for n, budget in [(2, 2), (10, 6), (100, 10), (700, 20)]:
            self.assertEqual(len(moments.rank_sections([section(i) for i in range(n)], [], [])), budget)
        self.assertEqual(moments.rank_sections(rows, [], [{"start": 0, "end": 2700}]), [])

    def test_editor_and_snapping_cannot_introduce_overlap_or_bridge_sections(self) -> None:
        words = [{"start": t, "end": t + 11, "text": "Word."} for t in (5, 20, 40, 185)]
        edited = [pick(t) for t in (5, 20, 40)] + [{**pick(40), "end": 187, "score": 99}]
        clips = prepare_clips(edited, words, 190, None,
                              within=[section(0), section(2)],
                              excluded=[{"start": 7.1, "end": 20.1}])
        self.assertEqual([p["title"] for p in clips], ["Moment 40"])

    def test_cache_selection_paging_targeted_search_and_legacy_map(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "talk.mp4"
            src.touch()
            self.enterContext(patch.object(cli, "WORK_DIR", root / "work"))
            job = cli.WORK_DIR / f"talk-{cli.file_id(src)}"
            job.mkdir(parents=True)
            words = [{"text": f"part{t // 90:02d}.", "start": t, "end": t + 2}
                     for t in range(2, 90 * 30, 3)]
            (job / "words.json").write_text(json.dumps(words))
            (job / "language-decision.json").write_text('{"language":"en","mixed":false}')
            self.enterContext(patch.object(cli.media, "probe", return_value={"duration": 2700}))
            self.enterContext(patch.object(cli.media, "extract_audio", side_effect=lambda src, dst: dst.touch()))
            self.enterContext(patch.object(cli.signals, "detect_reactions", return_value=[]))
            events = root / "events.jsonl"
            snapshot = job / "clips.json"
            rows = [section(i) for i in range(30)]
            suggestion = {"count": 2, "why": "Two good moments", "vibe": "funny"}
            search_prompts: list[str] = []

            def claude(prompt: str, schema: dict, model: str, **kwargs: int) -> dict:
                fields = schema["properties"]
                if "clips" in fields or "keep" in fields or "reviews" in fields:
                    self.assertIn("Target about 20–45 s, but natural boundaries win", prompt)
                if "reviews" in fields:
                    self.assertEqual(model, "sonnet")
                    items = []
                    for match in re.finditer(r"CANDIDATE (\d+) \(([\d.]+) to ([\d.]+) seconds\)", prompt):
                        items.append({"id": int(match[1]), "keep": True, "boundary_reason": "Opening to payoff.",
                                      "start": float(match[2]), "end": float(match[3])})
                    return {"reviews": items}
                if "keep" in fields:
                    self.assertIn("boundary_reason", schema["required"])
                    bounds = re.search(r"candidate \(([\d.]+) to ([\d.]+) seconds\)", prompt)
                    assert bounds is not None
                    return {"keep": True, "boundary_reason": "Opening to payoff.", "start": float(bounds[1]), "end": float(bounds[2])}
                if "clips" not in fields:
                    self.assertEqual(model, "sonnet")
                    return {"moment_map": rows}
                if "moment_map" in fields:
                    self.assertIn("up to 25 ranked candidates", prompt)
                    self.assertEqual(model, "opus")
                    return {"clips": [pick(2 + 15 * i, 100 - i) for i in range(25)],
                            "suggested": suggestion, "moment_map": rows}
                self.assertEqual(model, "sonnet")
                search_prompts.append(prompt)
                self.assertIn("funny, educational", prompt)
                self.assertIn("specific payoff", prompt)
                self.assertNotIn("part00.", prompt)
                self.assertEqual(len(set(re.findall(r"part\d+\.", prompt))), 6)
                return {"clips": [pick(2), pick(90 * 29 + 5)], "suggested": suggestion}

            ask = self.enterContext(patch("clipforge.select_clips.ask_claude", side_effect=claude))

            def run(*flags: str, source: Path = job) -> dict:
                with patch.object(sys, "argv", ["clipforge", str(source), "--progress-file", str(events), *flags]), redirect_stdout(StringIO()):
                    cli.main()
                return json.loads(events.read_text().splitlines()[-1])

            initial = run("--select-only", source=src)
            self.assertEqual((len(initial["candidates"]), initial["reserve_count"]), (10, 15))
            self.assertEqual(ask.call_count, 6)  # 1 selection + 5 batched reviews (5 candidates each)
            self.assertEqual(len(json.loads((job / "moment_map.json").read_text())["sections"]), 30)
            original = json.loads(snapshot.read_text())["clips"]
            transcribe = self.enterContext(patch.object(cli.transcribe, "transcribe", wraps=cli.transcribe.transcribe))
            probe = self.enterContext(patch.object(cli.media, "probe", return_value={"duration": 2700}))
            followup = ("--more", "--vibes", "funny,educational", "--instructions", "specific payoff")
            found = run(*followup, "--request-id", "search")
            self.assertEqual(found["new_from"], 11)
            self.assertEqual(found["reserve_count"], 15)
            self.assertEqual(len(found["candidates"]), 11)
            self.assertEqual(len(search_prompts), 1)
            self.assertEqual(ask.call_count, 8)
            run(*followup, "--request-id", "search")
            first_page = run("--show-more", "--request-id", "page1")
            retry = run("--show-more", "--request-id", "page1")
            self.assertEqual(first_page["candidates"], retry["candidates"])
            self.assertEqual(len(first_page["candidates"]), 21)
            final_page = run("--show-more")
            self.assertEqual((len(final_page["candidates"]), final_page["reserve_count"]), (26, 0))
            self.assertEqual(ask.call_count, 8)
            self.assertEqual(json.loads(snapshot.read_text())["clips"][:10], original)
            probe.assert_not_called()
            transcribe.assert_not_called()
            # An independent web job on this source starts with its own first page.
            other = root / "web-job"
            other.mkdir()
            separate = run("--select-only", "--selection-file", str(other / "clips.json"), source=src)
            self.assertEqual(separate["candidates"], initial["candidates"])
            self.assertEqual(separate["reserve_count"], 15)
            self.assertEqual(ask.call_count, 8)
            with patch.object(cli, "render") as render:
                with patch.object(sys, "argv", ["clipforge", str(src), "--only", "11,26"]):
                    cli.main()
                clips, ranks = render.call_args.args[5:7]
                self.assertEqual(ranks, [11, 26])
                self.assertEqual([clips[i - 1]["title"] for i in ranks], ["Moment 2615", "Moment 362"])
            # Old snapshots have no map or reserve. Rebuild the map once from cached words.
            (job / "moment_map.json").unlink()
            snapshot.write_text(json.dumps({"clips": original, "settings": [7, False, "en", False, None, 20, 45],
                                            "meta": {"suggested": suggestion}}))
            run(*followup)
            empty = run(*followup)
            self.assertIn("No additional", empty["message"])
            self.assertEqual(len(empty["candidates"]), 11)
            self.assertEqual(ask.call_count, 12)  # one map, two searches, one editor
