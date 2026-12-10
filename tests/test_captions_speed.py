"""Tests for word-by-word captions + clip speed / fade transitions.

Core engine scope only: core/captions.py (word_by_word preset) and
core/export.py (speed= / fade_seconds= on export_clip).
Run ALONE: python -m pytest tests/test_captions_speed.py -v
Do not run concurrently with other agents - they share storage/ and
ports.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest

from core.captions import PRESET_LABELS, STYLE_PRESETS, generate_ass, style_for
from core.export import VALID_SPEEDS, _atempo_chain, export_clip
from tests.helpers import duration as probe_duration
from tests.helpers import video_size

TEST_VIDEO = Path(__file__).resolve().parents[1] / "storage" / "test_video.mp4"

# Fake faster-whisper words: 6 words, 0.4s each, 0.0s to 2.4s.
FAKE_WORDS = [
    {"text": "never", "start": 0.0, "end": 0.4},
    {"text": "make", "start": 0.4, "end": 0.8},
    {"text": "this", "start": 0.8, "end": 1.2},
    {"text": "mistake", "start": 1.2, "end": 1.6},
    {"text": "again", "start": 1.6, "end": 2.0},
    {"text": "free", "start": 2.0, "end": 2.4},
]

OLD_PRESETS = [
    "yellow_highlight", "white", "green", "pink_highlight",
    "orange_highlight", "blue_highlight", "cyan_highlight",
    "red_highlight", "yellow_all",
]


# --- (a) word-by-word captions -------------------------------------------

def test_word_by_word_preset_registered():
    # The UI agents list presets from these two registries.
    assert "word_by_word" in STYLE_PRESETS
    assert PRESET_LABELS["word_by_word"] == "Word by word"
    assert len(STYLE_PRESETS) == 10
    # style_for() accepts it like every other preset.
    style = style_for(preset="word_by_word")
    assert style["primary_colour"] == "&H00FFFFFF"
    assert style["secondary_colour"] == "&H0000FFFF"


def test_word_by_word_ass_has_karaoke_fill_per_word():
    ass = generate_ass(FAKE_WORDS, preset="word_by_word")
    # Every word carries a \kf tag with its own duration (0.4s = 40cs).
    for w in FAKE_WORDS:
        assert "{\\kf40}%s" % w["text"] in ass, w["text"]
    # One event covers the whole line: 0.0s to 2.4s.
    assert "Dialogue: 0,0:00:00.00,0:00:02.40,Default" in ass
    # Karaoke fill, not plain flip: no bare \k tag anywhere.
    assert "{\\k40}" not in ass


def test_old_presets_still_use_plain_karaoke():
    # The 9 existing styles must work unchanged: plain \k, no \kf.
    for preset in OLD_PRESETS:
        ass = generate_ass(FAKE_WORDS, preset=preset)
        assert "{\\k40}never" in ass, preset
        assert "\\kf" not in ass, preset
        for w in FAKE_WORDS:
            assert w["text"] in ass, (preset, w["text"])


def test_ass_words_are_separated_by_spaces():
    # Regression (audit 2026-12-10): generate_ass joined the karaoke
    # segments with no separator, so a real burned-in frame read
    # "Hereisthethirdtip" - words with no spaces. The SRT was fine
    # (it joins with spaces); only the ASS was broken. The karaoke
    # tags sit between the words in the raw file, so strip them
    # before checking the visible text.
    import re
    for preset in ["yellow_highlight", "word_by_word"]:
        ass = generate_ass(FAKE_WORDS, preset=preset)
        visible = re.sub(r"\{\\k[f]?\d+\}", "", ass)
        assert "never make" in visible, preset
        assert "nevermake" not in visible, preset


def test_word_by_word_empty_words():
    # No words: header only, no crash, same as the other presets.
    ass = generate_ass([], preset="word_by_word")
    assert "[Events]" in ass
    assert "Dialogue:" not in ass


# --- speed / fade helpers -------------------------------------------------

def test_valid_speeds_and_atempo_chain():
    assert VALID_SPEEDS == (0.5, 1.0, 1.5, 2.0)
    assert _atempo_chain(1.5) == "atempo=1.5"
    assert _atempo_chain(0.5) == "atempo=0.5"
    # 2.0x chains two sqrt(2) filters (product 2.0), pitch stays natural.
    assert _atempo_chain(2.0) == "atempo=1.41421356,atempo=1.41421356"


# --- (b)(c)(d)(f) real exports -------------------------------------------
# Each export re-encodes a 10-30s clip to 1080x1920, so these take a
# while in the VM. Duration tolerance +-0.75s covers encoder/frame
# rounding (ffprobe reports container duration).

def test_export_speed_1_5(tmp_path):
    out = tmp_path / "speed15.mp4"
    result = export_clip(str(TEST_VIDEO), str(out), 0, 30, speed=1.5)
    assert out.is_file()
    assert abs(probe_duration(str(out)) - 20.0) < 0.75
    assert video_size(str(out)) == (1080, 1920)
    assert result["duration_sec"] == 20.0
    assert result["speed"] == 1.5


def test_export_speed_2_0(tmp_path):
    out = tmp_path / "speed20.mp4"
    result = export_clip(str(TEST_VIDEO), str(out), 0, 30, speed=2.0)
    assert out.is_file()
    assert abs(probe_duration(str(out)) - 15.0) < 0.75
    assert video_size(str(out)) == (1080, 1920)
    assert result["duration_sec"] == 15.0
    assert result["speed"] == 2.0


def test_export_fade(tmp_path):
    out = tmp_path / "fade.mp4"
    result = export_clip(str(TEST_VIDEO), str(out), 0, 10, fade_seconds=0.5)
    assert out.is_file()
    assert abs(probe_duration(str(out)) - 10.0) < 0.75
    assert video_size(str(out)) == (1080, 1920)
    assert result["duration_sec"] == 10.0
    assert result["fade_seconds"] == 0.5


def test_export_default_unchanged(tmp_path):
    # No new kwargs: same duration, size and result shape as before.
    out = tmp_path / "default.mp4"
    result = export_clip(str(TEST_VIDEO), str(out), 0, 10)
    assert out.is_file()
    assert abs(probe_duration(str(out)) - 10.0) < 0.75
    assert video_size(str(out)) == (1080, 1920)
    assert result["duration_sec"] == 10.0
    assert result["speed"] == 1.0
    assert result["fade_seconds"] == 0.0


# --- (e) validation -------------------------------------------------------

@pytest.mark.parametrize("bad_speed", [0, 0.25, 1.3, 2.5, 3.0, -1.0])
def test_export_invalid_speed_raises(tmp_path, bad_speed):
    with pytest.raises(ValueError, match="speed must be one of"):
        export_clip(str(TEST_VIDEO), str(tmp_path / "bad.mp4"),
                    0, 10, speed=bad_speed)


def test_export_negative_fade_raises(tmp_path):
    with pytest.raises(ValueError, match="fade_seconds must be"):
        export_clip(str(TEST_VIDEO), str(tmp_path / "bad.mp4"),
                    0, 10, fade_seconds=-0.5)
