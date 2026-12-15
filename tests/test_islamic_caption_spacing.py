import re, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import captions as C

SCRIPT = ("ایک ہی عمل کسی کو جنت اور کسی کو جہنم تک لے جا سکتا ہے۔ "
          "فرق صرف نیت کا ہوتا ہے۔")
def _words():
    out, t = [], 0.0
    for w in SCRIPT.split():
        out.append({"text": w, "start": t, "end": t + 0.5}); t += 0.5
    return out

def test_rows_fit_margin_and_gap():
    style = C.style_for(language="ur", font_size=72, text=SCRIPT)
    rows, gap = C._urdu_rows(_words(), style["font_size"], 5)
    assert gap >= 30
    for row in rows:
        total = sum(C._urdu_rendered_width(w["text"], style["font_size"])
                    for w in row) + gap * (len(row) - 1)
        assert total <= C.URDU_MAX_LINE_WIDTH + 1
        assert len(row) <= 5

def test_positions_inside_margins():
    ass = C.generate_ass(_words(), font_size=72, position="middle",
                         words_per_line=5,
                         reference="صحیح بخاری، حدیث نمبر 1", duration=10)
    for x in re.findall(r"\\pos\((\d+),", ass):
        assert 40 <= int(x) <= 1040

def test_reference_separate_footer_no_english_label():
    ass = C.generate_ass(_words(), font_size=72, position="middle",
                         reference="صحیح بخاری، حدیث نمبر 1", duration=10)
    assert "Reference" not in ass
    assert "صحیح بخاری، حدیث نمبر 1" in ass
    assert "Dialogue: 1," in ass

def test_highlight_one_yellow_per_step():
    ass = C.generate_ass(_words(), font_size=72, position="middle",
                         words_per_line=5)
    steps = {}
    for line in ass.splitlines():
        m = re.match(r"Dialogue: 0,([^,]+),", line)
        if m:
            steps.setdefault(m.group(1), []).append(line)
    for lines in steps.values():
        yellow = [l for l in lines if "&H0000FFFF" in l]
        assert len(yellow) == 1
