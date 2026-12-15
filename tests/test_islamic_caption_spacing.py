"""Islamic Hadees caption polish (Haroon 2026-12-15): balanced
natural-width block on a subtle band, bold Nastaliq, one
consistent smaller font size (~1.65x the perfect gold reference
footer), gold highlight, no orphan/scattered words. Reference
footer unchanged."""
import re, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import captions as C

SCRIPT = ("ایک ہی عمل کسی کو جنت اور کسی کو جہنم تک لے جا سکتا ہے، "
          "فرق صرف نیت کا ہوتا ہے۔ نبی صلی اللہ علیہ وسلم نے "
          "فرمایا، اعمال کا دارومدار نیتوں پر ہے، اور ہر انسان "
          "کو وہی ملے گا جس کی اس نے نیت کی۔ اس لیے ہر کام سے "
          "پہلے نیت اللہ کے لیے خالص کر لو۔")
REF = "صحیح بخاری، حدیث نمبر 1"

def _words(script=SCRIPT, step=0.55):
    out, t = [], 0.0
    for w in script.split():
        out.append({"text": w, "start": t, "end": t + step})
        t += step
    return out

def _ass(script=SCRIPT):
    words = _words(script)
    return C.generate_ass(words, font_size=58, position="middle",
                          words_per_line=7, reference=REF,
                          duration=words[-1]["end"])

def test_rows_fit_margin_and_gap():
    style = C.style_for(language="ur", font_size=58, text=SCRIPT)
    rows, gap = C._urdu_rows(_words(), style["font_size"], 6)
    assert gap >= 22
    for row in rows:
        total = C._urdu_line_width(row, style["font_size"], gap)
        assert total <= C.URDU_MAX_LINE_WIDTH + 1
        assert len(row) <= 6

def test_positions_inside_margins():
    for line in _ass().splitlines():
        if r"\p1" in line:
            continue  # band/overlay drawings, not word centres
        for x in re.findall(r"\\pos\((\d+),", line):
            assert 40 <= int(x) <= 1040

def test_reference_separate_footer_unchanged():
    ass = _ass()
    assert "Reference" not in ass
    # Exact footer event as before the polish (Haroon: perfect).
    assert ("Dialogue: 1,0:00:00.00,0:00:33.00,Default,,0,0,0,,"
            "{\\an5\\pos(540,1780)\\fs190\\1c&H0000D7FF}"
            + REF) in ass

def test_one_consistent_caption_size_vs_footer():
    sizes = {int(s) for s in re.findall(r"\\fs(\d+)", _ass())}
    caption = sizes - {190}          # 190 = reference footer
    assert len(caption) == 1         # no size jump per sentence
    size = caption.pop()
    assert 1.5 <= size / 190 <= 1.85  # ~1.65x footer, not giant

def test_gold_highlight_one_per_step():
    steps = {}
    for line in _ass().splitlines():
        m = re.match(r"Dialogue: 1,([^,]+),", line)
        if m and REF not in line:
            steps.setdefault(m.group(1), []).append(line)
    assert steps
    for lines in steps.values():
        gold = [l for l in lines if C.URDU_GOLD in l]
        assert len(gold) == 1
        assert "&H0000FFFF" not in "".join(lines)  # no harsh yellow

def test_band_behind_block_natural_width():
    bands = [l for l in _ass().splitlines()
             if r"\p1" in l and r"\fad(200,200)" in l]
    assert len(bands) >= 5
    for band in bands:
        assert band.startswith("Dialogue: 0,")  # under the words
        assert r"\1a&HA6&" in band              # semi-transparent

def test_no_orphan_or_weak_line_breaks():
    words = _words()
    sentences, cur = [], []
    for w in words:
        cur.append(w)
        if w["text"].endswith("۔"):
            sentences.append(cur); cur = []
    for sentence in sentences:
        for rows in C._urdu_chunks(sentence, 307, 7,
                                   single_line=True):
            assert len(rows) == 1  # ONE line (Haroon voice)
            assert len(rows[0]) >= 3

def test_short_line_not_scattered_or_orphaned():
    # Haroon's photo case: زبان اور نظر / کی بھی stretched wide.
    ass = _ass("زبان اور نظر کی بھی حفاظت کرو۔")
    steps = {}
    for line in ass.splitlines():
        m = re.match(r"Dialogue: 1,([^,]+),", line)
        if m and REF not in line:
            steps.setdefault(m.group(1), []).append(line)
    first = next(iter(steps.values()))
    ys = {re.search(r"\\pos\(\d+,(\d+)\)", l).group(1)
          for l in first}
    assert len(ys) == 1  # one line, کی بھی not orphaned
    xs = [int(re.search(r"\\pos\((\d+),", l).group(1))
          for l in first]
    assert max(xs) - min(xs) < 760  # natural width, not stretched

def test_bold_nastaliq_bundled():
    folder = C.fonts_dir()
    assert (folder / "NotoNastaliqUrdu-Bold.ttf").is_file()

def test_server_hadees_size_and_words():
    server = (Path(__file__).resolve().parents[1]
              / "server.py").read_text(encoding="utf-8")
    assert "caption_font_size=58 if islamic_preset" in server
    assert "caption_words_per_line=7 if islamic_preset" in server

def test_phrase_fade_and_centre_position():
    ass = _ass()
    assert r"\fad(200,0)" in ass and r"\fad(0,200)" in ass
    ys = {int(y) for y in re.findall(r"\\pos\(\d+,(\d+)\)", ass)}
    # Caption centre ~43% of 1920, footer stays at 1780.
    assert 830 + 16 in ys and 1780 in ys
