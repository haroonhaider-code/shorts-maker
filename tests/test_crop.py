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
