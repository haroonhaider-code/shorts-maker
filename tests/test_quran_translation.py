"""Quran Translation style (Haroon 2026-12-15): header rendering,
word-by-word RTL reveal order, full-line fade, edited-line
retiming, export smoke, page wiring. Hadees stays separate."""
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from core import quran  # noqa: E402

WEB = os.path.join(os.path.dirname(__file__), "..", "web")
CODE = os.path.join(os.path.dirname(__file__), "..")

LINE1 = "اللہ کی رحمت سے مایوس نہ ہو"
LINE2 = "وہ تمام گناہ معاف کر دیتا ہے"


def _lines():
    return quran.lines_from_text(
        LINE1 + "\n" + LINE2, timings=None, duration=8.0)


def _events(ass):
    return [ln for ln in ass.splitlines()
            if ln.startswith("Dialogue:")]


def test_lines_from_text_exact_wording_and_timing():
    lines = _lines()
    assert [ln["text"] for ln in lines] == [LINE1, LINE2]
    assert lines[0]["start"] == 0.0
    assert lines[1]["end"] == 8.0
    assert lines[0]["words"][0]["word"] == "اللہ"


def test_lines_from_text_real_timings_assigned():
    timings = [{"text": w, "start": i * 0.5, "end": i * 0.5 + 0.4}
               for i, w in enumerate((LINE1 + " " + LINE2).split())]
    lines = quran.lines_from_text(LINE1 + "\n" + LINE2, timings, 99)
    assert lines[0]["start"] == 0.0
    assert lines[1]["start"] > lines[0]["end"] - 0.5


def test_bismillah_header_whole_video():
    ass = quran.generate_quran_ass(_lines(), 8.0,
                                   header_mode="bismillah")
    header = [e for e in _events(ass) if quran.BISMILLAH in e]
    assert len(header) == 1
    assert "0:00:00.00,0:00:08.00,Header" in header[0]
    assert "PlayResX: 1080" in ass and "PlayResY: 1920" in ass


def test_surah_header_golden_with_aayat():
    ass = quran.generate_quran_ass(
        _lines(), 8.0, header_mode="surah",
        surah_name="سورة الزمر", aayat="Aayat (53-54)")
    assert "سورة الزمر" in ass and "Aayat (53-54)" in ass
    assert quran.GOLD in ass
    assert quran.BISMILLAH not in ass


def test_word_reveal_rtl_order_and_growth():
    ass = quran.generate_quran_ass(_lines(), 8.0, reveal="word",
                                   colour="yellow")
    line_events = [e for e in _events(ass) if ",Line," in e]
    # First step shows only first word; last step of line 1 shows
    # all its words. First word is rightmost (largest x).
    first_word_events = [e for e in line_events
                         if e.rstrip().endswith("اللہ")]
    assert first_word_events
    xs = {}
    for e in line_events:
        m = re.search(r"\\pos\((\d+),(\d+)\).*\}(.+)$", e)
        if m:
            xs.setdefault(m.group(3), int(m.group(1)))
    words = LINE1.split()
    # RTL: first spoken word rightmost in its row (line may wrap
    # to a second row, so compare within the first row).
    assert xs[words[0]] > xs[words[1]] > xs[words[2]]
    assert quran.COLOURS["yellow"] in ass


def test_fade_mode_full_line_white():
    ass = quran.generate_quran_ass(_lines(), 8.0, reveal="fade",
                                   colour="white")
    line_events = [e for e in _events(ass) if ",Line," in e]
    assert line_events
    assert all("\\fad(350,350)" in e for e in line_events)
    assert quran.COLOURS["white"] in ass
    # Every word present from line start (full line, not reveal).
    starts = {e.split(",")[1] for e in line_events}
    assert len(starts) == 2  # one start per line


def test_edited_line_retiming_keeps_span():
    lines = _lines()
    edited = quran.retime_lines(
        [dict(lines[0], text="اللہ بڑا مہربان ہے"), lines[1]])
    assert [w["word"] for w in edited[0]["words"]] == \
        ["اللہ", "بڑا", "مہربان", "ہے"]
    assert edited[0]["start"] == lines[0]["start"]
    assert edited[0]["end"] == lines[0]["end"]


def test_landscape_size():
    ass = quran.generate_quran_ass(_lines(), 8.0,
                                   size_name="landscape")
    assert "PlayResX: 1920" in ass and "PlayResY: 1080" in ass


def test_export_smoke_gradient_background(tmp_path):
    audio = tmp_path / "voice.wav"
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi",
         "-i", "sine=frequency=220:duration=4", str(audio)],
        check=True)
    out = tmp_path / "quran.mp4"
    path, note = quran.make_quran_video(
        str(audio), quran.lines_from_text(LINE1, None, 4.0),
        str(out), header_mode="surah", surah_name="سورة الزمر",
        aayat="Aayat (53)", reveal="word")
    assert os.path.isfile(path) and os.path.getsize(path) > 10000
    assert "gradient" in note  # never faked as stock
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=width,height",
         "-of", "csv=p=0", str(out)],
        capture_output=True, text=True, check=True)
    assert probe.stdout.strip() == "1080,1920"


def test_page_wiring_hadees_separate():
    html = open(os.path.join(WEB, "islamic.html"),
                encoding="utf-8").read()
    js = open(os.path.join(WEB, "islamic.js"),
              encoding="utf-8").read()
    server = open(os.path.join(CODE, "server.py"),
                  encoding="utf-8").read()
    assert 'id="islamicStyle"' in html
    assert "Quran Translation" in html and "Hadees" in html
    assert 'id="hadeesStyle"' in html and 'id="quranStyle"' in html
    assert 'id="quranAudio"' in html and 'id="quranText"' in html
    assert 'id="quranHeader"' in html and 'id="quranReveal"' in html
    assert "/api/islamic/quran/lines" in js
    assert "/api/islamic/quran/export" in js
    assert '"/api/islamic/quran/lines"' in server
    assert '"/api/islamic/quran/export"' in server
    # Hadees flow untouched.
    assert "islamic_hadees" in js and "generateHadeesBtn" in html
