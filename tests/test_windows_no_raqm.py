"""Windows constraints simulation (Haroon 2026-12-16, one round):
no libraqm, no Edge TTS, no stock key, paths with spaces."""
import pathlib
import subprocess

import pytest

from core import captions as c
from core import rtl_text as rtl

SCRIPT = ("مسلمان وہ ہے جس کی زبان اور ہاتھ سے دوسرے مسلمان "
          "محفوظ رہیں۔")
REF = "صحیح بخاری، حدیث نمبر 10"


@pytest.fixture
def no_raqm():
    rtl._raqm_cache = False
    c._URDU_FONT_CACHE.clear()
    yield
    rtl._raqm_cache = None
    c._URDU_FONT_CACHE.clear()


def _words():
    return [{"text": t, "start": i * 0.45, "end": i * 0.45 + 0.4}
            for i, t in enumerate(SCRIPT.split())]


def test_no_raqm_shape_and_caption_png(no_raqm):
    assert rtl.has_raqm() is False
    shaped = rtl.shape_rtl("مسلمان")
    assert shaped != "مسلمان"  # presentation forms, visual order
    steps = c.urdu_caption_steps(_words(), REF)
    assert len(steps) == len(_words())
    img = steps[3][2]
    band = img.crop((0, 600, 1080, 1100))
    assert band.getbbox() is not None  # ink, not crash/tofu-only


def test_no_raqm_pill_quran_motion_doodle(no_raqm):
    pill = c.render_pill_caption_png(_words()[:3], 1)
    assert pill.getbbox() is not None
    from core import quran
    lines = quran.lines_from_text(SCRIPT, duration=5.0)
    steps, w, h = quran._quran_steps(
        lines, 5.0, "bismillah", "", "", "yellow", "word",
        "vertical")
    assert steps and (w, h) == (1080, 1920)
    from core import motion, doodle
    frame = motion.render_frame(
        "عنوان", [SCRIPT, "دوسری لائن یہاں ہے"], 0, 4,
        "numbered_cards", motion.DEFAULT_STYLE)
    assert frame.size == (1080, 1920)
    dframe = doodle.render_frame(
        "kinetic_type", {"text": SCRIPT, "words": [
            {"word": t, "start": i * .4, "end": i * .4 + .35}
            for i, t in enumerate(SCRIPT.split())]}, 4)
    assert dframe.size[0] > 0


def test_spec_and_requirements_bundle_fallback():
    spec = pathlib.Path("shorts-maker.spec").read_text()
    for needle in ("core.rtl_text", "core.motion", "core.text_blur",
                   "arabic_reshaper", "bidi",
                   "collect_dynamic_libs"):
        assert needle in spec, needle
    req = pathlib.Path("requirements.txt").read_text()
    assert "arabic-reshaper" in req and "python-bidi" in req
    assert pathlib.Path(
        "assets/fonts/NotoNaskhArabic.ttf").is_file()
    # every core module is in spec hiddenimports
    for mod in pathlib.Path("core").glob("*.py"):
        if mod.stem != "__init__":
            assert '"core.%s"' % mod.stem in spec, mod.stem


def test_ffmpeg_filters_used_exist():
    out = subprocess.run(["ffmpeg", "-hide_banner", "-filters"],
                         capture_output=True, text=True).stdout
    for name in ("eq", "zoompan", "overlay", "drawbox", "fade",
                 "scale", "crop", "fps", "format", "rgbashift",
                 "boxblur", "delogo", "atempo", "afade", "amix",
                 "volume", "silenceremove", "xfade", "gblur"):
        assert (" %s " % name) in out, name


def test_topic_pipeline_spaces_no_stock_no_edge(no_raqm, tmp_path):
    """Own clip + stand-in voiceover, path with spaces: no stock
    key, no Edge TTS, no raqm - Islamic pipeline still exports."""
    work = tmp_path / "my videos folder"
    work.mkdir()
    clip = work / "nature clip.mp4"
    voice = work / "voice over.mp3"
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi",
         "-i", "color=c=darkgreen:s=720x1280:r=30:d=6",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", str(clip)],
        check=True)
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi",
         "-i", "sine=frequency=220:duration=6",
         "-c:a", "libmp3lame", str(voice)], check=True)
    from core import topic_video
    stages = []
    out = work / "hadees out.mp4"
    video, srt = topic_video.make_topic_video(
        "hadees", SCRIPT, "ur-PK-AsadNeural", [str(clip)],
        str(out), captions_on=True, voiceover_path=str(voice),
        caption_position="middle", reference=REF,
        soft_filter=True,
        progress=lambda f, s: stages.append(s))
    assert pathlib.Path(video).stat().st_size > 10000
    assert any("captions" in s.lower() for s in stages)
    assert stages[0].lower().startswith("generating voiceover")
