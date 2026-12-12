"""Tests for the crop page engine (core/crop.py).

Validation is pure logic; the export tests run real FFmpeg on the
60-second test video (478x850).
"""

from pathlib import Path

import pytest

from core.crop import (
    crop_preview,
    crop_video,
    position_rect,
    preset_rect,
    probe_video,
    validate_crop,
    validate_trim,
)

TEST_VIDEO = Path(__file__).parent.parent / "storage" / "test_video.mp4"


def test_validate_crop_ok():
    assert validate_crop(478, 850, 139, 325, 200, 200) == (139, 325, 200, 200)


def test_validate_crop_odd_rounds_down_to_even():
    # H.264 needs even dimensions; 201x199 becomes 200x198.
    assert validate_crop(478, 850, 10, 10, 201, 199) == (10, 10, 200, 198)


def test_validate_crop_outside_frame():
    with pytest.raises(ValueError):
        validate_crop(478, 850, 300, 10, 200, 200)  # x + w > 478
    with pytest.raises(ValueError):
        validate_crop(478, 850, 10, 700, 200, 200)  # y + h > 850


def test_validate_crop_bad_values():
    with pytest.raises(ValueError):
        validate_crop(478, 850, -1, 0, 200, 200)
    with pytest.raises(ValueError):
        validate_crop(478, 850, 0, 0, 0, 200)
    with pytest.raises(ValueError):
        validate_crop(478, 850, 0, 0, "wide", 200)


def test_preset_rect_9_16_on_landscape():
    x, y, w, h = preset_rect(1920, 1080, "9:16")
    assert h == 1080
    assert w % 2 == 0 and 600 <= w <= 608  # 1080 * 9/16 = 607.5, even 606
    assert x == (1920 - w) // 2 and y == 0


def test_preset_rect_1_1_on_portrait():
    x, y, w, h = preset_rect(478, 850, "1:1")
    assert (w, h) == (478, 478)
    assert x == 0 and y == (850 - 478) // 2


def test_preset_rect_unknown():
    with pytest.raises(ValueError):
        preset_rect(478, 850, "3:7")


def test_position_rect_corners():
    assert position_rect(478, 850, 200, 200, "top-left") == (0, 0)
    assert position_rect(478, 850, 200, 200, "bottom-right") == (278, 650)
    assert position_rect(478, 850, 200, 200, "center") == (139, 325)
    with pytest.raises(ValueError):
        position_rect(478, 850, 200, 200, "somewhere")


def test_probe_video():
    info = probe_video(TEST_VIDEO)
    assert info["width"] == 478
    assert info["height"] == 850
    assert 55 <= info["duration"] <= 65


def test_crop_video_real(tmp_path):
    dest = tmp_path / "cropped.mp4"
    out = crop_video(TEST_VIDEO, dest, 139, 325, 200, 200)
    assert Path(out).exists()
    info = probe_video(out)
    assert (info["width"], info["height"]) == (200, 200)
    assert 55 <= info["duration"] <= 65  # full length kept


def test_crop_preview_real(tmp_path):
    dest = tmp_path / "preview.mp4"
    out = crop_preview(TEST_VIDEO, dest, 139, 325, 200, 200)
    assert Path(out).exists()
    info = probe_video(out)
    assert (info["width"], info["height"]) == (200, 200)
    assert 4.5 <= info["duration"] <= 5.5


# Trim (2026-12-11): Start / End seconds on the Crop page.
# ---------------------------------------------------------------------------

def test_validate_trim_ok():
    assert validate_trim(60, None, None) == (0.0, None)
    assert validate_trim(60, 10, 30) == (10.0, 30.0)
    assert validate_trim(60, 50, None) == (50.0, None)
    assert validate_trim(60, 0, 60) == (0.0, 60.0)


def test_validate_trim_bad_values():
    with pytest.raises(ValueError):
        validate_trim(60, -1, None)
    with pytest.raises(ValueError):
        validate_trim(60, 30, 30)  # end must be after start
    with pytest.raises(ValueError):
        validate_trim(60, 40, 30)
    with pytest.raises(ValueError):
        validate_trim(60, None, 999)  # end past the video
    with pytest.raises(ValueError):
        validate_trim(60, 999, None)  # start past the video
    with pytest.raises(ValueError):
        validate_trim(60, float("nan"), None)


def test_crop_video_with_trim(tmp_path):
    dest = tmp_path / "trimmed.mp4"
    out = crop_video(TEST_VIDEO, dest, 139, 325, 200, 200,
                     start=10.0, duration=20.0)
    assert Path(out).exists()
    info = probe_video(out)
    assert (info["width"], info["height"]) == (200, 200)
    assert 19 <= info["duration"] <= 21


def test_crop_preview_with_trim_start(tmp_path):
    # 58s into a 60s video: only ~2 seconds are left, so the preview
    # must be ~2s, not 5s. That proves the trim start was honoured
    # (the default 25% start would give a full 5s preview).
    dest = tmp_path / "preview.mp4"
    out = crop_preview(TEST_VIDEO, dest, 139, 325, 200, 200, start=58.0)
    assert Path(out).exists()
    info = probe_video(out)
    assert (info["width"], info["height"]) == (200, 200)
    assert 1.5 <= info["duration"] <= 2.5


def test_crop_preview_no_trim_starts_at_quarter(tmp_path):
    # No start given: the old behaviour (quarter into the video).
    dest = tmp_path / "preview.mp4"
    out = crop_preview(TEST_VIDEO, dest, 139, 325, 200, 200)
    assert Path(out).exists()
    info = probe_video(out)
    assert 4.5 <= info["duration"] <= 5.5


def test_crop_page_trim_accepts_mm_ss():
    # Haroon, 2026-12-11: a 10-minute video meant converting minutes
    # to seconds by hand. The Crop page must accept player-style
    # times (3:00, 4:30) as well as plain seconds.
    web = Path(__file__).parent.parent / "web"
    html = (web / "crop.html").read_text(encoding="utf-8")
    js = (web / "crop.js").read_text(encoding="utf-8")
    assert "Start time" in html and "e.g. 3:00" in html
    assert "End time" in html and "e.g. 4:30" in html
    assert "function parseTrimTime" in js
    assert "parseTrimTime($(\"trimStart\").value)" in js
    assert "parseTrimTime($(\"trimEnd\").value)" in js


# Clean frame (2026-12-12): logo corners + branded edges.
# ---------------------------------------------------------------------------

from core.crop import corner_box, edge_trim_rect, logo_filter  # noqa: E402


def test_corner_box_each_corner_medium():
    # 640x360, medium = 22% of width = 141, height 141*0.45 = 63,
    # inset 2px because delogo rejects a box flush with the edge.
    assert corner_box(640, 360, "top-left") == (2, 2, 141, 63)
    assert corner_box(640, 360, "top-right") == (640 - 2 - 141, 2, 141, 63)
    assert corner_box(640, 360, "bottom-left") == (2, 360 - 2 - 63, 141, 63)
    assert corner_box(640, 360, "bottom-right") == (
        640 - 2 - 141, 360 - 2 - 63, 141, 63)


def test_corner_box_sizes_grow():
    small = corner_box(640, 360, "top-left", "small")
    medium = corner_box(640, 360, "top-left", "medium")
    large = corner_box(640, 360, "top-left", "large")
    assert small[2] < medium[2] < large[2]
    assert small[3] < medium[3] < large[3]


def test_corner_box_portrait_height_capped():
    # Portrait frame: box height must not swallow the frame.
    x, y, w, h = corner_box(478, 850, "top-right", "large")
    assert h <= int(850 * 0.25)
    assert x + w <= 478 - 2 and y == 2


def test_corner_box_bad_values():
    with pytest.raises(ValueError):
        corner_box(640, 360, "middle")
    with pytest.raises(ValueError):
        corner_box(640, 360, "top-left", "huge")
    with pytest.raises(ValueError):
        corner_box(16, 16, "top-left", "large")


def test_logo_filter_dedupes_and_empty():
    assert logo_filter(640, 360, []) == ""
    assert logo_filter(640, 360, None) == ""
    one = logo_filter(640, 360, ["top-left", "top-left"])
    assert one.count("delogo=") == 1
    two = logo_filter(640, 360, ["top-left", "bottom-right"])
    assert two.count("delogo=") == 2
    with pytest.raises(ValueError):
        logo_filter(640, 360, ["centre"])


def test_edge_trim_rect_no_aspect():
    # 10% off left/right of 1000 wide, 10% off top of 500 tall.
    assert edge_trim_rect(1000, 500, left=10, right=10, top=10) == (
        100, 50, 800, 450)


def test_edge_trim_rect_aspect_fits_centred_inside():
    # Remaining area 800x450 at (100, 50); 1:1 fits as 450x450,
    # centred horizontally inside the remaining area, so the object
    # in the middle stays whole.
    x, y, w, h = edge_trim_rect(1000, 500, left=10, right=10, top=10,
                                aspect="1:1")
    assert (w, h) == (450, 450)
    assert x == 100 + (800 - 450) // 2
    assert y == 50


def test_edge_trim_rect_aspect_9_16():
    x, y, w, h = edge_trim_rect(1920, 1080, left=15, right=15,
                                aspect="9:16")
    # Remaining width 1920 - 288 - 288 = 1344, full height 1080.
    # 9:16 by height would be 606 wide, centred in the remainder.
    assert h == 1080 and w == 606
    assert x == 288 + (1344 - 606) // 2 and y == 0


def test_edge_trim_rect_bad_values():
    with pytest.raises(ValueError):
        edge_trim_rect(1000, 500, left=41)  # over 40 percent
    with pytest.raises(ValueError):
        edge_trim_rect(1000, 500, left=-5)
    with pytest.raises(ValueError):
        edge_trim_rect(1000, 500, left=40, right=40)  # leaves 20%
    with pytest.raises(ValueError):
        edge_trim_rect(1000, 500, top=40, bottom=40)
    with pytest.raises(ValueError):
        edge_trim_rect(1000, 500, left="wide")
    with pytest.raises(ValueError):
        edge_trim_rect(1000, 500, left=10, aspect="3:7")


def _avg_rgb(path, x, y, w, h):
    """Average RGB of one rectangle of the first frame."""
    import subprocess
    out = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path),
         "-vf", "crop=%d:%d:%d:%d,scale=1:1" % (w, h, x, y),
         "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        capture_output=True, timeout=60)
    assert len(out.stdout) == 3, out.stderr
    return tuple(out.stdout)


def _synthetic_logo_video(tmp_path):
    """Blue video, white logo bars top-left, yellow object centre."""
    import shutil
    import subprocess
    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg not available")
    src = tmp_path / "logo_video.mp4"
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i",
         "color=c=blue:s=640x360:d=2:r=10,"
         "drawbox=x=10:y=10:w=90:h=12:color=white:t=fill,"
         "drawbox=x=10:y=30:w=60:h=12:color=white:t=fill,"
         "drawbox=x=270:y=130:w=100:h=100:color=yellow:t=fill",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", str(src)],
        check=True, timeout=120)
    return src


def test_clean_frame_blur_corner_keeps_object(tmp_path):
    src = _synthetic_logo_video(tmp_path)
    dest = tmp_path / "cleaned.mp4"
    out = crop_video(src, dest, 0, 0, 640, 360,
                     logo_corners=["top-left"], logo_size="medium")
    info = probe_video(out)
    assert (info["width"], info["height"]) == (640, 360)
    # Logo bars were white; after delogo the corner is blue again.
    r, g, b = _avg_rgb(out, 10, 10, 90, 12)
    assert b > 200 and r < 80 and g < 80
    # The centred object is untouched: still yellow.
    r, g, b = _avg_rgb(out, 310, 170, 20, 20)
    assert r > 200 and g > 200 and b < 80
    # Original file unchanged: logo still white there.
    r, g, b = _avg_rgb(src, 10, 10, 90, 12)
    assert r > 200 and g > 200 and b > 200


def test_clean_frame_preview_matches_export(tmp_path):
    src = _synthetic_logo_video(tmp_path)
    dest = tmp_path / "clean_preview.mp4"
    out = crop_preview(src, dest, 0, 0, 640, 360,
                       logo_corners=["top-left"], logo_size="medium")
    info = probe_video(out)
    assert (info["width"], info["height"]) == (640, 360)
    r, g, b = _avg_rgb(out, 10, 10, 90, 12)
    assert b > 200 and r < 80


def test_clean_frame_edges_export(tmp_path):
    src = _synthetic_logo_video(tmp_path)
    # Trim 25% left (logo side) and fit 1:1 in what remains:
    # remaining 480x360 at x=160, square is 360x360 at x=220.
    x, y, w, h = edge_trim_rect(640, 360, left=25, aspect="1:1")
    assert (x, y, w, h) == (220, 0, 360, 360)
    dest = tmp_path / "edges.mp4"
    out = crop_video(src, dest, x, y, w, h)
    info = probe_video(out)
    assert (info["width"], info["height"]) == (360, 360)
    # Object centre in the output: source centre (320, 180) maps to
    # (100, 180); still yellow, object whole and centred-ish.
    r, g, b = _avg_rgb(out, 90, 170, 20, 20)
    assert r > 200 and g > 200 and b < 80


def test_crop_page_clean_frame_controls():
    web = Path(__file__).parent.parent / "web"
    html = (web / "crop.html").read_text(encoding="utf-8")
    js = (web / "crop.js").read_text(encoding="utf-8")
    assert "Clean frame: hide logo / branding" in html
    assert "Blur logo corners (safest)" in html
    assert "Crop branded edges" in html
    for corner in ("Top-left logo", "Top-right logo",
                   "Bottom-left logo", "Bottom-right logo"):
        assert corner in html
    assert "videos you have the right to edit" in html
    assert "function cleanFromInputs" in js
    assert "clean_mode" in js and "logo_corners" in js
    assert "edge_left" in js and "clean_aspect" in js
