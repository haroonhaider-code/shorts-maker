"""AI images option (second page, topic video only).

Copyable per-scene image prompts (template, free, no key),
uploaded generated images rendered with a slow zoom/pan, and
free Cloudflare Workers AI image generation. All HTTP is
mocked, every token/key is obviously fake, no live call.
"""

import base64
import json
import logging
import struct
import urllib.error
import zlib
from pathlib import Path

from core import settings as settings_module
from core import topic_video as topic_module

FAKE_TOKEN = "fake-cloudflare-token"
FAKE_ACCOUNT = "0123456789abcdef0123456789abcdef"


def _png_bytes(width=64, height=96, rgb=(200, 80, 40)):
    """A real tiny PNG, built by hand (no Pillow dependency)."""
    def chunk(tag, data):
        body = tag + data
        return (struct.pack(">I", len(data)) + body
                + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF))

    raw = b"".join(b"\x00" + bytes(rgb) * width
                   for _ in range(height))
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height,
                                         8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw))
            + chunk(b"IEND", b""))


class _FakeResponse:
    def __init__(self, payload):
        self._payload = payload
        self._pos = 0

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self, size=-1):
        if size is None or size < 0:
            chunk = self._payload[self._pos:]
            self._pos = len(self._payload)
            return chunk
        chunk = self._payload[self._pos:self._pos + size]
        self._pos += len(chunk)
        return chunk


def test_template_prompts_no_key():
    script = topic_module.build_template_script(
        "morning routine", length="medium")
    scenes, prompts, note = topic_module.build_image_prompts(
        "morning routine", script)
    assert scenes and len(prompts) == len(scenes)
    assert len(scenes) <= 6
    for prompt in prompts:
        assert "morning routine" in prompt
        assert "Vertical 9:16" in prompt
        assert "cinematic" in prompt
        assert "no text" in prompt
        assert "no watermark" in prompt
    assert "Copy one prompt per image" in note
    # Empty script: plain message, no crash.
    scenes, prompts, note = topic_module.build_image_prompts(
        "topic", "")
    assert scenes == [] and prompts == []


def test_llm_prompts_fallback_to_template(monkeypatch):
    def boom(request, timeout=None, context=None):
        raise urllib.error.URLError("offline")

    monkeypatch.setattr("urllib.request.urlopen", boom)
    scenes, prompts, _note = topic_module.build_image_prompts(
        "nature", "Trees grow tall. Rivers flow far.",
        llm_provider="groq", api_key="fake-groq-key")
    assert len(prompts) == 2
    assert all("Vertical 9:16" in p for p in prompts)
    assert "fake-groq-key" not in " ".join(prompts)


def test_image_validation(tmp_path):
    good = tmp_path / "scene1.png"
    good.write_bytes(_png_bytes())
    assert topic_module.validate_image_file(good) is None
    wrong_ext = tmp_path / "clip.mp4"
    wrong_ext.write_bytes(_png_bytes())
    assert "Only JPG, PNG or WebP" in \
        topic_module.validate_image_file(wrong_ext)
    fake_png = tmp_path / "fake.png"
    fake_png.write_bytes(b"not a png at all")
    assert "not a real PNG" in \
        topic_module.validate_image_file(fake_png)
    empty = tmp_path / "empty.jpg"
    empty.write_bytes(b"")
    assert "empty" in topic_module.validate_image_file(empty)
    assert "not found" in topic_module.validate_image_file(
        tmp_path / "missing.png")
    big = tmp_path / "big.png"
    big.write_bytes(_png_bytes())
    with open(big, "ab") as handle:
        handle.truncate(topic_module.IMAGE_MAX_BYTES + 1)
    assert "too big" in topic_module.validate_image_file(big)


def test_scene_mapping_edge_cases():
    # Same count: scene weights rule the durations.
    plan = topic_module.plan_image_segments(
        ["a.png", "b.png"], [10, 30], 40)
    assert plan == [("a.png", 10.0), ("b.png", 30.0)]
    # Fewer images than scenes: repeat in order.
    plan = topic_module.plan_image_segments(["a.png"], [10, 20], 30)
    assert plan == [("a.png", 10.0), ("a.png", 20.0)]
    plan = topic_module.plan_image_segments(
        ["a.png", "b.png"], [1, 1, 1], 30)
    assert [p for p, _s in plan] == ["a.png", "b.png", "a.png"]
    # More images than scenes: all used, equal shares.
    plan = topic_module.plan_image_segments(
        ["a.png", "b.png", "c.png", "d.png"], [10, 20], 40)
    assert len(plan) == 4
    assert all(seconds == 10.0 for _p, seconds in plan)
    assert topic_module.plan_image_segments([], [1], 30) == []


def test_image_render_produces_valid_mp4(tmp_path):
    first = tmp_path / "one.png"
    second = tmp_path / "two.png"
    first.write_bytes(_png_bytes(rgb=(200, 80, 40)))
    second.write_bytes(_png_bytes(rgb=(40, 80, 200)))
    before = (first.read_bytes(), second.read_bytes())
    out = tmp_path / "material.mp4"
    topic_module.assemble_image_material(
        [str(first), str(second)], 2.0, out, weights=[10, 10])
    assert out.is_file() and out.stat().st_size > 0
    duration = topic_module.get_duration(out)
    assert 1.5 <= duration <= 2.6, duration
    # 1080x1920.
    import subprocess
    probe = subprocess.run(
        ["ffprobe", "-v", "quiet", "-select_streams", "v:0",
         "-show_entries", "stream=width,height", "-of", "json",
         str(out)], capture_output=True, text=True)
    stream = json.loads(probe.stdout)["streams"][0]
    assert (stream["width"], stream["height"]) == (1080, 1920)
    # Originals never modified.
    assert (first.read_bytes(), second.read_bytes()) == before


def test_cloudflare_success_base64_and_binary(
        monkeypatch, tmp_path, caplog):
    monkeypatch.setenv("SHORTS_MAKER_MATERIAL_STORAGE", str(tmp_path))
    png = _png_bytes()
    seen = []
    replies = [
        json.dumps({"result": {"image":
                               base64.b64encode(png).decode()}}
                   ).encode(),
        png,  # binary image response shape
    ]

    def fake_urlopen(request, timeout=None, context=None):
        seen.append((request, context))
        return _FakeResponse(replies[len(seen) - 1])

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    with caplog.at_level(logging.DEBUG):
        paths, reason = topic_module.generate_cloudflare_images(
            ["prompt one", "prompt two"], FAKE_ACCOUNT, FAKE_TOKEN)
    assert reason is None
    assert len(paths) == 2
    for path in paths:
        assert Path(path).read_bytes() == png
        assert path.endswith(".png")
    for request, context in seen:
        assert request.get_header("Authorization") == \
            "Bearer " + FAKE_TOKEN
        assert FAKE_TOKEN not in request.full_url
        assert FAKE_ACCOUNT in request.full_url
        assert "flux-1-schnell" in request.full_url
        assert context is not None
    assert FAKE_TOKEN not in caplog.text


def test_cloudflare_errors_plain_and_token_free(monkeypatch):
    cases = [
        (urllib.error.HTTPError("https://api.cloudflare.com", 401,
                                "Denied", None, None),
         "account ID or API token looks wrong"),
        (urllib.error.HTTPError("https://api.cloudflare.com", 429,
                                "Limited", None, None),
         "free Cloudflare image limit is finished"),
        (urllib.error.URLError("offline"),
         "Could not reach Cloudflare"),
    ]
    for failure, expected in cases:
        def fake_urlopen(request, timeout=None, context=None,
                         failure=failure):
            raise failure

        monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
        paths, reason = topic_module.generate_cloudflare_images(
            ["prompt"], FAKE_ACCOUNT, FAKE_TOKEN)
        assert paths == []
        assert expected in reason
        assert FAKE_TOKEN not in reason
    # Bad account ID never reaches a URL.
    paths, reason = topic_module.generate_cloudflare_images(
        ["prompt"], "bad/account id", FAKE_TOKEN)
    assert paths == [] and "account ID looks wrong" in reason
    paths, reason = topic_module.generate_cloudflare_images(
        ["prompt"], "", "")
    assert paths == [] and "Add your free Cloudflare" in reason


def test_settings_strip_cloudflare_token():
    exported = settings_module.export_settings({
        "stock_source": "auto",
        "cloudflare_token": "SECRET_CF_TOKEN",
        "cloudflare_account_id": "SECRET_CF_ACCOUNT",
        "coverr_key": "SECRET_COVERR",
    })
    text = json.dumps(exported)
    assert "SECRET_CF_TOKEN" not in text
    assert "SECRET_CF_ACCOUNT" not in text
    assert "SECRET_COVERR" not in text
    applied = settings_module.import_settings({
        "cloudflare_token": "SECRET_CF_TOKEN"})
    assert applied == {}


def test_ai_images_ui_and_server_wiring():
    base = Path(__file__).resolve().parents[1]
    html = (base / "web" / "create.html").read_text(encoding="utf-8")
    js = (base / "web" / "batch.js").read_text(encoding="utf-8")
    server_src = (base / "server.py").read_text(encoding="utf-8")
    for marker in ("materialMode", "AI images (copy prompts",
                   "Generate images with AI (free, or paid key)",
                   "getPromptsBtn", "topicImages",
                   "cloudflareAccountId", "cloudflareToken",
                   "topicPromptsBox"):
        assert marker in html, marker
    assert "/api/topic-prompts" in js
    assert "Copy all prompts" in js
    assert 'form.append("material_mode", mode)' in js
    assert "/api/topic-prompts" in server_src
    assert "ai_generate" in server_src
    # Pages stay separate: main page gains none of this.
    index = (base / "web" / "index.html").read_text(encoding="utf-8")
    assert "materialMode" not in index
    assert "cloudflareToken" not in index


def test_openai_paid_images_mocked(monkeypatch, tmp_path, caplog):
    monkeypatch.setenv("SHORTS_MAKER_MATERIAL_STORAGE", str(tmp_path))
    png = _png_bytes()
    seen = []

    def fake_urlopen(request, timeout=None, context=None):
        seen.append(request)
        payload = {"data": [{"b64_json":
                             base64.b64encode(png).decode()}]}
        return _FakeResponse(json.dumps(payload).encode())

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    with caplog.at_level(logging.DEBUG):
        paths, reason, label = topic_module.generate_ai_images(
            "openai", ["prompt"], openai_key="fake-openai-key")
    assert reason is None and label == "ChatGPT (OpenAI)"
    assert Path(paths[0]).read_bytes() == png
    request = seen[0]
    assert request.get_header("Authorization") == \
        "Bearer fake-openai-key"
    assert "fake-openai-key" not in request.full_url
    body = json.loads(request.data.decode())
    assert body["model"] == "gpt-image-1"
    assert body["size"] == "1024x1536"
    assert "fake-openai-key" not in caplog.text
    # No key: plain message pointing at the free option.
    paths, reason, _label = topic_module.generate_ai_images(
        "openai", ["prompt"])
    assert paths == [] and "free Cloudflare" in reason


def test_gemini_paid_images_mocked_both_shapes(monkeypatch, tmp_path):
    monkeypatch.setenv("SHORTS_MAKER_MATERIAL_STORAGE", str(tmp_path))
    png = _png_bytes()
    encoded = base64.b64encode(png).decode()
    replies = [
        {"candidates": [{"content": {"parts": [
            {"inlineData": {"data": encoded}}]}}]},
        {"candidates": [{"content": {"parts": [
            {"text": "here"},
            {"inline_data": {"data": encoded}}]}}]},
    ]
    seen = []

    def fake_urlopen(request, timeout=None, context=None):
        seen.append(request)
        return _FakeResponse(
            json.dumps(replies[len(seen) - 1]).encode())

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    paths, reason, label = topic_module.generate_ai_images(
        "gemini", ["one", "two"], gemini_key="fake-gemini-key")
    assert reason is None and label == "Gemini"
    assert len(paths) == 2
    for request in seen:
        assert request.get_header("X-goog-api-key") == \
            "fake-gemini-key"
        assert "fake-gemini-key" not in request.full_url
        assert "gemini-2.5-flash-image" in request.full_url


def test_paid_provider_errors_plain(monkeypatch):
    cases = [
        (401, "key looks wrong"),
        (429, "quota or balance is finished"),
    ]
    for code, expected in cases:
        def fake_urlopen(request, timeout=None, context=None,
                         code=code):
            raise urllib.error.HTTPError(
                "https://api.openai.com", code, "No", None, None)

        monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
        paths, reason = topic_module.generate_openai_images(
            ["prompt"], "fake-openai-key")
        assert paths == [] and expected in reason
        assert "fake-openai-key" not in reason
        paths, reason = topic_module.generate_gemini_images(
            ["prompt"], "fake-gemini-key")
        assert paths == [] and expected in reason
        assert "fake-gemini-key" not in reason


def test_retention_defaults_and_filter_graph():
    defaults = topic_module.AI_IMAGE_DEFAULTS
    assert defaults["ken_burns"] is True
    assert defaults["scene_transitions"] == "fade"
    assert defaults["zoom_pulse"] is True
    assert defaults["captions_on"] is True
    assert defaults["caption_style"] == "Word by word"
    assert 0 < defaults["music_volume"] <= 0.15
    assert defaults["hook_seconds"] == 2.5
    assert defaults["end_card_if_set"] is True
    for index in range(3):
        cmd = " ".join(topic_module._image_segment_cmd(
            "a.png", "b.mp4", 3.0, index))
        assert "zoompan" in cmd          # Ken Burns zoom/pan
        assert "exp(-on/7)" in cmd       # zoom pulse at change
        assert "fade=t=in" in cmd        # smooth transitions
        assert "fade=t=out" in cmd
        assert "1080x1920" in cmd
    ass = topic_module.build_hook_ass("Stop scrolling now")
    assert "Stop scrolling now" in ass
    assert "0:00:02.50" in ass
    # Paid keys stripped from settings backups too.
    exported = settings_module.export_settings({
        "openai_key": "SECRET_OPENAI",
        "gemini_key": "SECRET_GEMINI",
    })
    assert "SECRET_OPENAI" not in json.dumps(exported)
    assert "SECRET_GEMINI" not in json.dumps(exported)


def test_paid_ui_wiring_and_flow_manual_only():
    base = Path(__file__).resolve().parents[1]
    html = (base / "web" / "create.html").read_text(encoding="utf-8")
    js = (base / "web" / "batch.js").read_text(encoding="utf-8")
    assert "Cloudflare (free)" in html
    assert "ChatGPT / OpenAI (paid, your key)" in html
    assert "Gemini (paid, your key)" in html
    assert "cost money per image from your own account" in html
    # Google Flow: manual copy-prompt option only, no fake API.
    assert "Google Flow has no API key" in html
    assert "flow" not in js.lower().replace("overflow", "")
    assert 'form.append("image_provider"' in js
    assert 'form.append("openai_key"' in js
    assert 'form.append("gemini_key"' in js
    # Retention caption defaults applied when AI mode is chosen.
    assert '"Word by word"' in js
