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


def _urdu_rendered_width(word, font_size):
    return _urdu_word_width(word, font_size) * URDU_RENDER_FACTOR


def _urdu_rows(words, size, max_words):
    """Wrap words into rows fitting URDU_MAX_LINE_WIDTH with a
    real gap between words; never squeeze."""
    gap = max(30.0, size * 0.10)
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


def _urdu_full_line_events(words, style, position, words_per_line=8):
    """Full Urdu line on screen, spoken word yellow (Haroon
    2026-12-14), wrapped to at most 2 rows with proper spacing
    and margins (Haroon 2026-12-15 caption fix). Absolute RTL
    positions keep libass bidi from scrambling word order."""
    sentences, current = [], []
    for w in words:
        current.append(w)
        if str(w["text"]).rstrip().endswith(
                ("۔", ".", "؟", "?", "!")):
            sentences.append(current)
            current = []
    if current:
        sentences.append(current)
    base_y = {"middle": 960, "bottom": 1620}.get(position, 1620)
    if position == "top":
        base_y = 300
    size = int(style["font_size"])
    max_words = max(2, min(int(words_per_line or 8), 6))
    events = []
    for sentence in sentences:
        rows, gap = _urdu_rows(sentence, size, max_words)
        # Display at most 2 rows at a time, chunk by chunk.
        for chunk_start in range(0, len(rows), 2):
            chunk = rows[chunk_start:chunk_start + 2]
            placed = []  # (word, centre_x, y, font_size)
            for row_index, row in enumerate(chunk):
                widths = [_urdu_rendered_width(
                    _clean_word(w["text"]), size) for w in row]
                total = sum(widths) + gap * (len(row) - 1)
                # Auto-fit: shrink font (and positions together)
                # if a row still exceeds the margin budget.
                scale = min(1.0, URDU_MAX_LINE_WIDTH / total) \
                    if total > URDU_MAX_LINE_WIDTH else 1.0
                row_size = max(60, int(size * scale))
                if len(chunk) == 1:
                    y = base_y
                elif position == "bottom":
                    y = base_y + (row_index - 1) * 190
                elif position == "top":
                    y = base_y + row_index * 190
                else:
                    y = base_y + (row_index * 2 - 1) * 105
                cursor = 540 + total * scale / 2
                for w, width in zip(row, widths):
                    placed.append((w, cursor - width * scale / 2,
                                   y, row_size))
                    cursor -= width * scale + gap * scale
            chunk_words = [w for row in chunk for w in row]
            for spoken in chunk_words:
                start = _ass_time(spoken["start"])
                end = _ass_time(spoken["end"])
                for w, centre, y, row_size in placed:
                    colour = (style["secondary_colour"]
                              if w is spoken
                              else style["primary_colour"])
                    events.append(
                        "Dialogue: 0,%s,%s,Default,,0,0,0,,"
                        "{\\an5\\pos(%d,%d)\\fs%d\\1c%s}%s"
                        % (start, end, round(centre), y, row_size,
                           colour, _clean_word(w["text"])))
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


def generate_ass(words, preset="yellow_highlight", font_size=48,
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
            parts.append("{%s%d}%s%s" % (karaoke_tag, dur_cs, _clean_word(w["text"]), sep))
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
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    if result.returncode != 0:
        raise RuntimeError("Caption burn-in failed. Try again.")
    return str(output_path)
