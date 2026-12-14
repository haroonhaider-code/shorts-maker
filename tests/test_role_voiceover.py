"""Multi-role voiceover (2026-12-14): one script, child / man /
old man / woman voices. Edge TTS synthesis is mocked (the VM
cannot reach it); segment joining uses real FFmpeg on tone files.
"""
import asyncio
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import server
from core import topic_video as topic_module
from core import voiceover as vo

SCRIPT = ("[Child] Papa, look at this! [Man] What is it, beta? "
          "[Old Man] Listen to me. [Woman] Food is ready.")


def _tone(path, seconds=0.4, freq=440):
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi",
         "-i", "sine=frequency=%d:duration=%s" % (freq, seconds),
         "-c:a", "libmp3lame", str(path)],
        check=True, timeout=60)


# --- Parsing -------------------------------------------------------

def test_parse_tagged_script_order():
    assert vo.parse_role_script(SCRIPT) == [
        ("child", "Papa, look at this!"),
        ("man", "What is it, beta?"),
        ("old_man", "Listen to me."),
        ("woman", "Food is ready."),
    ]


def test_parse_roman_urdu_tags():
    script = "[Bacha] Papa dekho! [Aadmi] Kya hai? [Budha] Suno beta. [Aurat] Khana tayyar hai."
    roles = [role for role, _ in vo.parse_role_script(script)]
    assert roles == ["child", "man", "old_man", "woman"]


def test_parse_untagged_and_mixed():
    assert vo.parse_role_script("Just narration.") == [
        ("narrator", "Just narration.")]
    mixed = vo.parse_role_script(
        "Intro line. [Child] Hi! More narration [Woman] Hello.")
    assert mixed == [("narrator", "Intro line."),
                     ("child", "Hi! More narration"),
                     ("woman", "Hello.")]


def test_unknown_brackets_stay_spoken():
    script = "Play [music] now. [Child] Yay!"
    assert vo.parse_role_script(script) == [
        ("narrator", "Play [music] now."), ("child", "Yay!")]
    assert vo.has_role_tags("Play [music] now.") is False
    assert vo.has_role_tags(SCRIPT) is True


def test_strip_tags_for_captions():
    assert vo.strip_role_tags(SCRIPT) == (
        "Papa, look at this! What is it, beta? "
        "Listen to me. Food is ready.")


def test_same_role_neighbours_merge():
    assert vo.parse_role_script("[Man] One. [Man] Two.") == [
        ("man", "One. Two.")]


# --- Voice mapping -------------------------------------------------

def test_role_defaults_urdu_and_english():
    ur = vo.role_voice_defaults("ur")
    assert ur["man"]["voice"] == "ur-PK-AsadNeural"
    assert ur["woman"]["voice"] == "ur-PK-UzmaNeural"
    assert ur["child"]["pitch"] == "+18Hz"
    assert ur["old_man"]["rate"] == "-10%"
    en = vo.role_voice_defaults("en")
    assert en["child"]["voice"] == "en-US-AnaNeural"
    assert en["woman"]["voice"] == "en-US-AriaNeural"
    for spec in list(ur.values()) + list(en.values()):
        assert spec["voice"] in vo.voice_names()


def test_script_language_detection():
    assert vo.script_language("یہ اردو ہے", "en-US-AriaNeural") == "ur"
    assert vo.script_language("Roman Urdu script", "ur-PK-AsadNeural") == "ur"
    assert vo.script_language("English script", "en-US-AriaNeural") == "en"


def test_override_keeps_role_character():
    spec = vo.resolve_role_voice(
        "child", "en", {"child": "en-US-JennyNeural"})
    assert spec["voice"] == "en-US-JennyNeural"
    bad = vo.resolve_role_voice("child", "en", {"child": "nope"})
    assert bad["voice"] == "en-US-AnaNeural"


# --- Generation (mocked synthesis, real joining) -------------------

def test_generate_role_voiceover_order_and_join(tmp_path, monkeypatch):
    calls = []

    async def fake_generate(text, voice, out_path, timeout=120,
                            pitch="+0Hz", rate="+0%", **_kw):
        calls.append((text, voice, pitch, rate))
        _tone(out_path, seconds=0.4, freq=300 + 100 * len(calls))
        return str(out_path)

    monkeypatch.setattr(vo, "generate_voiceover", fake_generate)
    out = tmp_path / "roles.mp3"
    asyncio.run(vo.generate_role_voiceover(
        SCRIPT, "en-US-AriaNeural", str(out)))
    assert [c[1] for c in calls] == [
        "en-US-AnaNeural", "en-US-ChristopherNeural",
        "en-US-ChristopherNeural", "en-US-AriaNeural"]
    assert calls[2][2] == "-10Hz" and calls[2][3] == "-10%"
    assert out.is_file() and out.stat().st_size > 0
    # 4 x 0.4s segments + 3 pauses of 0.35s ~= 2.65s.
    duration = topic_module.get_duration(str(out))
    assert 2.2 < duration < 3.2


def test_generate_plain_script_single_voice(tmp_path, monkeypatch):
    calls = []

    async def fake_generate(text, voice, out_path, timeout=120,
                            pitch="+0Hz", rate="+0%", **_kw):
        calls.append((text, voice))
        _tone(out_path)
        return str(out_path)

    monkeypatch.setattr(vo, "generate_voiceover", fake_generate)
    out = tmp_path / "plain.mp3"
    asyncio.run(vo.generate_role_voiceover(
        "Hello world.", "ur-PK-AsadNeural", str(out)))
    assert calls == [("Hello world.", "ur-PK-AsadNeural")]


def test_generate_urdu_roles_use_urdu_voices(tmp_path, monkeypatch):
    calls = []

    async def fake_generate(text, voice, out_path, timeout=120,
                            pitch="+0Hz", rate="+0%", **_kw):
        calls.append((voice, pitch))
        _tone(out_path)
        return str(out_path)

    monkeypatch.setattr(vo, "generate_voiceover", fake_generate)
    asyncio.run(vo.generate_role_voiceover(
        "[Bacha] Papa dekho! [Budha] Suno beta.",
        "ur-PK-AsadNeural", str(tmp_path / "ur.mp3")))
    assert calls == [("ur-PK-UzmaNeural", "+18Hz"),
                     ("ur-PK-AsadNeural", "-12Hz")]


# --- Topic video captions exclude tags -----------------------------

def test_topic_video_captions_have_no_tags(tmp_path):
    material = tmp_path / "clip.mp4"
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi",
         "-i", "color=c=navy:s=360x640:d=3:r=10",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", str(material)],
        check=True, timeout=120)
    voice = tmp_path / "voice.mp3"
    _tone(voice, seconds=2.0)
    out = tmp_path / "video.mp4"
    _video, srt = topic_module.make_topic_video(
        "family", SCRIPT, "en-US-AriaNeural", [str(material)],
        str(out), voiceover_path=str(voice))
    srt_text = Path(srt).read_text(encoding="utf-8")
    assert "[Child]" not in srt_text and "[Woman]" not in srt_text
    assert "Papa" in srt_text and "ready" in srt_text
    scenes, prompts, _note = topic_module.build_image_prompts(
        "family", SCRIPT)
    assert all("[Child]" not in s for s in scenes + prompts)


# --- Server + UI wiring --------------------------------------------

@pytest.fixture()
def client():
    return TestClient(server.app)


def test_voices_endpoint_has_roles(client):
    data = client.get("/api/voices").json()
    assert [r["role"] for r in data["roles"]] == list(vo.ROLES)
    assert data["role_defaults"]["ur"]["man"]["voice"] == \
        "ur-PK-AsadNeural"


def test_voiceover_endpoint_role_validation(client):
    bad_role = client.post("/api/voiceover", json={
        "script": SCRIPT, "voice": "en-US-AriaNeural",
        "role_voices": {"alien": "en-US-AriaNeural"}})
    assert bad_role.status_code == 400
    bad_voice = client.post("/api/voiceover", json={
        "script": SCRIPT, "voice": "en-US-AriaNeural",
        "role_voices": {"child": "not-a-voice"}})
    assert bad_voice.status_code == 400


def test_voiceover_endpoint_multi_role(client, monkeypatch):
    async def fake_role(script, narrator, out_path,
                        role_voices=None, timeout=120,
                        style="normal"):
        assert "[Child]" in script
        _tone(out_path)
        return str(out_path)

    monkeypatch.setattr(vo, "generate_role_voiceover", fake_role)
    response = client.post("/api/voiceover", json={
        "script": SCRIPT, "voice": "en-US-AriaNeural",
        "role_voices": {"child": "auto"}})
    assert response.status_code == 200
    assert response.json()["audio_url"]


def test_create_page_role_ui():
    html = (Path(server.__file__).parent / "web" / "create.html") \
        .read_text(encoding="utf-8")
    for marker in ("[Child]", "[Old Man]", "[Bacha]", "[Budha]",
                   'data-role="child"', 'data-role="old_man"',
                   "data-listen-role", "roleSampleAudio"):
        assert marker in html
    js = (Path(server.__file__).parent / "web" / "batch.js") \
        .read_text(encoding="utf-8")
    assert "role_voices" in js and "listenRole" in js
    # Main page stays original-voice-only: no role UI there.
    index = (Path(server.__file__).parent / "web" / "index.html") \
        .read_text(encoding="utf-8")
    assert "data-role" not in index


# --- Stock failure messages (Haroon 2026-12-14: stock not working) ---

def test_stock_no_key_message_has_exact_steps():
    paths, note = topic_module.choose_material("nature")
    assert paths == []
    assert "pixabay.com/api/docs" in note
    assert "coverr.co/developers" in note
    assert "Paste" in note and "Pixabay or Coverr box" in note


def test_stock_wrong_key_message_plain(monkeypatch):
    import urllib.error

    def boom(*args, **kwargs):
        raise urllib.error.HTTPError(
            "https://pixabay.com", 400, "bad key", None, None)

    monkeypatch.setattr(topic_module, "_open", boom)
    paths, note = topic_module.choose_material(
        "nature", pixabay_key="wrong-key")
    assert paths == []
    assert "Pixabay key looks wrong" in note
    assert "wrong-key" not in note


def test_stock_no_internet_message_plain(monkeypatch):
    import urllib.error

    def boom(*args, **kwargs):
        raise urllib.error.URLError("no route")

    monkeypatch.setattr(topic_module, "_open", boom)
    paths, note = topic_module.choose_material(
        "nature", coverr_key="some-key")
    assert paths == []
    assert "Could not reach Coverr" in note
    assert "internet" in note


def test_role_template_on_create_page():
    html = (Path(server.__file__).parent / "web" / "create.html") \
        .read_text(encoding="utf-8")
    for marker in ("roleTemplate", "copyRoleTemplateBtn",
                   "[Narrator]", "[Bacha]", "[Aadmi]", "[Budha]",
                   "[Aurat]", "One speaker per line"):
        assert marker in html
    assert vo.parse_role_script(
        "[Narrator] A. **[Bacha]** B.")[1] == ("child", "B.")


def test_clean_spoken_text_natural():
    assert vo.clean_spoken_text("Wah!!! **bohat** khoob 😀...") == \
        "Wah! bohat khoob."
    assert "صلی اللہ علیہ وسلم" in vo.clean_spoken_text("Nabi ﷺ")
    assert vo.split_sentences("Pehli baat. Dusri baat? Teesri!") == [
        "Pehli baat.", "Dusri baat?", "Teesri!"]


def test_islamic_style_voice_and_pace(tmp_path, monkeypatch):
    calls = []

    async def fake_generate(text, voice, out_path, timeout=120,
                            pitch="+0Hz", rate="+0%", **_kw):
        calls.append((text, voice, pitch, rate))
        _tone(out_path, seconds=0.3)
        return str(out_path)

    monkeypatch.setattr(vo, "generate_voiceover", fake_generate)
    out = tmp_path / "islamic.mp3"
    asyncio.run(vo.generate_role_voiceover(
        "[Narrator] Ek hadees hai. [Bacha] Ammi, sunao na.",
        "en-US-AriaNeural", str(out), style="islamic"))
    # Narrator: deep Urdu male, slow. Child: Urdu voice, calmer.
    assert calls[0][1:] == ("ur-PK-AsadNeural", "-5Hz", "-15%")
    assert calls[1][1] == "ur-PK-UzmaNeural"
    assert calls[1][3] == "-15%"
    assert out.is_file()


def test_islamic_style_ui_and_validation(client):
    html = (Path(server.__file__).parent / "web" / "create.html") \
        .read_text(encoding="utf-8")
    assert 'id="voiceStyle"' in html and "Islamic" in html
    bad = client.post("/api/voiceover", json={
        "script": "Hello.", "voice": "en-US-AriaNeural",
        "voice_style": "rock"})
    assert bad.status_code == 400


def test_islamic_page_and_nav(client):
    page = client.get("/islamic")
    assert page.status_code == 200
    for marker in ("Islamic Hadees", "hadeesText", "hadeesReference",
                   "verify the hadees", "generateHadeesBtn",
                   "islamic.js", "islamic-page"):
        assert marker in page.text
    for route in ("/", "/download", "/create", "/batch", "/crop",
                  "/history"):
        assert 'href="/islamic"' in client.get(route).text, route
    js = (Path(server.__file__).parent / "web" / "islamic.js") \
        .read_text(encoding="utf-8")
    assert "islamic_hadees" in js and "voice_style" in js


def test_islamic_preset_validation(client):
    bad = client.post("/api/topic-video", data={
        "topic": "nature", "preset": "unknown_preset"})
    assert bad.status_code == 400


def test_caption_words_per_line():
    from core import captions as captions_module
    words = [{"text": "w%d" % i, "start": i * 0.4,
              "end": (i + 1) * 0.4} for i in range(7)]
    ass = captions_module.generate_ass(
        words, preset="word_by_word", words_per_line=3,
        position="middle")
    dialogues = [line for line in ass.splitlines()
                 if line.startswith("Dialogue:")]
    assert len(dialogues) == 3  # 3 + 3 + 1 words


def test_palette_variables_and_contrast():
    css = (Path(server.__file__).parent / "web" / "style.css") \
        .read_text(encoding="utf-8")
    for var in ("--primary: #0b2a5b", "--secondary: #ec4899",
                "--accent: #f59e0b", "--success:", "--error:"):
        assert var in css
    # Navy-dominant header, no pure black button text.
    assert "var(--primary) 68%" in css
    assert ".btn-primary { color: var(--text); }" in css


def test_dashboard_tool_cards():
    html = (Path(server.__file__).parent / "web" / "index.html") \
        .read_text(encoding="utf-8")
    for marker in ("All tools", "tool-grid", "tool-card-accent",
                   'href="/islamic"', 'href="/download"',
                   'href="/history"'):
        assert marker in html


def test_logo_assets_and_icon_chain():
    root = Path(server.__file__).parent
    for rel in ("web/logo.png", "web/favicon.ico",
                "web/apple-touch-icon.png", "web/icon-512.png",
                "assets/shorts-maker.ico"):
        assert (root / rel).stat().st_size > 1000, rel
    iss = (root / "installer" / "shorts-maker.iss").read_text(
        encoding="utf-8")
    assert iss.count('IconFilename: "{app}\\shorts-maker.ico"') == 2
    assert 'Source: "..\\assets\\shorts-maker.ico"' in iss
    assert "SetupIconFile=..\\assets\\shorts-maker.ico" in iss
    spec = (root / "shorts-maker.spec").read_text(encoding="utf-8")
    assert 'icon=os.path.join("assets", "shorts-maker.ico")' in spec
