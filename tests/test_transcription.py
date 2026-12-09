"""Tests for Team 1 - Transcription (probe, audio_extract, transcribe).

Run from the code/ folder with the project venv:
    ./.venv/bin/python -m pytest tests/test_transcription.py -v
Slow tests (marked) need the faster-whisper small model downloaded.

Test media is generated with FFmpeg in a temp dir, so no fixture
files are needed. No paid API is used anywhere.
"""

import json
import os
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.audio_extract import extract_audio
from core.probe import ProbeError, probe_video, require_audio
from core.transcribe import (
    edit_transcript,
    transcript_text,
    transcript_to_srt,
    transcribe_video,
)


def _make_video(path, duration=5, with_audio=True):
    video_src = f"color=c=0x0B2A5B:s=640x360:d={duration}"
    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
           "-f", "lavfi", "-i", video_src]
    if with_audio:
        cmd += ["-f", "lavfi", "-i", f"sine=frequency=440:duration={duration}",
                "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                "-c:a", "aac"]
    else:
        cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p"]
    cmd.append(str(path))
    subprocess.run(cmd, check=True)


@pytest.fixture()
def video_with_audio(tmp_path):
    path = tmp_path / "with_audio.mp4"
    _make_video(path, duration=5, with_audio=True)
    return str(path)


@pytest.fixture()
def video_no_audio(tmp_path):
    path = tmp_path / "no_audio.mp4"
    _make_video(path, duration=5, with_audio=False)
    return str(path)


def test_probe_reads_metadata(video_with_audio):
    info = probe_video(video_with_audio)
    assert info["width"] == 640
    assert info["height"] == 360
    assert info["has_audio"] is True
    assert abs(info["duration"] - 5.0) < 0.5
    assert info["fps"] > 0
    assert isinstance(info["duration"], float)  # plain float, JSON-safe
    json.dumps(info)


def test_probe_rejects_no_audio(video_no_audio):
    info = probe_video(video_no_audio)
    assert info["has_audio"] is False
    with pytest.raises(ValueError, match="no audio"):
        require_audio(info)


def test_probe_rejects_missing_file():
    with pytest.raises(ProbeError):
        probe_video("/tmp/does_not_exist_shorts_maker.mp4")


def test_probe_rejects_unsupported_format(tmp_path):
    bad = tmp_path / "clip.avi"
    bad.write_bytes(b"not a video")
    with pytest.raises(ProbeError):
        probe_video(str(bad))


def test_extract_audio_to_wav(video_with_audio, tmp_path):
    wav = extract_audio(video_with_audio, wav_path=str(tmp_path / "out.wav"))
    assert os.path.isfile(wav) and os.path.getsize(wav) > 0
    with open(wav, "rb") as f:
        assert f.read(4) == b"RIFF"  # real WAV header, not an MP4


def test_extract_audio_rejects_no_audio(video_no_audio, tmp_path):
    with pytest.raises(ValueError, match="no audio"):
        extract_audio(video_no_audio, wav_path=str(tmp_path / "out.wav"))


def test_transcribe_no_audio_returns_fallback_not_crash(video_no_audio):
    result = transcribe_video(video_no_audio)
    assert result["ok"] is False
    assert result["words"] == []
    assert result["segments"] == []
    assert "no audio" in result["error"].lower()
    json.dumps(result)


def test_transcribe_missing_file_returns_fallback():
    result = transcribe_video("/tmp/does_not_exist_shorts_maker.mp4")
    assert result["ok"] is False
    assert result["words"] == []


def test_edit_transcript_and_srt():
    transcript = {
        "ok": True, "language": "en",
        "segments": [
            {"start": 0.0, "end": 2.0, "text": "hello world"},
            {"start": 2.0, "end": 4.0, "text": "second line"},
        ],
        "words": [
            {"word": "hello", "start": 0.0, "end": 0.5, "probability": 0.9},
            {"word": "world", "start": 0.5, "end": 1.0, "probability": 0.9},
        ],
    }
    edited = edit_transcript(transcript, [{"word_index": 0, "new_text": "HELLO"}])
    assert edited["words"][0]["word"] == "HELLO"
    assert transcript["words"][0]["word"] == "hello"  # input not mutated
    srt = transcript_to_srt(edited)
    assert "00:00:00,000 --> 00:00:02,000" in srt
    assert "HELLO world" in srt
    assert transcript_text(edited).startswith("HELLO")


@pytest.mark.slow
def test_transcribe_real_speech(video_with_audio):
    # Tone-only audio has no speech; Whisper must still return ok
    # (possibly with zero words) and never crash.
    result = transcribe_video(video_with_audio, language="en")
    assert result["ok"] is True
    json.dumps(result)  # float32 fix: must be JSON serialisable
    for word in result["words"]:
        assert isinstance(word["start"], float)
        assert isinstance(word["probability"], float)
