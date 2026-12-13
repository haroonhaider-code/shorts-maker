"""Coverr free stock video (second page only).

Coverr is the third free stock source next to Pixabay and
Pexels. Auto order is Pixabay, then Coverr, then Pexels (Pexels
has paused new keys). Every HTTP call here is mocked and every
key is obviously fake: no live Coverr call, no real key, ever.
The key must travel in the x-api-key header only - never in a
URL, a log line, an error message, or a settings backup.
"""

import json
import logging
import ssl
import urllib.error
from pathlib import Path

from core import settings as settings_module
from core import topic_video as topic_module

FAKE_KEY = "fake-coverr-key"


class _FakeResponse:
    """Minimal urlopen response stand-in (context manager + read)."""

    def __init__(self, payload):
        self._payload = payload
        self._pos = 0

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self, size=-1):
        if size is None or size < 0:
            chunk = self._payload[self._pos:]
            self._pos = len(self._payload)
            return chunk
        chunk = self._payload[self._pos:self._pos + size]
        self._pos += len(chunk)
        return chunk


def _install(monkeypatch, handler):
    """Mock urllib.request.urlopen with handler(request) -> response
    (or raise). Returns the list of (request, context) seen."""
    seen = []

    def fake_urlopen(request, timeout=None, context=None):
        seen.append((request, context))
        return handler(request)

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    return seen


def test_coverr_success_downloads_clip_key_in_header_only(
        monkeypatch, tmp_path, caplog):
    monkeypatch.setenv("SHORTS_MAKER_MATERIAL_STORAGE", str(tmp_path))

    def handler(request):
        if "api.coverr.co/videos" in request.full_url:
            payload = {"hits": [{
                "id": "abc-123",
                "urls": {"mp4": "https://cdn.example.invalid/c.mp4"},
            }]}
            return _FakeResponse(json.dumps(payload).encode())
        return _FakeResponse(b"fake-coverr-mp4")

    seen = _install(monkeypatch, handler)
    with caplog.at_level(logging.DEBUG):
        paths, note = topic_module.choose_material(
            "nature", stock_source="coverr", coverr_key=FAKE_KEY)
    assert len(paths) == 1
    assert Path(paths[0]).read_bytes() == b"fake-coverr-mp4"
    assert "_coverr_abc-123.mp4" in paths[0]
    assert note == "Stock video from Coverr (1 clip)."
    api_request, context = seen[0]
    # Key in the header, never in the URL, never logged.
    assert api_request.get_header("X-api-key") == FAKE_KEY
    assert FAKE_KEY not in api_request.full_url
    assert "api_key" not in api_request.full_url
    assert "query=nature" in api_request.full_url
    assert "urls=true" in api_request.full_url
    assert FAKE_KEY not in caplog.text
    # Normal User-Agent + certifi-backed SSL context, like Pixabay.
    assert api_request.get_header("User-agent")
    assert "Python-urllib" not in api_request.get_header("User-agent")
    assert context is not None


def test_coverr_defensive_response_shapes(monkeypatch, tmp_path):
    """Hits under videos/data/results, mp4 URL in mp4 / mp4_url /
    video_url / download_url / src, a bare list response, and
    hits without a usable https mp4 are skipped, not crashed on."""
    monkeypatch.setenv("SHORTS_MAKER_MATERIAL_STORAGE", str(tmp_path))
    shapes = [
        {"videos": [{"id": 1, "mp4":
                     "https://cdn.example.invalid/a.mp4"}]},
        {"data": [{"_id": "x2", "mp4_url":
                   "https://cdn.example.invalid/b.mp4"}]},
        {"results": [{"slug": "sea", "video_url":
                      "https://cdn.example.invalid/c.mp4"}]},
        {"hits": [{"id": 4, "download_url":
                   "https://cdn.example.invalid/d.mp4"}]},
        {"hits": [{"id": 5, "src":
                   "https://cdn.example.invalid/e.mp4"}]},
        [{"id": 6, "urls": {"mp4_download":
                            "https://cdn.example.invalid/f.mp4"}}],
        {"data": {"videos": [{"id": 7, "urls":
                              ["https://cdn.example.invalid/g.mp4"]}]}},
        # Unusable hits first (no url, http only, thumbnail only),
        # then a good one: the good one is still picked.
        {"hits": [{"id": 8},
                  {"id": 9, "mp4": "http://cdn.example.invalid/h.mp4"},
                  {"id": 10, "src":
                   "https://cdn.example.invalid/thumb.jpg"},
                  {"id": 11, "mp4":
                   "https://cdn.example.invalid/i.mp4"}]},
    ]
    for payload in shapes:
        def handler(request, payload=payload):
            if "api.coverr.co/videos" in request.full_url:
                return _FakeResponse(json.dumps(payload).encode())
            return _FakeResponse(b"clip-bytes")

        _install(monkeypatch, handler)
        paths, reason = topic_module.fetch_coverr(
            "nature", FAKE_KEY, count=3)
        assert len(paths) == 1, payload
        assert reason is None
    # Garbage shapes: empty result with the plain topic message.
    for payload in ({"hits": []}, {"unexpected": True}, "nope", 42,
                    {"hits": [{"id": 1}, "junk", None]}):
        def handler(request, payload=payload):
            return _FakeResponse(json.dumps(payload).encode())

        _install(monkeypatch, handler)
        paths, reason = topic_module.fetch_coverr("nature", FAKE_KEY)
        assert paths == []
        assert "Coverr has no videos for this topic" in reason


def test_coverr_wrong_key_says_key_looks_wrong(monkeypatch):
    for code in (401, 403):
        def handler(request, code=code):
            raise urllib.error.HTTPError(
                "https://api.coverr.co/videos", code, "Denied",
                None, None)

        _install(monkeypatch, handler)
        paths, note = topic_module.choose_material(
            "nature", stock_source="coverr", coverr_key=FAKE_KEY)
        assert paths == []
        assert "Coverr key looks wrong" in note
        assert "coverr.co/developers" in note
        assert FAKE_KEY not in note


def test_coverr_network_error_says_internet_message(monkeypatch):
    for failure in (urllib.error.URLError("no route to host"),
                    urllib.error.URLError(
                        ssl.SSLError("certificate verify failed")),
                    TimeoutError("timed out")):
        def handler(request, failure=failure):
            raise failure

        _install(monkeypatch, handler)
        paths, note = topic_module.choose_material(
            "nature", stock_source="coverr", coverr_key=FAKE_KEY)
        assert paths == []
        assert "Could not reach Coverr" in note
        assert "Check your internet" in note
        assert FAKE_KEY not in note


def test_coverr_download_failure_message(monkeypatch, tmp_path):
    monkeypatch.setenv("SHORTS_MAKER_MATERIAL_STORAGE", str(tmp_path))

    def handler(request):
        if "api.coverr.co/videos" in request.full_url:
            payload = {"hits": [{"id": 1, "mp4":
                                 "https://cdn.example.invalid/x.mp4"}]}
            return _FakeResponse(json.dumps(payload).encode())
        raise urllib.error.URLError("download died")

    _install(monkeypatch, handler)
    paths, reason = topic_module.fetch_coverr("nature", FAKE_KEY)
    assert paths == []
    assert "Coverr videos could not be downloaded" in reason
    assert FAKE_KEY not in reason


def test_coverr_no_key_and_single_source_fallback(tmp_path):
    own = tmp_path / "own.mp4"
    own.write_bytes(b"own")
    paths, note = topic_module.choose_material(
        "nature", stock_source="coverr", own_paths=[str(own)])
    assert paths == [str(own)]
    assert "No Coverr key given" in note
    paths, reason = topic_module.fetch_coverr("nature", "")
    assert paths == [] and reason is None


def test_auto_falls_back_pixabay_then_coverr(monkeypatch, tmp_path):
    """Auto order: Pixabay first; when it fails, Coverr is tried
    next and its clip is used."""
    monkeypatch.setenv("SHORTS_MAKER_MATERIAL_STORAGE", str(tmp_path))
    order = []

    def handler(request):
        url = request.full_url
        if "pixabay.com/api/videos" in url:
            order.append("pixabay")
            raise urllib.error.HTTPError(
                "https://pixabay.com/api/videos/", 400, "Bad",
                None, None)
        if "api.coverr.co/videos" in url:
            order.append("coverr")
            payload = {"hits": [{"id": 3, "mp4":
                                 "https://cdn.example.invalid/c.mp4"}]}
            return _FakeResponse(json.dumps(payload).encode())
        if "api.pexels.com" in url:
            order.append("pexels")
            raise AssertionError("Pexels must not be tried after "
                                 "Coverr succeeds")
        return _FakeResponse(b"coverr-clip")

    _install(monkeypatch, handler)
    paths, note = topic_module.choose_material(
        "nature", stock_source="auto",
        pixabay_key="fake-pixabay-key", coverr_key=FAKE_KEY,
        pexels_key="fake-pexels-key")
    assert order == ["pixabay", "coverr"]
    assert len(paths) == 1
    assert note == "Stock video from Coverr (1 clip)."


def test_auto_all_sources_fail_combined_plain_error(monkeypatch):
    """Every keyed source fails in Auto: the final error names
    each source tried with its plain reason, and contains no key."""
    order = []

    def handler(request):
        url = request.full_url
        if "pixabay.com/api/videos" in url:
            order.append("pixabay")
            raise urllib.error.HTTPError(
                "https://pixabay.com/api/videos/", 400, "Bad",
                None, None)
        if "api.coverr.co/videos" in url:
            order.append("coverr")
            return _FakeResponse(json.dumps({"hits": []}).encode())
        if "api.pexels.com" in url:
            order.append("pexels")
            raise urllib.error.URLError("offline")
        raise AssertionError("unexpected url: " + url)

    _install(monkeypatch, handler)
    paths, note = topic_module.choose_material(
        "nature", stock_source="auto",
        pixabay_key="fake-pixabay-key", coverr_key=FAKE_KEY,
        pexels_key="fake-pexels-key")
    assert paths == []
    assert order == ["pixabay", "coverr", "pexels"]
    assert "Pixabay key looks wrong" in note
    assert "Coverr has no videos for this topic" in note
    assert "Could not reach Pexels" in note
    assert "Upload your own clips" in note
    for key in ("fake-pixabay-key", FAKE_KEY, "fake-pexels-key"):
        assert key not in note


def test_settings_export_and_import_strip_coverr_key():
    exported = settings_module.export_settings({
        "stock_source": "coverr",
        "coverr_key": "SECRET_COVERR_123",
        "pixabay_key": "SECRET_PIXABAY_123",
    })
    assert exported["stock_source"] == "coverr"
    assert "coverr_key" not in exported
    assert "SECRET_COVERR_123" not in json.dumps(exported)
    applied = settings_module.import_settings({
        "stock_source": "coverr",
        "coverr_key": "SECRET_COVERR_123",
    })
    assert applied == {"stock_source": "coverr"}
    assert "coverr" in settings_module.STOCK_SOURCES
    assert "coverr" in topic_module.STOCK_SOURCES


def test_coverr_ui_and_server_wiring():
    base = Path(__file__).resolve().parents[1]
    html = (base / "web" / "create.html").read_text(encoding="utf-8")
    js = (base / "web" / "batch.js").read_text(encoding="utf-8")
    server_src = (base / "server.py").read_text(encoding="utf-8")
    assert "Your free Coverr key (optional)" in html
    assert 'id="coverrKey"' in html
    assert "coverr.co/developers" in html
    assert "Coverr only" in html
    assert "Auto (Pixabay, then Coverr, then Pexels)" in html
    assert 'form.append("coverr_key", el("coverrKey").value.trim())' in js
    assert "coverr_key" in server_src
    # Second page only: the main page gains no Coverr key box.
    index = (base / "web" / "index.html").read_text(encoding="utf-8")
    assert "coverrKey" not in index
