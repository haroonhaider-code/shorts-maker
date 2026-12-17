"""Doodle page engine (Haroon 2026-12-14, 8 reference reels).

Key insight from the reels: the character does NOT animate
frame-by-frame. A static doodle/cartoon card hard-cuts per
phrase, and the real motion is kinetic typography - words appear
one by one synced to the song/dialogue. That is exactly what
Whisper word timestamps give us, so this module reuses the
existing transcription and only adds line splitting, original
programmatically-drawn characters (never copies of Bubu Dudu /
Milo & Nia / any creator's character), template frame rendering
with PIL, and an FFmpeg concat export with the original audio.
"""

from __future__ import annotations

import math
import os
import re
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

try:
    from core import rtl_text as _rtl
except Exception:
    import rtl_text as _rtl

TEMPLATES = ("doodle_paper", "blob_shayari", "kinetic_type",
             "couple_cartoon", "typography_collage")
POSES = ("happy", "love", "angry", "sad", "cool", "flower",
         "point", "sleep")
SIZES = {"9:16": (1080, 1920), "1:1": (1080, 1080),
         "16:9": (1920, 1080)}
DEFAULT_SIZE = {"doodle_paper": "9:16", "blob_shayari": "1:1",
                "kinetic_type": "9:16", "couple_cartoon": "9:16",
                "typography_collage": "16:9"}

_FONT_CANDIDATES = (
    Path(__file__).resolve().parent.parent / "assets" / "fonts"
    / "DejaVuSans-Bold.ttf",
    Path(r"C:\Windows\Fonts\arialbd.ttf"),
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
)
_font_cache = {}


def _font(size, text=""):
    size = int(max(12, size))
    if _rtl.contains_rtl(text):
        return _rtl.urdu_font(size)
    if size not in _font_cache:
        loaded = None
        for path in _FONT_CANDIDATES:
            try:
                if path.is_file():
                    loaded = ImageFont.truetype(str(path), size)
                    break
            except Exception:  # noqa: BLE001
                continue
        _font_cache[size] = loaded or ImageFont.load_default()
    return _font_cache[size]


# ---------------------------------------------------------------- lines
_SENTIMENT = (
    ("angry", "gussa naraz kyun chup pagal bewakoof jhoot dhoka "
              "angry hate shut"),
    ("sad", "rona roya aansu dukh dard juda judai akela tanha "
            "miss yaad sad cry tears"),
    ("love", "pyaar pyar mohabbat dil ishq jaan sanam love "
             "heart tumhara meri"),
    ("flower", "phool gulab bahar khushboo flower rose"),
    ("cool", "style swag hero attitude cool king boss"),
    ("sleep", "neend soya khawab raat sleep dream"),
    ("point", "dekho suno batao kya hai point look listen"),
)


def auto_pose(text, index=0):
    """Pick a pose from line sentiment; rotate happy/point else."""
    low = " " + re.sub(r"[^a-z ]", " ", (text or "").lower()) + " "
    for pose, words in _SENTIMENT:
        if any(" %s " % w in low for w in words.split()):
            return pose
    return ("happy", "point", "happy", "cool")[index % 4]


def split_lines(words, max_words=7, max_seconds=4.0, gap=0.7):
    """Whisper words -> phrase lines with per-word timing + pose."""
    lines, current = [], []
    for word in words or []:
        text = str(word.get("word", "")).strip()
        if not text:
            continue
        item = {"word": text, "start": float(word.get("start", 0)),
                "end": float(word.get("end", 0))}
        if current and (item["start"] - current[-1]["end"] > gap
                        or len(current) >= max_words
                        or item["end"] - current[0]["start"]
                        > max_seconds):
            lines.append(current)
            current = []
        current.append(item)
        if text.endswith((".", "!", "?", "۔")) and len(current) >= 3:
            lines.append(current)
            current = []
    if current:
        lines.append(current)
    out = []
    for i, line in enumerate(lines):
        text = " ".join(w["word"] for w in line)
        out.append({"text": text, "words": line,
                    "start": line[0]["start"], "end": line[-1]["end"],
                    "pose": auto_pose(text, i)})
    return out


def retime_line(line):
    """Edited text keeps original timing spread over new words."""
    words = [w for w in str(line.get("text", "")).split() if w]
    old = line.get("words") or []
    if not words:
        return dict(line, words=[])
    if [w["word"] for w in old] == words:
        return line
    start = float(line.get("start", old[0]["start"] if old else 0))
    end = float(line.get("end", old[-1]["end"] if old else start + 2))
    step = max(0.15, (end - start) / len(words))
    new = [{"word": w, "start": start + i * step,
            "end": start + (i + 1) * step}
           for i, w in enumerate(words)]
    return dict(line, words=new, start=start, end=end)


# ------------------------------------------------------------ characters
INK = (35, 32, 40)


def _face(d, cx, cy, r, pose, ink=INK):
    eye_y, dx = cy - r * 0.12, r * 0.38
    if pose == "angry":
        for s in (-1, 1):
            d.line([cx + s * dx - r * .22, eye_y - r * .28,
                    cx + s * dx + r * .22, eye_y - r * .05],
                   fill=ink, width=max(4, int(r * .09)))
            d.ellipse([cx + s * dx - r * .09, eye_y,
                       cx + s * dx + r * .09, eye_y + r * .18],
                      fill=ink)
        d.arc([cx - r * .3, cy + r * .28, cx + r * .3,
               cy + r * .75], 200, 340, fill=ink,
              width=max(4, int(r * .09)))
    elif pose == "sad":
        for s in (-1, 1):
            d.ellipse([cx + s * dx - r * .1, eye_y,
                       cx + s * dx + r * .1, eye_y + r * .2],
                      fill=ink)
            d.line([cx + s * dx, eye_y + r * .3,
                    cx + s * dx, eye_y + r * .62],
                   fill=(90, 160, 230), width=max(4, int(r * .08)))
        d.arc([cx - r * .28, cy + r * .3, cx + r * .28,
               cy + r * .72], 200, 340, fill=ink,
              width=max(4, int(r * .09)))
    elif pose == "sleep":
        for s in (-1, 1):
            d.arc([cx + s * dx - r * .2, eye_y - r * .1,
                   cx + s * dx + r * .2, eye_y + r * .2],
                  10, 170, fill=ink, width=max(4, int(r * .09)))
        d.ellipse([cx - r * .12, cy + r * .3, cx + r * .12,
                   cy + r * .55], outline=ink,
                  width=max(4, int(r * .08)))
        d.text((cx + r * .75, cy - r * .95), "z",
               font=_font(r * .8), fill=ink)
        d.text((cx + r * 1.15, cy - r * 1.35), "z",
               font=_font(r * 1.1), fill=ink)
    elif pose == "love":
        for s in (-1, 1):
            _heart(d, cx + s * dx, eye_y + r * .08, r * .24,
                   (236, 72, 153))
        d.arc([cx - r * .32, cy + r * .05, cx + r * .32,
               cy + r * .62], 15, 165, fill=ink,
              width=max(4, int(r * .09)))
    else:  # happy / cool / flower / point
        for s in (-1, 1):
            d.ellipse([cx + s * dx - r * .1, eye_y - r * .05,
                       cx + s * dx + r * .1, eye_y + r * .17],
                      fill=ink)
        d.arc([cx - r * .34, cy + r * .02, cx + r * .34,
               cy + r * .66], 15, 165, fill=ink,
              width=max(4, int(r * .09)))
    # cheeks
    for s in (-1, 1):
        d.ellipse([cx + s * r * .62 - r * .16, cy + r * .22,
                   cx + s * r * .62 + r * .16, cy + r * .42],
                  fill=(255, 183, 197))
    if pose == "cool":
        d.rounded_rectangle([cx - r * .78, eye_y - r * .22,
                             cx + r * .78, eye_y + r * .3],
                            radius=r * .18, fill=(25, 25, 35))
        d.line([cx - r * .78, eye_y - r * .1, cx - r * 1.05,
                eye_y - r * .3], fill=(25, 25, 35),
               width=max(4, int(r * .09)))
        d.line([cx + r * .78, eye_y - r * .1, cx + r * 1.05,
                eye_y - r * .3], fill=(25, 25, 35),
               width=max(4, int(r * .09)))


def _heart(d, cx, cy, r, colour):
    d.ellipse([cx - r, cy - r * .75, cx, cy + r * .25], fill=colour)
    d.ellipse([cx, cy - r * .75, cx + r, cy + r * .25], fill=colour)
    d.polygon([(cx - r * .92, cy), (cx + r * .92, cy),
               (cx, cy + r * 1.25)], fill=colour)


def _flower(d, cx, cy, r):
    for i in range(6):
        a = i * math.pi / 3
        x, y = cx + math.cos(a) * r, cy + math.sin(a) * r
        d.ellipse([x - r * .62, y - r * .62, x + r * .62,
                   y + r * .62], fill=(255, 150, 190),
                  outline=INK, width=3)
    d.ellipse([cx - r * .5, cy - r * .5, cx + r * .5, cy + r * .5],
              fill=(255, 205, 60), outline=INK, width=3)


def draw_character(d, kind, pose, cx, cy, r):
    """Original cute characters, drawn clean with PIL shapes."""
    lw = max(5, int(r * 0.07))
    if kind == "blob":
        d.ellipse([cx - r, cy - r * 1.05, cx + r, cy + r * 1.05],
                  fill=(255, 255, 255), outline=INK, width=lw)
        _arms(d, cx, cy, r, pose, (255, 255, 255))
        _face(d, cx, cy - r * .1, r * .8, pose)
    elif kind == "bear":
        for s in (-1, 1):
            d.ellipse([cx + s * r * .72 - r * .34, cy - r * 1.15,
                       cx + s * r * .72 + r * .34, cy - r * .47],
                      fill=(196, 144, 96), outline=INK, width=lw)
            d.ellipse([cx + s * r * .72 - r * .16, cy - r * .97,
                       cx + s * r * .72 + r * .16, cy - r * .65],
                      fill=(240, 205, 170))
        d.ellipse([cx - r, cy - r, cx + r, cy + r],
                  fill=(196, 144, 96), outline=INK, width=lw)
        d.ellipse([cx - r * .42, cy + r * .12, cx + r * .42,
                   cy + r * .72], fill=(245, 222, 190))
        _arms(d, cx, cy, r, pose, (196, 144, 96))
        _face(d, cx, cy - r * .18, r * .78, pose)
    elif kind == "cat":
        for s in (-1, 1):
            d.polygon([(cx + s * r * .85, cy - r * .45),
                       (cx + s * r * .95, cy - r * 1.25),
                       (cx + s * r * .25, cy - r * .85)],
                      fill=(255, 255, 255), outline=INK)
        d.ellipse([cx - r, cy - r * .9, cx + r, cy + r * .9],
                  fill=(255, 255, 255), outline=INK, width=lw)
        for s in (-1, 1):
            for i in range(3):
                y = cy + r * (.05 + i * .16)
                d.line([cx + s * r * .55, y, cx + s * r * 1.25,
                        y - r * .08], fill=INK, width=3)
        _arms(d, cx, cy, r, pose, (255, 255, 255))
        _face(d, cx, cy - r * .08, r * .78, pose)
    elif kind == "ghost":
        d.pieslice([cx - r, cy - r * 1.15, cx + r, cy + r * .85],
                   180, 360, fill=(255, 255, 255), outline=INK,
                   width=lw)
        d.rectangle([cx - r, cy - r * .15, cx + r, cy + r * .8],
                    fill=(255, 255, 255))
        for i in range(4):
            x = cx - r + i * r * .5
            d.polygon([(x, cy + r * .8), (x + r * .5, cy + r * .8),
                       (x + r * .25, cy + r * 1.12)],
                      fill=(255, 255, 255), outline=INK)
        d.line([cx - r, cy - r * .15, cx - r, cy + r * .8],
               fill=INK, width=lw)
        d.line([cx + r, cy - r * .15, cx + r, cy + r * .8],
               fill=INK, width=lw)
        _arms(d, cx, cy, r, pose, (255, 255, 255))
        _face(d, cx, cy - r * .25, r * .78, pose)
    elif kind == "bunny":
        for s in (-1, 1):
            d.ellipse([cx + s * r * .45 - r * .24, cy - r * 2.0,
                       cx + s * r * .45 + r * .24, cy - r * .7],
                      fill=(255, 255, 255), outline=INK, width=lw)
            d.ellipse([cx + s * r * .45 - r * .11, cy - r * 1.8,
                       cx + s * r * .45 + r * .11, cy - r * .9],
                      fill=(255, 183, 197))
        d.ellipse([cx - r, cy - r * .9, cx + r, cy + r * .9],
                  fill=(255, 255, 255), outline=INK, width=lw)
        _arms(d, cx, cy, r, pose, (255, 255, 255))
        _face(d, cx, cy - r * .05, r * .78, pose)
    else:  # bean
        d.rounded_rectangle([cx - r * .82, cy - r * 1.15,
                             cx + r * .82, cy + r * 1.15],
                            radius=r * .82, fill=(255, 255, 255),
                            outline=INK, width=lw)
        _arms(d, cx, cy, r, pose, (255, 255, 255))
        _face(d, cx, cy - r * .3, r * .72, pose)
    if pose == "flower":
        _flower(d, cx + r * 1.15, cy + r * .55, r * .34)
    if pose == "love":
        _heart(d, cx + r * 1.05, cy - r * 1.05, r * .3,
               (236, 72, 153))


def _arms(d, cx, cy, r, pose, fill):
    lw = max(5, int(r * 0.07))
    if pose == "point":
        d.line([cx + r * .85, cy + r * .35, cx + r * 1.55,
                cy - r * .15], fill=INK, width=lw * 2)
        d.ellipse([cx + r * 1.42, cy - r * .32, cx + r * 1.72,
                   cy - r * .02], fill=fill, outline=INK, width=lw)
        d.line([cx - r * .85, cy + r * .35, cx - r * 1.25,
                cy + r * .8], fill=INK, width=lw * 2)
    elif pose == "angry":
        for s in (-1, 1):
            d.line([cx + s * r * .85, cy + r * .3,
                    cx + s * r * .25, cy + r * .72],
                   fill=INK, width=lw * 2)
    else:
        for s in (-1, 1):
            d.line([cx + s * r * .88, cy + r * .3,
                    cx + s * r * 1.3, cy + r * .78],
                   fill=INK, width=lw * 2)
            d.ellipse([cx + s * r * 1.3 - r * .16, cy + r * .62,
                       cx + s * r * 1.3 + r * .16, cy + r * .94],
                      fill=fill, outline=INK, width=lw)


def _chibi(d, cx, cy, r, girl, pose):
    skin, hair = (255, 222, 196), ((90, 55, 35) if girl
                                    else (40, 35, 45))
    body = (236, 72, 153) if girl else (59, 130, 246)
    d.rounded_rectangle([cx - r * .62, cy + r * .55, cx + r * .62,
                         cy + r * 1.75], radius=r * .4, fill=body,
                        outline=INK, width=max(4, int(r * .06)))
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=skin,
              outline=INK, width=max(4, int(r * .06)))
    d.pieslice([cx - r * 1.02, cy - r * 1.25, cx + r * 1.02,
                cy + r * .25], 180, 360, fill=hair)
    if girl:
        for s in (-1, 1):
            d.ellipse([cx + s * r * .95 - r * .3, cy - r * .75,
                       cx + s * r * .95 + r * .3, cy + r * .75],
                      fill=hair)
        _flower(d, cx + r * .72, cy - r * .78, r * .2)
    _face(d, cx, cy + r * .12, r * .72, pose)


# ---------------------------------------------------------------- text
def _wrap(draw, words, font, max_w):
    rows, row = [], []
    for word in words:
        trial = row + [word]
        if row and _rtl.text_width(font, " ".join(trial)) > max_w:
            rows.append(row)
            row = [word]
        else:
            row = trial
    if row:
        rows.append(row)
    return rows


def _fit_font(draw, words, max_w, start, min_size=34):
    size = start
    while size > min_size:
        font = _font(size)
        if all(_rtl.text_width(font, w) <= max_w
               for w in words):
            return font, size
        size -= 8
    return _font(min_size), min_size


def _draw_words(draw, visible, cx, y, max_w, base, colours,
                key_index=None, key_scale=2.2, shadow=None,
                align_center=True):
    """Kinetic words: visible words only, key word much bigger."""
    if not visible:
        return y
    font, size = _fit_font(draw, visible, max_w, base)
    if _rtl.contains_rtl(" ".join(visible)):
        font = _rtl.urdu_font(size)
    rows = _wrap(draw, visible, font, max_w)
    if _rtl.contains_rtl(" ".join(visible)):
        rows = [list(reversed(r)) for r in rows]
    idx = 0
    for row in rows:
        widths = []
        for word in row:
            scale = key_scale if idx == key_index else 1.0
            widths.append(_rtl.text_width(
                _font(size * scale, word), word))
            idx += 1
        total = sum(widths) + size * .35 * (len(row) - 1)
        x = cx - total / 2 if align_center else cx
        row_h = size * (key_scale if key_index is not None
                        and any(i == key_index for i in range(
                            idx - len(row), idx)) else 1.25)
        for j, word in enumerate(row):
            gi = idx - len(row) + j
            scale = key_scale if gi == key_index else 1.0
            f = _font(size * scale, word)
            colour = colours[gi % len(colours)]
            wy = y + (row_h - size * scale) * .8
            if shadow:
                _rtl.draw_text(draw, (x + 5, wy + 5), word, f,
                               shadow, anchor="la")
            _rtl.draw_text(draw, (x, wy), word, f, colour,
                           anchor="la")
            x += widths[j] + size * .35
        y += row_h + size * .28
    return y


def _key_index(words):
    if not words:
        return None
    return max(range(len(words)),
               key=lambda i: len(re.sub(r"\W", "", words[i])))


# ------------------------------------------------------------- templates
def render_frame(template, line, visible_count, size_name=None,
                 line_index=0):
    """One static card: line words up to visible_count shown."""
    if template not in TEMPLATES:
        template = "doodle_paper"
    size_name = size_name if size_name in SIZES else \
        DEFAULT_SIZE[template]
    w, h = SIZES[size_name]
    words = [x["word"] for x in line.get("words", [])] or \
        str(line.get("text", "")).split()
    visible = words[:max(0, visible_count)]
    pose = line.get("pose") if line.get("pose") in POSES else "happy"
    img = Image.new("RGB", (w, h), (255, 255, 255))
    d = ImageDraw.Draw(img)
    kinds = ("bean", "bunny", "cat", "ghost", "bear", "blob")
    kind = kinds[line_index % len(kinds)]

    if template == "doodle_paper":
        d.rectangle([0, 0, w, h], fill=(18, 18, 22))
        strip_h = int(h * .52)
        top = (h - strip_h) // 2
        d.rectangle([0, top, w, top + strip_h], fill=(196, 164, 124))
        d.rectangle([0, top, w, top + 14], fill=(170, 138, 100))
        draw_character(d, kind, pose, w // 2, top + strip_h * .34,
                       int(w * .17))
        _draw_words(d, visible, w // 2, top + strip_h * .58,
                    w * .88, int(w * .075), [(35, 30, 25)],
                    key_index=_key_index(words), key_scale=2.0)
        if visible_count >= len(words) and words:
            _heart(d, w * .86, top + strip_h * .9, w * .035,
                   (236, 72, 153))
    elif template == "blob_shayari":
        d.rectangle([0, 0, w, h], fill=(24, 24, 34))
        _draw_words(d, visible, w // 2, h * .06, w * .9,
                    int(w * .085), [(255, 255, 255), (250, 204, 21)],
                    shadow=(0, 0, 0))
        draw_character(d, "blob", pose, w // 2, h * .76,
                       int(w * .17))
    elif template == "kinetic_type":
        d.rectangle([0, 0, w, h], fill=(253, 246, 227))
        palette = [(30, 30, 35), (236, 72, 153), (30, 30, 35),
                   (34, 160, 90), (30, 30, 35), (59, 130, 246),
                   (245, 130, 30)]
        colours = [palette[i % len(palette)]
                   for i in range(len(visible))]
        key = _key_index(words)
        if key is not None and key < len(colours):
            colours[key] = (236, 72, 153)
        _draw_words(d, visible, w // 2, h * .16, w * .9,
                    int(w * .11), colours, key_index=key,
                    key_scale=1.9)
        draw_character(d, kind, pose, w * .2, h * .86,
                       int(w * .13))
        if visible_count >= len(words) and words:
            _heart(d, w * .82, h * .84, w * .04, (236, 72, 153))
    elif template == "couple_cartoon":
        d.rectangle([0, 0, w, h], fill=(252, 231, 243))
        d.ellipse([-w * .3, h * .72, w * 1.3, h * 1.25],
                  fill=(251, 207, 232))
        _draw_words(d, visible, w // 2, h * .1, w * .9,
                    int(w * .09), [(60, 35, 60)],
                    key_index=_key_index(words), key_scale=1.5)
        girl_pose = pose
        boy_pose = {"angry": "sad", "sad": "point",
                    "love": "love"}.get(pose, "happy")
        _chibi(d, w * .32, h * .55, int(w * .17), False, boy_pose)
        _chibi(d, w * .68, h * .55, int(w * .17), True, girl_pose)
        if pose == "love":
            _heart(d, w // 2, h * .42, w * .05, (236, 72, 153))
    else:  # typography_collage
        d.rectangle([0, 0, w, h], fill=(255, 255, 255))
        draw_character(d, kind, pose, w * .22, h * .52,
                       int(min(w, h) * .2))
        palette = [(30, 30, 35), (236, 72, 153), (59, 130, 246),
                   (245, 130, 30), (34, 160, 90)]
        colours = [palette[i % len(palette)]
                   for i in range(len(visible))]
        key = _key_index(words)
        if key is not None and key < len(colours):
            colours[key] = (236, 72, 153)
        _draw_words(d, visible, w * .66, h * .22, w * .58,
                    int(min(w, h) * .1), colours, key_index=key,
                    key_scale=1.8)
    return img


# ---------------------------------------------------------------- export
def frame_plan(lines, duration):
    """[(line_index, visible_count, start, end)] word-by-word."""
    plan = []
    lines = [retime_line(line) for line in lines]
    for i, line in enumerate(lines):
        words = line.get("words") or []
        if not words:
            continue
        start = max(0.0, float(words[0]["start"]))
        if plan and start > plan[-1][3]:
            plan.append((i, 0, plan[-1][3], start))
        elif not plan and start > 0:
            plan.append((i, 0, 0.0, start))
        for j, word in enumerate(words):
            w_start = max(start, float(word["start"]))
            w_end = (float(words[j + 1]["start"])
                     if j + 1 < len(words) else
                     float(line.get("end", word["end"])))
            if j == len(words) - 1 and i + 1 < len(lines):
                nxt = lines[i + 1].get("words") or []
                if nxt:
                    w_end = max(w_end, min(float(nxt[0]["start"]),
                                           w_end + 0.8))
            plan.append((i, j + 1, w_start, max(w_end, w_start + .12)))
    if plan and duration and plan[-1][3] < duration:
        last = plan[-1]
        plan[-1] = (last[0], last[1], last[2], float(duration))
    return plan


def export_doodle(audio_path, lines, template, size_name, out_path,
                  duration=0, progress=None, cancelled=None,
                  ffmpeg="ffmpeg"):
    """Render word frames, concat with original audio via FFmpeg."""
    lines = [retime_line(line) for line in lines]
    plan = frame_plan(lines, duration)
    if not plan:
        raise ValueError("No lyric lines to export.")
    out_path = Path(out_path)
    work = out_path.parent / (out_path.stem + "_frames")
    work.mkdir(parents=True, exist_ok=True)
    entries = []
    try:
        for n, (li, visible, start, end) in enumerate(plan):
            if cancelled and cancelled():
                raise InterruptedError("Cancelled.")
            frame = render_frame(template, lines[li], visible,
                                 size_name, li)
            path = work / ("f%05d.png" % n)
            frame.save(path)
            entries.append((path, max(0.08, end - start)))
            if progress:
                progress(0.1 + 0.6 * (n + 1) / len(plan),
                         "Drawing doodle frames %d/%d"
                         % (n + 1, len(plan)))
        concat = work / "frames.txt"
        with open(concat, "w", encoding="utf-8") as fh:
            for path, dur in entries:
                fh.write("file '%s'\nduration %.3f\n"
                         % (str(path).replace("'", "'\\''"), dur))
            fh.write("file '%s'\n" % str(entries[-1][0]))
        if progress:
            progress(0.75, "Joining video with your song...")
        cmd = [ffmpeg, "-y", "-f", "concat", "-safe", "0",
               "-i", str(concat), "-i", str(audio_path),
               "-map", "0:v", "-map", "1:a", "-c:v", "libx264",
               "-pix_fmt", "yuv420p", "-r", "30", "-c:a", "aac",
               "-b:a", "160k", "-shortest", str(out_path)]
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if proc.returncode != 0 or not out_path.is_file():
            raise RuntimeError("Video export failed: "
                               + (proc.stderr or "")[-300:])
    finally:
        for path in work.glob("*"):
            try:
                path.unlink()
            except OSError:
                pass
        try:
            work.rmdir()
        except OSError:
            pass
    if progress:
        progress(1.0, "Done.")
    return str(out_path)
