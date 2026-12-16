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

def test_youtube_download_no_login_clients():
    clients = [c[0] for c in app._YOUTUBE_PLAYER_CLIENTS if c]
    for name in ("tv", "web_embedded", "mweb", "android_vr"):
        assert name in clients
    msg = app._plain_download_reason(
        "YouTube", Exception("Sign in to confirm you are not a bot"))
    assert "Login ki zaroorat nahi" in msg
    assert "cookies" not in open("app.py", encoding="utf-8").read().lower().split("cookiesfrombrowser")[0][-200:]

def test_stock_query_fallback_never_dead_end(monkeypatch):
    from core import topic_video as tv
    assert tv.stock_query_variants("قدرت")[0] == "nature"
    calls = []
    def fake_fetch(query, key, count=3):
        calls.append(query)
        if query == "nature":
            return ["/tmp/x.mp4"], None
        return [], "Pixabay has no videos for this topic."
    monkeypatch.setattr(tv, "fetch_pixabay", fake_fetch)
    paths, note = tv.choose_material(
        "قدرت کی خوبصورتی", pixabay_key="k")
    assert paths and "searched: nature" in note and calls[-1] == "nature"
