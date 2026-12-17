"""Audio extraction for Shorts Maker (Team 1 - Transcription).

MANDATORY FIX (from the prototype): librosa cannot read MP4 directly.
Audio MUST first be extracted to WAV with FFmpeg, and only the WAV file
is handed to librosa / faster-whisper. Never pass a video file to librosa.

This module uses FFmpeg only (no librosa import here), so other teams can
extract audio without pulling in the audio-analysis dependencies.

Public API
----------
extract_audio(video_path, wav_path=None, sample_rate=16000, channels=1) -> str
    Extracts the audio track to a 16-bit PCM WAV file and returns its path.
    Default output is storage/cache/<video-stem>_<hash>.wav next to the
    project code folder. Raises AudioExtractError with a readable message
    on failure, and ValueError if the video has no audio track.
"""

from __future__ import annotations

import hashlib
import os
import subprocess

try:
    from core.probe import probe_video, require_audio
except ImportError:  # allow running as a plain script from core/
    from probe import probe_video, require_audio  # type: ignore

DEFAULT_SAMPLE_RATE = 16000
DEFAULT_CHANNELS = 1


class AudioExtractError(Exception):
    """Raised when FFmpeg audio extraction fails, with a readable message."""


def _default_wav_path(video_path, sample_rate, channels):
    """Stable cache path for the extracted WAV of one video.

    Keyed by absolute path + file size + mtime: a size/mtime-free
    key is WRONG, because a different video written over the same
    path (e.g. a new YouTube download replacing downloaded.mp4)
    would silently reuse the old video's audio.
    """
    code_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    cache_dir = os.path.join(code_dir, "storage", "cache")
    os.makedirs(cache_dir, exist_ok=True)
    stem = os.path.splitext(os.path.basename(video_path))[0]
    stem = "".join(c if c.isalnum() or c in ("-", "_") else "_" for c in stem) or "audio"
    try:
        stat = os.stat(video_path)
        fingerprint = (f"{os.path.abspath(video_path)}|{stat.st_size}|"
                       f"{stat.st_mtime_ns}|{sample_rate}|{channels}")
    except OSError:
        fingerprint = (f"{os.path.abspath(video_path)}|{sample_rate}|"
                       f"{channels}")
    key = hashlib.sha256(fingerprint.encode()).hexdigest()[:12]
    return os.path.join(cache_dir, f"{stem}_{key}_{sample_rate}hz.wav")


def extract_audio(video_path, wav_path=None, sample_rate=16000, channels=1):
    """Extract audio from a video to a WAV file using FFmpeg.

    Parameters
    ----------
    video_path : str
        Source video file (MP4 / MOV / MKV / WebM).
    wav_path : str, optional
        Destination WAV path. Defaults to storage/cache/ (see above).
        The file is reused if it already exists and is non-empty.
    sample_rate : int, default 16000
        Whisper works best at 16 kHz mono; librosa analysis also uses it.
    channels : int, default 1
        1 = mono.

    Returns the WAV path (str). Raises ValueError if the video has no
    audio track, AudioExtractError if FFmpeg fails.
    """
    info = probe_video(video_path)
    require_audio(info)  # clear error, no crash, for no-audio videos

    if wav_path is None:
        wav_path = _default_wav_path(video_path, sample_rate, channels)
    else:
        parent = os.path.dirname(os.path.abspath(wav_path))
        os.makedirs(parent, exist_ok=True)

    if os.path.isfile(wav_path) and os.path.getsize(wav_path) > 0:
        return wav_path

    cmd = [
        "ffmpeg", "-y", "-v", "error",
        "-i", str(video_path),
        "-vn",
        "-ac", str(channels),
        "-ar", str(sample_rate),
        "-c:a", "pcm_s16le",
        str(wav_path),
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600)
    except FileNotFoundError:
        raise AudioExtractError(
            "FFmpeg is not installed or not on PATH. "
            "Install FFmpeg and try again."
        )
    except subprocess.TimeoutExpired:
        raise AudioExtractError(
            "Audio extraction timed out. The video may be very long or corrupt."
        )
    if proc.returncode != 0 or not os.path.isfile(wav_path):
        # Never surface FFmpeg stderr: it contains the local file
        # path and raw tool output.
        raise AudioExtractError(
            "Could not extract audio from this video. "
            "The file may be corrupt or in an unsupported format.")

    return wav_path


if __name__ == "__main__":
    import sys

    target = sys.argv[1] if len(sys.argv) > 1 else ""
    try:
        out = extract_audio(target)
    except (ValueError, AudioExtractError) as exc:
        print(f"ERROR: {exc}")
        sys.exit(1)
    print(out)
