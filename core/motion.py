"""Motion page engine (Haroon 2026-12-16, @usmanailab reel).

Motion-graphics templates (numbered cards, kinetic headline) rendered
with PIL frames + FFmpeg concat, dark navy/pink/gold scheme (our own
branding, not the reel's). Reference style: upload a reference
image/clip, dominant palette is extracted and saved as a named,
reusable preset (colours, caption style, pacing). Free/local.
"""
from __future__ import annotations

import json
import re
import subprocess
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

try:
    from core import rtl_text as _rtl
except Exception:
    import rtl_text as _rtl

TEMPLATES = ("numbered_cards", "kinetic_headline")
W, H = 1080, 1920
DEFAULT_STYLE = {"id": "default", "name": "Shorts Maker Navy",
                 "bg": "#071E42", "accent": "#EC4899",
                 "accent2": "#F59E0B", "text": "#FFFFFF",
                 "caption_style": "pill", "sec_per_word": 0.42}
_FONT = Path(__file__).resolve().parent.parent / "assets" / "fonts" \
    / "DejaVuSans-Bold.ttf"
_cache = {}


def _font(size, text=""):
    size = int(max(14, size))
    if _rtl.contains_rtl(text):
        return _rtl.urdu_font(size)
    if size not in _cache:
        try:
            _cache[size] = ImageFont.truetype(str(_FONT), size)
        except Exception:  # noqa: BLE001
            _cache[size] = ImageFont.load_default()
    return _cache[size]


def _rgb(hexv, fallback=(255, 255, 255)):
    try:
        h = str(hexv).lstrip("#")
        return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
    except Exception:  # noqa: BLE001
        return fallback


def _hex(rgb):
    return "#%02X%02X%02X" % tuple(max(0, min(255, int(c))) for c in rgb)


def extract_palette(image_path, count=5):
    """Dominant colours of an image, most common first."""
    img = Image.open(image_path).convert("RGB")
    img.thumbnail((160, 160))
    q = img.quantize(colors=count, method=Image.MEDIANCUT)
    pal = q.getpalette() or []
    counts = sorted(q.getcolors() or [], reverse=True)
    out = []
    for _n, idx in counts:
        rgb = tuple(pal[idx * 3:idx * 3 + 3])
        if len(rgb) == 3:
            out.append(_hex(rgb))
    return out or [DEFAULT_STYLE["bg"]]


def style_from_palette(name, palette, caption_style="pill",
                       sec_per_word=0.42):
    """Darkest colour = background, brightest saturated = accent."""
    cols = [_rgb(c) for c in palette] or [_rgb(DEFAULT_STYLE["bg"])]
    bg = min(cols, key=lambda c: sum(c))
    rest = [c for c in cols if c != bg] or cols
    accent = max(rest, key=lambda c: max(c) - min(c) + sum(c) / 3)
    accent2 = max(rest, key=lambda c: sum(c)) if len(rest) > 1 else accent
    sid = re.sub(r"[^a-z0-9]+", "-", str(name).lower()).strip("-") \
        or "style"
    return {"id": sid, "name": str(name)[:60], "bg": _hex(bg),
            "accent": _hex(accent), "accent2": _hex(accent2),
            "text": "#FFFFFF",
            "caption_style": caption_style
            if caption_style in ("pill", "punchy") else "pill",
            "sec_per_word": max(0.2, min(0.9, float(sec_per_word)))}


def load_styles(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        styles = [s for s in data if isinstance(s, dict) and s.get("id")]
    except Exception:  # noqa: BLE001
        styles = []
    return [DEFAULT_STYLE] + [s for s in styles
                              if s["id"] != "default"]


def save_style(path, style):
    styles = [s for s in load_styles(path) if s["id"] != "default"
              and s["id"] != style["id"]]
    styles.append(style)
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(styles, ensure_ascii=False),
                          encoding="utf-8")
    return style


def split_scenes(script):
    lines = [ln.strip(" -•\t") for ln in str(script or "").splitlines()]
    lines = [ln for ln in lines if ln]
    if len(lines) == 1:
        lines = [s.strip() for s in re.split(r"(?<=[.!?])\s+", lines[0])
                 if s.strip()]
    return lines[:12]


def _wrap(draw, words, font, max_w):
    rows, cur = [], []
    for w in words:
        trial = " ".join(cur + [w])
        if cur and _rtl.text_width(font, trial) > max_w:
            rows.append(cur)
            cur = [w]
        else:
            cur.append(w)
    if cur:
        rows.append(cur)
    return rows


def render_frame(title, scenes, idx, shown, template, style):
    """One frame: scene idx, first `shown` words revealed."""
    bg, accent = _rgb(style["bg"], (7, 30, 66)), _rgb(style["accent"])
    accent2, text = _rgb(style["accent2"]), _rgb(style["text"])
    img = Image.new("RGB", (W, H), bg)
    d = ImageDraw.Draw(img)
    # subtle glow band + top eyebrow
    d.rectangle([0, 0, W, 14], fill=accent)
    if title:
        _rtl.draw_text(d, (70, 80), str(title)[:48].upper(),
                       _font(40, title), accent2, anchor="la")
    words = scenes[idx].split()
    shown = max(1, min(shown, len(words)))
    if template == "numbered_cards":
        y = 300
        for i, scene in enumerate(scenes):
            active = i == idx
            _sw = scene.split()[:shown] if active else scene.split()
            _rows = _wrap(d, _sw, _font(52 if active else 42, scene), W - 340)
            card_h = max(120, 40 + 66 * min(2, len(_rows)))
            fill = (255, 255, 255) if active else (22, 48, 92)
            d.rounded_rectangle([70, y, W - 70, y + card_h], 36,
                                fill=fill)
            d.ellipse([105, y + 28, 185, y + 108], fill=accent)
            num = "%02d" % (i + 1)
            tw = d.textlength(num, font=_font(44))
            d.text((145 - tw / 2, y + 42), num, font=_font(44),
                   fill=(255, 255, 255))
            rows = _rows
            ty = y + 34
            for row in rows[:2]:
                _rtl.draw_text(
                    d, (220, ty), " ".join(row),
                    _font(52 if active else 42, scene),
                    (11, 42, 91) if active else text, anchor="la")
                ty += 66
            y += card_h + 34
            if y > H - 420:
                break
    else:  # kinetic_headline: big words, last shown in accent pill
        rows = _wrap(d, words[:shown], _font(96, scenes[idx]), W - 160)
        y = 620
        for r, row in enumerate(rows[:5]):
            x = 80
            for w in row:
                is_last = (r == len(rows[:5]) - 1 and w == row[-1]
                           and shown < len(words) + 1)
                ww = _rtl.text_width(_font(96, w), w)
                if is_last and shown <= len(words):
                    d.rounded_rectangle([x - 18, y - 8, x + ww + 18,
                                         y + 118], 28, fill=accent)
                    _rtl.draw_text(d, (x, y), w, _font(96, w),
                                   (255, 255, 255), anchor="la")
                else:
                    _rtl.draw_text(d, (x, y), w, _font(96, w), text,
                                   anchor="la")
                x += ww + 34
            y += 140
        d.text((70, 300), "%02d / %02d" % (idx + 1, len(scenes)),
               font=_font(48), fill=accent2)
    # pill karaoke caption near lower third (safe area)
    cap = " ".join(words[max(0, shown - 4):shown])
    if cap:
        f = _font(46, cap)
        cw = min(W - 140, _rtl.text_width(f, cap) + 70)
        x0 = (W - cw) / 2
        d.rounded_rectangle([x0, H - 360, x0 + cw, H - 258], 50,
                            fill=(0, 0, 0))
        _rtl.draw_text(d, (W / 2, H - 308), cap, f, text,
                       anchor="mm")
    return img


def export_motion(title, script, template, style, out_path,
                  audio_path=None, progress=None, ffmpeg="ffmpeg"):
    scenes = split_scenes(script)
    if not scenes:
        raise ValueError("Script likho pehle, har line ek scene.")
    if template not in TEMPLATES:
        template = "numbered_cards"
    style = {**DEFAULT_STYLE, **(style or {})}
    spw = float(style.get("sec_per_word", 0.42))
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        entries, n = [], 0
        total = sum(len(s.split()) for s in scenes) or 1
        for idx, scene in enumerate(scenes):
            words = scene.split()
            for shown in range(1, len(words) + 1):
                frame = td / ("f%04d.png" % n)
                render_frame(title, scenes, idx, shown, template,
                             style).save(frame)
                entries.append((frame, spw))
                n += 1
                if progress:
                    progress(0.1 + 0.6 * n / total,
                             "Motion scenes ban rahe hain...")
            # hold full scene a beat
            entries.append((entries[-1][0], 0.55))
        concat = td / "list.txt"
        lines = []
        for frame, dur in entries:
            lines.append("file '%s'" % frame)
            lines.append("duration %.3f" % dur)
        lines.append("file '%s'" % entries[-1][0])
        concat.write_text("\n".join(lines), encoding="utf-8")
        if progress:
            progress(0.8, "Video export ho rahi hai...")
        cmd = [ffmpeg, "-y", "-f", "concat", "-safe", "0",
               "-i", str(concat)]
        if audio_path and Path(audio_path).is_file():
            cmd += ["-i", str(audio_path), "-shortest"]
        else:
            cmd += ["-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo",
                    "-shortest"]
        cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", "30",
                "-c:a", "aac", str(out_path)]
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=600)
        if proc.returncode != 0 or not out_path.is_file():
            raise RuntimeError("Motion video export failed. "
                               + (proc.stderr or "")[-300:])
    if progress:
        progress(1.0, "Done.")
    return str(out_path)
