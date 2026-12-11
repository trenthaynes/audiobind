import json
import unittest
import urllib.request
from unittest.mock import patch

from audiobind import openlibrary


class OpenLibraryTests(unittest.TestCase):
    def test_search_normalises_results_and_never_accepts_external_work_urls(self):
        answer = {"docs": [
            {"key": "/works/OL123W", "title": "A book", "author_name": ["An author"],
             "first_publish_year": 2020, "cover_i": 123},
            {"key": "https://example.com", "title": "Invalid"},
        ]}
        with patch.object(openlibrary, "_get", return_value=json.dumps(answer).encode()) as request:
            results = openlibrary.search("A book", "An author")
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["cover_id"], "123")
        self.assertEqual(results[0]["date"], "2020")
        self.assertIn("title=A+book", request.call_args.args[0])

    def test_rejects_invalid_cover_identifiers_before_network_access(self):
        with patch.object(openlibrary, "_get") as request:
            with self.assertRaises(openlibrary.OpenLibraryError):
                openlibrary.cover_bytes("../bad")
        request.assert_not_called()

    def test_invalid_search_answer_is_reported(self):
        with patch.object(openlibrary, "_get", return_value=b"not json"):
            with self.assertRaises(openlibrary.OpenLibraryError):
                openlibrary.search("A book")

    def test_cover_redirect_refuses_a_different_image_or_external_host(self):
        handler = openlibrary._CoverRedirect()
        request = urllib.request.Request("https://covers.openlibrary.org/b/id/123-L.jpg?default=false")
        for url in (
            "https://example.com/download/olcovers25/olcovers25-L.zip/123-L.jpg",
            "https://archive.org/download/olcovers25/olcovers25-L.zip/456-L.jpg",
            "https://ia123.us.archive.org/view_archive.php?archive=/1/items/olcovers25/olcovers25-L.zip&file=456-L.jpg",
        ):
            with self.subTest(url=url), self.assertRaises(openlibrary.OpenLibraryError):
                handler.redirect_request(request, None, 302, "Found", {}, url)
