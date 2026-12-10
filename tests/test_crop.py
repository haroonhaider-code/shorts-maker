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
