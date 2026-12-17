"""Urdu caption PIL image overlay: platform-proof rendering."""
from core import captions as c

SCRIPT = ("ایک ہی عمل کسی کو جنت اور کسی کو جہنم تک لے جا "
          "سکتا ہے، فرق صرف نیت کا ہوتا ہے۔ "
          "زبان اور نظر کی بھی حفاظت کرو۔")

def _words():
    return [{"text": t, "start": i * 0.45, "end": i * 0.45 + 0.4}
            for i, t in enumerate(SCRIPT.split())]

def test_phrases_one_line_short():
    phrases = c._urdu_phrases(_words())
    assert phrases and all(1 <= len(p) <= 7 for p in phrases)
    assert sum(len(p) for p in phrases) == len(_words())

def test_small_font_and_natural_gap():
    assert c.URDU_IMG_FONT_SIZE <= 72
    assert c.URDU_IMG_GAP_RATIO <= 0.3
    font = c._urdu_pil_font(c.URDU_IMG_FONT_SIZE)
    phrase = c._urdu_phrases(_words())[0]
    width = sum(font.getlength(w["text"]) for w in phrase)
    assert width < 880  # never edge to edge

def test_render_png_and_steps():
    steps = c.urdu_caption_steps(_words(), "صحیح بخاری، حدیث نمبر 1")
    assert len(steps) == len(_words())
    start, end, img = steps[0]
    assert end > start and img.size == (1080, 1920)
    # ink present in caption band
    band = img.crop((0, 600, 1080, 1100))
    assert band.getbbox() is not None

def test_topic_video_routes_urdu_to_image_burn():
    import pathlib
    src = pathlib.Path("core/topic_video.py").read_text()
    assert "burn_urdu_captions_image" in src

def test_version_stamp_visible():
    import pathlib
    html = pathlib.Path("web/islamic.html").read_text()
    assert "v2026.12.17d" in html
