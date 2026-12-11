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

Urdu font note: Urdu script needs a Nastaliq font, for example
"Noto Nastaliq Urdu". If that font is not installed, FFmpeg will
fall back to the default font and Urdu may render badly. Roman Urdu
uses the normal Latin font.

Windows note: the FFmpeg ass= filter fails with absolute paths
containing C:\\ (for example C:\\Users\\...\\captions.ass). Use a
relative path, or escape it with escape_ass_path() below.
"""

import os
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


def _ass_time(seconds):
    """Seconds (float) to ASS time H:MM:SS.cc ."""
    seconds = max(0.0, float(seconds))
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = int(seconds % 60)
    cs = int(round((seconds - int(seconds)) * 100))
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _srt_time(seconds):
    """Seconds (float) to SRT time HH:MM:SS,mmm ."""
    seconds = max(0.0, float(seconds))
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = int(seconds % 60)
    ms = int(round((seconds - int(seconds)) * 1000))
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _clean_word(word):
    """Escape ASS special characters in one word."""
    text = str(word).strip()
    return text.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}")


def style_for(language=None, preset="yellow_highlight", font_size=None):
    """Return a style dict, with Urdu font when language is Urdu."""
    if preset not in STYLE_PRESETS:
        raise ValueError("Unknown caption preset: " + str(preset))
    style = dict(STYLE_PRESETS[preset])
    if font_size:
        style["font_size"] = int(font_size)
    if language and str(language).lower() in ("ur", "urdu"):
        style["font_name"] = URDU_FONT
    return style


def generate_ass(words, preset="yellow_highlight", font_size=48,
                 position="bottom", language=None):
    """Build an ASS string with word-by-word highlight.

    words: list of dicts {"text": str, "start": float, "end": float}.
    Each line groups words into one dialogue event and uses karaoke
    tags so the current word takes the secondary colour. The
    "word_by_word" preset uses \\kf (karaoke fill): the highlight
    sweeps across the word while it is spoken. The other presets
    use \\k: the whole word flips colour at once.
    Returns the full ASS file content as a string.
    """
    style = style_for(language=language, preset=preset, font_size=font_size)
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

    # Group words into lines: break after 2.5 seconds or 8 words,
    # so a line never gets too long to read.
    lines = []
    current = []
    line_start = float(words[0]["start"])
    for w in words:
        if current and (float(w["start"]) - line_start > 2.5 or len(current) >= 8):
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
    safe = escape_ass_path(ass_path)
    cmd = [
        "ffmpeg", "-y", "-i", str(input_path),
        # Single-quoted inside the filtergraph: a path containing a
        # comma, semicolon or bracket would otherwise split the
        # filter (escape_ass_path handles backslash, colon and
        # quote, but NOT commas). The old unquoted ass={safe} broke
        # on video names like "my,video.mp4".
        "-vf", f"ass='{safe}'",
        "-c:v", "libx264", "-pix_fmt", "yuv420p",
        "-c:a", "copy", str(output_path),
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    if result.returncode != 0:
        raise RuntimeError("Caption burn-in failed. Try again.")
    return str(output_path)
