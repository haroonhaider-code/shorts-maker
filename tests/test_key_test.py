"""Settings API key test (Haroon 2026-12-15: "jo API add kro
us ko test kr ka bi byta da k yha sai hai yha nhi").

Provider calls are mocked: VM cannot reach Pixabay/Coverr/
Pexels/Cloudflare/OpenAI/Gemini/Groq, live result confirms on
Haroon's laptop. No real key anywhere in this file.
"""
import urllib.error
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import server
from core import topic_video

WEB = Path(server.__file__).parent / "web"
client = TestClient(server.app)
FAKE = "FAKEKEY1234567890"


class _Resp:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, size=-1):
        return b'{"data": []}'


def _http_error(code):
    return urllib.error.HTTPError(
        "https://example.invalid/", code, "err", {}, None)


@pytest.fixture
def captured(monkeypatch):
    calls = []

    def fake_open(request, timeout=30):
        calls.append(request)
        return _Resp()

    monkeypatch.setattr(topic_video, "_open", fake_open)
    return calls


PROVIDERS = ["pixabay", "coverr", "pexels", "openai", "gemini",
             "groq"]


@pytest.mark.parametrize("provider", PROVIDERS)
def test_key_working_each_provider(captured, provider):
    out = topic_video.test_api_key(provider, FAKE)
    assert out["ok"] is True
    assert out["status"] == "working"
    assert "sai hai" in out["message"]
    assert FAKE not in out["message"]
    assert len(captured) == 1


def test_cloudflare_working_needs_both(captured):
    out = topic_video.test_api_key(
        "cloudflare", FAKE, account_id="a" * 32)
    assert out["ok"] is True and out["status"] == "working"
    assert "/accounts/" + "a" * 32 + "/ai/models" in \
        captured[0].full_url
    assert captured[0].headers.get("Authorization") == \
        "Bearer " + FAKE
    # Missing account id: no call, plain reason.
    out = topic_video.test_api_key("cloudflare", FAKE)
    assert out["ok"] is False and "Account ID" in out["message"]
    assert len(captured) == 1
    # Bad account id shape: no call.
    out = topic_video.test_api_key(
        "cloudflare", FAKE, account_id="bad id!")
    assert out["ok"] is False and out["status"] == "wrong"
    assert len(captured) == 1


def test_cloudflare_token_in_account_id_field_guidance(captured):
    # Haroon pasted the token into the Account ID box: plain
    # guidance, no provider call, token never echoed.
    token_shaped = "cfut_" + "x" * 40
    out = topic_video.test_api_key(
        "cloudflare", token_shaped, account_id=token_shaped)
    assert out["ok"] is False and out["status"] == "wrong"
    assert "Ye Token lag raha hai" in out["message"]
    assert "32" in out["message"]
    assert token_shaped not in out["message"]
    assert len(captured) == 0
    # Swapped the other way: account id in the token box.
    out = topic_video.test_api_key(
        "cloudflare", "a" * 32, account_id="b" * 32)
    assert out["ok"] is False
    assert "Account ID lag raha hai" in out["message"]
    assert len(captured) == 0


def test_key_travels_in_header_not_url(captured):
    for provider in ("coverr", "pexels", "openai", "gemini",
                     "groq"):
        topic_video.test_api_key(provider, FAKE)
    for request in captured:
        assert FAKE not in request.full_url
    headers = [str(r.headers) for r in captured]
    assert any(FAKE in h for h in headers)


@pytest.mark.parametrize("provider", PROVIDERS + ["cloudflare"])
def test_wrong_key_401(monkeypatch, provider):
    def fake_open(request, timeout=30):
        raise _http_error(401)

    monkeypatch.setattr(topic_video, "_open", fake_open)
    out = topic_video.test_api_key(
        provider, FAKE, account_id="a" * 32)
    assert out["ok"] is False
    assert out["status"] == "wrong"
    assert FAKE not in out["message"]


@pytest.mark.parametrize("provider", PROVIDERS)
def test_rate_limit_429_is_not_wrong_key(monkeypatch, provider):
    def fake_open(request, timeout=30):
        raise _http_error(429)

    monkeypatch.setattr(topic_video, "_open", fake_open)
    out = topic_video.test_api_key(provider, FAKE)
    assert out["ok"] is False
    assert out["status"] == "limit"
    assert "sai hai" in out["message"]
    assert "limit" in out["message"]


@pytest.mark.parametrize("provider", PROVIDERS)
def test_no_internet(monkeypatch, provider):
    def fake_open(request, timeout=30):
        raise urllib.error.URLError("no route")

    monkeypatch.setattr(topic_video, "_open", fake_open)
    out = topic_video.test_api_key(provider, FAKE)
    assert out["ok"] is False
    assert out["status"] == "network"
    assert "Internet" in out["message"]


def test_provider_down_500(monkeypatch):
    def fake_open(request, timeout=30):
        raise _http_error(500)

    monkeypatch.setattr(topic_video, "_open", fake_open)
    out = topic_video.test_api_key("pixabay", FAKE)
    assert out["ok"] is False
    assert out["status"] == "down"
    assert "Key ka masla nahi" in out["message"]


def test_empty_and_unknown(captured):
    out = topic_video.test_api_key("pixabay", "  ")
    assert out["status"] == "empty" and not captured
    out = topic_video.test_api_key("nope", FAKE)
    assert out["status"] == "unknown" and not captured


def test_llm_key_detected_by_prefix(captured):
    out = topic_video.test_api_key("llm", "gsk_" + FAKE)
    assert out["ok"] is True and out["provider"] == "groq"
    assert "api.groq.com" in captured[-1].full_url
    out = topic_video.test_api_key("llm", "AIza" + FAKE)
    assert out["ok"] is True and out["provider"] == "gemini"
    assert "generativelanguage" in captured[-1].full_url
    calls = len(captured)
    out = topic_video.test_api_key("llm", FAKE)
    assert out["ok"] is False and out["status"] == "unknown"
    assert len(captured) == calls  # key sent nowhere


def test_endpoint_and_guard(monkeypatch):
    def fake_open(request, timeout=30):
        return _Resp()

    monkeypatch.setattr(topic_video, "_open", fake_open)
    r = client.post("/api/settings/test-key",
                    json={"provider": "pixabay", "key": FAKE})
    assert r.status_code == 200
    data = r.json()
    assert data["ok"] is True and data["status"] == "working"
    assert FAKE not in r.text
    # Cross-site origin blocked by the local-only guard.
    r = client.post("/api/settings/test-key",
                    json={"provider": "pixabay", "key": FAKE},
                    headers={"Origin": "https://evil.example"})
    assert r.status_code == 403


def test_settings_ui_wiring():
    html = (WEB / "settings.html").read_text(encoding="utf-8")
    assert "khud test karke bata dega" in html
    assert 'src="keys.js?v=20261216d"' in html
    js = (WEB / "keys.js").read_text(encoding="utf-8")
    assert "Test key" in js
    assert "/api/settings/test-key" in js
    assert "runTest();  // Save ke baad khud test" in js
    for field in ("pixabayKey", "coverrKey", "pexelsKey",
                  "cloudflareAccountId", "cloudflareToken",
                  "openaiKey", "geminiKey", "llmKey"):
        assert field in js, field
    css = (WEB / "style.css").read_text(encoding="utf-8")
    for cls in (".key-test-ok", ".key-test-bad", ".key-test-warn"):
        assert cls in css, cls
