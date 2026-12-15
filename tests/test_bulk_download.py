"""Bulk profile download + no-watermark (Haroon 2026-12-15).
Mocks only; TikTok live bulk cannot run from the VM."""
import json
import sys
import types
from pathlib import Path

from fastapi.testclient import TestClient

import app as app_module
import server

WEB = Path(server.__file__).parent / "web"
client = TestClient(server.app)


def test_bulk_profile_allowlist():
    assert app_module.bulk_profile_service(
        "https://www.tiktok.com/@mahilapolicethana07") == (
            "TikTok", "mahilapolicethana07")
    assert app_module.bulk_profile_service(
        "https://www.youtube.com/@somechannel") == (
            "YouTube", "somechannel")
    # Single video is not a profile; profiles stay refused in
    # single mode.
    assert app_module.bulk_profile_service(
        "https://www.tiktok.com/@user/video/123") is None
    assert app_module._download_service(
        "https://www.tiktok.com/@user") is None
    assert app_module.bulk_profile_service(
        "https://www.snapchat.com/add/user") is None
    assert app_module.bulk_profile_service(
        "https://evil.example/@user") is None


def test_tiktok_no_watermark_format_preference():
    selectors = app_module._format_selectors("TikTok", "best")
    assert "download|watermark" in selectors[0]
    assert "download|watermark" in selectors[1]
    assert selectors[-1] == "b[ext=mp4]/b"  # marked fallback


class FakeYDL:
    entries = []
    plan = []
    calls = []

    def __init__(self, opts):
        self.opts = opts
        FakeYDL.calls.append(opts)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def extract_info(self, url, download=False):
        return {"entries": list(FakeYDL.entries)}

    def download(self, urls):
        action = FakeYDL.plan.pop(0) if FakeYDL.plan else "ok"
        if isinstance(action, Exception):
            raise action
        out = self.opts["outtmpl"].replace("%(ext)s", "mp4")
        Path(out).write_bytes(b"fake")


def _fake(monkeypatch, entries=None, plan=None):
    FakeYDL.entries = entries or []
    FakeYDL.plan = list(plan or [])
    FakeYDL.calls = []
    fake = types.ModuleType("yt_dlp")
    fake.YoutubeDL = FakeYDL
    monkeypatch.setitem(sys.modules, "yt_dlp", fake)


def test_fetch_profile_videos(monkeypatch):
    _fake(monkeypatch, entries=[
        {"id": "111", "title": "One", "duration": 30},
        {"id": "222", "title": "Two", "duration": 40},
        {"id": "111", "title": "Dup"},
        None,
    ])
    info = app_module.fetch_profile_videos(
        "https://www.tiktok.com/@someuser")
    assert info["count"] == 2
    assert info["videos"][0]["url"] == (
        "https://www.tiktok.com/@someuser/video/111")


def test_bulk_loop_skip_failure_watermark(monkeypatch, tmp_path):
    monkeypatch.setattr(app_module, "VIDEOS_DIR", tmp_path)
    videos = [
        {"id": "1", "title": "Old", "url": "u1"},
        {"id": "2", "title": "New clean", "url": "u2"},
        {"id": "3", "title": "Bad", "url": "u3"},
        {"id": "4", "title": "Marked", "url": "u4"},
    ]
    monkeypatch.setattr(
        app_module, "fetch_profile_videos",
        lambda url: {"service": "TikTok", "profile": "someuser",
                     "count": 4, "videos": videos})
    folder = tmp_path / "tiktok-someuser"
    folder.mkdir()
    (folder / "1_Old.mp4").write_bytes(b"x")
    (folder / "downloaded.json").write_text(
        json.dumps({"1": "1_Old.mp4"}))

    def fake_dl(url, format_choice=None, progress=None):
        if url == "u3":
            raise ValueError("TikTok download failed: private.")
        src = tmp_path / ("src_%s.mp4" % url)
        src.write_bytes(b"v")
        return str(src), {"watermark_possible": url == "u4"}

    monkeypatch.setattr(app_module, "download_video_url_info",
                        fake_dl)
    job_id = "bulk-test-job"
    server.JOBS[job_id] = {"progress": 0, "stage": "",
                           "done": False, "result": None,
                           "error": None}
    server._run_bulk_download(
        job_id, "https://www.tiktok.com/@someuser", 0)
    result = server.JOBS[job_id]["result"]
    assert len(result["skipped"]) == 1
    assert len(result["downloaded"]) == 2
    assert len(result["failed"]) == 1
    marked = [d for d in result["downloaded"]
              if d["watermark_possible"]]
    assert len(marked) == 1 and marked[0]["id"] == "4"
    assert result["downloaded"][0]["video_id"].startswith(
        "tiktok-someuser/")


def test_bulk_rate_limit_stops(monkeypatch, tmp_path):
    monkeypatch.setattr(app_module, "VIDEOS_DIR", tmp_path)
    videos = [{"id": str(i), "title": "V%d" % i, "url": "u%d" % i}
              for i in range(5)]
    monkeypatch.setattr(
        app_module, "fetch_profile_videos",
        lambda url: {"service": "TikTok", "profile": "p",
                     "count": 5, "videos": videos})

    def fake_dl(url, format_choice=None, progress=None):
        raise ValueError(
            "TikTok download failed: the site is limiting "
            "downloads right now.")

    monkeypatch.setattr(app_module, "download_video_url_info",
                        fake_dl)
    job_id = "bulk-429-job"
    server.JOBS[job_id] = {"progress": 0, "stage": "",
                           "done": False, "result": None,
                           "error": None}
    server._run_bulk_download(
        job_id, "https://www.tiktok.com/@p", 0)
    result = server.JOBS[job_id]["result"]
    assert result["stopped_reason"]
    assert len(result["failed"]) == 1
    assert result["remaining"] == 4


def test_bulk_endpoints_refuse_bad_link():
    res = client.post("/api/download/bulk/info",
                      json={"url": "https://example.com/@x"})
    assert res.status_code == 400
    assert "Bulk download" in res.json()["error"]


def test_download_page_bulk_ui():
    html = (WEB / "download.html").read_text(encoding="utf-8")
    js = (WEB / "download.js").read_text(encoding="utf-8")
    for marker in ("bulkUrl", "bulkLimit", "bulkCheckBtn",
                   "All videos (full profile)"):
        assert marker in html
    assert "/api/download/bulk/info" in js
    assert "may have watermark" in js
