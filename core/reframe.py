"""Convert video to vertical 9:16 (1080x1920).

What this is for: take a clip (landscape, square or already vertical)
and produce a 1080x1920 frame ready for Shorts / Reels / TikTok.
What this is NOT for: cutting clips, adding captions, or encoding
presets. Those live in export.py and captions.py.

Modes:
- "scale": source is already 9:16, scale only to 1080x1920.
- "blur": landscape source. Blurred full frame fills the background,
  the sharp full frame sits in the centre. Nothing is cropped away.
- "crop": landscape source. Centre crop to 9:16, edges are lost.
  Use only when the speaker is centred.
"""

import json
import subprocess

TARGET_W = 1080
TARGET_H = 1920


def _run(cmd):
    """Run an FFmpeg/ffprobe command, raise a readable error on failure.

    Generic message only: the old version appended the command head
    (which contains the input path) and FFmpeg stderr to the error.
    """
    result = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600)
    if result.returncode != 0:
        from core.export_errors import plain_export_error
        raise RuntimeError(plain_export_error(getattr(result,"stderr","") if "result" in dir() else "", "FFmpeg encoding"))
    return result


def get_dimensions(path):
    """Return (width, height) of the first video stream, using ffprobe."""
    result = _run([
        "ffprobe", "-v", "quiet", "-print_format", "json",
        "-show_streams", "-select_streams", "v:0", str(path),
    ])
    data = json.loads(result.stdout)
    streams = data.get("streams", [])
    if not streams:
        raise RuntimeError("No video stream found in this file.")
    return int(streams[0]["width"]), int(streams[0]["height"])


def is_vertical(path):
    """True if the source is already portrait 9:16 (within rounding)."""
    w, h = get_dimensions(path)
    return abs((w / h) - (9 / 16)) < 0.02


def build_filter(mode):
    """Return the FFmpeg video filter string for the given mode.

    The filter assumes one video input [0:v] and produces one output.
    Audio is not touched here, export.py handles audio.
    """
    if mode == "scale":
        # Already 9:16, scale only. No crop, no blur.
        return f"scale={TARGET_W}:{TARGET_H}"
    if mode == "crop":
        # Scale so the frame covers 1080x1920, then centre crop.
        return (
            f"scale={TARGET_W}:{TARGET_H}:force_original_aspect_ratio=increase,"
            f"crop={TARGET_W}:{TARGET_H}"
        )
    if mode == "blur":
        # Split: one copy fills the background blurred, one copy is the
        # sharp video scaled to fit inside 1080x1920, overlaid centred.
        return (
            "split[a][b];"
            f"[a]scale={TARGET_W}:{TARGET_H}:force_original_aspect_ratio=increase,"
            f"crop={TARGET_W}:{TARGET_H},gblur=sigma=25[bg];"
            f"[b]scale={TARGET_W}:{TARGET_H}:force_original_aspect_ratio=decrease[fg];"
            "[bg][fg]overlay=(W-w)/2:(H-h)/2"
        )
    raise ValueError("Unknown reframe mode: " + str(mode) + " (use scale, blur or crop)")


def reframe_video(input_path, output_path, mode="blur", max_seconds=None):
    """Convert input_path to 1080x1920 and write output_path.

    If the source is already vertical 9:16, mode is forced to "scale"
    so nothing is cropped or blurred.
    Returns the output path as a string.
    """
    if is_vertical(input_path):
        mode = "scale"
    filt = build_filter(mode)
    if mode == "blur":
        # Blur mode uses a filter_complex (split/overlay), output is [v].
        cmd = [
            "ffmpeg", "-y", "-i", str(input_path),
            "-filter_complex", filt + "[v]",
            "-map", "[v]",
            "-c:v", "libx264", "-preset", "veryfast",
            "-pix_fmt", "yuv420p",
            "-an", str(output_path),
        ]
    else:
        cmd = [
            "ffmpeg", "-y", "-i", str(input_path),
            "-vf", filt,
            "-c:v", "libx264", "-preset", "veryfast",
            "-pix_fmt", "yuv420p",
            "-an", str(output_path),
        ]
    if max_seconds:
        # Only the needed share is encoded, not the whole stock
        # clip (speed, Haroon 2026-12-16 Islamic generate slow).
        cmd[2:2] = ["-t", str(float(max_seconds))]
    _run(cmd)
    return str(output_path)
