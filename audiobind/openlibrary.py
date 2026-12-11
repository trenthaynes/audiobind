"""Search Open Library works and retrieve covers by their numeric cover ID."""

from __future__ import annotations

import json
import re
import urllib.parse
import urllib.request
from pathlib import Path

SEARCH_URL = "https://openlibrary.org/search.json"
COVER_URL = "https://covers.openlibrary.org/b/id/"
USER_AGENT = "Audiobind/1.0 (Open Library metadata lookup)"
MAX_RESPONSE = 2 * 1024 * 1024


class OpenLibraryError(Exception):
    """A search or cover retrieval failed."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise OpenLibraryError("Open Library redirected the request")


class _CoverRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urllib.parse.urlsplit(newurl)
        original = re.search(r"/([1-9][0-9]{0,11})-L\.jpg", req.full_url)
        if not original:
            params = urllib.parse.parse_qs(urllib.parse.urlsplit(req.full_url).query)
            original = re.fullmatch(r"([1-9][0-9]{0,11})-L\.jpg", (params.get("file") or [""])[0])
        cover_id = original.group(1) if original else ""
        direct = target.hostname == "archive.org" and bool(re.fullmatch(
            rf"/download/olcovers[0-9]+/olcovers[0-9]+-L\.zip/{cover_id}-L\.jpg", target.path
        )) and not target.query
        params = urllib.parse.parse_qs(target.query)
        archive = (bool(re.fullmatch(r"ia[0-9]+\.us\.archive\.org", target.hostname or ""))
                   and target.path == "/view_archive.php" and set(params) == {"archive", "file"}
                   and params["file"] == [f"{cover_id}-L.jpg"] and len(params["archive"]) == 1
                   and bool(re.fullmatch(r"/[0-9]+/items/olcovers[0-9]+/olcovers[0-9]+-L\.zip",
                                         params["archive"][0])))
        if (not cover_id or target.scheme != "https" or target.port not in (None, 443)
                or target.username or target.password or target.fragment or not (direct or archive)):
            raise OpenLibraryError("Open Library returned an untrusted cover location")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _get(url: str, accept: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": accept})
    try:
        redirects = _CoverRedirect() if url.startswith(COVER_URL) else _NoRedirect()
        with urllib.request.build_opener(redirects).open(request, timeout=15) as response:
            payload = response.read(MAX_RESPONSE + 1)
            if len(payload) > MAX_RESPONSE:
                raise OpenLibraryError("Open Library response was too large")
            return payload
    except (OSError, TimeoutError) as exc:
        raise OpenLibraryError("Open Library is unavailable") from exc


def search(title: str, author: str = "") -> list[dict]:
    title, author = str(title or "").strip()[:200], str(author or "").strip()[:200]
    if not title:
        raise OpenLibraryError("Enter a title to search")
    params = {"title": title, "limit": 12, "fields": "key,title,author_name,first_publish_year,cover_i"}
    if author:
        params["author"] = author
    try:
        payload = json.loads(_get(SEARCH_URL + "?" + urllib.parse.urlencode(params), "application/json"))
    except (ValueError, UnicodeError) as exc:
        raise OpenLibraryError("Open Library returned an invalid answer") from exc
    docs = payload.get("docs") if isinstance(payload, dict) else None
    if not isinstance(docs, list):
        raise OpenLibraryError("Open Library returned an invalid result list")
    results = []
    for doc in docs[:12]:
        if not isinstance(doc, dict):
            continue
        title = str(doc.get("title") or "").strip()[:300]
        key = str(doc.get("key") or "")
        if not title or not re.fullmatch(r"/works/OL[0-9]+W", key):
            continue
        authors = doc.get("author_name")
        if not isinstance(authors, list):
            authors = []
        year = doc.get("first_publish_year")
        cover = doc.get("cover_i")
        results.append({
            "title": title,
            "authors": [str(name)[:300] for name in authors[:10] if isinstance(name, str)],
            "date": str(year) if type(year) is int and 1000 <= year <= 2100 else "",
            "cover_id": str(cover) if type(cover) is int and 0 < cover < 10**12 else "",
            "work_url": "https://openlibrary.org" + key,
        })
    return results


def cover_bytes(cover_id: str) -> bytes:
    cover_id = str(cover_id or "")
    if not re.fullmatch(r"[1-9][0-9]{0,11}", cover_id):
        raise OpenLibraryError("Invalid cover ID")
    data = _get(COVER_URL + cover_id + "-L.jpg?default=false", "image/jpeg")
    if not data.startswith(b"\xff\xd8\xff") or len(data) < 500:
        raise OpenLibraryError("Open Library did not return a usable JPEG cover")
    return data


def download_cover(cover_id: str, destination: Path) -> None:
    destination.write_bytes(cover_bytes(cover_id))
