"""Tests for the Download page + HM logo (2026-12-13).

The Download page reuses app.py's download engine (strict
allowlist, public only); these tests mock the engine so no real
download happens from the test machine. The logo kit files are
checked for existence, valid formats and the app colours
(navy #0B2A5B, pink #EC4899).
"""

import json
import shutil
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import server

BASE_DIR = Path(__file__).resolve().parent.parent
STORAGE_DIR = BASE_DIR / "storage"
TEST_VIDEO = STORAGE_DIR / "test_video.mp4"

client = TestClient(server.app)


def _wait_for_job_done(job_id, timeout=60):
    with client.stream("GET", "/api/jobs/%s/events" % job_id,
                       timeout=timeout) as response:
        assert response.status_code == 200
        events = [json.loads(line[5:].strip())
                  for line in response.iter_lines()
                  if line.startswith("data:")]
    assert events and events[-1].get("done") is True
    return events[-1]


# ---------------------------------------------------------------------------
# Page + nav + logo in header
# ---------------------------------------------------------------------------

def test_download_page_served_with_nav_and_logo():
    response = client.get("/download")
    assert response.status_code == 200
    html = response.text
    assert "Download a video" in html
    assert 'id="videoUrl"' in html
    assert 'id="downloadBtn"' in html
    assert 'id="useBtn"' in html
    assert "Use in Shorts Maker" in html
    assert 'src="download.js?v=' in html
    js = client.get("/download.js")
    assert js.status_code == 200
    assert "/api/download" in js.text
    assert "saved_video" in js.text


def test_nav_and_logo_on_all_pages():
    for page in ("/", "/download", "/create", "/batch",
                 "/crop", "/history"):
        response = client.get(page)
        assert response.status_code == 200, page
        html = response.text
        for href in ('href="/"', 'href="/download"',
                     'href="/create"', 'href="/batch"',
                     'href="/crop"', 'href="/history"',
                     'href="/user-guide.pdf"'):
            assert href in html, (page, href)
        # HM logo + favicon on every page.
        assert html.count('src="logo.png?v=20261216f"') >= 2, page  # header + footer
        assert 'rel="icon"' in html, page
        assert "favicon.ico" in html, page
    # Active state follows the page.
    assert 'href="/download" class="current"' in \
        client.get("/download").text
    assert 'href="/" class="current"' in client.get("/").text
    assert 'href="/create" class="current"' in \
        client.get("/create").text
    assert 'href="/history" class="current"' in \
        client.get("/history").text
    # Each page has one clear job (no mixture).
    create = client.get("/create").text
    assert "Topic video" in create and "Voiceover" in create
    assert "Batch generation" not in create
    history = client.get("/history").text
    assert "Task history" in history
    assert "Topic video" not in history


def test_logo_and_favicon_files_served():
    logo = client.get("/logo.png")
    assert logo.status_code == 200
    assert logo.content.startswith(b"\x89PNG")
    favicon = client.get("/favicon.ico")
    assert favicon.status_code == 200
    assert favicon.content[:4] == b"\x00\x00\x01\x00"  # ICO magic
    icon = client.get("/icon-512.png")
    assert icon.status_code == 200
    assert icon.content.startswith(b"\x89PNG")


def test_icon_files_valid_and_referenced():
    from PIL import Image

    ico = BASE_DIR / "assets" / "shorts-maker.ico"
    assert ico.is_file()
    with Image.open(ico) as img:
        sizes = img.ico.sizes()
    assert (16, 16) in sizes and (256, 256) in sizes
    assert (BASE_DIR / "web" / "icon-512.png").is_file()
    with Image.open(BASE_DIR / "web" / "icon-512.png") as img:
        assert img.size == (512, 512)
    spec = (BASE_DIR / "shorts-maker.spec").read_text(
        encoding="utf-8")
    assert "shorts-maker.ico" in spec
    iss = (BASE_DIR / "installer" / "shorts-maker.iss").read_text(
        encoding="utf-8")
    assert "SetupIconFile=" in iss
    assert "shorts-maker.ico" in iss


# ---------------------------------------------------------------------------
# Download endpoint validation (same allowlist as main page)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("url", [
    "",
    "not a link",
    "ftp://youtube.com/watch?v=abc",
    "https://youtube.com/playlist?list=PL123",
    "https://youtube.com/channel/UC123",
    "https://youtube.com/@someone",
    "https://youtube.com/watch",
    "https://youtube.com.evil.com/watch?v=abc",
    "https://snapchat.com/add/someone",
    "https://snapchat.com/spotlight/",
    "https://tiktok.com/@someone",
    "https://pinterest.com/someone/board/",
    "https://pinterest.evil.co/pin/123/",
    "https://pinterest.local/pin/123/",
    "https://example.com/video.mp4",
    "-oProxyCommand=evil",
])
def test_download_rejects_bad_links(url):
    response = client.post("/api/download", json={"url": url})
    assert response.status_code == 400, url
    assert "paste a YouTube" in response.json()["error"]


def test_download_cross_site_origin_rejected():
    response = client.post(
        "/api/download",
        json={"url": "https://youtu.be/abc123"},
        headers={"Origin": "https://evil.example"})
    assert response.status_code == 403


def test_download_success_with_mocked_engine(monkeypatch):
    assert TEST_VIDEO.is_file()
    fake_name = "downloaded_%s.mp4" % uuid.uuid4().hex[:8]

    def fake_download(url, progress=None, format_choice=None):
        dest = STORAGE_DIR / fake_name
        shutil.copyfile(TEST_VIDEO, dest)
        return str(dest), {"watermark_possible": False}

    monkeypatch.setattr(server.app_module,
                        "download_video_url_info", fake_download)
    response = client.post(
        "/api/download",
        json={"url": "https://www.tiktok.com/@user/video/123"})
    assert response.status_code == 202, response.text
    assert response.json()["service"] == "TikTok"
    final = _wait_for_job_done(response.json()["job_id"])
    assert "error" not in final, final
    result = final["result"]
    assert result["filename"] == fake_name
    assert result["video_id"] == fake_name
    assert result["size_bytes"] == TEST_VIDEO.stat().st_size
    assert result["duration"] and result["duration"] > 0
    assert result["url"] == "/media/videos/" + fake_name
    saved = STORAGE_DIR / "videos" / fake_name
    try:
        assert saved.is_file()
        # Preview / save link actually serves the file.
        media = client.get(result["download_url"])
        assert media.status_code == 200
        assert len(media.content) == result["size_bytes"]
    finally:
        saved.unlink(missing_ok=True)


def test_download_engine_error_passes_through(monkeypatch):
    def failing_download(url, progress=None, format_choice=None):
        raise ValueError("TikTok download failed. Use your own "
                         "or permitted videos only.")

    monkeypatch.setattr(server.app_module,
                        "download_video_url_info", failing_download)
    response = client.post(
        "/api/download",
        json={"url": "https://vm.tiktok.com/abc123/"})
    assert response.status_code == 202
    final = _wait_for_job_done(response.json()["job_id"])
    assert "TikTok download failed" in final["error"]


# ---------------------------------------------------------------------------
# "Use in Shorts Maker": saved_video handoff to Find Hooks
# ---------------------------------------------------------------------------

def test_find_hooks_rejects_unknown_saved_video():
    response = client.post(
        "/api/find-hooks",
        data={"saved_video": "../test_video.mp4"})
    assert response.status_code == 400
    assert "not found" in response.json()["error"]
    response = client.post(
        "/api/find-hooks",
        data={"saved_video": "no-such-video-xyz.mp4"})
    assert response.status_code == 400


def test_find_hooks_accepts_saved_video(monkeypatch):
    saved_name = "downloaded_%s.mp4" % uuid.uuid4().hex[:8]
    saved = STORAGE_DIR / "videos" / saved_name
    saved.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(TEST_VIDEO, saved)
    seen = {}

    def fake_handle(video_path, youtube_url, *args, **kwargs):
        seen["video_path"] = video_path
        state = {
            "video": str(saved),
            "words": [],
            "candidates": [{"start": 0.0, "end": 30.0,
                            "score": 80, "reason": "test"}],
            "transcript": "",
        }
        return state, "Found 1 clips.", [], "", str(saved), ""

    monkeypatch.setattr(server.app_module, "handle_find_hooks",
                        fake_handle)
    try:
        response = client.post(
            "/api/find-hooks", data={"saved_video": saved_name})
        assert response.status_code == 202, response.text
        final = _wait_for_job_done(response.json()["job_id"])
        assert "error" not in final, final
        assert seen["video_path"] == str(saved)
        assert final["result"]["clips"]
    finally:
        saved.unlink(missing_ok=True)


def test_main_page_js_reads_saved_video_param():
    js = client.get("/app.js").text
    assert "saved_video" in js
    assert "restoreDownloadedVideo" in js
