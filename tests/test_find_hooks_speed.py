"""Find Hooks speed + long video + Crop split (Haroon 2026-12-14).

Covers: Auto smart model choice, fast decode settings, chunked
transcription word offsets across chunk boundaries, the removed
30-minute job timeout, Crop split planning/endpoint, and the
Download page direct-download fallback.
"""
import shutil
import time
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import app as app_module
import server
from core import crop as crop_module
from core import transcribe as transcribe_module

CODE = Path(__file__).resolve().parent.parent
TEST_VIDEO = CODE / "storage" / "test_video.mp4"


# --- Auto smart model -------------------------------------------------

def test_auto_model_short_video_uses_small():
    # Haroon 2026-12-15: 23-minute video on small was very slow.
    # Auto keeps small only up to 10 minutes now.
    assert app_module.resolve_model_size(
        app_module.AUTO_MODEL_LABEL, 5 * 60) == "small"
    assert app_module.resolve_model_size(
        app_module.AUTO_MODEL_LABEL, 10 * 60) == "small"


def test_auto_model_long_video_uses_base():
    assert app_module.resolve_model_size(
        app_module.AUTO_MODEL_LABEL, 11 * 60) == "base"
    # The exact reported case: 23 minutes must be fast (base).
    assert app_module.resolve_model_size(
        app_module.AUTO_MODEL_LABEL, 23 * 60) == "base"
    assert app_module.resolve_model_size(
        app_module.AUTO_MODEL_LABEL, 30 * 60) == "base"
    assert app_module.resolve_model_size(
        app_module.AUTO_MODEL_LABEL, 2 * 3600) == "base"


def test_eta_seconds_from_measured_rate():
    # Half done in 60s -> about 60s left.
    assert server._eta_seconds(0.5, 60) == 60
    # Too early / too late / bad input -> no estimate, never a guess.
    assert server._eta_seconds(0.02, 60) is None
    assert server._eta_seconds(0.995, 600) is None
    assert server._eta_seconds(None, 60) is None
    assert server._eta_seconds(0.5, 1) is None


def test_progress_ui_shows_percent_elapsed_and_eta():
    for name in ("app.js", "batch.js"):
        js = (CODE / "web" / name).read_text(encoding="utf-8")
        assert "data.eta" in js
        assert "min baaki" in js
        assert "elapsed" in js


def test_cache_reuse_and_remaining_time_are_visible():
    source = (CODE / "app.py").read_text(encoding="utf-8")
    assert "Saved transcript mil gaya (cache)" in source
    assert "takreeban %d min baaki" in source


def test_explicit_model_choice_is_respected():
    assert app_module.resolve_model_size(
        "Accurate - small (best for Urdu, slowest)", 2 * 3600) == "small"
    assert app_module.resolve_model_size(
        "Fast - tiny (fastest, less accurate)", 60) == "tiny"
    assert app_module.resolve_model_size("nonsense", 60) == "small"


def test_fast_decode_settings_no_fallback_retries():
    # beam 1 + single temperature pass: no re-decode ladder.
    assert transcribe_module.FAST_DECODE_KWARGS == {
        "beam_size": 1, "temperature": 0}


# --- Chunked transcription ---------------------------------------------

class _FakeWord:
    def __init__(self, word, start, end):
        self.word, self.start, self.end = word, start, end
        self.probability = 0.9


class _FakeSeg:
    def __init__(self, start, end, words):
        self.start, self.end = start, end
        self.words = words
        self.text = " ".join(w.word for w in words)


class _FakeInfo:
    language = "en"
    language_probability = 0.99


class _FakeModel:
    """One word per chunk, placed in the overlap zone, plus one
    normal word, so boundary de-duplication is exercised."""

    def transcribe(self, audio, **kwargs):
        assert kwargs["beam_size"] == 1
        assert kwargs["temperature"] == 0
        secs = len(audio) / 16000.0
        words = [_FakeWord("hello", 1.0, 1.5)]
        if secs > 12:
            # Word starting inside the 5s overlap of a 10s chunk.
            words.append(_FakeWord("overlap", 11.0, 11.5))
        return iter([_FakeSeg(0.0, secs, words)]), _FakeInfo()


def test_chunked_transcription_offsets_and_overlap(tmp_path, monkeypatch):
    import subprocess
    wav = tmp_path / "long.wav"
    # 25 seconds of silence; the fake model ignores content.
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi",
         "-i", "anullsrc=r=16000:cl=mono", "-t", "25", str(wav)],
        check=True)
    monkeypatch.setattr(transcribe_module, "CHUNK_SECONDS", 10)
    monkeypatch.setattr(transcribe_module, "_load_model",
                        lambda size: _FakeModel())
    monkeypatch.setattr(transcribe_module, "vad_available",
                        lambda: False)
    progress = []
    result = transcribe_module.transcribe_video(
        str(TEST_VIDEO), language="en", model_size="small",
        cache_dir=str(tmp_path), force=True,
        progress=progress.append, wav_path=str(wav))
    assert result["ok"]
    starts = [w["start"] for w in result["words"]]
    # Chunks at 0/10/20: "hello" at 1, 11, 21. The overlap word
    # (chunk-local 11s) is dropped in chunks 1-2 and the last
    # chunk has no overlap, so no duplicates and no 11s/21s
    # overlap copies.
    assert starts == [1.0, 11.0, 21.0]
    assert progress and progress[-1] == 1.0


# --- 30-minute job timeout removed --------------------------------------

def test_job_stream_no_30_minute_timeout():
    source = (CODE / "server.py").read_text(encoding="utf-8")
    assert "Job timed out after 30 minutes" not in source
    assert "6 * 60 * 60" in source


# --- Crop split ----------------------------------------------------------

def test_plan_parts_remainder():
    assert crop_module.plan_parts(95 * 60, 30 * 60) == [
        (0, 1800), (1800, 3600), (3600, 5400), (5400, 5700)]
    assert crop_module.plan_parts(1800, 1800) == [(0, 1800)]
    with pytest.raises(ValueError):
        crop_module.plan_parts(0, 1800)
    with pytest.raises(ValueError):
        crop_module.plan_parts(3600, 0)


@pytest.mark.skipif(not TEST_VIDEO.exists(), reason="no test video")
def test_split_video_real_ffmpeg(tmp_path):
    parts = crop_module.split_video(
        str(TEST_VIDEO), tmp_path, 20, "test_video")
    assert len(parts) == 3
    for part in parts:
        assert Path(part["path"]).is_file()
        assert 15 < part["duration"] < 30


def _wait_for_job(client, job_id, timeout=120):
    deadline = time.time() + timeout
    while time.time() < deadline:
        data = client.get("/api/jobs/" + job_id).json()
        if data.get("done"):
            return data
        time.sleep(0.5)
    raise AssertionError("job did not finish")


@pytest.mark.skipif(not TEST_VIDEO.exists(), reason="no test video")
def test_crop_split_endpoint_parts_in_videos_dir():
    client = TestClient(server.app)
    name = "split_src_%s.mp4" % uuid.uuid4().hex[:8]
    src = app_module.VIDEOS_DIR / name
    shutil.copy(TEST_VIDEO, src)
    made = []
    try:
        res = client.post("/api/crop/split",
                          json={"video_id": name, "part_minutes": 30})
        assert res.status_code == 202
        data = _wait_for_job(client, res.json()["job_id"])
        assert not data.get("error"), data
        parts = data["result"]["parts"]
        made = [p["video_id"] for p in parts]
        assert len(parts) == 1  # 60s video, 30-minute parts
        part = parts[0]
        assert "/" not in part["video_id"]
        assert part["download_url"] == "/media/videos/" + part["video_id"]
        assert client.get(part["download_url"]).status_code == 200
        # The Main-page handoff resolves the part as a saved video.
        assert server._crop_video_path(part["video_id"]) is not None
    finally:
        src.unlink(missing_ok=True)
        for video_id in made:
            (app_module.VIDEOS_DIR / video_id).unlink(missing_ok=True)


def test_crop_split_rejects_bad_minutes_and_unknown_video():
    client = TestClient(server.app)
    res = client.post("/api/crop/split",
                      json={"video_id": "x.mp4", "part_minutes": 7})
    assert res.status_code == 400
    res = client.post("/api/crop/split",
                      json={"video_id": "nope.mp4", "part_minutes": 30})
    assert res.status_code == 404


def test_crop_page_has_split_controls():
    html = (CODE / "web" / "crop.html").read_text(encoding="utf-8")
    js = (CODE / "web" / "crop.js").read_text(encoding="utf-8")
    assert 'id="partMinutes"' in html
    assert 'id="splitBtn"' in html
    assert 'value="30" selected' in html
    assert "/api/crop/split" in js
    assert "saved_video" in js
    assert "Use in Shorts Maker" in js


def test_download_page_direct_fallback():
    js = (CODE / "web" / "download.js").read_text(encoding="utf-8")
    assert "Download MP4 - Best quality" in js
    assert 'runDownload("best")' in js
