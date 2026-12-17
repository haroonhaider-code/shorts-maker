"""Haroon 2026-12-17: dragged MP4 -> generic Find Hooks error.

Exact step+cause messages, drag-drop path fixtures: Urdu/spaces
filename, HEVC, AV1, no-audio, VFR, 190s video with 180s clip,
short video, corrupt file, model-download failure, disk-full
upload, large padded MP4 upload. Local fixtures only.
"""
import io
import shutil
import subprocess
import uuid
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app as app_module
import server
from fastapi.testclient import TestClient

client = TestClient(server.app)
FFMPEG = shutil.which("ffmpeg")


def make_video(path, seconds=20, vcodec="libx264", audio=True,
               extra=None):
    cmd = [FFMPEG, "-y", "-v", "error",
           "-f", "lavfi", "-i",
           "color=c=navy:s=320x568:r=30:d=%d" % seconds]
    if audio:
        cmd += ["-f", "lavfi", "-i",
                "sine=frequency=440:d=%d" % seconds, "-shortest"]
    cmd += ["-c:v", vcodec, "-preset", "ultrafast"]
    if vcodec == "libsvtav1":
        cmd = [c if c != "ultrafast" else "12" for c in cmd]
    if audio:
        cmd += ["-c:a", "aac"]
    cmd += (extra or []) + [str(path)]
    subprocess.run(cmd, check=True, capture_output=True)
    return path


def run_hooks(path, duration="15 seconds", skip=True):
    return app_module.handle_find_hooks(
        str(path), "", "auto", False, duration, None,
        "YouTube Shorts", app_module.AUTO_MODEL_LABEL, skip,
        progress=lambda *a, **k: None)


pytestmark = pytest.mark.skipif(not FFMPEG, reason="ffmpeg needed")


def test_classifier_exact_causes_no_paths():
    cases = [
        (OSError(28, "No space left on device C:\\Users\\x"),
         "disk is full"),
        (MemoryError(), "not enough RAM"),
        (PermissionError(), "would not let"),
        (FileNotFoundError(), "not found"),
        (RuntimeError("boom C:\\Users\\secret"),
         "stopped at transcribing"),
    ]
    for exc, needle in cases:
        msg = app_module._plain_find_hooks_error(
            exc, "transcribing the voice (captions)")
        assert needle in msg
        assert "secret" not in msg and "C:" not in msg
        assert "something went wrong" not in msg


def test_urdu_spaces_filename_190s_180_clip(tmp_path):
    src = make_video(tmp_path / ("میری ویڈیو test %s.mp4" % uuid.uuid4().hex[:6]), seconds=190)
    state, status, *_ = run_hooks(src, "180 seconds (3 minutes)")
    assert state["candidates"], status
    cand = state["candidates"][0]
    assert cand["end"] - cand["start"] == 180
    assert "180 seconds" in status


@pytest.mark.parametrize("codec,extra", [
    ("libx265", ["-tag:v", "hvc1"]),
    ("libsvtav1", []),
])
def test_hevc_av1_auto_convert(tmp_path, codec, extra):
    encoders = subprocess.run(
        [FFMPEG, "-hide_banner", "-encoders"],
        capture_output=True, text=True).stdout
    if codec not in encoders:
        pytest.skip(codec + " encoder missing")
    src = make_video(tmp_path / (codec + ".mp4"), vcodec=codec,
                     extra=extra)
    state, status, *_ = run_hooks(src)
    assert state["candidates"], status
    assert "Converted" in status and "H.264" in status
    info = app_module.probe_video(state["video"])
    assert info["video_codec"] == "h264"


def test_no_audio_exact_reason(tmp_path):
    src = make_video(tmp_path / "noaudio.mp4", audio=False)
    _state, status, *_ = run_hooks(src)
    assert "no audio track" in status
    assert "something went wrong" not in status


def test_vfr_detected_and_converted(tmp_path):
    src = tmp_path / "vfr.mp4"
    subprocess.run(
        [FFMPEG, "-y", "-v", "error",
         "-f", "lavfi", "-i", "color=c=blue:s=320x568:r=10:d=5",
         "-f", "lavfi", "-i", "color=c=yellow:s=320x568:r=30:d=5",
         "-f", "lavfi", "-i", "sine=frequency=440:d=10",
         "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[v]",
         "-map", "[v]", "-map", "2:a", "-vsync", "vfr",
         "-c:v", "libx264", "-preset", "ultrafast",
         "-c:a", "aac", str(src)],
        check=True, capture_output=True)
    info = app_module.probe_video(str(src))
    assert info["is_vfr"] is True
    state, status, *_ = run_hooks(src)
    assert state["candidates"], status
    assert "variable frame rate" in status


def test_short_video_whole_clip_not_error(tmp_path):
    src = make_video(tmp_path / "short.mp4", seconds=20)
    state, status, *_ = run_hooks(src, "180 seconds (3 minutes)")
    assert state["candidates"], status
    assert state["candidates"][0]["end"] == pytest.approx(20, abs=1)


def test_corrupt_and_empty_and_unsupported(tmp_path):
    bad = tmp_path / "bad.mp4"
    bad.write_bytes(b"not a video at all" * 100)
    _s, status, *_ = run_hooks(bad)
    assert "corrupt" in status or "Could not read" in status
    empty = tmp_path / "empty.mp4"
    empty.write_bytes(b"")
    _s, status, *_ = run_hooks(empty)
    assert "empty (0 bytes)" in status
    weird = tmp_path / "clip.xyz"
    weird.write_bytes(b"x" * 100)
    _s, status, *_ = run_hooks(weird)
    assert "Unsupported video format" in status


def test_model_download_failure_audio_only_exact(tmp_path, monkeypatch):
    src = make_video(tmp_path / ("speech %s.mp4" % uuid.uuid4().hex[:6]), seconds=20)

    def boom(*a, **k):
        raise RuntimeError(
            "Transcription model could not download (first run "
            "needs internet once). Check internet, then run Find "
            "Hooks again. Hook scoring used audio only, so "
            "captions may be empty.")
    monkeypatch.setattr(app_module.core_transcribe, "transcribe", boom)
    state, status, *_ = run_hooks(src, skip=False)
    assert state["candidates"], status
    assert "could not download" in status
    assert "internet" in status


def test_large_padded_mp4_upload_streamed(tmp_path):
    src = make_video(tmp_path / "large.mp4", seconds=20)
    data = src.read_bytes()
    # Valid MP4 free box padding to ~60 MB: a large file without
    # encoding 60 MB of video.
    pad = 60 * 1024 * 1024
    free_box = (pad + 8).to_bytes(4, "big") + b"free" + b"\0" * pad
    big = tmp_path / "بڑی ویڈیو large.mp4"
    big.write_bytes(data + free_box)
    assert big.stat().st_size > 60 * 1024 * 1024
    with open(big, "rb") as fh:
        resp = client.post(
            "/api/find-hooks",
            files={"file": (big.name, fh, "video/mp4")},
            data={"clip_duration": "15 seconds",
                  "skip_transcription": "true",
                  "platform": "YouTube Shorts",
                  "language": "auto",
                  "transcribe_model": app_module.AUTO_MODEL_LABEL})
    assert resp.status_code == 202, resp.text
    job_id = resp.json()["job_id"]
    import time
    for _ in range(60):
        body = client.get("/api/jobs/" + job_id).json()
        if body.get("done"):
            break
        time.sleep(0.5)
    assert body.get("done"), body
    assert not body.get("error"), body
    assert body["result"]["clips"]


def test_disk_full_upload_exact_507(monkeypatch):
    class FakeUpload:
        filename = "میری ویڈیو.mp4"
        size = 10 * 1024 ** 3
        file = io.BytesIO(b"x" * 10)
    monkeypatch.setattr(server.shutil, "disk_usage",
                        lambda _p: type("U", (), {"free": 1000})())
    with pytest.raises(OSError) as err:
        server._save_upload(FakeUpload(), server.UPLOADS_DIR)
    assert "disk space" in str(err.value).lower()


def test_version_footer():
    html = client.get("/main").text
    assert "v2026.12.17b" in html
