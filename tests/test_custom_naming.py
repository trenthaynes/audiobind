"""Custom publishing patterns, including traversal and missing metadata."""

import tempfile
import unittest
from pathlib import Path

from audiobind import naming

try:
    from live import LiveServerCase
except ImportError:
    from tests.live import LiveServerCase


class NamingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(self.tmp)
        self.folder = "{author_sort}/[{series}/][{number} - ]{title}"
        self.filename = "[{number} - ]{title}[ - {narrator}]"

    def test_series_and_standalone(self):
        book = {"author": "T. W. Brown", "series": "Dead", "number": "2.5",
                "title": "A Book", "narrator": "Jane Reader"}
        path = naming.render(self.folder, self.filename, book, self.root, "m4b")
        self.assertEqual(str(path.relative_to(self.root)),
                         "Brown, T. W/Dead/2.5 - A Book/2.5 - A Book - Jane Reader.m4b")
        path = naming.render(self.folder, self.filename, {"author": "A Writer", "title": "Solo"},
                             self.root, "m4b")
        self.assertEqual(str(path.relative_to(self.root)), "Writer, A/Solo/Solo.m4b")

    def test_explicit_sort_wins(self):
        path = naming.render(self.folder, self.filename,
                             {"author": "First Last", "author_sort": "Pen Name", "title": "Book"},
                             self.root, "m4b")
        self.assertEqual(path.relative_to(self.root).parts[0], "Pen Name")

    def test_untrusted_patterns_cannot_escape(self):
        for folder in ("/absolute/{title}", "../{title}", "{title}/../../escape", "{author.__class__}",
                       "{title!r}", "{title:02}", "[nested[bad]]"):
            with self.subTest(folder=folder), self.assertRaises(ValueError):
                naming.render(folder, "{title}", {"title": "Book"}, self.root, "m4b")

    def test_metadata_cannot_escape_or_create_directories(self):
        path = naming.render("{author}/{title}", "{title}", {"title": "../../victim", "author": "A/B"},
                             self.root, "m4b")
        self.assertTrue(path.is_relative_to(self.root))
        self.assertEqual(len(path.relative_to(self.root).parts), 3)

    def test_symlink_escape_is_rejected(self):
        outside = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (self.root / "Writer").symlink_to(outside, target_is_directory=True)
        with self.assertRaises(ValueError):
            naming.render("{author}/{title}", "{title}", {"author": "Writer", "title": "Book"},
                          self.root, "m4b")

    def test_number_padding_preserves_decimals(self):
        path = naming.render("{author}/[{number_padded} - ]{title}", "{title}",
                             {"author": "Writer", "title": "Book", "number": "2.5"}, self.root, "m4b")
        self.assertEqual(path.parent.name, "02.5 - Book")


class NamingWebTests(LiveServerCase):
    def test_preview_and_save_validates_without_moving_files(self):
        payload = {"action": "preview", "enabled": True,
                   "folder": "{author_sort}/[{series}/][{number_padded} - ]{title}",
                   "filename": "[{number_padded} - ]{title}[ - {narrator}]"}
        status, body = self.post(payload, path="/api/naming")
        self.assertEqual(status, 200)
        self.assertEqual(body["examples"][0],
                         "Reynolds, Alastair/Revelation Space/02 - Redemption Ark/"
                         "02 - Redemption Ark - John Lee.m4b")
        self.assertIsNone(self.state.get_meta("publication_patterns"))
        payload["action"] = "save"
        status, _ = self.post(payload, path="/api/naming")
        self.assertEqual(status, 200)
        self.assertEqual(self.state.get_meta("publication_patterns")["folder"], payload["folder"])
        payload["folder"] = "../{title}"
        status, _ = self.post(payload, path="/api/naming")
        self.assertEqual(status, 400)
        self.assertNotEqual(self.state.get_meta("publication_patterns")["folder"], payload["folder"])
