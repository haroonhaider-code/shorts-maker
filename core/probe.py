"""Video probing for Shorts Maker (Team 1 - Transcription).

Reads video metadata with ffprobe (FFmpeg must be installed and on PATH).
No paid API, no Python video library needed.

Public API
----------
probe_video(path) -> dict
    resolution, duration, fps, audio presence, codecs, file size.
    Raises ProbeError with a clear, user-readable message on failure.
require_audio(info) -> None
    Raises ValueError with a clear message if the video has no audio track.
    Call this before transcription / hook scoring: a video with no audio
    cannot be transcribed and must be rejected, not crash the app.

Supported containers: .mp4, .mov, .mkv, .webm
All numbers returned are plain Python float / int (never NumPy types),
so the result is JSON serialisable as-is.
"""

from __future__ import annotations

import json
import os
import subprocess

SUPPORTED_EXTENSIONS = {".mp4", ".mov", ".mkv", ".webm", ".m4v", ".avi", ".mpg", ".mpeg", ".wmv", ".flv", ".3gp", ".ts", ".mts", ".m2ts"}


class ProbeError(Exception):
    """Raised when a video cannot be probed, with a user-readable message."""


def _parse_fps(value):
    """Parse an ffprobe frame-rate string such as '25/1' into a float."""
    if not value:
        return 0.0
    try:
        if "/" in str(value):
            num, den = str(value).split("/", 1)
            den = float(den)
            return float(num) / den if den else 0.0
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _run_ffprobe(path):
    """Run ffprobe and return its parsed JSON output."""
    cmd = [
        "ffprobe", "-v", "quiet",
        "-print_format", "json",
        "-show_format", "-show_streams",
        path,
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    except FileNotFoundError:
        raise ProbeError(
            "FFmpeg is not installed or not on PATH. "
            "Install FFmpeg and try again."
        )
    except subprocess.TimeoutExpired:
        raise ProbeError("Reading the video timed out. The file may be corrupt.")
    if proc.returncode != 0 or not proc.stdout.strip():
        raise ProbeError(
            "Could not read this video file. "
            "It may be corrupt or in an unsupported format."
        )
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError:
        raise ProbeError("Could not read this video file (bad probe output).")


def probe_video(path):
    """Return metadata for a video file.

    Returns a dict with:
        path, format_name, duration (seconds, float),
        width, height, fps (float), video_codec,
        has_audio (bool), audio_codec, audio_sample_rate (int or None),
        file_size (bytes, int), error (None on success).
    """
    if not path or not os.path.isfile(path):
        raise ProbeError("Video file not found. Please upload a video first.")

    ext = os.path.splitext(path)[1].lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise ProbeError(
            "Unsupported format. "
            "Supported formats: MP4, MOV, MKV, WebM."
        )

    data = _run_ffprobe(path)
    fmt = data.get("format", {}) or {}
    streams = data.get("streams", []) or []

    video_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)

    if video_stream is None:
        raise ProbeError("No video stream found in this file.")

    try:
        duration = float(fmt.get("duration") or video_stream.get("duration") or 0.0)
    except (TypeError, ValueError):
        duration = 0.0

    try:
        file_size = int(fmt.get("size") or os.path.getsize(path))
    except (TypeError, ValueError, OSError):
        file_size = 0

    sample_rate = None
    if audio_stream is not None:
        try:
            sample_rate = int(audio_stream.get("sample_rate") or 0) or None
        except (TypeError, ValueError):
            sample_rate = None

    return {
        "path": str(path),
        "format_name": str(fmt.get("format_name") or ""),
        "duration": float(duration),
        "width": int(video_stream.get("width") or 0),
        "height": int(video_stream.get("height") or 0),
        "fps": float(_parse_fps(video_stream.get("avg_frame_rate"))),
        "video_codec": str(video_stream.get("codec_name") or ""),
        "pix_fmt": str(video_stream.get("pix_fmt") or ""),
        "avg_frame_rate": _parse_fps(video_stream.get("avg_frame_rate")),
        "r_frame_rate": _parse_fps(video_stream.get("r_frame_rate")),
        "has_audio": audio_stream is not None,
        "audio_codec": str(audio_stream.get("codec_name") or "") if audio_stream else "",
        "audio_sample_rate": sample_rate,
        "file_size": int(file_size),
        "error": None,
    }


def require_audio(info):
    """Raise a clear error if the probed video has no audio track.

    A video with no audio cannot be transcribed or hook-scored.
    The app must show this message and stop, never crash.
    """
    if not info.get("has_audio"):
        raise ValueError(
            "This video has no audio track, so it cannot be transcribed. "
            "Please upload a video with sound."
        )


if __name__ == "__main__":
    import sys

    target = sys.argv[1] if len(sys.argv) > 1 else ""
    try:
        info = probe_video(target)
        require_audio(info)
    except (ProbeError, ValueError) as exc:
        print(f"ERROR: {exc}")
        sys.exit(1)
    print(json.dumps(info, indent=2, ensure_ascii=False))
