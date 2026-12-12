"""Tests: music library, caption colour/font, end card (2026-12-12).

Haroon ki voice call wali round: built-in copyright-free music,
captions Step 3 mein colour/font ke saath, optional end card
logo + text + presets ke saath. Sab preview-before-export, tick
off = purana behaviour.
"""

import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import server
from core import endcard, music
from core.captions import (
    CAPTION_COLOURS,
    CAPTION_FONTS,
    ass_filter,
    contains_urdu_script,
    fonts_dir,
    generate_ass,
    parse_colour,
    validate_font,
)
from core.crop import probe_video

BASE_DIR = Path(__file__).resolve().parent.parent
client = TestClient(server.app)

needs_ffmpeg = pytest.mark.skipif(
    shutil.which("ffmpeg") is None, reason="ffmpeg not available")


def _make_video(tmp_path, name="clip.mp4", seconds=4, size="360x640"):
    path = tmp_path / name
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error",
         "-f", "lavfi", "-i",
         "color=c=blue:s=%s:r=30:d=%d" % (size, seconds),
         "-f", "lavfi", "-i", "sine=frequency=440:d=%d" % seconds,
         "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p",
         "-c:a", "aac", str(path)],
        check=True, capture_output=True, timeout=120)
    return path


def _has_audio(path):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries",
         "stream=codec_type", "-of", "csv=p=0", str(path)],
        capture_output=True, text=True, timeout=60)
    return "audio" in out.stdout


# Built-in music library
# ---------------------------------------------------------------------------

def test_builtin_library_ten_cc0_tracks_present():
    tracks = music.list_builtin()
    assert len(tracks) == 10
    for track in tracks:
        assert track["licence"] == "CC0"
        assert track["author"] and track["source"].startswith("http")
        assert track["attribution"]
        assert Path(music.resolve_builtin(track["id"])).is_file()


def test_every_bundled_track_has_licence_entry():
    licences = (BASE_DIR / "MUSIC_LICENSES.md").read_text(
        encoding="utf-8")
    bundled = sorted(p.name for p in music.builtin_dir().iterdir()
                     if p.is_file())
    assert len(bundled) == 10
    for name in bundled:
        assert name in licences, name
    for track in music.BUILTIN_TRACKS:
        assert track["file"] in licences
        assert track["author"] in licences
        assert track["source"] in licences


def test_resolve_builtin_unknown_rejected():
    with pytest.raises(ValueError):
        music.resolve_builtin("no-such-track")
    with pytest.raises(ValueError):
        music.resolve_builtin("../../etc/passwd")
    path, error = server._resolve_music_track("builtin:nope")
    assert path is None and error
    path, error = server._resolve_music_track("")
    assert path is None and error is None


@needs_ffmpeg
def test_builtin_music_mix_keeps_duration_and_audio(tmp_path):
    clip = _make_video(tmp_path, seconds=5)
    out = tmp_path / "mixed.mp4"
    music.mix_music(str(clip), music.resolve_builtin("tabla-beat"),
                    str(out), music_volume=0.15)
    info = probe_video(out)
    assert 4.5 <= info["duration"] <= 5.5
    assert _has_audio(out)


def test_music_library_endpoints():
    body = client.get("/api/music").json()
    assert len(body["builtin"]) == 10
    ok = client.get("/api/music/library/preview",
                    params={"track_id": "tabla-beat"})
    assert ok.status_code == 200
    bad = client.get("/api/music/library/preview",
                     params={"track_id": "nope"})
    assert bad.status_code == 404


# Caption colour + font
# ---------------------------------------------------------------------------

WORDS = [{"text": "hello", "start": 0.0, "end": 0.5},
         {"text": "world", "start": 0.5, "end": 1.0}]


def _style_line(ass):
    return next(line for line in ass.splitlines()
                if line.startswith("Style:"))


def test_caption_colour_and_font_in_ass():
    line = _style_line(generate_ass(WORDS, colour="pink",
                                    font="Georgia"))
    assert "Georgia" in line
    assert "&H009948EC" in line          # pink highlight
    assert "&H00FFFFFF" in line          # baaki words white
    custom = _style_line(generate_ass(WORDS, colour="#FF7A00"))
    assert "&H00007AFF" in custom
    white = _style_line(generate_ass(WORDS, colour="white"))
    assert white.count("&H00FFFFFF") == 2


def test_caption_colour_font_validation():
    for name in ("white", "yellow", "green", "pink", "orange"):
        assert name in CAPTION_COLOURS
        assert parse_colour(name).startswith("&H00")
    assert parse_colour("") is None
    with pytest.raises(ValueError):
        parse_colour("rainbow")
    with pytest.raises(ValueError):
        parse_colour("#12345")
    for font in ("Arial", "Verdana", "Georgia", "Impact"):
        assert font in CAPTION_FONTS
        assert validate_font(font) == font
    with pytest.raises(ValueError):
        validate_font("Comic Sans")


def test_urdu_captions_use_bundled_nastaliq():
    urdu_words = [{"text": "سلام دنیا", "start": 0.0, "end": 1.0}]
    assert contains_urdu_script("سلام")
    assert not contains_urdu_script("salam")
    line = _style_line(generate_ass(urdu_words, font="Impact",
                                    colour="orange"))
    assert "Noto Nastaliq Urdu" in line
    folder = fonts_dir()
    assert folder is not None
    assert (folder / "NotoNastaliqUrdu.ttf").is_file()
    assert (folder / "OFL.txt").is_file()
    assert "fontsdir" in ass_filter("captions.ass")


@needs_ffmpeg
def test_urdu_caption_burn_works(tmp_path):
    from core.captions import burn_captions
    clip = _make_video(tmp_path, seconds=3)
    ass = tmp_path / "u.ass"
    ass.write_text(generate_ass(
        [{"text": "سلام دنیا", "start": 0.0, "end": 2.0}],
        colour="orange", font="Impact"), encoding="utf-8")
    out = tmp_path / "cap.mp4"
    burn_captions(str(clip), str(ass), str(out))
    assert out.is_file() and _has_audio(out)


def test_main_page_caption_music_endcard_controls():
    web = BASE_DIR / "web"
    html = (web / "index.html").read_text(encoding="utf-8")
    js = (web / "app.js").read_text(encoding="utf-8")
    # Captions Step 3 mein hain, Settings accordion mein nahi:
    # Step 3 heading ke baad aate hain.
    assert html.index("Step 3: Photo") < html.index('id="captionsOn"')
    for element_id in ("captionStyle", "captionColour", "captionFont",
                       "musicTrack", "musicPlayBtn", "musicVolume",
                       "musicUpload", "endCardOn", "endCardLogo",
                       "endCardText", "endCardPreset",
                       "endCardDuration"):
        assert 'id="%s"' % element_id in html, element_id
    for field in ("caption_colour", "caption_font", "music_track",
                  "music_volume", "end_card", "end_card_text",
                  "end_card_preset", "end_card_duration"):
        assert field in js, field
    # Koi platform naam/branding end card presets mein nahi.
    for preset in ("Pop", "Fade slide", "Zoom", "Slide"):
        assert preset in html


# End card
# ---------------------------------------------------------------------------

def test_endcard_preset_transforms_differ():
    states = {preset: endcard.preset_transform(preset, 0.25)
              for preset in endcard.PRESETS}
    assert states["pop"]["scale"] != 1.0
    assert states["fade_slide"]["alpha"] < 1.0
    assert states["fade_slide"]["y_frac"] > 0
    assert 0.85 < states["zoom"]["scale"] < 1.15
    assert states["slide"]["x_frac"] < 0
    for preset in endcard.PRESETS:
        end = endcard.preset_transform(preset, 1.0)
        assert end["alpha"] == 1.0
        assert end["x_frac"] == 0.0 and end["y_frac"] == 0.0
    with pytest.raises(ValueError):
        endcard.preset_transform("tiktok", 0.5)
    with pytest.raises(ValueError):
        endcard.validate_duration(7)
    with pytest.raises(ValueError):
        endcard.validate_text("x" * 61)


def test_endcard_logo_validation_and_storage(tmp_path, monkeypatch):
    monkeypatch.setenv("SHORTS_MAKER_LOGO_STORAGE", str(tmp_path / "logo"))
    from PIL import Image
    logo = tmp_path / "mylogo.png"
    Image.new("RGBA", (120, 120), (255, 122, 0, 255)).save(logo)
    saved = endcard.save_logo(str(logo))
    assert Path(saved).is_file()
    assert endcard.current_logo() == saved
    bad = tmp_path / "logo.txt"
    bad.write_text("not an image", encoding="utf-8")
    with pytest.raises(ValueError):
        endcard.save_logo(str(bad))
    fake = tmp_path / "fake.png"
    fake.write_text("not an image", encoding="utf-8")
    with pytest.raises(ValueError):
        endcard.save_logo(str(fake))
    assert endcard.remove_logo() is True
    assert endcard.current_logo() is None


@needs_ffmpeg
def test_endcard_appended_duration_and_audio(tmp_path, monkeypatch):
    monkeypatch.setenv("SHORTS_MAKER_LOGO_STORAGE", str(tmp_path / "logo"))
    from PIL import Image
    logo = tmp_path / "logo.png"
    Image.new("RGBA", (160, 160), (255, 122, 0, 255)).save(logo)
    for preset in endcard.PRESETS:
        clip = _make_video(tmp_path, name="clip_%s.mp4" % preset,
                           seconds=4)
        assert endcard.append_end_card(
            str(clip), text="Follow for more", preset=preset,
            duration=2.0, logo_path=str(logo)) is True
        info = probe_video(clip)
        assert (info["width"], info["height"]) == (360, 640)
        assert 5.7 <= info["duration"] <= 6.4  # 4s clip + 2s card
        assert _has_audio(clip)


@needs_ffmpeg
def test_endcard_text_only_and_empty_rejected(tmp_path):
    clip = _make_video(tmp_path, seconds=3)
    endcard.append_end_card(str(clip), text="My Page", preset="zoom",
                            duration=1.5, logo_path=None)
    assert 4.2 <= probe_video(clip)["duration"] <= 4.9
    clip2 = _make_video(tmp_path, name="clip2.mp4", seconds=3)
    with pytest.raises(ValueError):
        endcard.append_end_card(str(clip2), text="", preset="pop",
                                duration=2.0, logo_path=None)
    # Reject honay par file waisi ki waisi (duration unchanged).
    assert 2.7 <= probe_video(clip2)["duration"] <= 3.4


def test_endcard_logo_endpoints(tmp_path, monkeypatch):
    monkeypatch.setenv("SHORTS_MAKER_LOGO_STORAGE", str(tmp_path / "logo"))
    from PIL import Image
    import io
    buffer = io.BytesIO()
    Image.new("RGBA", (80, 80), (0, 128, 255, 255)).save(
        buffer, format="PNG")
    response = client.post(
        "/api/endcard/logo",
        files={"file": ("logo.png", buffer.getvalue(), "image/png")})
    assert response.status_code == 200, response.text
    assert response.json()["logo_url"]
    assert client.get("/api/endcard/logo").json()["logo"]
    bad = client.post(
        "/api/endcard/logo",
        files={"file": ("logo.txt", b"hello", "text/plain")})
    assert bad.status_code == 400
    assert client.delete("/api/endcard/logo").json()["removed"] is True
    assert client.get("/api/endcard/logo").json()["logo"] is None
