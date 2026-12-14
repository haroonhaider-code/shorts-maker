"""Logo revert, API key save, page-switch state (2026-12-14)."""
from pathlib import Path

from fastapi.testclient import TestClient

import server
from core import captions

WEB = Path(server.__file__).parent / "web"
client = TestClient(server.app)


def test_logo_white_play_triangle_no_gold():
    from PIL import Image
    im = Image.open(WEB / "logo.png").convert("RGBA")
    gold = white = 0
    for r, g, b, a in im.getdata():
        if a > 10 and r > 180 and 100 < g < 200 and b < 90:
            gold += 1
        if a > 10 and r > 245 and g > 245 and b > 245:
            white += 1
    assert gold == 0
    assert white > 500  # white play triangle present


def test_key_save_ui_on_create_and_islamic():
    for page in ("create.html", "islamic.html", "settings.html"):
        html = (WEB / page).read_text(encoding="utf-8")
        assert 'src="keys.js?v=' in html, page
        assert "never stored" not in html, page
    settings = (WEB / "settings.html").read_text(encoding="utf-8")
    for fid in ("pixabayKey", "coverrKey", "pexelsKey",
                "cloudflareAccountId", "cloudflareToken",
                "openaiKey", "geminiKey"):
        assert 'id="%s"' % fid in settings, fid
    for page in ("create.html", "islamic.html"):
        html = (WEB / page).read_text(encoding="utf-8")
        assert 'href="/settings"' in html, page
    r = client.get("/settings")
    assert r.status_code == 200 and "API keys" in r.text
    js = (WEB / "keys.js").read_text(encoding="utf-8")
    for field in ("pixabayKey", "coverrKey", "pexelsKey",
                  "cloudflareAccountId", "cloudflareToken",
                  "openaiKey", "geminiKey"):
        assert field in js, field
    assert "Save key on this laptop" in js
    assert "Clear saved key" in js
    assert "localStorage" in js
    r = client.get("/keys.js")
    assert r.status_code == 200


def test_settings_export_still_strips_secrets():
    r = client.post("/api/settings/export", json={
        "pixabay_key": "SECRET_PIX_1", "theme": "navy"})
    assert r.status_code == 200
    assert "SECRET_PIX_1" not in r.text


def test_page_state_restore_on_all_pages():
    for page in WEB.glob("*.html"):
        html = page.read_text(encoding="utf-8")
        assert 'src="state.js?v=' in html, page.name
    js = (WEB / "state.js").read_text(encoding="utf-8")
    assert "sessionStorage" in js
    assert '"password"' in js  # keys never stored by state.js
    app = (WEB / "app.js").read_text(encoding="utf-8")
    assert "sm-main-job" in app
    assert "reattachMainJob" in app


def test_islamic_captions_full_line_highlight():
    text = "اپنی ماں کے ساتھ رہو کیونکہ جنت اس کے قدموں کے نیچے ہے"
    words, t = [], 0.3
    for w in text.split():
        words.append({"text": w, "start": t, "end": t + 0.55})
        t += 0.6
    ass = captions.generate_ass(
        words, preset="yellow_highlight", words_per_line=3,
        position="middle", font_size=72)
    dialogues = [l for l in ass.splitlines()
                 if l.startswith("Dialogue:")]
    # Full line: every word placed, one highlight step per word.
    assert len(dialogues) >= 13
    assert any("\\pos(" in l for l in dialogues)
    assert any("&H0000FFFF" in l for l in dialogues)
    assert "Noto Nastaliq Urdu,360" in ass
    assert "&H0000FFFF" in ass  # yellow highlight colour


def test_cancel_endpoint_sets_flag_and_done():
    server.JOBS["testjob123"] = {"progress": 0.5, "stage": "x",
                                 "done": False, "result": None,
                                 "error": None}
    r = client.post("/api/jobs/testjob123/cancel")
    assert r.status_code == 200
    assert r.json()["cancelled"] is True
    job = server.JOBS.pop("testjob123")
    assert job["cancelled"] is True and job["done"] is True
    assert "Cancelled" in job["error"]


def test_progress_recorder_raises_after_cancel():
    import pytest
    server.JOBS["testjob456"] = {"progress": 0.1, "stage": "x",
                                 "done": True, "cancelled": True,
                                 "result": None, "error": "c"}
    recorder = server._ProgressRecorder("testjob456")
    with pytest.raises(server._JobCancelled):
        recorder(0.5, desc="working")
    server.JOBS.pop("testjob456")


def test_cancel_button_in_state_js():
    js = (WEB / "state.js").read_text(encoding="utf-8")
    assert "cancel-task-btn" in js
    assert "/cancel" in js


def test_settings_defaults_wired():
    settings = (WEB / "settings.html").read_text(encoding="utf-8")
    for fid in ("defaultPlatform", "defaultVideoSize",
                "defaultClipDuration", "defaultTranscribeModel",
                "defaultStockSource", "defaultDownloadQuality",
                "defaultVoice", "defaultVoiceStyle",
                "defaultMusicVolume", "defaultCaptionsOn",
                "defaultCaptionColour", "defaultCaptionFont"):
        assert 'id="%s"' % fid in settings, fid
    js = (WEB / "state.js").read_text(encoding="utf-8")
    assert "sm-default-" in js
    assert "defaultTranscribeModel" in js
    assert "transcribeModel" in js


def test_visual_trim_timeline():
    import json as _json
    import shutil
    import subprocess
    html = (WEB / "crop.html").read_text(encoding="utf-8")
    assert 'id="trimTimeline"' in html
    assert 'id="trimHandleStart"' in html
    assert 'id="trimHandleEnd"' in html
    if shutil.which("node") is None:
        return
    script = """
global.document = { getElementById: () => ({value: 'custom'}),
                    addEventListener: () => {} };
const g = require(process.argv[1]);
console.log(JSON.stringify({
  clamp: g.clampTrim(-5, 999, 100),
  minLen: g.clampTrim(50, 50.2, 100),
  inverted: g.clampTrim(90, 10, 100),
}));
"""
    r = subprocess.run(["node", "-e", script, str(WEB / "crop.js")],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    out = _json.loads(r.stdout.strip())
    assert out["clamp"] == {"start": 0, "end": 100}
    assert out["minLen"]["end"] - out["minLen"]["start"] >= 1
    assert out["inverted"]["end"] > out["inverted"]["start"]


def test_prompts_visible_on_create_and_islamic():
    create = (WEB / "create.html").read_text(encoding="utf-8")
    assert "Prompts — Copy for AI" in create
    assert 'id="copyRoleTemplateBtn"' in create
    assert 'id="getPromptsBtn"' in create
    islamic = (WEB / "islamic.html").read_text(encoding="utf-8")
    assert 'id="hadeesPrompt"' in islamic
    assert 'data-copy-target="hadeesPrompt"' in islamic
