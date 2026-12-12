"""Run the BookOrbit handoff against real short audio without using any catalog service."""

import shutil
import json
import subprocess
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from audiobind import catalog, matching, pipeline, web
from audiobind.catalog import Product
from audiobind.config import CONFIG
from audiobind.control import CONTROL
from audiobind.probe import probe_chapters, probe_tags
from audiobind.state import State
from audiobind.units import BookUnit, Part


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "requires FFmpeg")
class BookOrbitHandoffTest(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.source = self.root / "source"
        self.source.mkdir()
        for name, value in {
            "library_root": self.source,
            "output_root": self.root / "output",
            "work_dir": self.root / "work",
            "bookorbit_handoff": True,
        }.items():
            stack.enter_context(patch.object(CONFIG, name, value))
        stack.enter_context(patch.object(CONTROL, "_dry_run", False))
        stack.enter_context(patch.object(pipeline, "effective_auto_tiers", return_value={"HIGH"}))
        self.match = stack.enter_context(patch.object(matching, "match_unit", return_value=matching.Match()))
        self.state = State(self.root / "state")
        self.addCleanup(self.state.close)

    def track(self, name, album="Trial Book"):
        path = self.source / name
        subprocess.run(
            ["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", "sine=duration=1",
             "-metadata", f"album={album}", "-metadata", "album_artist=Trial Author",
             "-metadata", "show=Trial Series", "-metadata", "episode_id=2", str(path)],
            check=True,
        )
        return path

    def publish(self, *tracks):
        unit = BookUnit(str(self.source), "Trial Book", str(self.root),
                        [Part("Trial Book", [str(path) for path in tracks])], rel_path="trial")
        pipeline.process_unit(self.state, unit, log=lambda _: None)
        return self.state.get(unit.state_key)

    def test_single_m4b_is_copied_without_a_catalog_lookup(self):
        source = self.track("book.m4b")
        row = self.publish(source)
        self.assertEqual(row.status, "converted", row.note)
        published = Path(row.output)
        self.assertEqual(published.read_bytes(), source.read_bytes())
        self.assertEqual(list(published.parent.iterdir()), [published])
        self.assertIn("Copied as-is", web.handoff_outcome(row, web._detail_dict(row)))
        rendered = web.render(self.state, status="converted", view_mode="table")
        self.assertIn("Finished (1)", rendered)
        self.assertIn("Copied as-is", rendered)
        self.match.assert_not_called()
        self.assertEqual(self.publish(source).output, row.output)

    def test_custom_pattern_files_the_published_copy_using_author_sort_override(self):
        self.state.set_meta("publication_patterns", {
            "enabled": True,
            "folder": "{author_sort}/[{series}/][{number} - ]{title}",
            "filename": "[{number} - ]{title}[ - {narrator}]",
        })
        self.state.set_overrides("trial", {"author_sort": "Author, Trial", "narrator": "A Reader"})
        source = self.track("book.m4b")
        row = self.publish(source)
        self.assertEqual(row.status, "converted", row.note)
        self.assertEqual(Path(row.output).relative_to(CONFIG.output_root).parts,
                         ("Author, Trial", "Trial Series", "2 - Trial Book", "2 - Trial Book - A Reader.m4b"))
        self.assertEqual(Path(row.output).read_bytes(), source.read_bytes())

    def test_single_mp3_uses_one_chapter_when_there_is_no_catalog_match(self):
        row = self.publish(self.track("book.mp3"))
        self.assertEqual(row.status, "converted", row.note)
        self.assertEqual(Path(row.output).suffix, ".m4b")
        self.assertEqual(len(probe_chapters(row.output)), 1)

    def test_local_only_rejects_catalog_and_uses_user_metadata(self):
        source = self.track("book.mp3")
        unit = BookUnit(str(self.source), "Trial Book", str(self.root),
                        [Part("Trial Book", [str(source)])], rel_path="local")
        self.state.set_overrides(unit.state_key, {
            "title": "My Title", "authors": "My Author", "publisher": "My Publisher",
            "description": "My Description", "date": "2020",
        })
        self.match.return_value = matching.Match(product=Product(
            asin="B000WRONG1", title="Wrong title", authors=["Wrong author"], hours=1.0
        ), confidence="HIGH")
        with patch.object(catalog, "download", return_value=False) as download, \
             patch.object(catalog, "chapters") as chapters:
            pipeline.process_unit(self.state, unit, log=lambda _: None, force=True, manual=True, local_only=True)
        chapters.assert_not_called()
        self.assertTrue(all(call.args[0] == "" for call in download.call_args_list))
        row = self.state.get(unit.state_key)
        self.assertEqual(row.status, "converted", row.note)
        tags = probe_tags(row.output)
        self.assertEqual(tags["title"], "My Title")
        self.assertEqual(tags["artist"], "My Author")
        sidecar = json.loads(Path(row.output).with_name("metadata.json").read_text())
        self.assertEqual(sidecar["publisher"], "My Publisher")
        self.assertEqual(tags["date"][:4], "2020")
        self.assertEqual(tags["description"], "My Description")
        self.assertEqual(row.asin, "")
        self.match.assert_not_called()

    def test_selected_open_library_cover_is_embedded(self):
        source = self.track("book.mp3")
        unit = BookUnit(str(self.source), "Trial Book", str(self.root),
                        [Part("Trial Book", [str(source)])], rel_path="cover")
        self.state.set_overrides(unit.state_key, {"title": "My Book", "openlibrary_cover": "123"})
        cover = self.root / "cover.jpg"
        subprocess.run(
            ["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", "color=red:s=64x64:d=1",
             "-frames:v", "1", "-threads", "1", str(cover)], check=True,
        )
        with patch("audiobind.openlibrary.cover_bytes", return_value=cover.read_bytes()) as fetch:
            pipeline.process_unit(self.state, unit, log=lambda _: None, force=True, manual=True, local_only=True)
        row = self.state.get(unit.state_key)
        self.assertEqual(row.status, "converted", row.note)
        self.assertEqual(Path(row.output).with_name("cover.jpg").read_bytes(), cover.read_bytes())
        self.assertTrue(pipeline.encode.has_embedded_cover(row.output))
        fetch.assert_called_once_with("123")

    def test_multiple_tracks_merge_and_keep_readable_series_tags(self):
        row = self.publish(self.track("01.m4a"), self.track("02.m4a"))
        self.assertEqual(row.status, "converted", row.note)
        self.assertEqual(len(probe_chapters(row.output)), 2)
        tags = probe_tags(row.output)
        self.assertEqual((tags["show"], tags["episode_id"]), ("Trial Series", "2"))
        self.assertIn("Converted 2 tracks", web.handoff_outcome(row, web._detail_dict(row)))

    def test_different_albums_are_held_for_review(self):
        row = self.publish(self.track("01.mp3"), self.track("02.mp3", album="Another Book"))
        self.assertEqual(row.status, "review")
        self.assertIn("Multiple album titles", row.note)
        self.assertEqual(row.output, "")
        rendered = web.render(self.state, status="attention", view_mode="table")
        self.assertIn('data-open-tab="overview"', rendered)
        self.assertIn("Multiple album titles", rendered)

    def test_dry_run_records_the_copy_without_writing_output(self):
        with patch.object(CONTROL, "_dry_run", True):
            row = self.publish(self.track("book.m4b"))
        self.assertEqual(row.status, "ready", row.note)
        self.assertEqual(web.handoff_outcome(row, web._detail_dict(row)), "Would copy as-is")
        self.assertFalse(CONFIG.output_root.exists())

    def test_manual_conversion_uses_overrides_without_an_audible_match(self):
        source = self.track("book.mp3")
        unit = BookUnit(str(self.source), "Trial Book", str(self.root),
                        [Part("Trial Book", [str(source)])], rel_path="manual")
        self.state.set_overrides(unit.state_key, {
            "title": "Correct Title", "authors": "Correct Author", "narrator": "Correct Narrator",
            "series": "Correct Series", "series_index": "3",
        })
        self.match.return_value = matching.Match(rejected="No matching Audible edition")
        pipeline.process_unit(self.state, unit, log=lambda _: None, force=True, manual=True)
        row = self.state.get(unit.state_key)
        self.assertEqual(row.status, "converted", row.note)
        tags = probe_tags(row.output)
        self.assertEqual(tags["title"], "Correct Title")
        self.assertEqual(tags["artist"], "Correct Author")
        self.assertEqual(tags["composer"], "Correct Narrator")
        self.assertEqual((tags["show"], tags["episode_id"]), ("Correct Series", "3"))
        self.assertEqual(len(probe_chapters(row.output)), 1)
