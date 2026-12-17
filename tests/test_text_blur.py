"""Blur text / brand logo in Auto Editor (Haroon 2026-12-16)."""
import subprocess
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFont

from core import text_blur

ROOT = Path(__file__).resolve().parent.parent


def _frame(with_text=True):
    img = Image.new("RGB", (360, 640), (40, 70, 100))
    d = ImageDraw.Draw(img)
    for y in range(640):
        d.line([(0, y), (360, y)], fill=(40 + y // 10, 70, 100))
    if with_text:
        try:
            f = ImageFont.truetype(
                "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 28)
        except Exception:
            f = ImageFont.load_default()
        d.text((225, 18), "@brand", fill=(255, 255, 255), font=f,
               stroke_width=2, stroke_fill=(0, 0, 0))
        d.text((30, 535), "old caption text", fill=(255, 255, 0),
               font=f, stroke_width=2, stroke_fill=(0, 0, 0))
    return np.asarray(img.convert("L"))


def test_modes():
    assert text_blur.normalise_mode("auto") == "auto"
    assert text_blur.normalise_mode("corners") == "corners"
    assert text_blur.normalise_mode("") == "off"
    with pytest.raises(ValueError):
        text_blur.normalise_mode("everything")
    assert text_blur.fixed_bands("bottom") == [text_blur.BOTTOM_BAND]
    assert len(text_blur.corner_rects()) == 4


def test_detect_bands_top_and_bottom():
    bands = text_blur.detect_bands_from_frames([_frame()] * 3)
    assert any(y0 < 0.15 for y0, y1 in bands)
    assert any(y1 > 0.8 for y0, y1 in bands)
    # Middle of frame must stay clear (face area).
    assert all(y1 < 0.4 or y0 > 0.6 for y0, y1 in bands)


def test_detect_no_text_no_bands():
    assert text_blur.detect_bands_from_frames([_frame(False)] * 3) == []
    assert text_blur.detect_corner_rects([_frame(False)] * 3) == []


def test_detect_corner_logo():
    rects = text_blur.detect_corner_rects([_frame()] * 3)
    assert (0.66, 0.0, 1.0, 0.14) in rects  # @brand top-right


def test_blur_filter_graph():
    graph = text_blur.blur_filter([(0.74, 0.95)], 1080, 1920)
    assert "overlay=0:1420" in graph and "boxblur" in graph
    graph = text_blur.blur_filter_rects(text_blur.corner_rects(),
                                        1080, 1920)
    assert graph.count("overlay=") == 4
    assert text_blur.blur_filter([], 1080, 1920) == ""


def test_apply_blur_real_video(tmp_path):
    src = tmp_path / "clip.mp4"
    img = tmp_path / "frame.png"
    Image.fromarray(_frame()).convert("RGB").save(img)
    # Colour version with text for a realistic clip.
    colour = Image.new("RGB", (360, 640), (40, 70, 100))
    d = ImageDraw.Draw(colour)
    try:
        f = ImageFont.truetype(
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 28)
    except Exception:
        f = ImageFont.load_default()
    d.text((225, 18), "@brand", fill=(255, 255, 255), font=f,
           stroke_width=2, stroke_fill=(0, 0, 0))
    d.text((30, 535), "old caption text", fill=(255, 255, 0), font=f,
           stroke_width=2, stroke_fill=(0, 0, 0))
    colour.save(img)
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-loop", "1", "-i", str(img),
         "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
         "-t", "3", "-r", "24", "-c:v", "libx264",
         "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(src)],
        check=True)
    result = text_blur.apply_text_blur(str(src), "auto")
    assert result["bands"] and src.is_file()
    out = tmp_path / "after.png"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(src),
                    "-frames:v", "1", str(out)], check=True)
    after = np.asarray(Image.open(out).convert("L"))
    # Text rows lose their sharp edges after blur.
    before = _frame()
    assert (text_blur._row_edge_density(after).mean()
            < text_blur._row_edge_density(before).mean())


def test_auto_editor_ui_wiring():
    html = (ROOT / "web" / "auto-editor.html").read_text()
    js = (ROOT / "web" / "auto-editor.js").read_text()
    server = (ROOT / "server.py").read_text()
    assert 'id="edBlurText"' in html
    assert 'value="auto" selected' in html
    assert 'value="corners"' in html
    assert "blur_text" in js
    assert server.count('blur_text: str = "off"') == 2
    assert "apply_text_blur" in server


def test_main_page_blur_ui_wiring_default_off():
    html = (ROOT / "web" / "main.html").read_text()
    js = (ROOT / "web" / "app.js").read_text()
    assert 'id="blurText"' in html
    assert 'value="off" selected' in html
    assert 'value="auto"' in html
    assert 'value="corners"' in html
    # Preview + export dono payloads mein jata hai.
    assert js.count('blur_text: el("blurText")') == 2
