"""Run the BookOrbit handoff against real short audio without using any catalog service."""

import shutil
import subprocess
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from audiobind import matching, pipeline, web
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

    def test_single_mp3_uses_one_chapter_when_there_is_no_catalog_match(self):
        row = self.publish(self.track("book.mp3"))
        self.assertEqual(row.status, "converted", row.note)
        self.assertEqual(Path(row.output).suffix, ".m4b")
        self.assertEqual(len(probe_chapters(row.output)), 1)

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
