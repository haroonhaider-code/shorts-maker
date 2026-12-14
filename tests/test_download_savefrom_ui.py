"""SaveFrom-style download + failure-proof engine + dashboard
activity + sidebar/template UI (Haroon 2026-12-14). Mocks only;
real downloads cannot run from the VM."""
import sys
import types
from pathlib import Path

from fastapi.testclient import TestClient

import app as app_module
import server

WEB = Path(server.__file__).parent / "web"
client = TestClient(server.app)


class FakeYDL:
    """Records opts; behaviour driven by class-level plan."""
    plan = []          # list of exceptions or "ok"
    calls = []

    def __init__(self, opts):
        self.opts = opts
        FakeYDL.calls.append(opts)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def download(self, urls):
        action = FakeYDL.plan.pop(0) if FakeYDL.plan else "ok"
        if isinstance(action, Exception):
            raise action
        out = self.opts["outtmpl"].replace("%(ext)s", "mp4")
        Path(out).write_bytes(b"fake-video-bytes")

    def extract_info(self, url, download=False):
        action = FakeYDL.plan.pop(0) if FakeYDL.plan else "ok"
        if isinstance(action, Exception):
            raise action
        return {
            "title": "Test Video", "duration": 95,
            "thumbnail": "https://example.com/t.jpg",
            "uploader": "Tester",
            "formats": [
                {"height": 1080, "vcodec": "avc", "filesize": 1000},
                {"height": 720, "vcodec": "avc", "filesize": 600},
                {"height": 360, "vcodec": "avc", "filesize": 200},
                {"height": None, "vcodec": "none", "filesize": 100},
            ],
        }


def _install_fake(monkeypatch, plan):
    FakeYDL.plan = list(plan)
    FakeYDL.calls = []
    fake = types.ModuleType("yt_dlp")
    fake.YoutubeDL = FakeYDL
    monkeypatch.setitem(sys.modules, "yt_dlp", fake)
    monkeypatch.setattr(app_module, "_find_js_runtime",
                        lambda: ("deno", "/fake/deno"))
    monkeypatch.setattr(app_module, "_DOWNLOAD_SLEEP",
                        lambda s: None)


def test_fetch_info_options(monkeypatch):
    _install_fake(monkeypatch, ["ok"])
    info = app_module.fetch_video_info(
        "https://www.youtube.com/watch?v=abc123")
    assert info["title"] == "Test Video"
    choices = [o["choice"] for o in info["options"]]
    assert choices == ["best", "720", "360", "mp3"]
    assert info["options"][0]["size_bytes"] == 1100


def test_download_fallback_format_then_client(monkeypatch):
    _install_fake(monkeypatch, [
        RuntimeError("Requested format is not available"),
        RuntimeError("Sign in to confirm you are not a bot"),
        RuntimeError("Requested format is not available"),
        RuntimeError("Requested format is not available"),
        "ok",
    ])
    path = app_module.download_video_url(
        "https://www.youtube.com/watch?v=abc123")
    assert Path(path).exists()
    Path(path).unlink()
    # 5th attempt used an alternate public player client.
    assert FakeYDL.calls[-1]["extractor_args"]["youtube"][
        "player_client"] == ["tv_embedded"]


def test_download_transient_retry(monkeypatch):
    _install_fake(monkeypatch, [
        RuntimeError("Connection timed out"), "ok"])
    path = app_module.download_video_url(
        "https://www.tiktok.com/@u/video/123")
    assert Path(path).exists()
    Path(path).unlink()
    assert len(FakeYDL.calls) == 2


def test_download_private_fails_fast_plain(monkeypatch):
    _install_fake(monkeypatch, [RuntimeError("Private video")])
    try:
        app_module.download_video_url(
            "https://www.youtube.com/watch?v=abc123")
        raise AssertionError("should have raised")
    except ValueError as exc:
        assert "private" in str(exc)
    assert len(FakeYDL.calls) == 1


def test_download_info_endpoint_allowlist():
    r = client.post("/api/download/info",
                    json={"url": "https://example.com/v"})
    assert r.status_code == 400
    assert "error" in r.json()


def test_activity_endpoint_real_shape():
    r = client.get("/api/activity")
    assert r.status_code == 200
    data = r.json()
    assert isinstance(data["running"], list)
    assert isinstance(data["recent"], list)


def test_sidebar_dashboard_template_ui():
    css = (WEB / "style.css").read_text(encoding="utf-8")
    index = (WEB / "index.html").read_text(encoding="utf-8")
    create = (WEB / "create.html").read_text(encoding="utf-8")
    download = (WEB / "download.html").read_text(encoding="utf-8")
    for marker in (".site-header { position: fixed",
                   ".page-nav a.current", "btn-shimmer",
                   ".stat-card", ".activity-list", ".quality-row",
                   "prefers-reduced-motion"):
        assert marker in css, marker
    for marker in ("statProjects", "activityList", "All tools"):
        assert marker in index, marker
    assert "Script Template — Copy for AI" in create
    assert "Meri story/topic:" in create
    assert create.count("copyRoleTemplateBtn") == 1
    for marker in ("videoInfo", "qualityRow", "infoThumb"):
        assert marker in download, marker
