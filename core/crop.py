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


def _run(cmd, timeout=600):
    """Run an FFmpeg/ffprobe command, raise a readable error on failure.

    Generic message only: the old version appended the command head
    (which contains the input path) and FFmpeg stderr to the error.
    """
    result = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                            timeout=timeout)
    if result.returncode != 0:
        from core.export_errors import plain_export_error
        raise RuntimeError(plain_export_error(getattr(result,"stderr","") if "result" in dir() else "", "FFmpeg encoding"))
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


# Clean frame (Haroon, 2026-12-12): uploaded videos often carry a
# logo / branding in a corner or along the edges. Do tareeqay hain
# taake object aadha andar aadha bahar na ho jaye: (1) corner box ko
# delogo se saaf karo, poora frame aur object waisa ka waisa rehta
# hai; (2) branded edges percent mein kaat kar bachi hui jagah ke
# centre mein aspect fit karo. Yeh sirf rectangle/filter ka hisaab
# hai, koi AI inpainting nahi.
LOGO_CORNERS = ("top-left", "top-right", "bottom-left", "bottom-right")
# Box width as a fraction of the frame width; box height follows the
# width (a logo is wider than tall), capped so a portrait frame does
# not get a huge box.
LOGO_SIZES = {"small": 0.16, "medium": 0.22, "large": 0.30}
LOGO_BOX_RATIO = 0.45  # box height = box width * this
# delogo refuses a box that touches the frame edge ("Logo area is
# outside of the frame", verified on FFmpeg 8.1), so the box sits
# this many pixels inside the corner. Broadcast logos normally have
# padding from the edge anyway, so nothing visible is left behind.
LOGO_INSET = 2


def corner_box(src_w, src_h, corner, size="medium"):
    """The delogo box (x, y, w, h) for one corner of the frame.

    size is 'small', 'medium' or 'large'. The box is inset
    LOGO_INSET px from the edges because delogo rejects a box flush
    with the frame. Raises ValueError on an unknown corner/size or
    a frame too small for the box.
    """
    src_w = _to_int(src_w, "video width")
    src_h = _to_int(src_h, "video height")
    if corner not in LOGO_CORNERS:
        raise ValueError("Unknown logo corner: " + str(corner))
    if size not in LOGO_SIZES:
        raise ValueError("Unknown logo size: " + str(size))
    if src_w <= 0 or src_h <= 0:
        raise ValueError("Video has no size to crop.")
    w = int(round(src_w * LOGO_SIZES[size]))
    h = int(round(w * LOGO_BOX_RATIO))
    h = min(h, int(src_h * 0.25))
    w = max(w, 16)
    h = max(h, 16)
    if w + 2 * LOGO_INSET > src_w or h + 2 * LOGO_INSET > src_h:
        raise ValueError("Video is too small to clean a logo corner.")
    x = LOGO_INSET if corner.endswith("left") else src_w - LOGO_INSET - w
    y = LOGO_INSET if corner.startswith("top") else src_h - LOGO_INSET - h
    return x, y, w, h


def logo_filter(src_w, src_h, corners, size="medium"):
    """FFmpeg filter string cleaning the chosen logo corners.

    delogo interpolates the box from the pixels around it, which on
    a synthetic logo-over-background test restored the background
    cleanly, where a gblur overlay left a visible ghost of the logo.
    Isi liye delogo chuna, blur overlay nahi. Returns '' when no
    corner is chosen. Duplicate corners are applied once.
    """
    parts = []
    for corner in dict.fromkeys(corners or []):
        x, y, w, h = corner_box(src_w, src_h, corner, size)
        parts.append("delogo=x=%d:y=%d:w=%d:h=%d" % (x, y, w, h))
    return ",".join(parts)


def _edge_percent(value, name):
    try:
        value = float(value)
    except (TypeError, ValueError):
        raise ValueError(name + " must be a number of percent.")
    if not math.isfinite(value) or value < 0 or value > 40:
        raise ValueError(name + " must be between 0 and 40 percent.")
    return value


def edge_trim_rect(src_w, src_h, left=0, right=0, top=0, bottom=0,
                   aspect=None):
    """Crop rectangle after trimming branded edges by percent.

    left/right are percent of the width, top/bottom percent of the
    height. With an aspect preset, the largest centred rectangle of
    that aspect is fitted inside the remaining area, so the object
    stays centred and whole; without one, the remaining area itself
    is the rectangle. Returns a validated (x, y, w, h).
    """
    src_w = _to_int(src_w, "video width")
    src_h = _to_int(src_h, "video height")
    if src_w <= 0 or src_h <= 0:
        raise ValueError("Video has no size to crop.")
    left = _edge_percent(left, "Left edge")
    right = _edge_percent(right, "Right edge")
    top = _edge_percent(top, "Top edge")
    bottom = _edge_percent(bottom, "Bottom edge")
    if left + right >= 80 or top + bottom >= 80:
        raise ValueError("Edge trim is too much. Leave at least 20 "
                         "percent of the video in the middle.")
    area_x = int(round(src_w * left / 100.0))
    area_y = int(round(src_h * top / 100.0))
    area_w = src_w - area_x - int(round(src_w * right / 100.0))
    area_h = src_h - area_y - int(round(src_h * bottom / 100.0))
    if area_w < 32 or area_h < 32:
        raise ValueError("Edge trim leaves too little video. "
                         "Use smaller percents.")
    if aspect is None or aspect == "custom":
        return validate_crop(src_w, src_h, area_x, area_y, area_w, area_h)
    if aspect not in ASPECT_PRESETS:
        raise ValueError("Unknown aspect preset: " + str(aspect))
    ratio = ASPECT_PRESETS[aspect]
    h = area_h
    w = int(h * ratio)
    if w > area_w:
        w = area_w
        h = int(w / ratio)
    w -= w % 2
    h -= h % 2
    x = area_x + (area_w - w) // 2
    y = area_y + (area_h - h) // 2
    return validate_crop(src_w, src_h, x, y, w, h)


def crop_video(src, dest, x, y, w, h, start=0.0, duration=None,
               logo_corners=None, logo_size="medium"):
    """Crop a rectangle out of a video with FFmpeg.

    Video is re-encoded (libx264, veryfast); audio is copied untouched
    when the source has an audio stream. start/duration (seconds) crop
    a time slice too - used by the preview. logo_corners (clean
    frame) cleans those corners with delogo BEFORE the crop, in
    source coordinates, so the crop rectangle keeps its meaning and
    the object inside it is untouched. Returns the dest path.
    """
    src_w, src_h = get_dimensions(src)
    x, y, w, h = validate_crop(src_w, src_h, x, y, w, h)
    clean = logo_filter(src_w, src_h, logo_corners, logo_size)
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    cmd = ["ffmpeg", "-y"]
    if start and start > 0:
        cmd += ["-ss", str(float(start))]
    cmd += ["-i", str(src)]
    if duration is not None and duration > 0:
        cmd += ["-t", str(float(duration))]
    vf = "crop=%d:%d:%d:%d" % (w, h, x, y)
    if clean:
        vf = clean + "," + vf
    cmd += ["-vf", vf,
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
                 start=None, logo_corners=None, logo_size="medium"):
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
    # Preview bilkul wahi dikhata hai jo export karega, clean frame
    # ke saath, taake object poora hai ya nahi pehle hi check ho jaye.
    return crop_video(src, dest, x, y, w, h,
                      start=start, duration=preview_seconds,
                      logo_corners=logo_corners, logo_size=logo_size)


def plan_parts(duration, part_seconds):
    """[(start, end), ...] splitting duration into equal parts.

    The last part is the remainder (a 95-minute video at 30-minute
    parts gives 30/30/30/5). Plain ValueErrors, same style as
    validate_trim, so the endpoint can show them as-is.
    """
    duration = float(duration or 0)
    part_seconds = float(part_seconds or 0)
    if duration <= 0:
        raise ValueError("Could not read the video duration.")
    if part_seconds <= 0:
        raise ValueError("Choose a part length first.")
    parts = []
    start = 0.0
    while start < duration:
        end = min(duration, start + part_seconds)
        parts.append((start, end))
        start = end
    # A tiny remainder (a 2:00:20 video at 30-minute parts) is
    # not a usable part; fold it into the previous one.
    if len(parts) > 1 and parts[-1][1] - parts[-1][0] < min(
            120, part_seconds * 0.1):
        parts[-2] = (parts[-2][0], parts[-1][1])
        parts.pop()
    return parts


def split_video(src, dest_dir, part_seconds, name_stem, progress_cb=None):
    """Split a video into equal parts (Haroon 2026-12-14: 1-2 hour
    video ke 30-30 minute parts, phir part Main page par le ja kar
    hooks nikaalo).

    Stream copy first: no re-encode, so splitting is disk-speed
    even for a 2-hour file. Copy cuts at keyframes, so a part can
    drift a few seconds from the grid; the probed duration is
    returned so the page shows the real length. If copy fails for
    a part (for example VP9/Opus from a WebM cannot go into MP4),
    only that part is re-encoded. progress_cb(index, total, stage)
    is called before each part. Returns a list of dicts:
    {index, path, start, end, duration}. On failure the parts made
    so far are deleted (all-or-nothing, no half sets left behind)
    and a plain RuntimeError is raised. The original is untouched.
    """
    import os
    import uuid

    info = probe_video(src)
    plan = plan_parts(info["duration"], part_seconds)
    dest_dir = Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    made = []
    try:
        for i, (start, end) in enumerate(plan, start=1):
            if progress_cb is not None:
                try:
                    progress_cb(i, len(plan),
                                "Making part %d of %d..." % (i, len(plan)))
                except Exception:
                    pass
            dest = dest_dir / ("%s_part%02d_%s.mp4"
                               % (name_stem, i, uuid.uuid4().hex[:6]))
            length = end - start
            try:
                _run(["ffmpeg", "-y", "-v", "error",
                      "-ss", "%.3f" % start, "-i", str(src),
                      "-t", "%.3f" % length,
                      "-c", "copy", "-avoid_negative_ts", "make_zero",
                      "-movflags", "+faststart", str(dest)],
                     timeout=3600)
                if not dest.is_file() or dest.stat().st_size == 0:
                    raise RuntimeError("empty part")
                part_info = probe_video(str(dest))
                if part_info["duration"] <= 0:
                    raise RuntimeError("empty part")
            except Exception:
                # Stream copy cannot carry this codec into MP4.
                # Re-encode only this part, same settings as the
                # crop export, and keep going with the rest.
                if progress_cb is not None:
                    try:
                        progress_cb(i, len(plan),
                                    "Part %d needs converting, "
                                    "this takes longer..." % i)
                    except Exception:
                        pass
                _run(["ffmpeg", "-y", "-v", "error",
                      "-ss", "%.3f" % start, "-i", str(src),
                      "-t", "%.3f" % length,
                      "-c:v", "libx264", "-preset", "veryfast",
                      "-crf", "20", "-c:a", "aac",
                      "-movflags", "+faststart", str(dest)],
                     timeout=7200)
                part_info = probe_video(str(dest))
            made.append({"index": i, "path": str(dest),
                         "start": start, "end": end,
                         "duration": part_info["duration"]})
    except Exception:
        for part in made:
            try:
                os.unlink(part["path"])
            except OSError:
                pass
        raise RuntimeError(
            "Could not split this video. Try again with a "
            "different video.")
    return made
