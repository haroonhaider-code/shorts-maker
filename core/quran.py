"""Quran Translation style for the Islamic page (Haroon 2026-12-15,
from @pakgmail.com0 TikTok videos: "aisi chahiye").

Separate style from Islamic Hadees, no mixture. Look: Bismillah or
golden Surah-name header on top, one large Urdu Nastaliq line in
the centre (yellow or white), words revealed one by one
right-to-left synced to the voice OR the full line fading in/out,
deep peaceful nature background changing per sentence with a slow
zoom and a light dark overlay. True 1080x1920 export (landscape
1920x1080 optional), text never cut.

Reuses: core/captions.py Urdu RTL absolute-position fix + Nastaliq
font sizing, core/doodle.py line splitting/retiming, core/
topic_video.py stock + image validation. Nothing duplicated.
"""

import math
import shutil
import subprocess
import tempfile
from pathlib import Path

from core import captions as captions_module
from core import doodle as doodle_module
from core import rtl_text as _rtl
from core import topic_video as topic_module

BISMILLAH = "بِسْمِ اللَّهِ الرَّحْمَٰنِ الرَّحِيمِ"
SIZES = {"vertical": (1080, 1920), "landscape": (1920, 1080)}
HEADER_MODES = ("bismillah", "surah", "none")
REVEAL_MODES = ("word", "fade")
# Yellow = elegant gold #FFD700, same as hadees highlight
COLOURS = {"yellow": "&H0000D7FF", "white": "&H00FFFFFF"}
GOLD = "&H0000C8FF"  # #FFC800 in ASS &HBBGGRR

# Peaceful gradient palettes (top, bottom, glow) when no stock key
# and no own image: deep nature tones, never claimed as stock.
_GRADIENTS = [
    ((26, 84, 96), (10, 40, 52), (255, 190, 90)),    # lake dusk
    ((34, 96, 70), (14, 48, 36), (190, 230, 180)),   # forest
    ((104, 62, 104), (38, 26, 62), (255, 150, 90)),   # sunset
    ((30, 70, 118), (12, 30, 58), (170, 205, 255)),   # mountain night
    ((88, 104, 58), (34, 48, 26), (255, 220, 140)),  # valley dawn
    ((22, 92, 104), (10, 44, 52), (140, 230, 215)),   # river teal
]


def split_audio_lines(words):
    """Whisper words -> editable Quran lines (longer phrases than
    doodle lyrics: a translation sentence stays one line)."""
    return doodle_module.split_lines(
        words, max_words=12, max_seconds=9.0, gap=0.9)


def lines_from_text(text, timings=None, duration=0.0):
    """Typed/pasted lines + voiceover word timings -> timed lines.

    One non-empty typed line = one sentence on screen. Real
    WordBoundary timings are assigned by cumulative word count;
    proportional-by-character fallback only when timings are
    missing/short. Text is kept exactly as typed (Quran wording
    must be exact; the page makes editing mandatory)."""
    raw = [ln.strip() for ln in str(text or "").splitlines()
           if ln.strip()]
    if not raw:
        return []
    counts = [len(ln.split()) for ln in raw]
    total_words = sum(counts)
    timings = [t for t in (timings or [])
               if str(t.get("text", "")).strip()]
    lines = []
    if timings and len(timings) >= max(1, int(total_words * 0.6)):
        # Scale timing index if TTS merged/split a few words.
        cursor = 0
        for ln, count in zip(raw, counts):
            take = max(1, round(count * len(timings) / total_words))
            chunk = timings[cursor:cursor + take] or timings[-1:]
            cursor += take
            words = ln.split()
            step = max(0.12, (float(chunk[-1]["end"])
                              - float(chunk[0]["start"]))
                       / max(1, len(words)))
            start = float(chunk[0]["start"])
            lines.append({
                "text": ln,
                "words": [{"word": w,
                           "start": round(start + i * step, 3),
                           "end": round(start + (i + 1) * step, 3)}
                          for i, w in enumerate(words)],
                "start": round(start, 3),
                "end": round(float(chunk[-1]["end"]), 3)})
        return lines
    duration = float(duration or 0) or max(3.0, total_words * 0.45)
    weights = [max(1, len(ln)) for ln in raw]
    cursor = 0.0
    for ln, weight in zip(raw, weights):
        span = duration * weight / sum(weights)
        words = ln.split()
        step = span / max(1, len(words))
        lines.append({
            "text": ln,
            "words": [{"word": w,
                       "start": round(cursor + i * step, 3),
                       "end": round(cursor + (i + 1) * step, 3)}
                      for i, w in enumerate(words)],
            "start": round(cursor, 3),
            "end": round(cursor + span, 3)})
        cursor += span
    return lines


def retime_lines(lines):
    """Edited line text keeps its timing spread over the new words
    (core/doodle.retime_line); empty lines drop out."""
    out = []
    for line in lines or []:
        if not isinstance(line, dict):
            continue
        if not str(line.get("text", "")).strip():
            continue
        fixed = doodle_module.retime_line(line)
        if fixed.get("words"):
            out.append(fixed)
    out.sort(key=lambda ln: float(ln.get("start", 0)))
    return out


def _word_width(word, size, urdu):
    if urdu:
        # Shared measured ink width (captions._urdu_ink_metrics,
        # frame-verified 2026-12-15): natural spacing, no
        # scattered floating words.
        return captions_module._urdu_rendered_width(word, size)
    try:
        from PIL import ImageFont
        font = ImageFont.truetype("DejaVuSans-Bold.ttf", int(size))
        return float(font.getlength(word))
    except Exception:
        return len(word) * size * 0.55


def _layout_line(words, width, nominal):
    """Wrap words into centred rows that fit `width`.

    Returns (rows, font_size): rows = [[(word, centre_x), ...]],
    font shrunk when a single row is still too wide, so text is
    never cut. Urdu rows run right-to-left (first word rightmost),
    Roman rows left-to-right."""
    urdu = captions_module.contains_urdu_script(
        " ".join(w["word"] for w in words))
    budget = width - 140
    widths = [_word_width(captions_module._clean_word(w["word"]),
                           nominal, urdu) for w in words]
    space = max(22.0, nominal * 0.062) if urdu else max(_word_width(" ", nominal, urdu), nominal * 0.09)
    # Balanced rows (never a greedy orphan row): choose the
    # row count the width needs, then partition to minimise
    # the widest row.
    total_w = sum(widths) + space * max(0, len(words) - 1)
    n_rows = max(1, -(-int(total_w) // int(budget)))
    n_rows = min(n_rows, len(words))
    # dp[i][r] = (widest row width, next index) for words[i:]
    import math as _math
    dp = {}
    def solve(i, r):
        if (i, r) in dp:
            return dp[(i, r)]
        if r == 1:
            row = list(zip(words[i:], widths[i:]))
            wsum = sum(widths[i:]) + space * max(
                0, len(words) - i - 1)
            dp[(i, r)] = (wsum, len(words))
            return dp[(i, r)]
        best = (_math.inf, i + 1)
        for j in range(i + 1, len(words) - r + 2):
            wsum = sum(widths[i:j]) + space * (j - i - 1)
            rest, _n = solve(j, r - 1)
            cand = (max(wsum, rest), j)
            if cand[0] < best[0]:
                best = cand
        dp[(i, r)] = best
        return best
    rows, i = [], 0
    for r in range(n_rows, 0, -1):
        _w, j = solve(i, r)
        row = list(zip(words[i:j], widths[i:j]))
        rows.append((row, sum(widths[i:j])
                     + space * max(0, j - i - 1)))
        i = j
    widest = max((rw for _r, rw in rows), default=0) or 1
    scale = min(1.0, budget / widest)
    font_size = max(40, int(nominal * scale))
    laid = []
    for row, row_w in rows:
        total = row_w * scale
        if urdu:
            cursor = width / 2 + total / 2
            centres = []
            for _word, w in row:
                centres.append(cursor - w * scale / 2)
                cursor -= w * scale + space * scale
        else:
            cursor = width / 2 - total / 2
            centres = []
            for _word, w in row:
                centres.append(cursor + w * scale / 2)
                cursor += w * scale + space * scale
        laid.append([(word, round(c))
                     for (word, _w), c in zip(row, centres)])
    return laid, font_size, urdu


def generate_quran_ass(lines, duration, header_mode="bismillah",
                       surah_name="", aayat="", colour="yellow",
                       reveal="word", size_name="vertical"):
    """ASS for the Quran Translation style. Header stays on top
    for the whole video; each line reveals word-by-word RTL or
    fades as a full line, timed to the voice."""
    width, height = SIZES.get(size_name, SIZES["vertical"])
    colour = COLOURS.get(colour, COLOURS["yellow"])
    reveal = reveal if reveal in REVEAL_MODES else "word"
    header_mode = header_mode if header_mode in HEADER_MODES \
        else "bismillah"
    duration = max(0.5, float(duration or 0))
    # Nastaliq nominal sizes (glyphs render ~1/5 nominal, see
    # captions.style_for): header ~96px glyph, line ~68px.
    header_fs = 400 if width <= 1080 else 360
    line_fs = 320 if width <= 1080 else 290
    header_y = 300 if height > width else 185
    centre_y = int(height * 0.55)
    events = []

    def ev(start, end, style, tags, text, layer=1):
        events.append(
            "Dialogue: %d,%s,%s,%s,,0,0,0,,{%s}%s" % (
                layer,
                captions_module._ass_time(start),
                captions_module._ass_time(end), style, tags,
                captions_module._clean_word(text)))

    def _fit_fs(text, fs):
        w = _word_width(text, fs, True)
        return max(60, int(fs * min(1.0, (width - 100) / w))) if w else fs

    if header_mode == "bismillah":
        ev(0, duration, "Header",
           "\\an5\\pos(%d,%d)\\fs%d\\1c&H00FFFFFF"
           % (width // 2, header_y, _fit_fs(BISMILLAH, header_fs)),
           BISMILLAH)
    elif header_mode == "surah" and str(surah_name).strip():
        ev(0, duration, "Header",
           "\\an5\\pos(%d,%d)\\fs%d\\1c%s"
           % (width // 2, header_y,
              _fit_fs(str(surah_name).strip(), header_fs), GOLD),
           str(surah_name).strip())
        if str(aayat).strip():
            ev(0, duration, "Header",
               "\\an5\\pos(%d,%d)\\fnArial\\fs%d\\1c%s"
               % (width // 2, header_y + int(header_fs * 0.40),
                  int(header_fs * 0.13), GOLD),
               str(aayat).strip())

    lines = retime_lines(lines)
    # One consistent line size for the whole video (smallest
    # fitted size wins), same polish as the hadees caption.
    if lines:
        line_fs = min(_layout_line(ln["words"], width, line_fs)[1]
                      for ln in lines)
    for index, line in enumerate(lines):
        words = line["words"]
        start = float(line["start"])
        end = float(line["end"])
        if index + 1 < len(lines):
            end = min(end + 0.25,
                      float(lines[index + 1]["start"]) + 0.05)
        end = max(end, start + 0.4)
        rows, font_size, urdu = _layout_line(words, width, line_fs)
        row_gap = int(font_size * (0.62 if urdu else 1.25))
        first_y = centre_y - row_gap * (len(rows) - 1) // 2
        placed = []  # (word, x, y) in spoken order
        for r, row in enumerate(rows):
            for word, x in row:
                placed.append((word, x, first_y + r * row_gap))
        if urdu:
            natural = max(
                (sum(_word_width(
                    captions_module._clean_word(w["word"]),
                    font_size, True) for w, _x in row)
                 + max(22.0, font_size * 0.062)
                 * max(0, len(row) - 1))
                for row in rows)
            band_w = max(540, min(width - 120,
                                  int(natural) + 130))
            band = captions_module._urdu_band_event(
                start, end, centre_y + 16,
                height=400 if len(rows) > 1 else 290,
                width=band_w, layer=0)
            # Band helper centres on a 1080 canvas; recentre
            # for landscape.
            if width != 1080:
                band = band.replace(
                    "\\pos(%d," % round((1080 - band_w) / 2),
                    "\\pos(%d," % round((width - band_w) / 2), 1)
            events.append(band)
        if reveal == "fade":
            for word, x, y in placed:
                ev(start, end, "Line",
                   "\\an5\\pos(%d,%d)\\fs%d\\1c%s\\bord1.6\\3c%s\\3a&H30&\\shad2\\4a&H80&\\blur0.5\\fad(350,350)"
                   % (x, y, font_size, colour, colour), word["word"])
        else:
            for k, (word, _x, _y) in enumerate(placed):
                step_start = max(start, float(word["start"]))
                step_end = (float(placed[k + 1][0]["start"])
                            if k + 1 < len(placed) else end)
                step_end = max(step_end, step_start + 0.08)
                for shown, x, y in placed[:k + 1]:
                    ev(step_start, step_end, "Line",
                       "\\an5\\pos(%d,%d)\\fs%d\\1c%s\\bord1.6\\3c%s\\3a&H30&\\shad2\\4a&H80&\\blur0.5"
                       % (x, y, font_size, colour, colour), shown["word"])

    header = (
        "[Script Info]\nScriptType: v4.00+\n"
        "PlayResX: %d\nPlayResY: %d\nScaledBorderAndShadow: yes\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, "
        "SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
        "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, "
        "BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, "
        "MarginV, Encoding\n"
        "Style: Header,%s,%d,&H00FFFFFF,&H00FFFFFF,&H00000000,"
        "&H80000000,-1,0,0,0,100,100,0,0,1,3,2,5,20,20,20,1\n"
        "Style: Default,%s,%d,%s,%s,&H00000000,&H80000000,-1,0,0,0,"
        "100,100,0,0,1,2,2,5,20,20,20,1\n"
        "Style: Line,%s,%d,%s,%s,&H00000000,&H80000000,-1,0,0,0,"
        "100,100,0,0,1,2,2,5,20,20,20,1\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, "
        "MarginV, Effect, Text\n"
        % (width, height, captions_module.URDU_FONT, header_fs,
           captions_module.URDU_FONT, line_fs, colour, colour,
           captions_module.URDU_FONT, line_fs, colour, colour))
    return header + "\n".join(events) + "\n"



def _quran_steps(lines, duration, header_mode, surah_name, aayat,
                 colour, reveal, size_name):
    """PIL overlay steps (Windows-proof; ASS/libass ignored the
    bundled font on Windows and rendered giant - same root cause
    as hadees captions 2026-12-16)."""
    from PIL import Image, ImageDraw
    width, height = SIZES.get(size_name, SIZES["vertical"])
    scale = width / 1080.0
    line_colour = (255, 215, 0, 255) if colour == "yellow" \
        else (255, 255, 255, 255)
    header = ""
    if header_mode == "bismillah":
        header = BISMILLAH
    elif header_mode == "surah":
        header = str(surah_name or "").strip()
    steps = []
    lines = retime_lines(lines)
    for li, line in enumerate(lines):
        words = [str(w["word"]) for w in line["words"]]
        start, end = float(line["start"]), float(line["end"])
        if li + 1 < len(lines):
            end = max(end, float(lines[li + 1]["start"]))
        end = min(max(end, start + 0.4), max(duration, end))
        counts = range(1, len(words) + 1) if reveal == "word" \
            else [len(words)]
        for count in counts:
            if reveal == "word" and count < len(words):
                s_t = float(line["words"][count - 1]["start"])
                e_t = float(line["words"][count]["start"])
            elif reveal == "word":
                s_t = float(line["words"][count - 1]["start"])
                e_t = end
            else:
                s_t, e_t = start, end
            img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
            draw = ImageDraw.Draw(img)
            if header:
                hf = _rtl.urdu_font(int(64 * scale))
                while _rtl.text_width(hf, header) > width * 0.9:
                    hf = _rtl.urdu_font(max(24, hf.size - 4))
                    if hf.size <= 24:
                        break
                _rtl.draw_text(draw, (width / 2, height * 0.16),
                               header, hf, (255, 215, 0, 255),
                               anchor="mm", stroke_width=2,
                               stroke_fill=(0, 0, 0, 170))
                if header_mode == "surah" and str(aayat).strip():
                    af = _rtl.urdu_font(int(34 * scale))
                    _rtl.draw_text(draw, (width / 2, height * 0.23),
                                   str(aayat).strip(), af,
                                   (255, 215, 0, 255), anchor="mm")
            shown = words[:count]
            size = int(68 * scale)
            font = _rtl.urdu_font(size)
            gap = max(10.0, size * 0.26)
            rows, row, row_w = [], [], 0.0
            for w in shown:
                wdt = _rtl.text_width(font, w)
                if row and row_w + gap + wdt > width * 0.88:
                    rows.append(row); row, row_w = [], 0.0
                row.append((w, wdt)); row_w += wdt + (gap if row else 0)
            if row:
                rows.append(row)
            for ri, row in enumerate(rows):
                total = sum(w for _t, w in row) + gap * (len(row) - 1)
                cursor = width / 2 + total / 2
                y = height * 0.55 + (ri - (len(rows) - 1) / 2) * size * 1.9
                for w, wdt in row:
                    _rtl.draw_text(draw, (cursor - wdt / 2, y), w,
                                   font, line_colour, anchor="mm",
                                   stroke_width=2,
                                   stroke_fill=(0, 0, 0, 170))
                    cursor -= wdt + gap
            steps.append((max(0.0, s_t), max(e_t, s_t + 0.08), img))
    return steps, width, height


def burn_quran_image(input_path, lines, duration, output_path,
                     header_mode="bismillah", surah_name="",
                     aayat="", colour="yellow", reveal="word",
                     size_name="vertical"):
    steps, width, height = _quran_steps(
        lines, duration, header_mode, surah_name, aayat, colour,
        reveal, size_name)
    if not steps:
        raise RuntimeError("No lines to render.")
    fps = 12
    total = max(e for _s, e, _i in steps)
    cmd = ["ffmpeg", "-y", "-v", "error", "-i", str(input_path),
           "-f", "rawvideo", "-pix_fmt", "rgba",
           "-s", "%dx%d" % (width, height), "-r", str(fps),
           "-i", "-", "-filter_complex",
           "[0:v][1:v]overlay=0:0:eof_action=pass[v]",
           "-map", "[v]", "-map", "0:a?", "-c:v", "libx264",
           "-preset", "veryfast", "-crf", "20",
           "-pix_fmt", "yuv420p", "-c:a", "copy", "-shortest",
           str(output_path)]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE,
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
    from PIL import Image as _Im
    blank = _Im.new("RGBA", (width, height), (0, 0, 0, 0)).tobytes()
    try:
        idx = 0
        for f in range(int(total * fps) + 1):
            t = f / fps
            while idx < len(steps) and steps[idx][1] <= t:
                idx += 1
            data = steps[idx][2].tobytes() \
                if idx < len(steps) and steps[idx][0] <= t else blank
            proc.stdin.write(data)
        proc.stdin.close()
    except (BrokenPipeError, OSError):
        pass
    if proc.wait(timeout=900) != 0:
        raise RuntimeError("Quran text render failed. Try again.")
    return str(output_path)


def gradient_image(path, index, size_name="vertical"):
    """Peaceful generated nature-tone background (gradient + glow
    + mountain silhouettes). Used only when no stock key and no
    own image; the export note says so plainly."""
    from PIL import Image, ImageDraw, ImageFilter
    width, height = SIZES.get(size_name, SIZES["vertical"])
    w, h = width // 2, height // 2
    top, bottom, glow = _GRADIENTS[index % len(_GRADIENTS)]
    img = Image.new("RGB", (w, h))
    draw = ImageDraw.Draw(img)
    for y in range(h):
        t = y / max(1, h - 1)
        draw.line([(0, y), (w, y)], fill=tuple(
            int(top[i] + (bottom[i] - top[i]) * t) for i in range(3)))
    glow_img = Image.new("RGB", (w, h), (0, 0, 0))
    gd = ImageDraw.Draw(glow_img)
    cx, cy, r = w // 2, int(h * 0.30), int(min(w, h) * 0.42)
    gd.ellipse([cx - r, cy - r, cx + r, cy + r], fill=glow)
    img = Image.blend(img, Image.blend(
        img, glow_img, 0.55).filter(ImageFilter.GaussianBlur(60)),
        0.65)
    draw = ImageDraw.Draw(img, "RGBA")
    for layer, alpha in ((0.62, 90), (0.74, 130), (0.86, 175)):
        base = int(h * layer)
        points = [(0, h), (0, base + 30)]
        steps = 7
        for i in range(steps + 1):
            x = int(w * i / steps)
            peak = base - int(h * 0.10 * abs(
                math.sin(i * 1.7 + index + layer * 5)))
            points.append((x, peak))
        points += [(w, base + 40), (w, h)]
        draw.polygon(points, fill=(2, 10, 14, alpha))
    img.save(str(path), quality=90)
    return str(path)


def _run(cmd, timeout=900):
    result = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                            timeout=timeout)
    if result.returncode != 0:
        raise RuntimeError("Video render failed. Try again.")
    return result


def _segment_cmd(src, dest, seconds, index, size_name):
    """One background segment: image slow zoom or clip scaled/
    cropped, dark overlay for text readability, exact seconds."""
    width, height = SIZES.get(size_name, SIZES["vertical"])
    frames = max(1, int(round(float(seconds) * 30)))
    overlay = ("drawbox=x=0:y=0:w=iw:h=ih:color=black@0.26:t=fill,"
               "format=yuv420p")
    if Path(str(src)).suffix.lower() in topic_module.IMAGE_EXTENSIONS:
        zoom = ("1+0.14*on/%d" % frames if index % 2 == 0
                else "1.14-0.14*on/%d" % frames)
        filt = (
            "scale=%d:%d:force_original_aspect_ratio=increase,"
            "crop=%d:%d,zoompan=z='%s':x='iw/2-(iw/zoom/2)':"
            "y='ih/2-(ih/zoom/2)':d=%d:s=%dx%d:fps=30,%s"
            % (int(width * 1.5), int(height * 1.5),
               int(width * 1.5), int(height * 1.5), zoom, frames,
               width, height, overlay))
        return ["ffmpeg", "-y", "-v", "error", "-loop", "1",
                "-i", str(src), "-vf", filt,
                "-frames:v", str(frames), "-c:v", "libx264",
                "-preset", "veryfast", "-an", str(dest)]
    filt = ("scale=%d:%d:force_original_aspect_ratio=increase,"
            "crop=%d:%d,fps=30,%s"
            % (width, height, width, height, overlay))
    return ["ffmpeg", "-y", "-v", "error", "-stream_loop", "-1",
            "-i", str(src), "-t", "%.3f" % float(seconds),
            "-vf", filt, "-c:v", "libx264", "-preset", "veryfast",
            "-an", str(dest)]


def make_quran_video(audio_path, lines, out_path,
                     header_mode="bismillah", surah_name="",
                     aayat="", colour="yellow", reveal="word",
                     size_name="vertical", bg_paths=None,
                     progress=None, cancelled=None):
    """Render the Quran Translation video. Original audio kept.
    Background changes per sentence (bg_paths cycle in order;
    generated peaceful gradients when none given). Returns
    (out_path, note)."""
    if shutil.which("ffmpeg") is None:
        raise RuntimeError("FFmpeg is not installed or not on PATH.")
    lines = retime_lines(lines)
    if not lines:
        raise RuntimeError("No lines to render. Add the translation "
                           "lines first.")
    duration = topic_module.get_duration(audio_path)
    if duration <= 0:
        raise RuntimeError("Audio has no duration. Upload the "
                           "audio again.")
    size_name = size_name if size_name in SIZES else "vertical"
    out_path = str(out_path)
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)

    def _progress(frac, stage):
        if cancelled and cancelled():
            raise RuntimeError("Cancelled.")
        if progress:
            progress(frac, stage)

    # Sentence segments cover the whole audio; gaps belong to the
    # sentence before them, background changes per sentence.
    bounds = []
    for i, line in enumerate(lines):
        seg_start = 0.0 if i == 0 else bounds[-1][1]
        seg_end = (duration if i == len(lines) - 1 else
                   max(seg_start + 0.4, float(lines[i + 1]["start"])))
        bounds.append((seg_start, min(seg_end, duration)))

    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        paths = [str(p) for p in (bg_paths or [])
                 if Path(str(p)).is_file()]
        note = ""
        if not paths:
            paths = [gradient_image(tmp / ("bg%d.jpg" % i), i,
                                    size_name)
                     for i in range(len(lines))]
            note = ("Peaceful gradient background used (no stock "
                    "key or own image). Add a free Pixabay/Coverr "
                    "key in Settings for nature stock video.")
        segments = []
        for i, (seg_start, seg_end) in enumerate(bounds):
            _progress(0.15 + 0.55 * i / max(1, len(bounds)),
                      "Background %d of %d..." % (i + 1, len(bounds)))
            dest = tmp / ("seg%d.mp4" % i)
            _run(_segment_cmd(paths[i % len(paths)], dest,
                              max(0.4, seg_end - seg_start), i,
                              size_name))
            segments.append(dest)
        concat = tmp / "concat.txt"
        concat.write_text("".join("file '%s'\n" % p
                                  for p in segments),
                          encoding="utf-8")
        _progress(0.75, "Joining background and audio...")
        muxed = tmp / "muxed.mp4"
        _run(["ffmpeg", "-y", "-v", "error", "-f", "concat",
              "-safe", "0", "-i", str(concat), "-i", str(audio_path),
              "-map", "0:v", "-map", "1:a", "-c:v", "libx264",
              "-pix_fmt", "yuv420p", "-preset", "veryfast",
              "-c:a", "aac", "-t", "%.3f" % duration, str(muxed)])
        _progress(0.88, "Adding header and translation text...")
        captioned = tmp / "captioned.mp4"
        burn_quran_image(muxed, lines, duration, captioned,
                         header_mode=header_mode,
                         surah_name=surah_name, aayat=aayat,
                         colour=colour, reveal=reveal,
                         size_name=size_name)
        shutil.copy(str(captioned), out_path)
    _progress(1.0, "Done.")
    return out_path, note
