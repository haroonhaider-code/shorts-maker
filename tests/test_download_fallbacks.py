"""No-login YouTube fallbacks: Cobalt/Invidious/Piped/nightly/POT.

Mocks only: VM cannot prove public instances live. No login,
no cookies anywhere in the chain.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app as app_module
import server
from fastapi.testclient import TestClient

client = TestClient(server.app)
URL = "https://www.youtube.com/watch?v=abc123XYZ09"


def test_video_id():
    assert app_module._youtube_video_id(URL) == "abc123XYZ09"
    assert app_module._youtube_video_id(
        "https://youtu.be/abc123XYZ09") == "abc123XYZ09"
    assert app_module._youtube_video_id(
        "https://youtube.com/shorts/abc123XYZ09") == "abc123XYZ09"


def test_cobalt_tunnel(monkeypatch, tmp_path):
    monkeypatch.setattr(app_module, "_http_json",
                        lambda *a, **k: {"status": "tunnel",
                                         "url": "https://x/v.mp4"})
    def fake_stream(url, dest, progress=None, stage=""):
        Path(dest).write_bytes(b"video")
        return str(dest)
    monkeypatch.setattr(app_module, "_stream_to_file", fake_stream)
    dest = tmp_path / "out.mp4"
    assert app_module._cobalt_download(URL, dest, "720") == str(dest)
    assert dest.read_bytes() == b"video"


def test_invidious_combined(monkeypatch, tmp_path):
    monkeypatch.setattr(app_module, "_invidious_instances",
                        lambda: ["https://inv.example"])
    monkeypatch.setattr(app_module, "_http_json", lambda *a, **k: {
        "formatStreams": [
            {"url": "https://x/360.mp4", "resolution": "360p"},
            {"url": "https://x/720.mp4", "resolution": "720p"}],
        "adaptiveFormats": []})
    seen = {}
    def fake_stream2(url, dest, progress=None, stage=""):
        seen.update(url=url)
        Path(dest).write_bytes(b"v")
        return str(dest)
    monkeypatch.setattr(app_module, "_stream_to_file", fake_stream2)
    app_module._invidious_download("abc123XYZ09",
                                   tmp_path / "o.mp4", "720")
    assert seen["url"].endswith("720.mp4")


def test_piped_merge(monkeypatch, tmp_path):
    monkeypatch.setattr(app_module, "_http_json", lambda *a, **k: {
        "videoStreams": [{"url": "https://x/v", "height": 1080,
                          "videoOnly": True}],
        "audioStreams": [{"url": "https://x/a", "bitrate": 128}]})
    seen = {}
    monkeypatch.setattr(
        app_module, "_merge_av",
        lambda v, a, dest, progress=None, stage="":
        seen.update(v=v, a=a) or str(dest))
    app_module._piped_download("abc123XYZ09", tmp_path / "o.mp4",
                               "best")
    assert seen == {"v": "https://x/v", "a": "https://x/a"}


def test_all_fallbacks_fail_honest(monkeypatch):
    for name in ("_cobalt_download", "_invidious_download",
                 "_piped_download", "_nightly_download"):
        def boom(*a, **k):
            raise ValueError("down")
        monkeypatch.setattr(app_module, name, boom)
    monkeypatch.setattr(app_module, "_ytdlp_nightly_exe",
                        lambda: None)
    with pytest.raises(ValueError) as err:
        app_module._youtube_public_fallbacks(
            URL, "tok123", "best", None, None)
    msg = str(err.value)
    assert "Cobalt" in msg and "Invidious" in msg
    assert "Piped" in msg and "Login ki zaroorat nahi" in msg
    assert "Update yt-dlp" in msg


def test_update_button_and_endpoint(monkeypatch):
    html = client.get("/download").text
    assert "updateYtdlpBtn" in html and "Update yt-dlp" in html
    monkeypatch.setattr(app_module, "update_ytdlp_nightly",
                        lambda: {"ok": True,
                                 "message": "update ho gaya"})
    body = client.post("/api/download/update-ytdlp").json()
    assert body["ok"] is True


def test_no_cookies_in_download_code():
    src = Path(app_module.__file__).read_text()
    assert "cookiesfrombrowser" not in src
    assert "cookiefile" not in src
    assert "bgutil" in src
