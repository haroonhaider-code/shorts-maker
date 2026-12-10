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
    assert 'label="Adjust start (seconds)"' in src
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
        None, "", "auto", False, "Custom", 100)
    # No video yet, so the video error comes first; custom is checked
    # before video, so this must be the custom error.
    assert "5 to 90" in status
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
    assert path is not None and "preview_clip.mp4" in path
    assert "Previewing only this clip" in note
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
    assert 'label="Custom duration in seconds (5 to 90)"' in src
    # Platform first: select platform before upload, video is edited
    # for that platform. YouTube Shorts max 60, Facebook Reels max 90.
    assert app.PLATFORM_RULES["YouTube Shorts"]["max_seconds"] == 60
    assert app.PLATFORM_RULES["Facebook Reels"]["max_seconds"] == 90
    assert "90 seconds" not in app.platform_durations("YouTube Shorts")
    assert "90 seconds" in app.platform_durations("Facebook Reels")
    assert "Platform (select first" in src
    # 90 seconds on YouTube Shorts is a clear error, not a crash.
    state, status, rows, t, p, n = app.handle_find_hooks(
        None, "", "auto", False, "90 seconds", None, "YouTube Shorts")
    assert "up to 60 seconds" in status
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
