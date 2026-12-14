"""Doodle page: line splitting, pose pick, template render,
export plan, page/nav wiring (Haroon 2026-12-14)."""
import os
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from core import doodle  # noqa: E402

WEB = os.path.join(os.path.dirname(__file__), "..", "web")
CODE = os.path.join(os.path.dirname(__file__), "..")


def _words(text, step=0.5, start=0.0):
    return [{"word": w, "start": start + i * step,
             "end": start + i * step + 0.4}
            for i, w in enumerate(text.split())]


def test_split_lines_gap_and_max_words():
    words = _words("hai tamanna hamein tumhein") + \
        _words("dulhan banayein ghar mein", start=5.0)
    lines = doodle.split_lines(words)
    assert len(lines) == 2
    assert lines[0]["text"] == "hai tamanna hamein tumhein"
    assert lines[1]["start"] == 5.0
    long_line = doodle.split_lines(_words(" ".join(["lafz"] * 15)))
    assert all(len(l["words"]) <= 7 for l in long_line)


def test_auto_pose_sentiment():
    assert doodle.auto_pose("mujhe tumse pyaar hai") == "love"
    assert doodle.auto_pose("gussa kyun ho tum") == "angry"
    assert doodle.auto_pose("rona aa raha hai") == "sad"
    assert doodle.auto_pose("kuch bhi") in doodle.POSES


def test_retime_edited_line():
    line = doodle.split_lines(_words("hai tamanna hamein"))[0]
    edited = doodle.retime_line(dict(line, text="meri tamanna hai"))
    assert [w["word"] for w in edited["words"]] == \
        ["meri", "tamanna", "hai"]
    assert edited["words"][0]["start"] == line["start"]


def test_templates_render_dimensions():
    line = doodle.split_lines(
        _words("hai tamanna hamein tumhein dulhan"))[0]
    expected = {"doodle_paper": (1080, 1920),
                "blob_shayari": (1080, 1080),
                "kinetic_type": (1080, 1920),
                "couple_cartoon": (1080, 1920),
                "typography_collage": (1920, 1080)}
    for template, size in expected.items():
        img = doodle.render_frame(template, line, 3)
        assert img.size == size, template
        img2 = doodle.render_frame(template, line, 5, "9:16")
        assert img2.size == (1080, 1920)


def test_frame_plan_word_by_word():
    lines = doodle.split_lines(_words("hai tamanna hamein"))
    plan = doodle.frame_plan(lines, 3.0)
    assert [p[1] for p in plan] == [1, 2, 3]
    assert plan[-1][3] == 3.0
    assert all(p[3] > p[2] for p in plan)


def test_export_mock_ffmpeg(tmp_path, monkeypatch):
    calls = {}

    def fake_run(cmd, capture_output, text):
        calls["cmd"] = cmd
        open(cmd[-1], "wb").write(b"fake-mp4")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(doodle.subprocess, "run", fake_run)
    lines = doodle.split_lines(_words("hai tamanna hamein"))
    out = doodle.export_doodle(
        "song.mp3", lines, "doodle_paper", None,
        tmp_path / "out.mp4", duration=2.0)
    assert os.path.isfile(out)
    assert "concat" in calls["cmd"] and "song.mp3" in calls["cmd"]


def test_page_and_nav_wiring():
    html = open(os.path.join(WEB, "doodle.html"),
                encoding="utf-8").read()
    for marker in ("doodleFile", "doodleTemplate", "doodleLines",
                   "doodleExportBtn", 'href="/doodle"'):
        assert marker in html, marker
    for page in ("index", "main", "download", "create", "islamic",
                 "batch", "crop", "history", "settings"):
        page_html = open(os.path.join(WEB, page + ".html"),
                         encoding="utf-8").read()
        assert 'href="/doodle"' in page_html, page
    server = open(os.path.join(CODE, "server.py"),
                  encoding="utf-8").read()
    assert '"/api/doodle/lyrics"' in server
    assert '"/api/doodle/export"' in server
    assert '"/doodle"' in server
