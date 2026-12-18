"""Optional photo on one side of the video frame.

What this is for: place one photo on 1 side of a 9:16 frame.
What this is NOT for: a required step. If no photo is given, the
video passes through unchanged and export continues normally.

Sides: "left", "right" (photo beside the video), "top", "bottom"
(photo above or below the video). Default is "right".
The photo is scaled and cropped to fill its strip, so it never
distorts. The video is scaled to fill the rest of the frame.
"""

import subprocess
from pathlib import Path

TARGET_W = 1080
TARGET_H = 1920
SIDES = ("left", "right", "top", "bottom")


def place_photo(video_path, photo_path, output_path, side="right",
                photo_fraction=0.35):
    """Place photo on one side of a 1080x1920 video.

    If photo_path is None, empty, or the file does not exist, return
    the input video path unchanged and do nothing. This is the
    optional behaviour Haroon locked: no photo is not an error.
    Returns (output_path, applied_bool).
    """
    if not photo_path or not Path(photo_path).exists():
        return str(video_path), False
    # Team D fix: app.py passes "Left"/"Right" (capitalised), this
    # module only accepted lowercase, so the photo path was dead code.
    side = str(side).strip().lower()
    if side not in SIDES:
        raise ValueError("Unknown photo side: " + str(side))

    if side in ("left", "right"):
        photo_w = int(TARGET_W * float(photo_fraction))
        video_w = TARGET_W - photo_w
        filt = (
            f"[0:v]scale={video_w}:{TARGET_H}[v];"
            f"[1:v]scale={photo_w}:{TARGET_H}:force_original_aspect_ratio=increase,"
            f"crop={photo_w}:{TARGET_H}[p];"
        )
        if side == "right":
            filt += "[v][p]hstack[vout]"
        else:
            filt += "[p][v]hstack[vout]"
    else:
        photo_h = int(TARGET_H * float(photo_fraction))
        video_h = TARGET_H - photo_h
        filt = (
            f"[0:v]scale={TARGET_W}:{video_h}[v];"
            f"[1:v]scale={TARGET_W}:{photo_h}:force_original_aspect_ratio=increase,"
            f"crop={TARGET_W}:{photo_h}[p];"
        )
        if side == "bottom":
            filt += "[v][p]vstack[vout]"
        else:
            filt += "[p][v]vstack[vout]"

    cmd = [
        "ffmpeg", "-y",
        "-i", str(video_path), "-i", str(photo_path),
        "-filter_complex", filt,
        "-map", "[vout]", "-map", "0:a?",
        "-c:v", "libx264", "-pix_fmt", "yuv420p",
        "-c:a", "aac", str(output_path),
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600)
    if result.returncode != 0:
        from core.export_errors import plain_export_error
        raise RuntimeError(plain_export_error(getattr(result,"stderr",""), "photo placement"))
    return str(output_path), True
