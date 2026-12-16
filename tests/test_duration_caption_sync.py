import sys; sys.path.insert(0, ".")
"""3-min duration + caption sync after silence removal (2026-12-16)."""
import app
from core.effects import remap_words_to_keeps, plan_silence_removal

def test_three_minute_preset_and_custom():
    assert "180 seconds (3 minutes)" in app.CLIP_DURATIONS
    assert "120 seconds (2 minutes)" in app.CLIP_DURATIONS
    assert app.parse_clip_duration("180 seconds (3 minutes)") == 180
    for dur, custom in [("180 seconds (3 minutes)", None), ("Custom", 180), ("Custom", 300)]:
        _s, status, *_ = app.handle_find_hooks(None, "", "auto", False, dur, custom, "YouTube Shorts")
        assert "upload a video" in status.lower(), status
    _s, status, *_ = app.handle_find_hooks(None, "", "auto", False, "Custom", 301)
    assert "5 to 300" in status

def test_caption_remap_after_silence():
    # speech 0-1s, silence 1-4s, speech 4-5s (clip starts at 10s abs)
    keeps = plan_silence_removal(5.0, [(1.0, 4.0)])
    words = [{"start": 10.0, "end": 11.0, "text": "pehla"},
             {"start": 14.0, "end": 15.0, "text": "dusra"}]
    out = remap_words_to_keeps(words, keeps, clip_start=10.0)
    assert out[0]["start"] == 0.0
    # dusra word ab silence ke foran baad aata hai, 4s par nahi
    assert out[1]["start"] < 1.5, out
    assert out[1]["end"] - out[1]["start"] <= 1.15

def test_server_defers_captions_until_after_silence():
    src = open("server.py", encoding="utf-8").read()
    assert "remove_silences_with_map" in src
    assert "_burn_captions_remapped" in src
    assert "caption timing may shift" not in src
