import asyncio, sys, types
import pytest
from core import voiceover
import server

def fake_edge_fail(monkeypatch):
    mod = types.ModuleType("edge_tts")
    class C:
        def __init__(self, *a, **k): pass
        async def stream(self):
            raise ConnectionError("WSServerHandshakeError 403 https://x.y C:\\secret\\k")
            yield
    mod.Communicate = C
    monkeypatch.setitem(sys.modules, "edge_tts", mod)
    monkeypatch.setattr(voiceover, "_set_ssl_context", lambda mode="system": None)

def test_offline_fallback_used(monkeypatch, tmp_path):
    fake_edge_fail(monkeypatch)
    def fake_off(text, voice, out, rate="+0%"):
        open(out, "wb").write(b"mp3")
        voiceover.LAST_VOICE_NOTE = "offline awaz use hui"
        return out
    monkeypatch.setattr(voiceover, "_offline_voiceover", fake_off)
    out = str(tmp_path / "v.mp3")
    assert asyncio.run(voiceover.generate_voiceover(
        "test", "ur-PK-AsadNeural", out, timeout=20)) == out

def test_exact_error_and_log(monkeypatch, tmp_path):
    fake_edge_fail(monkeypatch)
    monkeypatch.setenv("SHORTS_MAKER_VOICEOVER_STORAGE", str(tmp_path / "vo"))
    def fake_off(text, voice, out, rate="+0%"):
        raise RuntimeError("No offline voice on this computer")
    monkeypatch.setattr(voiceover, "_offline_voiceover", fake_off)
    with pytest.raises(RuntimeError) as e:
        asyncio.run(voiceover.generate_voiceover(
            "test", "ur-PK-AsadNeural", str(tmp_path/"v.mp3"), timeout=20))
    msg = str(e.value)
    assert "ConnectionError" in msg and "403" in msg
    assert "secret" not in msg and "voiceover-diagnostic.log" in msg
    log = (tmp_path / "voiceover-diagnostic.log").read_text()
    assert "ConnectionError" in log

def test_safe_topic_error_exact():
    msg = server._safe_topic_error(
        RuntimeError("weird boom 123"), "Generating voiceover...")
    assert "RuntimeError" in msg and "weird boom 123" in msg
    assert msg != "Topic video failed. Try again."

def test_voice_endpoint(monkeypatch):
    async def fake(voice):
        return {"ok": True, "audio_path": "/tmp/x.mp3",
                "message": "Awaz chal gayi.", "log": "storage/voiceover-diagnostic.log"}
    monkeypatch.setattr(voiceover, "test_voice", fake)
    monkeypatch.setattr(server, "_media_url", lambda p: "/media/x.mp3")
    from fastapi.testclient import TestClient
    r = TestClient(server.app).post(
        "/api/voice/test", json={"voice": "ur-PK-AsadNeural"})
    assert r.status_code == 200 and r.json()["ok"] is True
