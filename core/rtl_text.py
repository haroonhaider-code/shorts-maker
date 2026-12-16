"""Urdu/Arabic PIL text that works with AND without libraqm.

Haroon laptop 2026-12-16: Windows Pillow build has no libraqm, so
draw.text(direction="rtl", language="ur") raised KeyError and the
Islamic video failed. With libraqm Pillow shapes RTL itself. Without
it we shape with arabic-reshaper + python-bidi (pure python, bundled)
into visual order and draw with NO direction args, using the bundled
Noto Naskh Arabic font (Nastaliq has no presentation-form glyphs, so
reshaped text in Nastaliq renders as tofu boxes - verified).
"""
import re

_RTL_RE = re.compile(r"[؀-ۿݐ-ݿࢠ-ࣿﭐ-﷿ﹰ-﻿]")
_raqm_cache = None


def has_raqm():
    global _raqm_cache
    if _raqm_cache is None:
        try:
            from PIL import features
            _raqm_cache = bool(features.check("raqm"))
        except Exception:
            _raqm_cache = False
    return _raqm_cache


def contains_rtl(text):
    return bool(_RTL_RE.search(str(text or "")))


def shape_rtl(text):
    """Text ready to draw: unchanged with libraqm, visual-order
    presentation forms without it. Non-RTL text unchanged."""
    text = str(text or "")
    if has_raqm() or not contains_rtl(text):
        return text
    try:
        import arabic_reshaper
        from bidi.algorithm import get_display
        return get_display(arabic_reshaper.reshape(text))
    except Exception:
        # Last resort: reverse RTL runs so word order is right even
        # if letters stay unjoined. Never raise.
        return " ".join(reversed(text.split()))


def draw_text(draw, xy, text, font, fill, anchor="mm",
              stroke_width=0, stroke_fill=None):
    """draw.text that never passes direction/language without raqm."""
    kwargs = dict(font=font, fill=fill, anchor=anchor)
    if stroke_width:
        kwargs["stroke_width"] = stroke_width
        kwargs["stroke_fill"] = stroke_fill
    if has_raqm() and contains_rtl(text):
        kwargs["direction"] = "rtl"
        kwargs["language"] = "ur"
        draw.text(xy, str(text), **kwargs)
    else:
        draw.text(xy, shape_rtl(text), **kwargs)


def text_width(font, text):
    return float(font.getlength(shape_rtl(text)
                                 if not has_raqm() else str(text)))


def urdu_font(size):
    """Bundled Urdu PIL font: Nastaliq with raqm, Naskh without."""
    from pathlib import Path
    from PIL import ImageFont
    folder = Path(__file__).resolve().parent.parent / "assets" / "fonts"
    names = (("NotoNastaliqUrdu-Bold.ttf", "NotoNastaliqUrdu.ttf")
             if has_raqm() else
             ("NotoNaskhArabic.ttf", "NotoNastaliqUrdu.ttf"))
    for name in names:
        if (folder / name).is_file():
            if has_raqm():
                return ImageFont.truetype(str(folder / name),
                                          int(size))
            # BASIC layout: shaped visual-order text must not be
            # re-shaped/reversed by a raqm-capable Pillow either.
            return ImageFont.truetype(
                str(folder / name), int(size),
                layout_engine=ImageFont.Layout.BASIC)
    return ImageFont.load_default()
