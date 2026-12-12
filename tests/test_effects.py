"""Tests for voice pitch + jump cuts (core/effects.py).

Haroon, 2026-12-12: original voice thodi patli ya moti ho sakay,
preview mein sun kar choose ho; aur clip plain na lage. Jump cuts
Haroon ne revise kiye: 30 second mein 5 light cuts, hook ke pehle
3 second mein koi cut nahi, poori duration export ho.
"""

import shutil
import subprocess
import wave
from pathlib import Path

import pytest

from core.effects import (
    apply_jump_cuts,
    apply_voice_pitch,
    jump_cut_filter,
    jump_cut_interval,
    pitch_factor,
    pitch_filter,
    plan_jump_cuts,
    voice_semitones,
    word_boundaries,
)
from core.crop import probe_video

needs_ffmpeg = pytest.mark.skipif(
    shutil.which("ffmpeg") is None, reason="ffmpeg not available")


# Voice presets + filter building (pure logic)
# ---------------------------------------------------------------------------

def test_voice_presets_map_to_semitones():
    assert voice_semitones("original") == 0
    assert voice_semitones("slightly_thin") == 2
    assert voice_semitones("thin") == 4
    assert voice_semitones("slightly_deep") == -2
    assert voice_semitones("deep") == -4
    assert voice_semitones("Slightly Thin") == 2
    assert voice_semitones(None) == 0


def test_voice_preset_invalid():
    with pytest.raises(ValueError):
        voice_semitones("chipmunk")
    with pytest.raises(ValueError):
        voice_semitones(7)


def test_pitch_factor():
    assert pitch_factor(0) == 1.0
    assert pitch_factor(12) == pytest.approx(2.0)
    assert pitch_factor(-12) == pytest.approx(0.5)
    assert pitch_factor(4) == pytest.approx(1.2599, abs=0.001)


def test_pitch_filter_original_is_empty():
    # Default Original: koi filter nahi, purana behaviour waisa.
    assert pitch_filter(0, use_rubberband=True) == ""
    assert pitch_filter(0, use_rubberband=False) == ""


def test_pitch_filter_rubberband():
    assert pitch_filter(4, use_rubberband=True) == \
        "rubberband=pitch=%.6f" % pitch_factor(4)
    assert pitch_filter(-4, use_rubberband=True).startswith(
        "rubberband=pitch=0.")


def test_pitch_filter_fallback_chain():
    f = pitch_filter(4, use_rubberband=False, sample_rate=44100)
    # asetrate pitch+speed, aresample wapas, atempo speed wapas:
    # duration waisi, pitch badli hui.
    assert f.startswith("asetrate=%d,aresample=44100,atempo=" % round(
        44100 * pitch_factor(4)))
    assert f.endswith("%.6f" % (1.0 / pitch_factor(4)))


# Jump cut planning (pure logic)
# ---------------------------------------------------------------------------

def test_jump_cut_modes():
    assert jump_cut_interval("off") is None
    assert jump_cut_interval("normal") == 6.0
    assert jump_cut_interval("fast") == 3.0
    with pytest.raises(ValueError):
        jump_cut_interval("turbo")


def test_plan_normal_30s_five_cuts_after_hook():
    # Haroon revised: 30s clip = 5 cuts, hook (pehle 3s) mein
    # koi cut nahi.
    cuts = plan_jump_cuts(30, "normal")
    assert len(cuts) == 5
    assert cuts == sorted(cuts)
    assert cuts[0] >= 3.0
    assert cuts[-1] <= 29.5
    gaps = [b - a for a, b in zip([0] + cuts, cuts + [30])]
    assert min(gaps) >= 0.8


def test_plan_fast_30s_about_10_cuts_after_hook():
    cuts = plan_jump_cuts(30, "fast")
    assert 9 <= len(cuts) <= 11
    assert cuts[0] >= 3.0


def test_plan_no_cuts_inside_hook_even_with_boundaries():
    boundaries = [0.5 * i for i in range(1, 60)]
    for mode in ("normal", "fast"):
        cuts = plan_jump_cuts(30, mode, boundaries)
        assert cuts and min(cuts) >= 3.0


def test_plan_off_and_short_clip():
    assert plan_jump_cuts(30, "off") == []
    cuts = plan_jump_cuts(5, "fast")
    assert len(cuts) <= 1
    assert all(3.0 <= c <= 4.5 for c in cuts)
    assert plan_jump_cuts(5, "normal") == [] or len(
        plan_jump_cuts(5, "normal")) <= 1
    assert plan_jump_cuts(1.2, "fast") == []
    with pytest.raises(ValueError):
        plan_jump_cuts(0, "fast")
    with pytest.raises(ValueError):
        plan_jump_cuts(30, "turbo")


def test_plan_snaps_to_word_boundaries():
    # Boundaries har 1.5s par hain; cuts unhi par padne chahiye,
    # lafz ke beech mein nahi, aur hook ke andar bilkul nahi.
    boundaries = [1.5 * i for i in range(1, 20)]
    cuts = plan_jump_cuts(30, "fast", boundaries)
    assert 9 <= len(cuts) <= 11
    assert min(cuts) >= 3.0
    snapped = [c for c in cuts if any(abs(c - b) < 0.01
                                      for b in boundaries)]
    assert len(snapped) >= 6


def test_word_boundaries_relative_to_clip():
    words = [{"start": 10, "end": 11}, {"start": 11, "end": 12.5},
             {"start": 40, "end": 41}, {"bad": True}]
    assert word_boundaries(words, 10, 40) == [1.0, 2.5]
    assert word_boundaries(None, 0, 30) == []


def test_jump_cut_filter_alternates_zoom():
    fc = jump_cut_filter(30, [10, 20], 1080, 1920)
    assert "split=3" in fc
    assert "concat=n=3:v=1:a=0" in fc
    # Sirf beech wala segment zoom hota hai (alternate punch-in).
    assert fc.count("scale=") == 1
    assert "crop=1080:1920" in fc
    assert jump_cut_filter(30, [], 1080, 1920) == ""


# Integration: synthetic videos, real FFmpeg, no network
# ---------------------------------------------------------------------------

def _make_video(tmp_path, name="tone.mp4", seconds=6, size="320x320",
                draw=""):
    src = tmp_path / name
    vf = "color=c=black:s=%s:d=%d:r=10" % (size, seconds)
    if draw:
        vf += "," + draw
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error",
         "-f", "lavfi", "-i", vf,
         "-f", "lavfi", "-i",
         "sine=frequency=440:sample_rate=48000:duration=%d" % seconds,
         "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p",
         "-c:a", "aac", str(src)],
        check=True, timeout=180)
    return src


def _tone_frequency(path, tmp_path):
    """Zero-crossing frequency estimate of the audio track."""
    wav = tmp_path / ("tone_%s.wav" % Path(path).stem)
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-i", str(path),
         "-map", "0:a", "-ac", "1", "-ar", "48000", str(wav)],
        check=True, timeout=120)
    with wave.open(str(wav)) as w:
        frames = w.readframes(w.getnframes())
        rate = w.getframerate()
    samples = [int.from_bytes(frames[i:i + 2], "little", signed=True)
               for i in range(0, len(frames) - 1, 2)]
    crossings = sum(1 for a, b in zip(samples, samples[1:])
                    if (a < 0) != (b < 0))
    return crossings / 2.0 / (len(samples) / rate)


@needs_ffmpeg
@pytest.mark.parametrize("preset,low,high", [
    ("thin", 520, 590),        # 440 * 2^(4/12) = 554
    ("deep", 320, 380),        # 440 * 2^(-4/12) = 349
    ("slightly_thin", 470, 520),
])
def test_voice_pitch_changes_pitch_not_duration(tmp_path, preset,
                                                  low, high):
    src = _make_video(tmp_path)
    assert apply_voice_pitch(src, preset) is True
    info = probe_video(src)
    assert 5.7 <= info["duration"] <= 6.3  # duration waisi
    assert low <= _tone_frequency(src, tmp_path) <= high


@needs_ffmpeg
def test_voice_original_is_noop(tmp_path):
    src = _make_video(tmp_path)
    before = src.read_bytes()
    assert apply_voice_pitch(src, "original") is False
    assert src.read_bytes() == before
    with pytest.raises(ValueError):
        apply_voice_pitch(src, "chipmunk")


def _avg_rgb_at(path, when, x, y, w, h):
    out = subprocess.run(
        ["ffmpeg", "-v", "error", "-ss", str(when), "-i", str(path),
         "-vf", "crop=%d:%d:%d:%d,scale=1:1" % (w, h, x, y),
         "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        capture_output=True, timeout=60)
    assert len(out.stdout) == 3, out.stderr
    return tuple(out.stdout)


@needs_ffmpeg
def test_jump_cuts_fast_30s_full_duration(tmp_path):
    # Centre mein safed object; zoom segment mein woh bada dikhega.
    src = _make_video(
        tmp_path, name="jump.mp4", seconds=30,
        draw="drawbox=x=130:y=130:w=60:h=60:color=white:t=fill")
    assert apply_jump_cuts(src, "fast") is True
    info = probe_video(src)
    assert (info["width"], info["height"]) == (320, 320)
    assert 29.5 <= info["duration"] <= 30.5  # poori duration
    # Pehla segment (zoom nahi): object ke kinare se bahar kala.
    r, g, b = _avg_rgb_at(src, 0.7, 128, 156, 2, 8)
    assert r < 80
    # Hook ke andar (2.1s) abhi koi cut/zoom nahi: kinara kala.
    r, g, b = _avg_rgb_at(src, 2.1, 128, 156, 2, 8)
    assert r < 80
    # Dusra segment (hook ke baad, punch-in zoom): object bada,
    # kinara is jagah tak aa gaya, matlab framing visibly badli
    # aur object phir bhi frame ke andar poora hai. Fast 30s ke
    # cuts lagbhag 5.5s se shuru hote hain.
    before = _avg_rgb_at(src, 0.7, 124, 156, 8, 8)[0]
    after = _avg_rgb_at(src, 6.5, 124, 156, 8, 8)[0]
    assert after > before + 20
    # Audio timeline waisi: tone ab bhi 440 ke qareeb.
    assert 420 <= _tone_frequency(src, tmp_path) <= 460


@needs_ffmpeg
def test_jump_cuts_off_is_noop(tmp_path):
    src = _make_video(tmp_path, seconds=4)
    before = src.read_bytes()
    assert apply_jump_cuts(src, "off") is False
    assert src.read_bytes() == before
    with pytest.raises(ValueError):
        apply_jump_cuts(src, "turbo")


def test_main_page_voice_and_jump_controls():
    web = Path(__file__).parent.parent / "web"
    html = (web / "index.html").read_text(encoding="utf-8")
    js = (web / "app.js").read_text(encoding="utf-8")
    assert 'id="voicePreset"' in html
    for label in ("Original", "Slightly thin", "Thin",
                  "Slightly deep", "Deep"):
        assert label in html
    assert 'id="jumpCuts"' in html
    assert "about 5 cuts in 30 sec" in html
    assert "about 20 cuts" not in html
    assert "voice_preset" in js and "jump_cuts" in js
