"""Voiceover fallback ladder + plain errors (2026-12-16 laptop
Islamic hadees failure showed only a generic message)."""
import asyncio
import sys
import types

import pytest

from core import voiceover
import server


class _FakeCommunicate:
    calls = []
    fail_voices = set()
    fail_first = 0

    def __init__(self, text, voice, proxy=None, pitch="+0Hz",
                 rate="+0%"):
        type(self).calls.append((voice, pitch, rate, proxy))
        self.voice = voice

    async def stream(self):
        if type(self).fail_first > 0:
            type(self).fail_first -= 1
            raise ConnectionError("boom")
        if self.voice in type(self).fail_voices:
            raise RuntimeError("403 Forbidden")
        yield {"type": "WordBoundary", "offset": 0,
               "duration": 5000000, "text": "test"}
        yield {"type": "audio", "data": b"MP3DATA"}


@pytest.fixture
def fake_edge(monkeypatch):
    mod = types.ModuleType("edge_tts")
    mod.Communicate = _FakeCommunicate
    for name in ("network", "communicate", "voices"):
        sub = types.SimpleNamespace(SSL_CTX=None)
        setattr(mod, name, sub)
    monkeypatch.setitem(sys.modules, "edge_tts", mod)
    _FakeCommunicate.calls = []
    _FakeCommunicate.fail_voices = set()
    _FakeCommunicate.fail_first = 0
    return mod


def test_pitch_rate_normalised():
    assert voiceover._normalise_pitch("-5Hz") == "-5Hz"
    assert voiceover._normalise_pitch("bad") == "+0Hz"
    assert voiceover._normalise_rate("-15%") == "-15%"
    assert voiceover._normalise_rate("15") == "+0%"


def test_islamic_voice_falls_back_to_alternate(fake_edge, tmp_path):
    _FakeCommunicate.fail_voices = {"ur-PK-AsadNeural"}
    out = tmp_path / "vo.mp3"
    timings = []
    asyncio.run(voiceover.generate_voiceover(
        "جو شخص اچھی بات کہے", "ur-PK-AsadNeural", str(out),
        pitch="-5Hz", rate="-15%", word_timings=timings))
    assert out.read_bytes() == b"MP3DATA"
    voices = [c[0] for c in _FakeCommunicate.calls]
    assert "ur-IN-SalmanNeural" in voices
    assert timings and timings[0]["text"] == "test"


def test_transient_failure_retries(fake_edge, tmp_path):
    _FakeCommunicate.fail_first = 1
    out = tmp_path / "vo.mp3"
    asyncio.run(voiceover.generate_voiceover(
        "hello world", "en-US-AriaNeural", str(out)))
    assert out.read_bytes() == b"MP3DATA"


def test_plain_errors_reach_user():
    for msg in (
        "Voiceover could not connect to the free voice service. x",
        "The free voice service refused the request (403). x",
        "No audio came back for voice ur-PK-AsadNeural. x",
    ):
        out = server._safe_topic_error(
            RuntimeError(msg),
            "Generating voiceover (free Edge TTS)...")
        assert msg[:30] in out
        assert "background clip" not in out


def test_stage_advice_matches_step():
    vo = server._safe_topic_error(
        RuntimeError("weird"), "Generating voiceover (free Edge TTS)...")
    assert "background clip" not in vo
    assert "date/time" in vo
    stock = server._safe_topic_error(
        RuntimeError("weird"), "Finding stock video...")
    assert "background clip" in stock


def test_403_message_mentions_clock():
    msg = voiceover._plain_tts_error(
        RuntimeError("403 Forbidden"), "ur-PK-AsadNeural", 60)
    assert "date/time" in msg
