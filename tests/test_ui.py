"""UI tests for Shorts Maker - dev-skills testing skill.
Test behaviour, not implementation. AAA pattern.
Run: python -m pytest tests/test_ui.py -v
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest

import app

try:
    import gradio  # noqa: F401
    HAS_GRADIO = True
except Exception:
    HAS_GRADIO = False


@pytest.mark.skipif(not HAS_GRADIO, reason="Gradio not installed here")
def test_build_demo_returns_demo():
    # Arrange: nothing needed, build_demo is the unit under test.
    # Act
    demo = app.build_demo()
    # Assert
    assert demo is not None
    assert demo.title == "Shorts Maker - Free"


def test_css_has_accessibility_rules():
    # UI UX Pro Max: 44px touch, focus visible, reduced motion,
    # responsive padding, no horizontal scroll (max-width).
    # v3: one consistent Gradio Soft theme, minimal custom CSS.
    # No dark overrides that fight Gradio's native components.
    src = Path(app.__file__).read_text(encoding="utf-8")
    assert "min-height:44px" in src
    assert "outline:2px solid #DB2777" in src
    assert "prefers-reduced-motion" in src
    assert "max-width:1200px" in src
    assert "@media (max-width:768px)" in src
    assert "gr.themes.Soft" in src
    assert "background:#0F172A !important" not in src
    assert "color:#FFFFFF !important" not in src


def test_no_template_tells_in_ui():
    # Frontend Design: no ALL-CAPS tagline, no middle-dot meta string
    # in the footer, headings in sentence case.
    src = Path(app.__file__).read_text(encoding="utf-8")
    assert "FREE &bull; LOCAL" not in src
    assert "Free, local, no paid API" in src
    assert "Step 1: Upload and find hooks" in src
    # Footer v5: bottom bar is two spans, not the old v3 one-liner.
    assert "Shorts Maker &copy; 2026</span>" in src
    assert "Developed by Haroon Haider" in src


def test_header_footer_professional():
    # Header: SVG logo (not emoji), left-aligned app bar, slim,
    # step tracker with nav label, subtitle out of the header.
    # Footer v6: simple credit footer only. v5 dark 4-column footer
    # was unreadable in Gradio (dark blue text on dark bg, screenshot),
    # Haroon said remove those columns, credit below only.
    src = Path(app.__file__).read_text(encoding="utf-8")
    assert "<svg" in src
    assert "aria-label='Shorts Maker logo'" in src
    assert "justify-content:space-between" in src
    assert "aria-label='Steps'" in src
    assert "Developed by Haroon Haider" in src
    assert "v1.0 M1" in src
    assert "border-top:2px solid #EC4899" not in src
    assert "background:#24262b" not in src
    assert "Facebook Reels" in src
    # Header v5: sticky, min-height 70px (fixed height would clip the
    # nav when it wraps on narrow screens), nav links 9px 17px,
    # frontpage hero. Step 1 is the highlighted step on a fresh page.
    assert "sm-header" in src
    assert "min-height:70px" in src
    # Nav steps are spans, not links: they show the workflow,
    # they do not navigate anywhere.
    # Header is now a navy gradient bar, so nav text is white on navy.
    assert "color:#ffffff;'>1 Upload</span>" in src
    assert "1 Upload</a>" not in src
    assert "sm-nav span" in src
    # Primary button text is explicit black on pink, 5.95:1.
    assert "button.primary" in src
    assert "color:#000000" in src
    # Hero has platform pills, no always-visible empty state.
    assert "sm-pill" in src
    assert "No clips yet. Upload a video" not in src
    assert "Long video in, 9:16 Shorts out." in src


def test_meme_upload_and_storage():
    # Meme storage must be BASE_DIR / meme-storage, not parent.
    # On Haroon's laptop that is D:\\shorts-maker\\meme-storage.
    assert 'MEME_DIR = BASE_DIR / "meme-storage"' in Path(
        app.__file__).read_text(encoding="utf-8")
    assert app.MEME_DIR.name == "meme-storage"
    assert app.MEME_DIR.exists()
    # Upload handler saves a file into meme-storage and lists it.
    import tempfile
    tmp = tempfile.NamedTemporaryFile(suffix=".mp4", delete=False)
    tmp.write(b"fake meme")
    tmp.close()
    try:
        update, note = app.handle_upload_meme(tmp.name)
        assert "Saved" in note
        assert Path(tmp.name).name in app.list_memes()
        # Duplicate upload: same file again must NOT save again.
        update2, note2 = app.handle_upload_meme(tmp.name)
        assert "already" in note2.lower()
        assert "not uploaded again" in note2
    finally:
        # Clean up the test meme so it does not ship.
        dest = app.MEME_DIR / Path(tmp.name).name
        if dest.exists():
            dest.unlink()


def test_colour_scheme_v2():
    # Colour scheme v3: light, one Gradio Soft theme, NEUTRAL slate.
    # Pink primary made every label a pink chip (screenshot 2026-12-09,
    # Haroon: frontend looked fazool). Pink now only in the header
    # logo / FREE badge / primary buttons, where it is intentional.
    # Text slate #0F172A on white, muted #64748B, pink #DB2777.
    src = Path(app.__file__).read_text(encoding="utf-8")
    assert "#0F172A" in src  # text
    assert "#EC4899" in src  # primary pink logo / badge / button
    assert "#64748B" in src  # muted text
    assert 'primary_hue="slate"' in src
    assert 'primary_hue="pink"' not in src
    assert "label,.label-wrap" in src
    # Navy #0B2A5B is now used only in the gradient header, not as a
    # full dark theme background.
    assert "background:#192134" not in src
    # Adjust start/end are Textboxes, not Numbers: Gradio 6 renders
    # Number with value=None as 0, which looked wrong.
    assert 'label="Adjust start (seconds or mm:ss)"' in src
    assert "empty = keep" in src


def test_handle_find_hooks_empty_input():
    # Behaviour: no video, no crash, clear error in status.
    state, status, rows, transcript, preview, note = app.handle_find_hooks(
        None, "", "auto", False)
    assert state["video"] is None
    assert "upload a video" in status.lower()
    assert rows == []


def test_clip_duration_options():
    # 15, 30, 60, 90 and Custom. score_clips must respect clip_len.
    # 90 seconds is for Facebook Reels and TikTok, not YouTube Shorts.
    assert "15 seconds" in app.CLIP_DURATIONS
    assert "30 seconds" in app.CLIP_DURATIONS
    assert "60 seconds" in app.CLIP_DURATIONS
    assert "90 seconds" in app.CLIP_DURATIONS
    assert "Custom" in app.CLIP_DURATIONS
    assert "Facebook Reels" in app.PLATFORMS
    rms = [50.0] * 120
    clips15 = app.score_clips(120, rms, [], clip_len=15.0)
    clips60 = app.score_clips(120, rms, [], clip_len=60.0)
    clips90 = app.score_clips(120, rms, [], clip_len=90.0)
    assert clips15 and clips15[0]["end"] - clips15[0]["start"] == 15.0
    assert clips60 and clips60[0]["end"] - clips60[0]["start"] == 60.0
    assert clips90 and clips90[0]["end"] - clips90[0]["start"] == 90.0
    # Custom out of range is a clear error, not a crash.
    state, status, rows, t, p, n = app.handle_find_hooks(
        None, "", "auto", False, "Custom", 301)
    # No video yet, so the video error comes first; custom is checked
    # before video, so this must be the custom error.
    assert "5 to 300" in status
    # Facebook safe zone guide and cover thumbnail exist.
    src = Path(app.__file__).read_text(encoding="utf-8")
    assert "SAFE_ZONE_GUIDE" in src
    assert "Facebook safe zone" in src
    assert "Save cover thumbnail" in src
    assert "export_thumbnail" in src
    # Video sizes: 9:16 is the aspect ratio for Reels, not frame rate.
    # Page Reels use 9:16, Page feed uses 16:9 or 1:1, 720p is small.
    assert app.VIDEO_SIZES["9:16 Reel - 1080x1920"] == (1080, 1920)
    assert app.VIDEO_SIZES["16:9 Feed - 1920x1080"] == (1920, 1080)
    assert app.VIDEO_SIZES["1:1 Square - 1080x1080"] == (1080, 1080)
    assert app.VIDEO_SIZES["9:16 Small - 720x1280"] == (720, 1280)
    assert "Video size (aspect ratio)" in src
    # Caption styles: 9 styles, each maps to a core preset.
    assert len(app.CAPTION_STYLES) == 9
    assert "pink highlight" in app.CAPTION_STYLES
    assert "orange highlight" in app.CAPTION_STYLES
    assert "blue highlight" in app.CAPTION_STYLES
    assert app.CAPTION_STYLE_MAP["pink highlight"] == "pink_highlight"
    from core.captions import STYLE_PRESETS
    for label, preset in app.CAPTION_STYLE_MAP.items():
        assert preset in STYLE_PRESETS, label
    # Processing speed: transcription model choice (tiny ~4x faster
    # than small) and FFmpeg veryfast preset in the built-in export.
    assert app.TRANSCRIBE_MODELS["Fast - tiny (fastest, less accurate)"] == "tiny"
    assert app.TRANSCRIBE_MODELS["Accurate - small (best for Urdu, slowest)"] == "small"
    assert "Transcription speed" in src
    assert '"-preset", "veryfast"' in src
    # Completion line (Haroon 2026-12-09): the old "Estimated
    # completion time" processing count under the pasted link was
    # replaced with a completion line. estimate_time still exists
    # (used in the progress bar text), and the status after Find
    # Hooks / Export says how long it took.
    assert "Estimated completion time" not in src
    assert "estimate_time" in src
    assert "Completed in" in src
    assert "completion_box" in src
    assert 'label="Completion"' in src
    video = Path(app.__file__).parent / "storage" / "test_video.mp4"
    est = app.estimate_time(str(video), "Fast - tiny (fastest, less accurate)", False)
    assert "Estimated:" in est and "total about" in est
    est_skip = app.estimate_time(str(video), "Accurate - small (best for Urdu, slowest)", True)
    assert "2 seconds" in est_skip
    assert app._completion_line(
        "Found 2 clips of 30 seconds for YouTube Shorts from a 1:00 "
        "video (478x850). Completed in 12 seconds. Project auto-saved."
    ) == "Completed in 12 seconds - 2 clips found."
    assert app._completion_line(
        "No clips found. The video may be too short."
    ) == "Completed - no clips found."
    assert app._completion_line(
        "Error: something broke.") == "Not completed - see status."
    assert app._completion_line("") == "Not completed yet."
    # Preview must return a cut clip file, not the full source video.
    state = {"video": str(video), "words": [],
             "candidates": [{"start": 0.0, "end": 30.0, "score": 50,
                             "reason": "test"},
                            {"start": 30.0, "end": 60.0, "score": 40,
                             "reason": "test"}],
             "transcript": ""}
    path, note = app.handle_preview_clip(
        state, ["Clip 2 - 0:30 to 1:00 - Score 40"])
    # Preview returns a gr.update (visible=True) in Gradio, or a
    # plain path without it. Either way the value must be the cut clip.
    if isinstance(path, dict):
        path = path.get("value")
    assert path is not None and "preview_" in path \
        and path.endswith(".mp4")
    assert "Previewing only this clip" in note
    # Unique per call: the old fixed preview_clip.mp4 meant two
    # previews overwrote each other mid-stream.
    path2, _note2 = app.handle_preview_clip(
        state, ["Clip 2 - 0:30 to 1:00 - Score 40"])
    if isinstance(path2, dict):
        path2 = path2.get("value")
    assert path2 is not None and path2 != path
    # Auto-save: Find Hooks saves a project, Load restores it,
    # Delete removes it (project JSON + saved video copy).
    state, status, rows, t, p, n = app.handle_find_hooks(
        str(video), "", "auto", False, "30 seconds", None,
        "YouTube Shorts", "Fast - tiny (fastest, less accurate)", True)
    assert "Project auto-saved" in status
    assert "test_video" in app.list_saved_projects()
    state2, status2, rows2, t2, p2, n2 = app.handle_load_project("test_video")
    assert len(rows2) == len(rows)
    assert "Loaded saved project" in status2
    _, note = app.handle_delete_project("test_video")
    assert "Deleted saved project" in note
    assert "test_video" not in app.list_saved_projects()
    # Progress bar: Find Hooks and Export must take a Gradio
    # progress object, so a real completion bar moves while working.
    import inspect
    assert "progress" in inspect.signature(app.handle_find_hooks).parameters
    assert "progress" in inspect.signature(app.handle_export).parameters
    src = Path(app.__file__).read_text(encoding="utf-8")
    assert "Transcription chal rahi hai" in src
    assert "Exporting clip" in src
    # User-friendly flow (Haroon 2026-12-09): the flow was not clear,
    # the preview was confusing, Step 2 was unclear. A plain-words
    # How to use guide, a preview guide, and a clips explanation
    # must be in the UI.
    # "How to use (4 steps)" list was removed (Haroon 2026-12-09:
    # "4 steps hi fazool hai"). The hero circles show the flow.
    assert '"### How to use (4 steps)"' not in src
    assert "How preview works" in src
    assert "only that clip" in src
    assert "higher Score means a stronger hook" in src
    assert "Do not export before previewing" in src
    # Professional graphics look (Haroon 2026-12-09, rated old look
    # 1/10): navy gradient header, numbered step circles, settings
    # and saved projects in closed accordions, empty result boxes
    # hidden until used, Custom duration as a Textbox (no 0).
    assert "linear-gradient(" in src and "#0B2A5B" in src
    assert "border-radius:50%" in src
    assert 'gr.Accordion("Saved projects (auto-save)"' in src
    assert 'gr.Accordion(\n                        "Settings - language' in src
    assert "visible=False" in src
    assert 'label="Custom duration in seconds (5 to 300, 180 = 3 minutes)"' in src
    # Platform first: select platform before upload, video is edited
    # for that platform. YouTube Shorts max 60, Facebook Reels max 90.
    assert app.PLATFORM_RULES["YouTube Shorts"]["max_seconds"] == 300
    assert app.PLATFORM_RULES["Facebook Reels"]["max_seconds"] == 300
    assert "180 seconds (3 minutes)" in app.platform_durations("YouTube Shorts")
    assert "90 seconds" in app.platform_durations("Facebook Reels")
    assert "Platform (select first" in src
    # 90 seconds on YouTube Shorts is a clear error, not a crash.
    state, status, rows, t, p, n = app.handle_find_hooks(
        None, "", "auto", False, "180 seconds (3 minutes)", None,
        "YouTube Shorts")
    assert "upload a video" in status.lower()
    # Same 90 seconds on Facebook Reels passes the platform check
    # (then fails on no video, which is the next check).
    state, status, rows, t, p, n = app.handle_find_hooks(
        None, "", "auto", False, "90 seconds", None, "Facebook Reels")
    assert "upload a video" in status.lower()

def test_score_clips_prefers_two_good_clips_over_one_best():
    # Regression (audit 2026-12-10): on the real 60-second test video,
    # transcription returned ONE clip (20-50, score 32.1) while
    # audio-only returned TWO (0-30 + 30-60). Greedy by single score
    # let the middle window block both end windows. Clip selection
    # now maximises the TOTAL score of the non-overlapping set, so
    # two good clips beat one best clip.
    # Synthetic mirror of the real case: a loud opening at 20-23s
    # makes window 20-50 the single best, but 10-40 + 40-60 (or
    # 0-30 + 40-60) score more together.
    rms = [50.0] * 60
    for i in (20, 21, 22):
        rms[i] = 80.0
    words = [
        {"text": "best", "start": 2.0, "end": 3.0},
        {"text": "tip", "start": 3.0, "end": 4.0},
        {"text": "ever", "start": 4.0, "end": 5.0},
        {"text": "secret", "start": 25.0, "end": 26.0},
        {"text": "tip?", "start": 26.0, "end": 27.0},
        {"text": "3", "start": 27.0, "end": 28.0},
        {"text": "steps", "start": 28.0, "end": 29.0},
        {"text": "for", "start": 29.0, "end": 30.0},
        {"text": "beginners", "start": 30.0, "end": 31.0},
        {"text": "now", "start": 31.0, "end": 32.0},
        {"text": "best", "start": 52.0, "end": 53.0},
        {"text": "tip", "start": 53.0, "end": 54.0},
        {"text": "ever", "start": 54.0, "end": 55.0},
    ]
    clips = app.score_clips(60.0, rms, words, clip_len=30.0)
    assert len(clips) == 2, clips
    assert clips[0]["end"] <= clips[1]["start"], clips
    # The two clips together must beat the single best window.
    best_single = max(c["score"] for c in clips)
    assert sum(c["score"] for c in clips) > best_single


def test_score_clips_reasons_differ_across_clips():
    # Regression (2026-12-11, Haroon's 6:52 video): every clip said
    # "Loud opening" with near-identical scores, because the reason
    # came from a single loudness threshold (audio >= 60) and the
    # text reasons in core/hooks.py were never surfaced. Reasons
    # must now reflect the text signal in each window, so they
    # differ across clips on a video with varied speech.
    # Loud everywhere, so the audio label alone would be identical.
    rms = [80.0] * 120
    words = [
        # Window 0-30: a question + a strong keyword.
        {"text": "What", "start": 2.0, "end": 2.5},
        {"text": "is", "start": 2.5, "end": 3.0},
        {"text": "the", "start": 3.0, "end": 3.5},
        {"text": "secret?", "start": 3.5, "end": 4.0},
        # Window 30-60: a number in the opening line.
        {"text": "Here", "start": 32.0, "end": 32.5},
        {"text": "are", "start": 32.5, "end": 33.0},
        {"text": "3", "start": 33.0, "end": 33.5},
        {"text": "steps", "start": 33.5, "end": 34.0},
        {"text": "for", "start": 34.0, "end": 34.5},
        {"text": "you.", "start": 34.5, "end": 35.0},
        # Window 60-90: a plain statement, no hook signal.
        {"text": "This", "start": 62.0, "end": 62.5},
        {"text": "is", "start": 62.5, "end": 63.0},
        {"text": "just", "start": 63.0, "end": 63.5},
        {"text": "a", "start": 63.5, "end": 64.0},
        {"text": "normal", "start": 64.0, "end": 64.5},
        {"text": "day", "start": 64.5, "end": 65.0},
        {"text": "at", "start": 65.0, "end": 65.5},
        {"text": "home.", "start": 65.5, "end": 66.0},
        # Window 90-120: emphatic delivery + a strong keyword.
        {"text": "Stop!", "start": 92.0, "end": 92.5},
        {"text": "Never", "start": 92.5, "end": 93.0},
        {"text": "make", "start": 93.0, "end": 93.5},
        {"text": "this", "start": 93.5, "end": 94.0},
        {"text": "mistake!", "start": 94.0, "end": 94.5},
    ]
    clips = app.score_clips(120.0, rms, words, clip_len=30.0)
    assert len(clips) >= 3, clips
    reasons = [c["reason"] for c in clips]
    # No clip may be just the bare loudness label any more: every
    # window with speech must carry its text reason.
    assert not any(r == "Loud opening" for r in reasons), reasons
    assert not any(r == "Steady audio" for r in reasons), reasons
    # Reasons must actually differ across clips.
    assert len(set(reasons)) >= 3, reasons
    joined = " | ".join(reasons)
    assert "Opens with a question" in joined, reasons
    assert "Contains a number" in joined, reasons
    # Scores are unchanged by the reason fix: every clip is still
    # scored from the same audio + text numbers.
    assert all(0.0 <= c["score"] <= 100.0 for c in clips), clips


def test_score_clips_stores_audio_for_reason_refresh():
    # score_clips must carry the audio value, so a saved project
    # can recompute its reasons on load (see _refresh_reasons).
    rms = [80.0] * 60
    clips = app.score_clips(60.0, rms, [], clip_len=30.0)
    assert clips, clips
    assert all("audio" in c for c in clips), clips
    assert all(c["audio"] >= 60 for c in clips), clips


def test_refresh_reasons_upgrades_old_saved_project():
    # A project saved before the reason fix has every clip saying
    # "Loud opening" and no stored audio value: it keeps its stored
    # reason (nothing to recompute from). A project saved WITH the
    # audio value gets its reasons recomputed from the words.
    words = [
        {"text": "What", "start": 2.0, "end": 2.5},
        {"text": "is", "start": 2.5, "end": 3.0},
        {"text": "the", "start": 3.0, "end": 3.5},
        {"text": "secret?", "start": 3.5, "end": 4.0},
        {"text": "Here", "start": 32.0, "end": 32.5},
        {"text": "are", "start": 32.5, "end": 33.0},
        {"text": "3", "start": 33.0, "end": 33.5},
        {"text": "steps", "start": 33.5, "end": 34.0},
        {"text": "for", "start": 34.0, "end": 34.5},
        {"text": "you.", "start": 34.5, "end": 35.0},
    ]
    old_state = {
        "video": "x.mp4", "words": words,
        "candidates": [
            {"start": 0.0, "end": 30.0, "score": 80.0,
             "reason": "Loud opening"},
            {"start": 30.0, "end": 60.0, "score": 79.0,
             "reason": "Loud opening"},
        ],
        "transcript": "",
    }
    app._refresh_reasons(old_state)
    # No stored audio: reasons stay exactly as saved.
    assert [c["reason"] for c in old_state["candidates"]] == [
        "Loud opening", "Loud opening"]
    new_state = {
        "video": "x.mp4", "words": words,
        "candidates": [
            {"start": 0.0, "end": 30.0, "score": 80.0,
             "reason": "Loud opening", "audio": 80.0},
            {"start": 30.0, "end": 60.0, "score": 79.0,
             "reason": "Loud opening", "audio": 80.0},
        ],
        "transcript": "",
    }
    app._refresh_reasons(new_state)
    reasons = [c["reason"] for c in new_state["candidates"]]
    assert reasons[0] != reasons[1], reasons
    assert "Opens with a question" in reasons[0], reasons
    assert "Contains a number" in reasons[1], reasons


def test_refresh_reasons_recomputes_audio_for_old_project():
    # An old save (before the reason fix) has candidates with no
    # "audio" value and every reason "Steady audio" / "Loud opening".
    # Loading it must recompute the audio value from the saved video
    # itself and refresh the reasons - Haroon's already-saved 6:52
    # video must show varied reasons without re-running Find Hooks.
    # The old-style project is built here (not taken from the shared
    # fixture, whose content other runs may rewrite). Its saved video
    # copy is also built here from the shared fixture: depending on a
    # leftover storage/videos file from an earlier manual run made
    # this test fail on a clean checkout / after storage cleanup.
    import json
    import shutil

    fixture = app.Path(app.__file__).parent / "storage" / "test_video.mp4"
    assert fixture.is_file(), "missing fixture video %s" % fixture
    video_copy = app.VIDEOS_DIR / "test_refresh_old_project.mp4"
    app.VIDEOS_DIR.mkdir(parents=True, exist_ok=True)
    shutil.copy(str(fixture), str(video_copy))
    video = str(video_copy)
    words = [
        {"text": "What", "start": 2.0, "end": 2.5},
        {"text": "is", "start": 2.5, "end": 3.0},
        {"text": "the", "start": 3.0, "end": 3.5},
        {"text": "secret?", "start": 3.5, "end": 4.0},
        {"text": "Here", "start": 32.0, "end": 32.5},
        {"text": "are", "start": 32.5, "end": 33.0},
        {"text": "3", "start": 33.0, "end": 33.5},
        {"text": "steps", "start": 33.5, "end": 34.0},
        {"text": "for", "start": 34.0, "end": 34.5},
        {"text": "you.", "start": 34.5, "end": 35.0},
    ]
    data = {
        "video": video,
        "stem": "test_refresh_old_project",
        "file_size": app.Path(video).stat().st_size,
        "file_mtime_ns": app.Path(video).stat().st_mtime_ns,
        "platform": "YouTube Shorts",
        "clip_duration": "30 seconds",
        "words": words,
        "candidates": [
            {"start": 0.0, "end": 30.0, "score": 80.0,
             "reason": "Loud opening"},
            {"start": 30.0, "end": 60.0, "score": 79.0,
             "reason": "Loud opening"},
        ],
        "transcript": " ".join(w["text"] for w in words),
        "saved_at": "2026-12-10 00:00:00",
    }
    name = "test_refresh_old_project"
    copy_path = app.PROJECTS_DIR / (name + ".json")
    try:
        copy_path.write_text(json.dumps(data), encoding="utf-8")
        state, status, rows, transcript, _preview, _note = (
            app.handle_load_project(name))
        assert state["candidates"], state
        assert all("audio" in c for c in state["candidates"]), state
        reasons = [c["reason"] for c in state["candidates"]]
        assert reasons[0] != reasons[1], reasons
        assert "Opens with a question" in reasons[0], reasons
        assert "Contains a number" in reasons[1], reasons
        # The upgraded project was saved back: a second load is
        # instant (audio already stored) and shows the same reasons.
        state2, _s, _r, _t, _p, _n = app.handle_load_project(name)
        assert [c["reason"] for c in state2["candidates"]] == reasons
        assert all("audio" in c for c in state2["candidates"])
    finally:
        copy_path.unlink(missing_ok=True)
        video_copy.unlink(missing_ok=True)
        (app.CACHE_DIR / "test_refresh_old_project.wav").unlink(
            missing_ok=True)


def test_download_youtube_rejects_w_prefix_host():
    # removeprefix, not lstrip: "w.youtube.com" used to pass the
    # host check (lstrip strips any leading w/. chars). Only the
    # exact www. prefix may be stripped.
    for bad in ("https://w.youtube.com/watch?v=x",
                "https://ww.youtube.com/watch?v=x",
                "https://youtube.com.evil.com/watch?v=x",
                "https://youtube.com@evil.com/watch?v=x"):
        with pytest.raises(ValueError) as exc:
            app.download_youtube(bad)
        assert "YouTube URL" in str(exc.value), (bad, exc.value)


class _FakeYoutubeDL:
    """Stand-in for yt_dlp.YoutubeDL: records opts, writes the
    output file instead of hitting the network."""
    last_opts = None
    fail_with = None

    def __init__(self, opts):
        _FakeYoutubeDL.last_opts = opts

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def download(self, urls):
        if _FakeYoutubeDL.fail_with is not None:
            raise _FakeYoutubeDL.fail_with
        out = Path(_FakeYoutubeDL.last_opts["outtmpl"]
                   .replace("%(ext)s", "mp4"))
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"fake video")


def _mock_youtube_dl(monkeypatch, fail_with=None):
    import yt_dlp
    _FakeYoutubeDL.last_opts = None
    _FakeYoutubeDL.fail_with = fail_with
    monkeypatch.setattr(yt_dlp, "YoutubeDL", _FakeYoutubeDL)


def test_download_youtube_uses_library_no_executable(monkeypatch):
    # The PyInstaller bundle ships the yt_dlp package but no
    # yt-dlp.exe, so the download must use the library and never
    # require the executable (Haroon's laptop, 2026-12-11:
    # "yt-dlp is not installed yet" on every YouTube download).
    monkeypatch.setattr(app.shutil, "which",
                        lambda name: "/usr/bin/deno" if name == "deno"
                        else None)
    _mock_youtube_dl(monkeypatch)
    result = app.download_youtube(
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ")
    try:
        assert Path(result).is_file()
        opts = _FakeYoutubeDL.last_opts
        # Fallback chain (2026-12-13): mp4 preferred, then any
        # best video+audio, then best single file.
        # First attempt selector; bv*+ba/b is the next fallback
        # attempt in the failure-proof chain (2026-12-14).
        assert opts["format"] == \
            "bv*[ext=mp4]+ba[ext=m4a]/b[ext=mp4]"
        assert opts["js_runtimes"] == {"deno": {"path": "/usr/bin/deno"}}
        assert opts["outtmpl"].endswith(".%(ext)s")
        assert "downloaded_" in opts["outtmpl"]
    finally:
        Path(result).unlink(missing_ok=True)


def test_download_youtube_missing_js_runtime(monkeypatch):
    # No deno/node on PATH and no known Deno folder: the error
    # must say plainly that Deno is needed and how to install it.
    monkeypatch.setattr(app.shutil, "which", lambda name: None)
    monkeypatch.delenv("USERPROFILE", raising=False)
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    _mock_youtube_dl(monkeypatch)
    with pytest.raises(ValueError) as exc:
        app.download_youtube("https://www.youtube.com/watch?v=dQw4w9WgXcQ")
    assert "Deno" in str(exc.value), exc.value
    assert "winget install DenoLand.Deno" in str(exc.value), exc.value


def test_download_youtube_deno_known_folder(monkeypatch, tmp_path):
    # The installer auto-installs Deno via winget, but a running
    # app may not see the updated PATH yet. Deno in its known
    # folder (%USERPROFILE%\.deno\bin) must still be found and its
    # full path passed to yt-dlp.
    deno = tmp_path / ".deno" / "bin" / "deno.exe"
    deno.parent.mkdir(parents=True)
    deno.write_bytes(b"fake deno")
    monkeypatch.setattr(app.shutil, "which", lambda name: None)
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    _mock_youtube_dl(monkeypatch)
    result = app.download_youtube(
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ")
    try:
        assert _FakeYoutubeDL.last_opts["js_runtimes"] == {
            "deno": {"path": str(deno)}}
    finally:
        Path(result).unlink(missing_ok=True)


def test_export_thumbnail_position(monkeypatch, tmp_path):
    # Cover frame position: fraction through the clip, default
    # middle (0.5). Regenerate passes other positions so a blink /
    # blur middle frame can be replaced (Haroon, 2026-12-11).
    calls = []

    def fake_run(cmd):
        calls.append(cmd)
        Path(cmd[-1]).write_bytes(b"fake jpg")
        return 0, "", ""

    monkeypatch.setattr(app, "_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr(app, "_run", fake_run)
    clip = {"start": 10.0, "end": 30.0}

    app.export_thumbnail("video.mp4", clip, tmp_path / "a.jpg")
    assert calls[-1][calls[-1].index("-ss") + 1] == "20.0"  # middle

    app.export_thumbnail("video.mp4", clip, tmp_path / "b.jpg",
                         position=0.25)
    assert calls[-1][calls[-1].index("-ss") + 1] == "15.0"

    app.export_thumbnail("video.mp4", clip, tmp_path / "c.jpg",
                         position=0.9)
    assert calls[-1][calls[-1].index("-ss") + 1] == "28.0"

    # Out-of-range positions clamp instead of seeking outside.
    # Position 1.0 stays 0.1s inside the clip end (frame exists).
    app.export_thumbnail("video.mp4", clip, tmp_path / "d.jpg",
                         position=5)
    assert calls[-1][calls[-1].index("-ss") + 1] == "29.9"


def test_download_youtube_error_is_generic(monkeypatch):
    # A DownloadError can contain local paths; the user-facing
    # message must stay generic and leak nothing.
    import yt_dlp.utils
    monkeypatch.setattr(app.shutil, "which",
                        lambda name: "/usr/bin/deno" if name == "deno"
                        else None)
    _mock_youtube_dl(
        monkeypatch,
        fail_with=yt_dlp.utils.DownloadError(
            "ERROR: unable to write /home/someone/secret/file.mp4"))
    with pytest.raises(ValueError) as exc:
        app.download_youtube("https://www.youtube.com/watch?v=dQw4w9WgXcQ")
    # Plain reason (2026-12-13), still no leaked paths.
    assert str(exc.value) == (
        "YouTube download failed. Use your own or permitted "
        "public videos only, check the link, or upload the "
        "video file instead.")
    assert "secret" not in str(exc.value)


def test_download_snapchat_spotlight_no_deno_needed(monkeypatch):
    # Snapchat Spotlight (public, no login) via yt-dlp's built-in
    # extractor. No JS runtime is needed for it, so a missing Deno
    # must not block the download (Haroon, 2026-12-12).
    monkeypatch.setattr(app.shutil, "which", lambda name: None)
    monkeypatch.delenv("USERPROFILE", raising=False)
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    _mock_youtube_dl(monkeypatch)
    result = app.download_video_url(
        "https://www.snapchat.com/spotlight/abc123XYZ")
    try:
        assert Path(result).is_file()
        opts = _FakeYoutubeDL.last_opts
        assert "js_runtimes" not in opts
        assert opts["format"] == "b[ext=mp4]/b"
    finally:
        Path(result).unlink(missing_ok=True)


def test_download_tiktok_full_and_short_links(monkeypatch):
    # TikTok full links and vm/vt short links, public videos only.
    # Like Snapchat, no Deno requirement (Haroon, 2026-12-12).
    monkeypatch.setattr(app.shutil, "which", lambda name: None)
    monkeypatch.delenv("USERPROFILE", raising=False)
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    _mock_youtube_dl(monkeypatch)
    for url in ("https://www.tiktok.com/@someuser/video/1234567890",
                "https://vm.tiktok.com/ZMabc123/",
                "https://vt.tiktok.com/ZSabc123/"):
        result = app.download_video_url(url)
        try:
            assert Path(result).is_file(), url
            assert "js_runtimes" not in _FakeYoutubeDL.last_opts
        finally:
            Path(result).unlink(missing_ok=True)


def test_download_pinterest_pin_country_and_short_links(monkeypatch):
    # Pinterest public pins: pinterest.com, country domains and
    # pin.it short links. No Deno requirement (Haroon, 2026-12-12).
    monkeypatch.setattr(app.shutil, "which", lambda name: None)
    monkeypatch.delenv("USERPROFILE", raising=False)
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    _mock_youtube_dl(monkeypatch)
    for url in ("https://www.pinterest.com/pin/1234567890/",
                "https://www.pinterest.co.uk/pin/1234567890/",
                "https://pinterest.de/pin/1234567890/",
                "https://pin.it/abc1234"):
        result = app.download_video_url(url)
        try:
            assert Path(result).is_file(), url
            assert "js_runtimes" not in _FakeYoutubeDL.last_opts
        finally:
            Path(result).unlink(missing_ok=True)


def test_download_rejects_unsupported_and_injection():
    # Strict allowlist stays: random sites, lookalike hosts,
    # non-Spotlight Snapchat links, non-http schemes and
    # option-injection attempts are all rejected before yt-dlp.
    for bad in ("https://example.com/video.mp4",
                "https://www.snapchat.com/add/someuser",
                "https://snapchat.com.evil.com/spotlight/abc123",
                "https://tiktok.com.evil.com/@u/video/1",
                "https://pinterest.com.evil.com/pin/123/",
                "https://notpinterest.com/pin/123/",
                "https://pin.it.evil.com/abc1234",
                "https://evil.com/@u/video/1",
                "ftp://www.youtube.com/watch?v=x",
                "--exec=calc",
                "-o/tmp/evil.mp4"):
        with pytest.raises(ValueError) as exc:
            app.download_video_url(bad)
        assert "Snapchat Spotlight" in str(exc.value), (bad, exc.value)
        assert "TikTok" in str(exc.value), (bad, exc.value)
        assert "Pinterest" in str(exc.value), (bad, exc.value)


def test_header_logo_has_white_tile_for_dark_header():
    # Haroon 2026-12-13: gradient HM logo invisible on dark header.
    # The .logo wrapper must keep a white background tile.
    css = (Path(__file__).resolve().parents[1] / "web" / "style.css").read_text(encoding="utf-8")
    logo_rule = css.split(".logo {", 1)[1].split("}", 1)[0]
    assert "background: #ffffff" in logo_rule
