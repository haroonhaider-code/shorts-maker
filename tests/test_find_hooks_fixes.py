"""Haroon 2026-12-13 bug round: URL Find Hooks produced no video
and upload Find Hooks looked stuck for a very long time.

Covers: plain download failure reasons, download progress hooks,
format fallback + ffmpeg location in yt-dlp options, job polling
endpoint + elapsed, transcription progress callback wiring.
Mocks only; no real downloads.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest
from fastapi.testclient import TestClient

import app as app_module
import server

client = TestClient(server.app)


@pytest.mark.parametrize("raw,needle", [
    ("ERROR: [youtube] abc: Private video", "private"),
    ("ERROR: Sign in to confirm you're not a bot", "bot-check"),
    ("ERROR: [youtube] abc: Video unavailable", "not available"),
    ("ERROR: Requested format is not available", "format"),
    ("ERROR: <urlopen error timed out>", "internet"),
    ("ERROR: ffmpeg not found", "FFmpeg"),
    ("ERROR: something else C:\\Users\\x\\secret", "check the link"),
])
def test_plain_download_reasons(raw, needle):
    msg = app_module._plain_download_reason("YouTube", Exception(raw))
    assert needle in msg
    assert "C:" not in msg and "secret" not in msg


def test_download_options_fallback_progress_and_ffmpeg(monkeypatch):
    seen = {}

    class FakeYDL:
        def __init__(self, opts):
            seen["opts"] = opts

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def download(self, urls):
            seen["urls"] = urls
            for hook in seen["opts"].get("progress_hooks", []):
                hook({"status": "downloading",
                      "downloaded_bytes": 50, "total_bytes": 100})
                hook({"status": "finished"})
            # Create the file the engine then looks for.
            tmpl = seen["opts"]["outtmpl"].replace("%(ext)s", "mp4")
            Path(tmpl).write_bytes(b"fake")

    fake_yt = type("M", (), {"YoutubeDL": FakeYDL})
    monkeypatch.setitem(sys.modules, "yt_dlp", fake_yt)
    monkeypatch.setattr(app_module, "_find_js_runtime",
                        lambda: ("deno", "/fake/deno"))
    monkeypatch.setattr(app_module, "find_ffmpeg_dir",
                        lambda: "/fake/ffmpeg-bin")
    progress = []
    path = app_module.download_video_url(
        "https://www.youtube.com/watch?v=abc123",
        progress=lambda frac, stage: progress.append((frac, stage)))
    try:
        assert Path(path).is_file()
        opts = seen["opts"]
        # Fallback chain, not mp4-only.
        assert opts["format"] == "bv*[ext=mp4]+ba[ext=m4a]/b[ext=mp4]"
        assert opts["merge_output_format"] == "mp4"
        assert opts["ffmpeg_location"] == "/fake/ffmpeg-bin"
        assert opts["retries"] == 5
        assert any("Downloading video... 50%" in stage
                   for _frac, stage in progress)
        assert any("Download complete" in stage
                   for _frac, stage in progress)
    finally:
        Path(path).unlink(missing_ok=True)


def test_job_polling_endpoint_and_elapsed():
    import time
    server.JOBS["test-job-poll"] = {
        "progress": 0.4, "stage": "Working...", "done": False,
        "result": None, "error": None,
        "started_at": time.time() - 65}
    try:
        body = client.get("/api/jobs/test-job-poll").json()
        assert body["progress"] == 0.4
        assert body["stage"] == "Working..."
        assert body["elapsed"] >= 65
    finally:
        server.JOBS.pop("test-job-poll", None)
    body = client.get("/api/jobs/no-such-job").json()
    assert body["done"] is True and "Unknown job" in body["error"]


def test_pages_poll_instead_of_giving_up_on_stream_drop():
    for page_js in ("/app.js", "/batch.js", "/download.js"):
        js = client.get(page_js).text
        assert "pollJob" in js, page_js
        assert '"/api/jobs/"' in js, page_js


def test_transcription_progress_callback(monkeypatch):
    from core import transcribe as core_transcribe

    class FakeSeg:
        def __init__(self, end):
            self.start = end - 1.0
            self.end = end
            self.text = "hello"
            self.words = []

    class FakeModel:
        def transcribe(self, audio, **kwargs):
            assert kwargs.get("condition_on_previous_text") is False
            info = type("I", (), {"language": "ur",
                                  "language_probability": 0.9})()
            return iter([FakeSeg(30.0), FakeSeg(60.0)]), info

    monkeypatch.setattr(core_transcribe, "_load_model",
                        lambda size: FakeModel())
    monkeypatch.setattr(core_transcribe, "probe_video",
                        lambda p: {"has_audio": True})
    monkeypatch.setattr(core_transcribe, "require_audio",
                        lambda info: None)
    monkeypatch.setattr(core_transcribe, "extract_audio",
                        lambda p: "fake.wav")
    import numpy as np
    # Chunked reader (2026-12-14): one 60s chunk, no overlap tail.
    monkeypatch.setattr(
        core_transcribe, "_wav_chunks",
        lambda p, chunk_seconds=600, overlap_seconds=5: iter(
            [(0.0, 60.0, 60.0,
              np.zeros(16000 * 60, dtype=np.float32))]))
    monkeypatch.setattr(core_transcribe, "load_cached_transcript",
                        lambda *a, **k: None)
    monkeypatch.setattr(core_transcribe, "_save_cache",
                        lambda *a, **k: None)
    seen = []
    result = core_transcribe.transcribe_video(
        "fake.mp4", language="ur", progress=seen.append)
    assert result["ok"] is True
    assert seen == [0.5, 1.0]
