"""Tests for the 2026-12-11 technical review fixes.

Covers only what the review changed:
  1. Transcript cache keyed by content (size + mtime), language and
     model - not by bare stem (app.transcribe_cached).
  2. WAV cache keyed by content (core.audio_extract).
  3. core.transcribe cache load uses the resolved language code, so
     a cache saved under "ur" is hit when the UI passes "Urdu".
  4. burn_captions quotes the ASS path, so video names containing
     commas / semicolons / brackets no longer break the burn
     (core.captions.burn_captions).
  5. save/load project matches on mtime as well as size, and the
     project file is written atomically (app.save_project).
  6. Double approve of the same topic-video draft: the second call
     returns "Already approved" instead of a 500 (server).

Run from the code/ folder with the project venv:
    ./.venv/bin/python -m pytest tests/test_tech_review_fixes.py -v
"""

import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import app as app_module
import server
from core import captions as captions_module
from core import transcribe as transcribe_module
from core.audio_extract import _default_wav_path

client = TestClient(server.app)


def _make_video(path, duration=5):
    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
           "-f", "lavfi", "-i", "color=c=0x0B2A5B:s=640x360:d=%d" % duration,
           "-f", "lavfi", "-i", "sine=frequency=440:duration=%d" % duration,
           "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p",
           "-c:a", "aac", str(path)]
    subprocess.run(cmd, check=True, capture_output=True, text=True)
    return Path(path)


def _stub_transcribe_factory(calls):
    """A fake core.transcribe module whose transcribe() records calls
    and returns one marker word."""

    class _Stub:
        def transcribe(self, video_path, language, model_size="small",
                       progress=None, **kwargs):
            calls.append((str(video_path), language, model_size))
            return [{"start": 0.0, "end": 1.0, "text": "hello"}]

    return _Stub()


# ---------------------------------------------------------------------------
# 1. app.py transcript cache keying
# ---------------------------------------------------------------------------

def test_transcript_cache_file_differs_by_content_language_model(tmp_path):
    video = _make_video(tmp_path / "video.mp4")
    base = app_module._transcript_cache_file(str(video), "Urdu", "small")
    assert app_module._transcript_cache_file(str(video), "Urdu", "small") == base
    assert app_module._transcript_cache_file(str(video), "English", "small") != base
    assert app_module._transcript_cache_file(str(video), "Urdu", "tiny") != base
    # Same stem, different content (rewrite the file, new mtime).
    with open(video, "ab") as f:
        f.write(b"extra-bytes-change-size-and-mtime")
    assert app_module._transcript_cache_file(str(video), "Urdu", "small") != base


def test_transcribe_cached_no_stale_reuse_same_stem(tmp_path, monkeypatch):
    monkeypatch.setattr(app_module, "CACHE_DIR", tmp_path)
    video = _make_video(tmp_path / "video.mp4")
    calls = []
    monkeypatch.setattr(app_module, "core_transcribe",
                        _stub_transcribe_factory(calls))
    words, _ = app_module.transcribe_cached(str(video), "Urdu", "small")
    assert words and words[0]["text"] == "hello"
    assert len(calls) == 1
    # Second call, same file: cache hit, no re-transcription.
    words, note = app_module.transcribe_cached(str(video), "Urdu", "small")
    assert len(calls) == 1
    assert "cache" in note.lower()
    # Different video, same stem: must re-transcribe, not reuse.
    with open(video, "ab") as f:
        f.write(b"different-video-same-name")
    words, _ = app_module.transcribe_cached(str(video), "Urdu", "small")
    assert len(calls) == 2
    # Language switch: must re-transcribe, not reuse the Urdu words.
    words, _ = app_module.transcribe_cached(str(video), "English", "small")
    assert len(calls) == 3


# ---------------------------------------------------------------------------
# 2. core/audio_extract WAV cache keying
# ---------------------------------------------------------------------------

def test_wav_cache_path_differs_when_file_changes(tmp_path):
    video = _make_video(tmp_path / "video.mp4")
    before = _default_wav_path(str(video), 16000, 1)
    with open(video, "ab") as f:
        f.write(b"more-bytes")
    assert _default_wav_path(str(video), 16000, 1) != before


# ---------------------------------------------------------------------------
# 3. core/transcribe cache load uses the resolved language code
# ---------------------------------------------------------------------------

def test_transcribe_video_cache_hit_for_ui_language_label(tmp_path):
    video = _make_video(tmp_path / "video.mp4")
    cached = {
        "ok": True, "error": None, "language": "ur",
        "language_probability": 0.9,
        "segments": [{"start": 0.0, "end": 1.0, "text": "salam"}],
        "words": [{"word": "salam", "start": 0.0, "end": 1.0,
                   "probability": 0.9}],
        "transcript_available": True, "cached": False,
        "cache_path": "",
    }
    cache_path = transcribe_module._cache_path(str(video), "ur", "small",
                                               str(tmp_path))
    transcribe_module._save_cache(cached, cache_path)
    # UI passes "Urdu"; the cache was saved under the resolved "ur".
    result = transcribe_module.transcribe_video(str(video), language="Urdu",
                                                model_size="small",
                                                cache_dir=str(tmp_path))
    assert result.get("cached") is True
    assert result["words"][0]["word"] == "salam"


# ---------------------------------------------------------------------------
# 4. burn_captions with a comma in the video / ASS file name
# ---------------------------------------------------------------------------

def test_burn_captions_comma_in_filename(tmp_path):
    video = _make_video(tmp_path / "my,video.mp4")
    words = [{"start": 0.0, "end": 1.0, "text": "hello"},
             {"start": 1.0, "end": 2.0, "text": "world"}]
    ass_path = tmp_path / "my,video_clip1.ass"
    captions_module.write_ass(words, str(ass_path))
    out_path = tmp_path / "my,video_out.mp4"
    result = captions_module.burn_captions(str(video), str(ass_path),
                                           str(out_path))
    assert Path(result).is_file()
    assert Path(result).stat().st_size > 0


# ---------------------------------------------------------------------------
# 5. save/load project: mtime match + atomic write
# ---------------------------------------------------------------------------

def test_save_load_project_mtime_mismatch_rejects(tmp_path, monkeypatch):
    monkeypatch.setattr(app_module, "PROJECTS_DIR", tmp_path)
    video = _make_video(tmp_path / "video.mp4")
    state = {"video": str(video), "words": [], "transcript": "",
             "candidates": [{"start": 0.0, "end": 15.0, "score": 80.0,
                             "reason": "test"}]}
    saved = app_module.save_project(state)
    assert saved and Path(saved).is_file()
    assert app_module.load_project(str(video)) is not None
    # Same name + same size, different mtime: must NOT restore.
    st = video.stat()
    os.utime(video, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))
    assert app_module.load_project(str(video)) is None


# ---------------------------------------------------------------------------
# 6. Double approve of one draft: second call is "Already approved"
# ---------------------------------------------------------------------------

def test_double_approve_same_draft(tmp_path):
    draft_id = "testdoubleapprove"
    draft_video = tmp_path / "drafts" / "abc_topic.mp4"
    draft_video.parent.mkdir(parents=True, exist_ok=True)
    _make_video(draft_video, duration=2)
    final_video = server.STORAGE_DIR / "outputs" / draft_video.name
    try:
        with server._DRAFTS_LOCK:
            server.DRAFTS[draft_id] = {
                "video_path": str(draft_video), "srt_path": None,
                "script": "test", "script_note": "", "captions": "",
                "approved": False, "final_path": None,
                "caption_style": "yellow highlight",
                "clip_speed": 1.0, "fade_in_out": True,
            }
        results = []

        def _approve():
            results.append(client.post("/api/topic-video/approve",
                                       json={"draft_id": draft_id}))

        threads = [threading.Thread(target=_approve) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert len(results) == 2
        statuses = sorted(r.status_code for r in results)
        assert statuses == [200, 200], [r.text for r in results]
        bodies = [r.json() for r in results]
        assert any("Already approved" in b.get("status", "")
                   for b in bodies)
        assert any(b.get("status", "").startswith("Approved.")
                   for b in bodies)
    finally:
        with server._DRAFTS_LOCK:
            server.DRAFTS.pop(draft_id, None)
        final_video.unlink(missing_ok=True)
