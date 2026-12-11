"""Free-form video crop for Shorts Maker (crop page).

What this is for: crop any rectangle out of a video - custom x, y,
width and height, or an aspect preset (9:16, 1:1, 16:9, 4:5). The
cropped video keeps its original audio.
What this is NOT for: reframing to 9:16 (core/reframe.py), cutting
clips (core/clipper.py), or captions (core/captions.py). Those keep
their own modules.
"""

import json
import math
import subprocess
from pathlib import Path

from core.reframe import get_dimensions

VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm"}
PREVIEW_SECONDS = 5.0


def _run(cmd):
    """Run an FFmpeg/ffprobe command, raise a readable error on failure.

    Generic message only: the old version appended the command head
    (which contains the input path) and FFmpeg stderr to the error.
    """
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    if result.returncode != 0:
        raise RuntimeError("FFmpeg failed. Try again with a different video.")
    return result


def probe_video(path):
    """Return {'width': int, 'height': int, 'duration': float} for a video."""
    result = _run([
        "ffprobe", "-v", "quiet", "-print_format", "json",
        "-show_format", "-show_streams", "-select_streams", "v:0",
        str(path),
    ])
    data = json.loads(result.stdout)
    streams = data.get("streams", [])
    if not streams:
        raise RuntimeError("No video stream found in this file.")
    duration = float(data.get("format", {}).get("duration") or 0)
    return {
        "width": int(streams[0]["width"]),
        "height": int(streams[0]["height"]),
        "duration": duration,
    }


def _has_audio(path):
    """True when the file has at least one audio stream."""
    result = _run([
        "ffprobe", "-v", "quiet", "-print_format", "json",
        "-show_streams", "-select_streams", "a:0", str(path),
    ])
    return bool(json.loads(result.stdout).get("streams"))


def _to_int(value, name):
    try:
        return int(value)
    except (TypeError, ValueError):
        raise ValueError(name + " must be a whole number, got: " + str(value))


def validate_crop(src_w, src_h, x, y, w, h):
    """Validate a crop rectangle and normalise it.

    Returns (x, y, w, h) as ints. Width and height are rounded DOWN to
    even numbers, because H.264 (yuv420p) refuses odd dimensions.
    Raises ValueError with a plain message when the rectangle is bad.
    """
    src_w = _to_int(src_w, "video width")
    src_h = _to_int(src_h, "video height")
    x = _to_int(x, "crop x")
    y = _to_int(y, "crop y")
    w = _to_int(w, "crop width")
    h = _to_int(h, "crop height")
    if src_w <= 0 or src_h <= 0:
        raise ValueError("Video has no size to crop.")
    if w <= 0 or h <= 0:
        raise ValueError("Crop width and height must be bigger than 0.")
    if x < 0 or y < 0:
        raise ValueError("Crop x and y cannot be negative.")
    if x + w > src_w or y + h > src_h:
        raise ValueError(
            "Crop goes outside the video (%dx%d). x + width and "
            "y + height must stay inside the frame." % (src_w, src_h))
    # Even dimensions for H.264; rounding down never leaves the frame.
    w -= w % 2
    h -= h % 2
    if w <= 0 or h <= 0:
        raise ValueError("Crop width and height are too small after "
                         "rounding to even numbers.")
    return x, y, w, h


ASPECT_PRESETS = {
    "9:16": 9 / 16,
    "1:1": 1.0,
    "16:9": 16 / 9,
    "4:5": 4 / 5,
}


def preset_rect(src_w, src_h, aspect):
    """Largest centred rectangle of the given aspect preset ('9:16',
    '1:1', '16:9', '4:5') that fits inside the frame. Returns
    (x, y, w, h), already validated and even-sized."""
    if aspect not in ASPECT_PRESETS:
        raise ValueError("Unknown aspect preset: " + str(aspect))
    ratio = ASPECT_PRESETS[aspect]
    # Fit by height first, then by width if the frame is too narrow.
    h = src_h
    w = int(h * ratio)
    if w > src_w:
        w = src_w
        h = int(w / ratio)
    w -= w % 2
    h -= h % 2
    x = (src_w - w) // 2
    y = (src_h - h) // 2
    return validate_crop(src_w, src_h, x, y, w, h)


def position_rect(src_w, src_h, w, h, position):
    """Place a w x h rectangle at a named position of the frame.

    Positions: center, top-left, top-center, top-right, center-left,
    center-right, bottom-left, bottom-center, bottom-right.
    Returns (x, y)."""
    positions = {
        "center": ((src_w - w) // 2, (src_h - h) // 2),
        "top-left": (0, 0),
        "top-center": ((src_w - w) // 2, 0),
        "top-right": (src_w - w, 0),
        "center-left": (0, (src_h - h) // 2),
        "center-right": (src_w - w, (src_h - h) // 2),
        "bottom-left": (0, src_h - h),
        "bottom-center": ((src_w - w) // 2, src_h - h),
        "bottom-right": (src_w - w, src_h - h),
    }
    if position not in positions:
        raise ValueError("Unknown crop position: " + str(position))
    return positions[position]


def crop_video(src, dest, x, y, w, h, start=0.0, duration=None):
    """Crop a rectangle out of a video with FFmpeg.

    Video is re-encoded (libx264, veryfast); audio is copied untouched
    when the source has an audio stream. start/duration (seconds) crop
    a time slice too - used by the preview. Returns the dest path.
    """
    src_w, src_h = get_dimensions(src)
    x, y, w, h = validate_crop(src_w, src_h, x, y, w, h)
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    cmd = ["ffmpeg", "-y"]
    if start and start > 0:
        cmd += ["-ss", str(float(start))]
    cmd += ["-i", str(src)]
    if duration is not None and duration > 0:
        cmd += ["-t", str(float(duration))]
    cmd += ["-vf", "crop=%d:%d:%d:%d" % (w, h, x, y),
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20"]
    if _has_audio(src):
        cmd += ["-c:a", "copy"]
    cmd += [str(dest)]
    _run(cmd)
    return str(dest)


def validate_trim(duration, start=None, end=None):
    """Validate a trim (start/end seconds) against a video duration.

    start/end are optional: None means "from the start" / "to the
    end". Returns (start, end) as floats, with end None when the
    trim runs to the end of the video. Raises ValueError with a
    plain message on bad values (negative start, end at or before
    start, either past the end of the video, not a number).
    """
    try:
        duration = float(duration)
    except (TypeError, ValueError):
        raise ValueError("Could not read the video duration.")
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError("Could not read the video duration.")
    if start is None or (isinstance(start, str) and start.strip() == ""):
        start = 0.0
    if end is None or (isinstance(end, str) and end.strip() == ""):
        end = None
    try:
        start = float(start)
    except (TypeError, ValueError):
        raise ValueError("Trim start must be a number of seconds.")
    if end is not None:
        try:
            end = float(end)
        except (TypeError, ValueError):
            raise ValueError("Trim end must be a number of seconds.")
    if not math.isfinite(start) or start < 0:
        raise ValueError("Trim start must be 0 or more seconds.")
    if start >= duration:
        raise ValueError("Trim start is after the video ends.")
    if end is not None:
        if not math.isfinite(end):
            raise ValueError("Trim end must be a number of seconds.")
        if end <= start:
            raise ValueError("Trim end must be after the trim start.")
        if end > duration:
            raise ValueError("Trim end is after the video ends.")
    return start, end


def crop_preview(src, dest, x, y, w, h, preview_seconds=PREVIEW_SECONDS,
                 start=None):
    """A short preview clip of the crop.

    start: where the preview starts (seconds). None (default) keeps
    the old behaviour: a quarter into the video. A trim start is
    passed through, clamped inside the video, so the preview shows
    the trimmed part, not the untrimmed video.
    Returns the dest path.
    """
    info = probe_video(src)
    total = info["duration"] or 0
    if start is None:
        if total > preview_seconds * 2:
            start = total * 0.25
        else:
            start = 0.0
    else:
        start = max(0.0, min(float(start), max(0.0, total - 0.5)))
    return crop_video(src, dest, x, y, w, h,
                      start=start, duration=preview_seconds)
