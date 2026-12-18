"""Word-by-word captions: ASS generation, SRT export, burn-in.

What this is for: turn a transcript (list of words with start/end
times) into a highlighted word-by-word ASS file, burn it into a
video with FFmpeg, and write a separate SRT file for CapCut.
What this is NOT for: transcription itself. That lives in
transcribe.py. This module only formats words that already exist,
so the user can edit the transcript first.

Style presets:
- "yellow_highlight": current word yellow, rest white.
- "white": all words white, no highlight colour.
- "green": current word green, rest white.
- "pink_highlight": current word pink #EC4899, rest white.
- "orange_highlight": current word orange #FF7A00, rest white.
- "blue_highlight": current word blue #2563EB, rest white.
- "cyan_highlight": current word cyan #00E5FF, rest white.
- "red_highlight": current word red, rest white.
- "yellow_all": all words yellow, no karaoke highlight.
- "word_by_word": karaoke sweep (\\kf) — the highlight colour sweeps
  across each word as it is spoken, instead of flipping the whole
  word at once like the other highlight presets.

Urdu font note: Urdu script needs a Nastaliq font. Noto Nastaliq
Urdu (SIL OFL 1.1, licence in assets/fonts/OFL.txt) is bundled in
assets/fonts/ and handed to libass with fontsdir, so Urdu captions
render properly on Windows without installing anything. Urdu
script in the caption text auto-selects it, whatever Latin font
was chosen. Roman Urdu uses the chosen Latin font.

Windows note: the FFmpeg ass= filter fails with absolute paths
containing C:\\ (for example C:\\Users\\...\\captions.ass). Use a
relative path, or escape it with escape_ass_path() below.
"""

import os
import re
import subprocess
from pathlib import Path

try:
    from core import rtl_text as _rtl
except Exception:  # direct module import (tests)
    import rtl_text as _rtl

# ASS colours are &HBBGGRR (blue, green, red, reversed from HTML).
STYLE_PRESETS = {
    "yellow_highlight": {
        "font_name": "Arial",
        "font_size": 48,
        "primary_colour": "&H00FFFFFF",    # white, words not yet spoken
        "secondary_colour": "&H0000FFFF",  # yellow, current word (karaoke)
        "outline_colour": "&H00000000",    # black outline
        "back_colour": "&H80000000",       # semi-transparent black box
        "bold": -1,
        "outline": 2,
        "shadow": 1,
    },
    "white": {
        "font_name": "Arial",
        "font_size": 48,
        "primary_colour": "&H00FFFFFF",
        "secondary_colour": "&H00FFFFFF",
        "outline_colour": "&H00000000",
        "back_colour": "&H80000000",
        "bold": -1,
        "outline": 2,
        "shadow": 1,
    },
    "green": {
        "font_name": "Arial",
        "font_size": 48,
        "primary_colour": "&H00FFFFFF",
        "secondary_colour": "&H0000FF00",  # green, current word
        "outline_colour": "&H00000000",
        "back_colour": "&H80000000",
        "bold": -1,
        "outline": 2,
        "shadow": 1,
    },
    "pink_highlight": {
        "font_name": "Arial",
        "font_size": 48,
        "primary_colour": "&H00FFFFFF",
        "secondary_colour": "&H009948EC",  # pink #EC4899, current word
        "outline_colour": "&H00000000",
        "back_colour": "&H80000000",
        "bold": -1,
        "outline": 2,
        "shadow": 1,
    },
    "orange_highlight": {
        "font_name": "Arial",
        "font_size": 48,
        "primary_colour": "&H00FFFFFF",
        "secondary_colour": "&H00007AFF",  # orange #FF7A00, current word
        "outline_colour": "&H00000000",
        "back_colour": "&H80000000",
        "bold": -1,
        "outline": 2,
        "shadow": 1,
    },
    "blue_highlight": {
        "font_name": "Arial",
        "font_size": 48,
        "primary_colour": "&H00FFFFFF",
        "secondary_colour": "&H00EB6325",  # blue #2563EB, current word
        "outline_colour": "&H00000000",
        "back_colour": "&H80000000",
        "bold": -1,
        "outline": 2,
        "shadow": 1,
    },
    "cyan_highlight": {
        "font_name": "Arial",
        "font_size": 48,
        "primary_colour": "&H00FFFFFF",
        "secondary_colour": "&H00FFE500",  # cyan #00E5FF, current word
        "outline_colour": "&H00000000",
        "back_colour": "&H80000000",
        "bold": -1,
        "outline": 2,
        "shadow": 1,
    },
    "red_highlight": {
        "font_name": "Arial",
        "font_size": 48,
        "primary_colour": "&H00FFFFFF",
        "secondary_colour": "&H000000FF",  # red, current word
        "outline_colour": "&H00000000",
        "back_colour": "&H80000000",
        "bold": -1,
        "outline": 2,
        "shadow": 1,
    },
    "yellow_all": {
        "font_name": "Arial",
        "font_size": 48,
        "primary_colour": "&H0000FFFF",  # yellow, all words
        "secondary_colour": "&H0000FFFF",
        "outline_colour": "&H00000000",
        "back_colour": "&H80000000",
        "bold": -1,
        "outline": 2,
        "shadow": 1,
    },
    "punchy": {
        # ClipCut style: huge bold caps, 3 words, keyword yellow.
        "font_name": "Arial",
        "font_size": 76,
        "primary_colour": "&H00FFFFFF",
        "secondary_colour": "&H0000FFFF",
        "outline_colour": "&H00000000",
        "back_colour": "&H80000000",
        "bold": -1,
        "outline": 5,
        "shadow": 2,
    },
    "pill": {
        "font_name": "Arial", "font_size": 54,
        "primary_colour": "&H00FFFFFF", "secondary_colour": "&H00EB6325",
        "outline_colour": "&H00000000", "back_colour": "&H80000000",
        "bold": -1, "outline": 2, "shadow": 1,
    },
    "word_by_word": {
        "font_name": "Arial",
        "font_size": 48,
        "primary_colour": "&H00FFFFFF",    # white, words not yet spoken
        "secondary_colour": "&H0000FFFF",  # yellow, sweeps across the word
        "outline_colour": "&H00000000",
        "back_colour": "&H80000000",
        "bold": -1,
        "outline": 2,
        "shadow": 1,
    },
}

# UI display label for each preset key. The UI lists these labels and
# maps the chosen one back to the key (the Gradio side keeps the same
# mapping in app.py CAPTION_STYLE_MAP). Add new presets here and in
# STYLE_PRESETS above so every surface lists the same names.
PRESET_LABELS = {
    "yellow_highlight": "Yellow highlight",
    "white": "White",
    "green": "Green",
    "pink_highlight": "Pink highlight",
    "orange_highlight": "Orange highlight",
    "blue_highlight": "Blue highlight",
    "cyan_highlight": "Cyan highlight",
    "red_highlight": "Red highlight",
    "yellow_all": "Yellow all",
    "word_by_word": "Word by word",
    "punchy": "Punchy big (3 words)",
    "pill": "Pill words (blue active)",
}

# ASS alignment: 2 = bottom centre, 8 = top centre, 5 = middle centre.
POSITIONS = {"bottom": 2, "top": 8, "middle": 5}

URDU_FONT = "Noto Nastaliq Urdu"

# Caption colour choice (Haroon 2026-12-12): preset swatches plus a
# custom #RRGGBB. The chosen colour is the HIGHLIGHT colour (the
# word being spoken); the other words stay white. White means all
# words white. For an "all words" preset the chosen colour becomes
# the colour of every word. UI hint says the same in plain words.
CAPTION_COLOURS = {
    "white": "#FFFFFF",
    "yellow": "#FFFF00",
    "green": "#00FF00",
    "pink": "#EC4899",
    "orange": "#FF7A00",
}

# Fonts that exist on Windows, for Latin / Roman text. Urdu script
# always uses URDU_FONT above instead (see style_for).
CAPTION_FONTS = ["Arial", "Verdana", "Georgia", "Impact"]

_HEX_RE = re.compile(r"^#?[0-9A-Fa-f]{6}$")
# Arabic script block (Urdu, Arabic, Persian letters).
_URDU_RE = re.compile(r"[\u0600-\u06FF\u0750-\u077F\uFB50-\uFDFF\uFE70-\uFEFF]")


def parse_colour(value):
    """Preset naam ya #RRGGBB ko ASS colour (&H00BBGGRR) banao.

    Empty/None = None (koi colour choice nahi, preset jaisa hai
    waisa). Ghalat value par plain ValueError, crash nahi.
    """
    if value is None or str(value).strip() == "":
        return None
    text = str(value).strip().lower()
    if text in CAPTION_COLOURS:
        text = CAPTION_COLOURS[text].lower()
    if not _HEX_RE.match(text):
        raise ValueError(
            "Caption colour must be White, Yellow, Green, Pink, "
            "Orange or a custom colour like #FF7A00.")
    hexpart = text.lstrip("#")
    r, g, b = hexpart[0:2], hexpart[2:4], hexpart[4:6]
    return ("&H00%s%s%s" % (b, g, r)).upper()


def validate_font(value):
    """Chosen Latin font check karo. Empty = None (preset font)."""
    if value is None or str(value).strip() == "":
        return None
    for font in CAPTION_FONTS:
        if str(value).strip().lower() == font.lower():
            return font
    raise ValueError(
        "Caption font must be Arial, Verdana, Georgia or Impact.")


def contains_urdu_script(text):
    """True when the text has Urdu/Arabic script letters."""
    return bool(_URDU_RE.search(str(text or "")))


def fonts_dir():
    """Bundled fonts folder (assets/fonts) or None when missing.

    Frozen bundle mein yeh _internal/assets/fonts hota hai, source
    mein code/assets/fonts. Dono jagah parents[1] se milta hai.
    """
    folder = Path(__file__).resolve().parents[1] / "assets" / "fonts"
    return folder if folder.is_dir() else None


def ass_filter(ass_path):
    """FFmpeg ass filter string, bundled fonts ke saath.

    fontsdir dene se libass ko Noto Nastaliq Urdu mil jata hai,
    warna Windows par Urdu fallback font mein bigad jata hai.
    Path single quotes mein hai taake comma wale naam filter na
    todein (escape_ass_path backslash/colon/quote sambhalta hai).
    """
    safe = escape_ass_path(ass_path)
    folder = fonts_dir()
    if folder is None:
        return "ass='%s'" % safe
    return "ass='%s':fontsdir='%s'" % (safe, escape_ass_path(str(folder)))


def _ass_time(seconds):
    """Seconds (float) to ASS time H:MM:SS.cc ."""
    total_cs = int(round(max(0.0, float(seconds)) * 100))
    h, rem = divmod(total_cs, 360000)
    m, rem = divmod(rem, 6000)
    s, cs = divmod(rem, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _srt_time(seconds):
    """Seconds (float) to SRT time HH:MM:SS,mmm ."""
    total_ms = int(round(max(0.0, float(seconds)) * 1000))
    h, rem = divmod(total_ms, 3600000)
    m, rem = divmod(rem, 60000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _clean_word(word):
    """Escape ASS special characters in one word."""
    text = str(word).strip()
    return text.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}")


def style_for(language=None, preset="yellow_highlight", font_size=None,
              colour=None, font=None, text=None):
    """Return a style dict for a preset plus colour/font choices.

    Colour choice = highlight colour, baaki words white (White
    choice = sab white; "yellow_all" jaisay all-words preset par
    chosen colour har word ka colour ban jata hai). Font choice
    Latin text ke liye hai; caption text mein Urdu script ho ya
    language Urdu ho to Noto Nastaliq Urdu auto lag jata hai,
    warna Urdu Windows par fallback mein bigad jata hai.
    """
    if preset not in STYLE_PRESETS:
        raise ValueError("Unknown caption preset: " + str(preset))
    style = dict(STYLE_PRESETS[preset])
    if font_size:
        style["font_size"] = int(font_size)
    chosen = parse_colour(colour)
    if chosen is not None:
        style["secondary_colour"] = chosen
        if preset.endswith("_all") or chosen == "&H00FFFFFF":
            style["primary_colour"] = chosen
        else:
            style["primary_colour"] = "&H00FFFFFF"
    chosen_font = validate_font(font)
    if chosen_font:
        style["font_name"] = chosen_font
    if (language and str(language).lower() in ("ur", "urdu")) \
            or contains_urdu_script(text):
        style["font_name"] = URDU_FONT
        # Noto Nastaliq Urdu glyphs render at roughly 1/5 of the
        # nominal font size (huge ascender metrics), so 48px Urdu
        # captions were nearly invisible on 1080x1920 - Haroon
        # 2026-12-14: "caption nhi ahi". Verified on rendered
        # frames: 48 tiny, 240 readable, 360 tutorial-size.
        style["font_size"] = int(style["font_size"]) * 5
        style["outline"] = max(int(style.get("outline", 2)), 4)
    return style


def _urdu_word_width(word, font_size):
    """Advance width of one Urdu word at the ASS font size."""
    try:
        from PIL import ImageFont
        folder = fonts_dir()
        font_path = (folder / "NotoNastaliqUrdu.ttf"
                     if folder else None)
        if font_path and font_path.is_file():
            font = ImageFont.truetype(str(font_path),
                                      int(font_size))
            return float(font.getlength(word))
    except Exception:
        pass
    return len(word) * font_size * 0.22


# libass renders Nastaliq ink at ~0.28-0.34x the PIL advance
# (measured on rendered frames 2026-12-15, same factor quran.py
# uses). Positioning with the raw PIL advance and scaling only
# the positions (old code) squeezed 8 unscaled words edge to
# edge with letters colliding (Haroon's exported video).
URDU_RENDER_FACTOR = 0.34
URDU_MAX_LINE_WIDTH = 950  # 88% of 1080, margin both sides
# Professional polish (Haroon 2026-12-15: timing + gold reference
# footer perfect, upper caption "professional nahi lag raha"):
# balanced 1-2 line block on a subtle dark rounded band, one
# consistent font size for the whole video, elegant gold
# highlight matching the reference footer, soft outline/shadow.
URDU_TARGET_LINE_WIDTH = 850
URDU_BAND_WIDTH = 960
URDU_GOLD = "&H0000D7FF"  # #FFD700, same gold as the reference
# Words a line/chunk should not END on (prepositions etc. read
# awkwardly stranded at the end of a visual line).
_URDU_WEAK_END = {"کو", "کا", "کی", "کے", "پر", "سے", "نے", "اور",
                  "ہی", "تک", "لیے", "میں", "بھی", "تو", "جو"}


_URDU_FONT_CACHE = {}


def _urdu_pil_font(font_size):
    """PIL Nastaliq font (bold weight when bundled) for measuring."""
    size = int(font_size)
    if size not in _URDU_FONT_CACHE:
        font = None
        try:
            from PIL import ImageFont
            folder = fonts_dir()
            # No libraqm (Haroon Windows): reshaped presentation
            # forms need Naskh; Nastaliq lacks them (tofu).
            names = (("NotoNastaliqUrdu-Bold.ttf",
                      "NotoNastaliqUrdu.ttf") if _rtl.has_raqm()
                     else ("NotoNaskhArabic.ttf",
                           "NotoNastaliqUrdu.ttf"))
            for name in names:
                if folder and (folder / name).is_file():
                    if _rtl.has_raqm():
                        font = ImageFont.truetype(
                            str(folder / name), size)
                    else:
                        font = ImageFont.truetype(
                            str(folder / name), size,
                            layout_engine=ImageFont.Layout.BASIC)
                    break
        except Exception:
            font = None
        _URDU_FONT_CACHE[size] = font
    return _URDU_FONT_CACHE[size]


_URDU_METRICS_CACHE = {}


def _urdu_ink_metrics(word, font_size):
    # Cache: Nastaliq getbbox shaping is very expensive and the
    # layout search asks for the same word/size hundreds of times
    # (Islamic generate took minutes, Haroon 2026-12-16).
    key = (str(word), int(font_size))
    if key in _URDU_METRICS_CACHE:
        return _URDU_METRICS_CACHE[key]
    result = _urdu_ink_metrics_uncached(word, font_size)
    _URDU_METRICS_CACHE[key] = result
    return result


def _urdu_ink_metrics_uncached(word, font_size):
    """(rendered ink width, centre correction) for one word.

    Measured on rendered frames 2026-12-15 (Haroon photo:
    "زبان اور نظر / کی بھی" scattered edge to edge): libass ink
    width = PIL glyph bbox width x ~0.29 for every word, while
    advance x 0.34 overestimated most words by 15-25% (huge
    floating gaps) and underestimated کی/کو/کسی. Ink also sits
    ~35px left of the advance centre at fs360, except words
    whose bbox is wider than their advance (کی/کو/کسی), which
    sit right; the correction recentres the ink.
    """
    font = _urdu_pil_font(font_size)
    if font is None:
        return (_urdu_word_width(word, font_size)
                * URDU_RENDER_FACTOR, 0.0)
    try:
        bbox = font.getbbox(word)
        advance = float(font.getlength(word))
    except Exception:
        return (_urdu_word_width(word, font_size)
                * URDU_RENDER_FACTOR, 0.0)
    bbox_w = max(1.0, float(bbox[2] - bbox[0]))
    width = bbox_w * 0.295
    over = max(0.0, bbox_w - advance)
    correction = (35.0 - over * 0.42) * float(font_size) / 360.0
    return width, correction


def _urdu_rendered_width(word, font_size):
    return _urdu_ink_metrics(word, font_size)[0]


def _urdu_gap(size):
    return max(22.0, size * 0.062)


def _urdu_line_width(words, size, gap=None):
    if not words:
        return 0.0
    gap = _urdu_gap(size) if gap is None else gap
    return (sum(_urdu_rendered_width(_clean_word(w["text"]), size)
                for w in words) + gap * (len(words) - 1))


def _urdu_rows(words, size, max_words):
    """Wrap words into rows fitting URDU_MAX_LINE_WIDTH with a
    real gap between words; never squeeze. (Kept for callers /
    tests; the caption layout below uses balanced chunks.)"""
    gap = _urdu_gap(size)
    rows, row, row_w = [], [], 0.0
    for w in words:
        width = _urdu_rendered_width(_clean_word(w["text"]), size)
        extra = width if not row else gap + width
        if row and (row_w + extra > URDU_MAX_LINE_WIDTH
                    or len(row) >= max_words):
            rows.append(row)
            row, row_w, extra = [], 0.0, width
        row.append(w)
        row_w += extra
    if row:
        rows.append(row)
    return rows, gap


def _urdu_weak_end(word):
    text = str(word["text"]).strip().rstrip("،۔؟?!؛:")
    return text in _URDU_WEAK_END


def _urdu_best_split(chunk, size, max_words):
    """Best 1- or 2-row split of one display chunk.

    Balanced row widths, no orphan single-word row (the old
    greedy wrap left "ہے۔" alone on line 2), no row ending on a
    weak preposition when a better split exists. Returns
    (rows, cost) or (None, inf) when nothing fits the margins.
    """
    gap = _urdu_gap(size)
    n = len(chunk)
    best, best_cost = None, float("inf")
    width = _urdu_line_width(chunk, size, gap)
    if n <= max_words and width <= URDU_MAX_LINE_WIDTH:
        # One line suits short chunks; longer chunks read better
        # as a balanced two-line block.
        cost = abs(width - 640) * 0.25
        if n >= 6:
            cost += 420
        if _urdu_weak_end(chunk[-1]):
            cost += 60
        best, best_cost = [list(chunk)], cost
    for k in range(1, n):
        first, second = chunk[:k], chunk[k:]
        if len(first) > max_words or len(second) > max_words:
            continue
        w1 = _urdu_line_width(first, size, gap)
        w2 = _urdu_line_width(second, size, gap)
        if max(w1, w2) > URDU_MAX_LINE_WIDTH:
            continue
        cost = abs(w1 - w2) * 0.9 + max(w1, w2) * 0.08
        if min(len(first), len(second)) == 1:
            cost += 340  # orphan word row
        if min(w1, w2) < 240:
            cost += 160
        if _urdu_weak_end(first[-1]):
            cost += 120
        if _urdu_weak_end(second[0]) or str(
                second[0]["text"]).strip() in ("کی", "کا", "کے"):
            cost += 240  # line 2 must not open with کی/کا/کے
        if n <= 3:
            cost += 200  # short chunk: one line preferred
        if cost < best_cost:
            best, best_cost = [first, second], cost
    return best, best_cost


def _urdu_chunks(sentence, size, max_words, single_line=False):
    """Partition a sentence into display chunks (each 1-2 rows).

    Dynamic programming over the whole sentence, so chunk sizes
    stay even (7+7, never 8+1) and breaks prefer clause
    punctuation. Each chunk is shown while its words are spoken.
    """
    n = len(sentence)
    if n == 0:
        return []
    max_chunk = (max_words if single_line
                 else max(4, min(10, 2 * max_words)))
    # dp[i] = (cost, next_index, rows) for sentence[i:]
    dp = [None] * (n + 1)
    dp[n] = (0.0, n, None)
    for i in range(n - 1, -1, -1):
        best = None
        for j in range(i + 1, min(n, i + max_chunk) + 1):
            if dp[j] is None:
                continue
            chunk = sentence[i:j]
            rows, split_cost = _urdu_best_split(
                chunk, size, max_words)
            if single_line and (rows is None or len(rows) > 1):
                continue
            if rows is None:
                continue
            cost = split_cost + dp[j][0]
            cost += abs(len(chunk) - (6 if single_line else 8)) * (95 if single_line else 42)
            if len(chunk) <= 2 and j < n:
                cost += 320  # tiny chunk mid-sentence
            last = str(chunk[-1]["text"]).rstrip()
            if j < n and last.endswith(("،", "؛")):
                cost -= 460  # natural clause break
            if j < n and _urdu_weak_end(chunk[-1]):
                cost += 170
            if i > 0 and str(chunk[0]["text"]).strip().rstrip(
                    "،۔") in ("ہے", "ہیں", "تھا", "تھی"):
                cost += 300  # chunk must not open with auxiliary
            if best is None or cost < best[0]:
                best = (cost, j, rows)
        dp[i] = best
    if dp[0] is None:  # very long words: one word per chunk
        return [[[w]] for w in sentence]
    chunks, i = [], 0
    while i < n:
        _cost, j, rows = dp[i]
        chunks.append(rows)
        i = j
    return chunks


def _urdu_band_event(start, end, centre_y, height=452,
                     width=URDU_BAND_WIDTH, layer=0):
    """Subtle dark rounded band behind the caption block.

    Semi-transparent deep green-navy with a thin gold edge, so
    white Nastaliq stays readable on bright nature backgrounds
    without a heavy box. Fixed width/height per video: the block
    never jumps around between sentences.
    """
    x = round((1080 - width) / 2) if width <= 1080 else 60
    y = round(centre_y - height / 2)
    r = 56
    w, h = int(width), int(height)
    q = r // 2
    path = ("m {r} 0 l {wr} 0 b {wq} 0 {w} {q} {w} {r} "
            "l {w} {hr} b {w} {hq} {wq} {h} {wr} {h} "
            "l {r} {h} b {q} {h} 0 {hq} 0 {hr} "
            "l 0 {r} b 0 {q} {q} 0 {r} 0").format(
                r=r, q=q, w=w, h=h, wr=w - r, wq=w - q,
                hr=h - r, hq=h - q)
    return ("Dialogue: %d,%s,%s,Default,,0,0,0,,"
            "{\\an7\\pos(%d,%d)\\p1\\1c&H0017110B\\1a&HA6&"
            "\\3c%s\\3a&HE6&\\bord1\\shad0\\blur3\\fad(200,200)}%s"
            % (layer, _ass_time(start), _ass_time(end), x, y,
               URDU_GOLD, path))


def _urdu_full_line_events(words, style, position, words_per_line=8):
    """Full Urdu line on screen, spoken word gold (Haroon
    2026-12-14/15), as a balanced 1-2 line block centred on a
    subtle dark band. One font size computed once from the
    widest chunk of the whole video, so the size never jumps
    between sentences. Absolute RTL positions keep libass bidi
    from scrambling word order. The reference footer is a
    separate event and is not touched here."""
    sentences, current = [], []
    for w in words:
        current.append(w)
        if str(w["text"]).rstrip().endswith(
                ("۔", ".", "؟", "?", "!")):
            sentences.append(current)
            current = []
    if current:
        sentences.append(current)
    centre_y, band_h = {"middle": (830, 400),
                        "bottom": (1420, 380),
                        "top": (430, 380)}.get(
                            position, (1420, 380))
    base_size = int(style["font_size"])
    max_words = max(2, min(int(words_per_line or 8), 7))

    single_line = position == "middle"
    def layout(size):
        return [_urdu_chunks(s, size, max_words,
                             single_line=single_line)
                for s in sentences]

    def widest(all_chunks, size):
        return max((_urdu_line_width(row, size)
                    for chunks in all_chunks
                    for rows in chunks for row in rows),
                   default=0.0)

    # Consistent size: scale once so the widest line of the
    # whole video sits near the target width (bigger when the
    # script allows, smaller only when it must fit margins).
    all_chunks = layout(base_size)
    wide = widest(all_chunks, base_size)
    if wide > 0:
        scale = min(1.08, max(0.80,
                              URDU_TARGET_LINE_WIDTH / wide))
        size = max(60, int(base_size * scale))
    else:
        size = base_size
    if size != base_size:
        all_chunks = layout(size)
        wide = widest(all_chunks, size)
        if wide > 920:  # re-layout grew a line: shrink to fit
            size = max(60, int(size * 900 / wide))
    gap = _urdu_gap(size)
    line_spacing = max(190, int(size * 0.62))
    # Elegant gold highlight, matching the reference footer;
    # an explicitly chosen non-yellow colour is respected.
    highlight = style["secondary_colour"]
    if highlight == "&H0000FFFF":
        highlight = URDU_GOLD
    events = []
    if single_line and words:
        # Dark blurred-nature look: gentle full-frame darkening
        # under the caption (layer 0; words + gold footer above).
        events.append(
            "Dialogue: 0,%s,%s,Default,,0,0,0,,"
            "{\\an7\\pos(0,0)\\p1\\1c&H00000000\\1a&HD1&"
            "\\bord0\\shad0}m 0 0 l 1080 0 l 1080 1920 "
            "l 0 1920"
            % (_ass_time(float(words[0]["start"])),
               _ass_time(float(words[-1]["end"]))))
    for chunks in all_chunks:
        for rows in chunks:
            chunk_words = [w for row in rows for w in row]
            # Band hugs the natural text width (never stretched
            # to the edges for a short line), centred.
            natural = max(_urdu_line_width(row, size, gap)
                          for row in rows)
            band_w = max(540, min(URDU_BAND_WIDTH,
                                  int(natural) + 130))
            events.append(_urdu_band_event(
                float(chunk_words[0]["start"]),
                float(chunk_words[-1]["end"]),
                centre_y,
                height=band_h if len(rows) > 1 else 290,
                width=band_w))
            placed = []  # (word, centre_x, y)
            for row_index, row in enumerate(rows):
                metrics = [_urdu_ink_metrics(
                    _clean_word(w["text"]), size) for w in row]
                widths = [m[0] for m in metrics]
                total = sum(widths) + gap * (len(row) - 1)
                if len(rows) == 1:
                    y = centre_y + 16
                else:
                    y = centre_y + 16 + (row_index * 2 - 1) \
                        * line_spacing // 2
                cursor = 540 + total / 2
                for w, (width, fix) in zip(row, metrics):
                    placed.append(
                        (w, cursor - width / 2 + fix, y))
                    cursor -= width + gap
            for step, spoken in enumerate(chunk_words):
                start = _ass_time(spoken["start"])
                end = _ass_time(spoken["end"])
                # Soft phrase fade in/out (reference style);
                # middle steps have no fade, so no flicker.
                fade = ""
                if single_line and step == 0:
                    fade = "\\fad(200,0)"
                if single_line and step == len(chunk_words) - 1:
                    fade = "\\fad(0,200)"
                for w, centre, y in placed:
                    colour = (highlight if w is spoken
                              else style["primary_colour"])
                    events.append(
                        "Dialogue: 1,%s,%s,Default,,0,0,0,,"
                        "{\\an5\\pos(%d,%d)\\fs%d\\1c%s"
                        "\\bord1.6\\3c%s\\3a&H30&"
                        "\\shad2\\4c&H00000000\\4a&H80&"
                        "\\blur0.5%s}%s"
                        % (start, end, round(centre), y, size,
                           colour, colour, fade,
                           _clean_word(w["text"])))
    return events


def _reference_event(reference, duration):
    """Hadees reference as its own small centred footer line,
    whole video, never mixed into the caption stream (the old
    'Reference: ...' script line scrambled and cut off)."""
    text = " ".join(str(reference or "").split()).strip()
    if not text or not duration:
        return None
    if contains_urdu_script(text):
        size = 190
        width = _urdu_rendered_width(text, size)
        if width > URDU_MAX_LINE_WIDTH:
            size = max(60, int(size * URDU_MAX_LINE_WIDTH / width))
        tag = "{\\an5\\pos(540,1780)\\fs%d\\1c&H0000D7FF}" % size
    else:
        size = 42
        if len(text) * size * 0.55 > URDU_MAX_LINE_WIDTH:
            size = max(24, int(URDU_MAX_LINE_WIDTH
                               / (len(text) * 0.55)))
        tag = ("{\\an5\\pos(540,1780)\\fnArial\\fs%d"
               "\\1c&H0000D7FF}" % size)
    return ("Dialogue: 1,%s,%s,Default,,0,0,0,,%s%s"
            % (_ass_time(0), _ass_time(duration), tag,
               _clean_word(text)))


def generate_ass(words, preset="yellow_highlight", font_size=None,
                 position="bottom", language=None, colour=None,
                 font=None, words_per_line=8, reference=None,
                 duration=None):
    """Build an ASS string with word-by-word highlight.

    words: list of dicts {"text": str, "start": float, "end": float}.
    Each line groups words into one dialogue event and uses karaoke
    tags so the current word takes the secondary colour. The
    "word_by_word" preset uses \\kf (karaoke fill): the highlight
    sweeps across the word while it is spoken. The other presets
    use \\k: the whole word flips colour at once.
    Returns the full ASS file content as a string.
    """
    all_text = " ".join(str(w.get("text", "")) for w in words or [])
    style = style_for(language=language, preset=preset,
                      font_size=font_size, colour=colour, font=font,
                      text=all_text)
    alignment = POSITIONS.get(position, 2)
    header = (
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        "PlayResX: 1080\n"
        "PlayResY: 1920\n"
        "ScaledBorderAndShadow: yes\n"
        "\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
        "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, "
        "ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: Default,{style['font_name']},{style['font_size']},"
        f"{style['primary_colour']},{style['secondary_colour']},"
        f"{style['outline_colour']},{style['back_colour']},{style['bold']},"
        f"0,0,0,100,100,0,0,1,{style['outline']},{style['shadow']},"
        f"{alignment},20,20,120,1\n"
        "\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, "
        "Effect, Text\n"
    )
    if not words:
        return header

    if contains_urdu_script(all_text):
        events = _urdu_full_line_events(words, style, position,
                                        words_per_line)
        ref = _reference_event(
            reference,
            duration or max(float(w["end"]) for w in words))
        if ref:
            events.append(ref)
        return header + "\n".join(events) + "\n"

    if preset == "punchy":
        words_per_line = 3
    # Group words into lines: break after 2.5 seconds or 8 words,
    # so a line never gets too long to read.
    lines = []
    current = []
    line_start = float(words[0]["start"])
    for w in words:
        if current and (float(w["start"]) - line_start > 2.5
                        or len(current) >= max(1, int(words_per_line))):
            lines.append(current)
            current = []
            line_start = float(w["start"])
        current.append(w)
    if current:
        lines.append(current)

    events = []
    # \kf (fill) sweeps the highlight across the word as it is spoken;
    # \k flips the whole word at once. Only "word_by_word" sweeps.
    karaoke_tag = "\\kf" if preset == "word_by_word" else "\\k"
    for line in lines:
        start = _ass_time(line[0]["start"])
        end = _ass_time(line[-1]["end"])
        parts = []
        prev_end = float(line[0]["start"])
        for j, w in enumerate(line):
            # Karaoke duration in centiseconds for this word.
            dur_cs = max(1, int(round((float(w["end"]) - float(w["start"])) * 100)))
            # A space after every word except the last of the line.
            # _clean_word strips whitespace, so without this the
            # rendered caption reads "Hereisthethirdtip" with the
            # words joined. The space sits inside the word's own
            # karaoke segment, so the highlight timing is unchanged.
            sep = " " if j < len(line) - 1 else ""
            text = _clean_word(w["text"])
            if preset == "punchy":
                text = text.upper()
            parts.append("{%s%d}%s%s" % (karaoke_tag, dur_cs, text, sep))
            prev_end = float(w["end"])
        events.append(
            f"Dialogue: 0,{start},{end},Default,,0,0,0,,{''.join(parts)}"
        )
    ref = _reference_event(
        reference,
        duration or max(float(w["end"]) for w in words))
    if ref:
        events.append(ref)
    return header + "\n".join(events) + "\n"


def write_ass(words, path, **kwargs):
    """Write the ASS file for words to path. Returns the path."""
    content = generate_ass(words, **kwargs)
    Path(path).write_text(content, encoding="utf-8")
    return str(path)


def words_to_srt(words, max_seconds=2.5, max_words=8):
    """Group words into SRT entries. Returns the SRT text.

    The SRT is the separate file for CapCut, so the user can restyle
    captions there instead of using burned-in captions.
    """
    if not words:
        return ""
    lines = []
    current = []
    line_start = float(words[0]["start"])
    for w in words:
        if current and (float(w["start"]) - line_start > max_seconds or len(current) >= max_words):
            lines.append(current)
            current = []
            line_start = float(w["start"])
        current.append(w)
    if current:
        lines.append(current)
    out = []
    for i, line in enumerate(lines, start=1):
        text = " ".join(str(w["text"]).strip() for w in line)
        out.append(str(i))
        out.append(f"{_srt_time(line[0]['start'])} --> {_srt_time(line[-1]['end'])}")
        out.append(text)
        out.append("")
    return "\n".join(out)


def write_srt(words, path, **kwargs):
    """Write the SRT file for words to path. Returns the path."""
    content = words_to_srt(words, **kwargs)
    Path(path).write_text(content, encoding="utf-8")
    return str(path)


def escape_ass_path(path):
    """Make a path safe for the FFmpeg ass= filter.

    On Windows an absolute path like C:\\Users\\x\\captions.ass breaks
    the filter, because ':' and '\\' are filter separators. Prefer a
    relative path when the file is under the current directory, otherwise
    escape backslashes and the drive colon.
    """
    p = str(path)
    try:
        rel = os.path.relpath(p)
        if not rel.startswith(".."):
            p = rel
    except ValueError:
        pass
    # Escape for the filter: backslash, colon, single quote.
    return p.replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")


def burn_captions(input_path, ass_path, output_path):
    """Burn an ASS file into a video. Returns the output path.

    Raises RuntimeError with a generic message if burning fails
    (FFmpeg stderr is never surfaced: it contains local paths).
    """
    cmd = [
        "ffmpeg", "-y", "-i", str(input_path),
        # ass_filter quotes the path (a comma in the name would
        # otherwise split the filter) and adds fontsdir so the
        # bundled Nastaliq font is found for Urdu captions.
        "-vf", ass_filter(ass_path),
        "-c:v", "libx264", "-pix_fmt", "yuv420p",
        "-c:a", "copy", str(output_path),
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600)
    if result.returncode != 0:
        from core.export_errors import plain_export_error
        raise RuntimeError(plain_export_error(getattr(result,"stderr",""), "burning captions"))
    return str(output_path)


# ------------------------------------------------------------------
# Urdu caption IMAGE overlay (Haroon 2026-12-16: laptop render
# was giant/scattered, nothing like VM frames).
#
# Root cause: ASS/libass text depends on the platform font
# provider. On Windows, ffmpeg's libass uses DirectWrite and
# IGNORES fontsdir (that option only works with the fontconfig
# provider), so the bundled Nastaliq is never loaded; a system
# Urdu font with normal metrics renders the x5-compensated
# nominal size (fs290+) huge, with different advances, hence
# giant words and huge gaps. The VM (fontconfig + fontsdir)
# rendered correctly, so frame checks passed while the laptop
# differed.
#
# Fix: render each caption step as a transparent PNG with PIL
# + the bundled Bold Nastaliq (Pillow wheels bundle libraqm
# for shaping on Windows too) and overlay with ffmpeg. Pixels
# are identical on every platform; no libass, no font lookup.
# Small elegant size, words together with small natural gaps.
URDU_IMG_FONT_SIZE = 68      # PIL px at 1080 wide (small, elegant)
URDU_IMG_REF_SIZE = 38       # gold reference footer, ~1.8x smaller
URDU_IMG_MAX_WIDTH = 880
URDU_IMG_GAP_RATIO = 0.26    # gap = 0.26 * font size (~18px)


def _urdu_phrases(words, max_words=7):
    """Sentences -> short phrases (3-7 words), punctuation aware."""
    sentences, current = [], []
    for w in words:
        current.append(w)
        if str(w["text"]).rstrip().endswith(("۔", ".", "؟", "?", "!")):
            sentences.append(current)
            current = []
    if current:
        sentences.append(current)
    phrases = []
    for sentence in sentences:
        i, n = 0, len(sentence)
        while i < n:
            remaining = n - i
            if remaining <= max_words:
                take = remaining
            else:
                take = max_words
                # avoid leaving 1-2 word orphan phrase
                if remaining - take <= 2:
                    take = remaining - 3
                # prefer clause break inside the window
                for k in range(take, 3, -1):
                    if str(sentence[i + k - 1]["text"]).rstrip().endswith(("،", "؛")):
                        take = k
                        break
                if _urdu_weak_end(sentence[i + take - 1]) and take > 3:
                    take -= 1
            phrases.append(sentence[i:i + take])
            i += take
    return phrases


def _pil_word_width(font, word):
    return _rtl.text_width(font, word)


def render_urdu_caption_png(phrase, spoken_index, reference,
                            size=URDU_IMG_FONT_SIZE, width=1080,
                            height=1920, centre_y_ratio=0.43):
    """One transparent full-frame caption step as PIL Image."""
    from PIL import Image, ImageDraw
    scale = width / 1080.0
    size = int(size * scale)
    font = _urdu_pil_font(size)
    if font is None:
        raise RuntimeError("Bundled Urdu font missing.")
    gap = max(10.0, size * URDU_IMG_GAP_RATIO)
    texts = [str(w["text"]).strip() for w in phrase]
    widths = [_pil_word_width(font, t) for t in texts]
    total = sum(widths) + gap * (len(texts) - 1)
    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    # Gentle darkening so white text reads on bright nature.
    draw.rectangle([0, 0, width, height], fill=(0, 0, 0, 42))
    centre_y = int(height * centre_y_ratio)
    band_w = min(width - 80 * scale, total + 110 * scale)
    band_h = 210 * scale
    x0 = (width - band_w) / 2
    draw.rounded_rectangle(
        [x0, centre_y - band_h / 2, x0 + band_w,
         centre_y + band_h / 2],
        radius=int(48 * scale), fill=(8, 18, 14, 105),
        outline=(255, 215, 0, 46), width=max(1, int(2 * scale)))
    cursor = width / 2 + total / 2  # RTL: first word rightmost
    for idx, (text, wdt) in enumerate(zip(texts, widths)):
        cx = cursor - wdt / 2
        colour = (255, 215, 0, 255) if idx == spoken_index \
            else (255, 255, 255, 255)
        _rtl.draw_text(draw, (cx, centre_y), text, font, colour,
                       anchor="mm",
                       stroke_width=max(1, int(2 * scale)),
                       stroke_fill=(0, 0, 0, 160))
        cursor -= wdt + gap
    ref = " ".join(str(reference or "").split()).strip()
    if ref:
        ref_size = int(URDU_IMG_REF_SIZE * scale)
        ref_font = _urdu_pil_font(ref_size)
        while ref_font and _pil_word_width(ref_font, ref) > width * 0.88 \
                and ref_size > 20:
            ref_size -= 2
            ref_font = _urdu_pil_font(ref_size)
        if ref_font:
            _rtl.draw_text(draw, (width / 2, height - 140 * scale),
                           ref, ref_font, (255, 215, 0, 255),
                           anchor="mm",
                           stroke_width=max(1, int(2 * scale)),
                           stroke_fill=(0, 0, 0, 170))
    return img


def urdu_caption_steps(words, reference=None, width=1080,
                       height=1920, centre_y_ratio=0.43):
    """[(start, end, PIL image)] one per spoken word."""
    phrases = _urdu_phrases(words)
    # One consistent size for the whole video: shrink only if
    # the widest phrase would exceed the margin.
    size = URDU_IMG_FONT_SIZE
    font = _urdu_pil_font(int(size * width / 1080.0))
    if font is None:
        raise RuntimeError("Bundled Urdu font missing.")
    gap = max(10.0, size * width / 1080.0 * URDU_IMG_GAP_RATIO)
    widest = 0.0
    for phrase in phrases:
        wdt = sum(_pil_word_width(font, str(w["text"]).strip())
                  for w in phrase) + gap * (len(phrase) - 1)
        widest = max(widest, wdt)
    limit = URDU_IMG_MAX_WIDTH * width / 1080.0
    if widest > limit:
        size = max(42, int(size * limit / widest))
    steps = []
    for phrase in phrases:
        for idx, word in enumerate(phrase):
            start = float(word["start"])
            if idx + 1 < len(phrase):
                end = float(phrase[idx + 1]["start"])
            else:
                end = float(word["end"]) + 0.12
            if end <= start:
                end = start + 0.2
            img = render_urdu_caption_png(
                phrase, idx, reference, size=size, width=width,
                height=height, centre_y_ratio=centre_y_ratio)
            steps.append((start, end, img))
    return steps


def burn_urdu_captions_image(input_path, words, output_path,
                             reference=None, position="middle",
                             soft_filter=False):
    """Burn Urdu captions as PIL image overlays (platform-proof).

    Resolution comes from the input video, so 720/1080 exports
    scale identically. Raises RuntimeError on failure.
    """
    import tempfile
    width, height = 1080, 1920
    try:
        probe = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=width,height", "-of",
             "csv=p=0", str(input_path)],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
        parts = probe.stdout.strip().split(",")
        if len(parts) == 2:
            width, height = int(parts[0]), int(parts[1])
    except Exception:
        pass
    ratio = {"middle": 0.43, "bottom": 0.74,
             "top": 0.22}.get(position, 0.43)
    steps = urdu_caption_steps(words, reference, width, height,
                               ratio)
    if not steps:
        raise RuntimeError("No caption words.")
    # Single transparent rawvideo stream piped to ffmpeg:
    # one overlay, fast, identical pixels everywhere.
    fps = 12
    total = max(end for _s, end, _i in steps)
    cmd = ["ffmpeg", "-y", "-v", "error", "-i", str(input_path),
           "-f", "rawvideo", "-pix_fmt", "rgba",
           "-s", "%dx%d" % (width, height), "-r", str(fps),
           "-i", "-",
           "-filter_complex",
           "[0:v][1:v]overlay=0:0:eof_action=pass%s[v]" % (
               ",eq=saturation=1.15:contrast=1.05:brightness=0.02"
               if soft_filter else ""),
           "-map", "[v]", "-map", "0:a?",
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
           "-pix_fmt", "yuv420p", "-c:a", "copy", "-shortest",
           str(output_path)]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE,
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
    from PIL import Image as _Im
    blank = _Im.new("RGBA", (width, height), (0, 0, 0, 0)).tobytes()
    try:
        frame_count = int(total * fps) + 1
        idx = 0
        for f in range(frame_count):
            t = f / fps
            while idx < len(steps) and steps[idx][1] <= t:
                idx += 1
            if idx < len(steps) and steps[idx][0] <= t:
                data = steps[idx][2].tobytes()
            else:
                data = blank
            proc.stdin.write(data)
        proc.stdin.close()
    except (BrokenPipeError, OSError):
        pass
    if proc.wait(timeout=900) != 0:
        from core.export_errors import plain_export_error
        raise RuntimeError(plain_export_error(getattr(result,"stderr",""), "burning captions"))
    return str(output_path)


# --- Pill captions (ClipCut style, 2026-12-16) -----------------------
# Lowercase word pills, active word blue pill. PIL image overlay so
# Windows = VM pixels and text NEVER overflows edges (font shrinks
# to fit 88% width, phrase max 4 words).

def _pill_font(size):
    from PIL import ImageFont
    for cand in (Path(__file__).resolve().parent.parent
                 / "assets" / "fonts" / "DejaVuSans-Bold.ttf",):
        if cand.is_file():
            return ImageFont.truetype(str(cand), int(size))
    return ImageFont.load_default()


def render_pill_caption_png(phrase, spoken_index, width=1080,
                            height=1920, centre_y_ratio=0.74):
    from PIL import Image, ImageDraw
    scale = width / 1080.0
    texts = [str(w["text"]).strip().lower() for w in phrase]
    urdu = contains_urdu_script(" ".join(texts))
    size = int(54 * scale)
    while size > 14:
        font = _urdu_pil_font(size) if urdu else _pill_font(size)
        pad_x, gap = int(size * 0.55), int(size * 0.28)
        widths = [_rtl.text_width(font, t) + pad_x * 2
                  for t in texts]
        total = sum(widths) + gap * (len(texts) - 1)
        if total <= width * 0.88:
            break
        size -= 4
    pill_h = int(size * 1.65)
    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    cy = int(height * centre_y_ratio)
    order = list(range(len(texts)))
    if urdu:
        order.reverse()  # first spoken word rightmost
    x = (width - total) / 2
    for idx in order:
        text, wdt = texts[idx], widths[idx]
        active = idx == spoken_index
        fill = (37, 99, 235, 255) if active else (255, 255, 255, 235)
        draw.rounded_rectangle([x, cy - pill_h / 2, x + wdt,
                                cy + pill_h / 2],
                               radius=pill_h // 2, fill=fill)
        _rtl.draw_text(draw, (x + wdt / 2, cy), text, font,
                       (255, 255, 255, 255) if active
                       else (15, 23, 42, 255), anchor="mm")
        x += wdt + gap
    return img


def pill_caption_steps(words, width=1080, height=1920):
    phrases, cur = [], []
    for w in words or []:
        cur.append(w)
        if len(cur) >= 4 or str(w["text"]).rstrip().endswith((".", "?", "!")):
            phrases.append(cur); cur = []
    if cur:
        phrases.append(cur)
    steps = []
    for phrase in phrases:
        for idx, word in enumerate(phrase):
            start = float(word["start"])
            end = float(phrase[idx + 1]["start"]) if idx + 1 < len(phrase) \
                else float(word["end"]) + 0.12
            steps.append((start, max(end, start + 0.2),
                          render_pill_caption_png(phrase, idx, width, height)))
    return steps


def burn_pill_captions_image(input_path, words, output_path):
    """Burn pill captions via one transparent overlay stream."""
    width, height = 1080, 1920
    try:
        probe = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=width,height", "-of", "csv=p=0",
             str(input_path)], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
        parts = probe.stdout.strip().split(",")
        if len(parts) == 2:
            width, height = int(parts[0]), int(parts[1])
    except Exception:
        pass
    steps = pill_caption_steps(words, width, height)
    if not steps:
        raise RuntimeError("No caption words.")
    fps, total = 12, max(e for _s, e, _i in steps)
    cmd = ["ffmpeg", "-y", "-v", "error", "-i", str(input_path),
           "-f", "rawvideo", "-pix_fmt", "rgba", "-s",
           "%dx%d" % (width, height), "-r", str(fps), "-i", "-",
           "-filter_complex", "[0:v][1:v]overlay=0:0:eof_action=pass[v]",
           "-map", "[v]", "-map", "0:a?", "-c:v", "libx264",
           "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
           "-c:a", "copy", "-shortest", str(output_path)]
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
            proc.stdin.write(steps[idx][2].tobytes()
                             if idx < len(steps) and steps[idx][0] <= t
                             else blank)
        proc.stdin.close()
    except (BrokenPipeError, OSError):
        pass
    if proc.wait(timeout=900) != 0:
        from core.export_errors import plain_export_error
        raise RuntimeError(plain_export_error(getattr(result,"stderr",""), "burning captions"))
    return str(output_path)
