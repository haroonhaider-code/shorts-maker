"""Role voice selection must apply (Haroon 2026-12-14).

Bug report: changing the role voice dropdown changed nothing,
kept speaking Urdu. Explicit choice must win over auto language
detection in preview and generation; Old Man Auto is never a
female voice; new Urdu/Hindi voices are real edge-tts ids.
"""
import asyncio

from core import voiceover


def test_old_man_auto_never_female():
    for lang in ("ur", "en"):
        spec = voiceover.resolve_role_voice("old_man", lang, {})
        assert "Uzma" not in spec["voice"]
        assert "Aria" not in spec["voice"]
    assert voiceover.resolve_role_voice(
        "old_man", "ur", {})["voice"] == "ur-PK-AsadNeural"


def test_explicit_override_wins_over_language():
    spec = voiceover.resolve_role_voice(
        "man", "ur", {"man": "en-US-ChristopherNeural"})
    assert spec["voice"] == "en-US-ChristopherNeural"
    spec = voiceover.resolve_role_voice(
        "woman", "en", {"woman": "ur-IN-GulNeural"})
    assert spec["voice"] == "ur-IN-GulNeural"


def test_new_urdu_hindi_voices_present():
    names = voiceover.voice_names()
    for name in ("ur-IN-GulNeural", "ur-IN-SalmanNeural",
                 "hi-IN-MadhurNeural", "hi-IN-SwaraNeural"):
        assert name in names
    labels = {v["name"]: v["label"]
              for v in voiceover.list_voices()}
    assert "Urdu (female)" in labels["ur-IN-GulNeural"]
    assert "Urdu (male)" in labels["ur-IN-SalmanNeural"]
    assert "Punjabi ke qareeb" in labels["hi-IN-MadhurNeural"]


def test_selected_voice_reaches_synthesis(monkeypatch, tmp_path):
    used = []

    async def fake_generate(text, voice, out_path, timeout=120,
                            pitch="+0Hz", rate="+0%",
                            word_timings=None):
        used.append((text, voice))
        with open(out_path, "wb") as f:
            f.write(b"fake mp3")
        return str(out_path)

    monkeypatch.setattr(voiceover, "generate_voiceover",
                        fake_generate)
    script = "[Budha] Meri baat suno beta."
    asyncio.run(voiceover.generate_role_voiceover(
        script, "ur-PK-AsadNeural", str(tmp_path / "a.mp3"),
        role_voices={"old_man": "en-US-ChristopherNeural"}))
    assert used and used[0][1] == "en-US-ChristopherNeural"

    used.clear()
    asyncio.run(voiceover.generate_role_voiceover(
        "[Aurat] Khana tayyar hai.", "en-US-AriaNeural",
        str(tmp_path / "b.mp3"),
        role_voices={"woman": "ur-IN-GulNeural"}))
    assert used and used[0][1] == "ur-IN-GulNeural"


def test_tts_error_messages_distinct():
    import asyncio as _a
    timeout = voiceover._plain_tts_error(
        _a.TimeoutError(), "ur-PK-AsadNeural", 120)
    assert "timed out" in timeout
    refused = voiceover._plain_tts_error(
        RuntimeError("403 Forbidden"), "ur-PK-AsadNeural", 120)
    assert "403" in refused and "internet" not in refused
    conn = voiceover._plain_tts_error(
        ConnectionError("dns failed"), "ur-PK-AsadNeural", 120)
    assert "internet" in conn


def test_tts_retries_transient(monkeypatch, tmp_path):
    calls = {"n": 0}

    class FakeCommunicate:
        def __init__(self, *a, **k):
            pass

        async def stream(self):
            calls["n"] += 1
            if calls["n"] < 3:
                raise ConnectionError("temporary")
            yield {"type": "audio", "data": b"mp3"}
            yield {"type": "WordBoundary", "offset": 0,
                   "duration": 4000000, "text": "Test"}

    import edge_tts
    monkeypatch.setattr(edge_tts, "Communicate", FakeCommunicate)
    asyncio.run(voiceover.generate_voiceover(
        "Test hai.", "ur-PK-AsadNeural",
        str(tmp_path / "r.mp3"), timeout=10))
    assert calls["n"] == 3


def test_word_boundary_parsing():
    bounds = [
        {"type": "WordBoundary", "offset": 1000000,
         "duration": 3000000, "text": "اپنی"},
        {"type": "WordBoundary", "offset": 4500000,
         "duration": 2000000, "text": "ماں"},
    ]
    words = voiceover.parse_word_boundaries(bounds)
    assert words[0] == {"text": "اپنی", "start": 0.1, "end": 0.4}
    assert words[1]["start"] == 0.45


def test_role_timings_include_pauses(monkeypatch, tmp_path):
    async def fake_generate(text, voice, out_path, timeout=120,
                            pitch="+0Hz", rate="+0%",
                            word_timings=None):
        if word_timings is not None:
            t = 0.0
            for w in text.split():
                word_timings.append({"text": w, "start": t,
                                     "end": t + 0.4})
                t += 0.45
        with open(out_path, "wb") as f:
            f.write(b"fake")
        return str(out_path)

    monkeypatch.setattr(voiceover, "generate_voiceover",
                        fake_generate)
    monkeypatch.setattr(voiceover, "_join_segments",
                        lambda paths, out, pauses=None: out)
    timings = []
    asyncio.run(voiceover.generate_role_voiceover(
        "[Man] Pehli line hai. [Woman] Doosri line hai.",
        "ur-PK-AsadNeural", str(tmp_path / "x.mp3"),
        word_timings=timings))
    assert len(timings) == 6
    # second speaker starts after first segment + role pause
    assert timings[3]["start"] > timings[2]["end"]
