"""Full testing round fixes (2026-12-12): blockers B1-B8 + warnings.

Mocks/fake keys only. No real API key is ever used here.
"""
import json
import sys
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app as app_module
import server
from core import captions as captions_module
from core import topic_video as topic_module

BASE = Path(__file__).resolve().parents[1]
client = TestClient(server.app)


# B1: VAD data in the bundle
def test_spec_collects_faster_whisper_data():
    spec = (BASE / "shorts-maker.spec").read_text(encoding="utf-8")
    assert 'collect_data_files("faster_whisper")' in spec
    fw = pytest.importorskip("faster_whisper")
    vad = Path(fw.__file__).parent / "assets" / "silero_vad_v6.onnx"
    assert vad.is_file()


# B2: main export must not fade by default
def test_export_fade_default_off_batch_sends_explicitly():
    assert server.ExportRequest(token="t").fade_in_out is False
    batch_js = (BASE / "web" / "batch.js").read_text(encoding="utf-8")
    assert 'fade_in_out: el("fadeToggle").checked' in batch_js
    assert 'form.append("fade_in_out"' in batch_js
    app_js = (BASE / "web" / "app.js").read_text(encoding="utf-8")
    assert "fade_in_out" not in app_js


# B3: download allowlist + yt-dlp options
@pytest.mark.parametrize("url,expected", [
    ("https://www.pinterest.com/pin/123/", "Pinterest"),
    ("https://www.pinterest.co.uk/pin/123/", "Pinterest"),
    ("https://pinterest.de/pin/123/", "Pinterest"),
    ("https://pin.it/abc123", "Pinterest"),
    ("https://pinterest.evil.co/pin/123/", None),
    ("https://pinterest.local/pin/123/", None),
    ("https://pinterest.technology/pin/123/", None),
    ("https://pinterest.com.evil.com/pin/123/", None),
    ("https://pinterest.com/someuser/someboard/", None),
    ("https://www.youtube.com:443/watch?v=abc", "YouTube"),
    ("https://youtube.com./watch?v=abc", "YouTube"),
    ("https://www.youtube.com/watch?v=abc&list=PL1", "YouTube"),
    ("https://www.youtube.com/playlist?list=PL1", None),
    ("https://www.youtube.com/@somechannel", None),
    ("https://www.youtube.com/channel/UC123", None),
    ("https://youtu.be/abc123", "YouTube"),
    ("https://www.snapchat.com/spotlight/abc-DEF_123", "Snapchat"),
    ("https://www.snapchat.com/add/someuser", None),
    ("https://www.tiktok.com/@user/video/123", "TikTok"),
    ("https://www.tiktok.com/@user", None),
    ("https://vm.tiktok.com/abc123/", "TikTok"),
    ("https://example.com/video.mp4", None),
])
def test_download_service_allowlist(url, expected):
    assert app_module._download_service(url) == expected


def test_download_opts_hardened(monkeypatch):
    captured = {}

    class FakeDL:
        def __init__(self, opts):
            captured.update(opts)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def download(self, urls):
            out = captured["outtmpl"].replace("%(ext)s", "mp4")
            Path(out).write_bytes(b"fake")

    fake = type(sys)("yt_dlp")
    fake.YoutubeDL = FakeDL
    monkeypatch.setitem(sys.modules, "yt_dlp", fake)
    monkeypatch.setattr(app_module, "_find_js_runtime",
                        lambda: ("deno", "/fake/deno"))
    path = app_module.download_video_url(
        "https://www.youtube.com/watch?v=abc&list=PL1")
    try:
        assert captured["noplaylist"] is True
        assert captured["max_filesize"] == 500 * 1024 * 1024
        assert captured["socket_timeout"] == 30
    finally:
        Path(path).unlink(missing_ok=True)


# B4: auto-restore only when settings match
def _find_hooks_env(monkeypatch, tmp_path, saved):
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"fake-video")
    monkeypatch.setattr(app_module, "VIDEOS_DIR", tmp_path)
    monkeypatch.setattr(app_module, "load_project", lambda p: saved)
    monkeypatch.setattr(app_module, "probe_video", lambda p: {
        "has_audio": True, "duration": 60.0, "width": 100,
        "height": 100})
    monkeypatch.setattr(app_module, "extract_wav", lambda a, b: None)
    monkeypatch.setattr(app_module, "rms_per_second", lambda p: [0.1])
    monkeypatch.setattr(app_module, "transcribe_cached",
                        lambda *a, **k: ([{"start": 0.0, "end": 1.0,
                                           "text": "hi"}], ""))
    monkeypatch.setattr(app_module, "score_clips", lambda *a, **k: [
        {"start": 0.0, "end": 30.0, "score": 9.0, "reason": "fresh"}])
    saved_calls = []
    monkeypatch.setattr(app_module, "save_project",
                        lambda *a, **k: saved_calls.append((a, k)))
    return video, saved_calls


def _saved_project(**overrides):
    saved = {
        "platform": "YouTube Shorts", "clip_duration": "30 seconds",
        "language": "auto",
        "transcribe_model": "Accurate - small (best for Urdu, slowest)",
        "custom_duration": None, "skip_transcription": False,
        "words": [{"start": 0.0, "end": 1.0, "text": "old"}],
        "candidates": [{"start": 0.0, "end": 30.0, "score": 1.0,
                        "reason": "saved", "audio": 0.5}],
        "transcript": "old", "saved_at": "2026-12-12 10:00:00",
    }
    saved.update(overrides)
    return saved


def test_restore_when_settings_match(monkeypatch, tmp_path):
    video, _ = _find_hooks_env(monkeypatch, tmp_path, _saved_project())
    _state, status, rows, *_ = app_module.handle_find_hooks(str(video), "", "auto", False)
    assert "restored" in status
    assert rows[0][3] == 1.0  # saved score, not re-scored


@pytest.mark.parametrize("overrides,kwargs", [
    ({"clip_duration": "15 seconds"}, {}),
    ({"platform": "TikTok"}, {}),
    ({"language": "Urdu"}, {}),
    ({"transcribe_model": "Fast - tiny"}, {}),
    ({}, {"clip_duration": "15 seconds"}),
    ({}, {"language": "Urdu"}),
])
def test_no_restore_when_settings_differ(monkeypatch, tmp_path,
                                         overrides, kwargs):
    video, _ = _find_hooks_env(monkeypatch, tmp_path,
                               _saved_project(**overrides))
    kwargs.setdefault("language", "auto")
    _state, status, rows, *_ = app_module.handle_find_hooks(
        str(video), "", captions_on=False, **kwargs)
    assert "restored" not in status
    assert rows[0][4] == "fresh"


def test_save_project_stores_settings(monkeypatch, tmp_path):
    monkeypatch.setattr(app_module, "PROJECTS_DIR", tmp_path)
    video = tmp_path / "v.mp4"
    video.write_bytes(b"x")
    state = {"video": str(video), "words": [], "candidates": [],
             "transcript": "",
             "settings": {"language": "Urdu",
                          "transcribe_model": "Fast - tiny",
                          "custom_duration": "45",
                          "skip_transcription": True}}
    app_module.save_project(state, "TikTok", "Custom")
    data = json.loads((tmp_path / "v.json").read_text(encoding="utf-8"))
    assert data["language"] == "Urdu"
    assert data["transcribe_model"] == "Fast - tiny"
    assert data["custom_duration"] == "45"
    assert data["skip_transcription"] is True


# B5: edited transcript is really used
def test_remap_edited_words_same_and_different_count():
    words = [{"start": 0.0, "end": 1.0, "text": "a"},
             {"start": 1.0, "end": 2.0, "text": "b"}]
    same = app_module.remap_edited_words(words, "hello world")
    assert [w["text"] for w in same] == ["hello", "world"]
    assert same[1]["start"] == 1.0
    more = app_module.remap_edited_words(words, "one two three four")
    assert [w["text"] for w in more] == ["one", "two", "three", "four"]
    assert more[0]["start"] == 0.0 and more[-1]["end"] >= 2.0
    assert all(more[i]["end"] <= more[i + 1]["end"]
               for i in range(len(more) - 1))
    assert app_module.remap_edited_words(words, "") == []
    assert app_module.remap_edited_words([], "hello") == []


def test_edited_transcript_flows_to_srt_titles_and_state(
        monkeypatch, tmp_path):
    monkeypatch.setattr(app_module, "save_project",
                        lambda *a, **k: None)
    state = {"video": "v.mp4",
             "words": [{"start": 0.0, "end": 1.0, "text": "old"},
                       {"start": 1.0, "end": 2.0, "text": "words"}],
             "candidates": [{"start": 0.0, "end": 2.0, "score": 1}],
             "transcript": "old words"}
    new_state, note = app_module.handle_save_transcript(
        state, "brand new edited text")
    assert "edited text will be used" in note
    srt = tmp_path / "out.srt"
    app_module.write_srt(new_state["words"], 0.0, 2.0, srt)
    assert "brand" in srt.read_text(encoding="utf-8")
    titles = app_module.titles_and_hashtags(
        new_state["words"], {"start": 0.0, "end": 2.0})
    assert "brand" in " ".join(titles["titles"]).lower() or \
        "brand" in titles["facebook"]
    # Server stores the returned state.
    token = uuid.uuid4().hex
    server.STATES[token] = state
    try:
        resp = client.post("/api/transcript", json={
            "token": token, "transcript": "server side edit"})
        assert resp.status_code == 200
        assert [w["text"] for w in server.STATES[token]["words"]] == \
            ["server", "side", "edit"]
    finally:
        server.STATES.pop(token, None)


def test_transcript_save_after_skip_is_honest():
    state = {"video": "v.mp4", "words": [], "candidates": [],
             "transcript": ""}
    _state, note = app_module.handle_save_transcript(state, "typed")
    assert "skipped" in note and "SRT will be used" not in note


# B6: Host / Origin guard
def test_host_origin_guard():
    assert client.get("/api/health").status_code == 200
    assert client.get(
        "/api/health", headers={"host": "evil.example"}
    ).status_code == 403
    assert client.post(
        "/api/transcript", json={"token": "x", "transcript": "y"},
        headers={"origin": "https://evil.example"}).status_code == 403
    assert client.post(
        "/api/transcript", json={"token": "x", "transcript": "y"},
        headers={"sec-fetch-site": "cross-site"}).status_code == 403
    # Local UI origin still works (404 = unknown token, not blocked).
    assert client.post(
        "/api/transcript", json={"token": "x", "transcript": "y"},
        headers={"host": "127.0.0.1:8000",
                 "origin": "http://127.0.0.1:8000",
                 "sec-fetch-site": "same-origin"}).status_code == 404


# B7 + caption-status honesty + adjust note, real small export
def test_multi_clip_export_per_clip_files():
    src = BASE / "storage" / "test_video.mp4"
    if not src.is_file():
        pytest.skip("test video missing")
    stem = "qa_multi_" + uuid.uuid4().hex[:8]
    video = BASE / "storage" / "videos" / (stem + ".mp4")
    video.parent.mkdir(parents=True, exist_ok=True)
    video.write_bytes(src.read_bytes())
    words = ([{"start": float(i), "end": float(i) + 0.9,
               "text": "word%d" % i} for i in range(20)])
    token = uuid.uuid4().hex
    server.STATES[token] = {
        "video": str(video), "words": words,
        "candidates": [
            {"start": 0.0, "end": 6.0, "score": 9.0, "reason": "a"},
            {"start": 10.0, "end": 16.0, "score": 8.0, "reason": "b"}],
        "transcript": " ".join(w["text"] for w in words)}
    try:
        resp = client.post("/api/export", json={
            "token": token, "clip_indexes": [0, 1],
            "start_adj": "0:01", "cover_tick": True,
            "captions_on": False})
        body = resp.json()
        assert "error" not in body, body
        assert len(body["exports"]) == 2
        for item in body["exports"]:
            assert item["video_url"] and item["srt_url"]
            assert item["cover_url"]
        assert body["exports"][0]["video_url"] != \
            body["exports"][1]["video_url"]
        assert body["video_url"] == body["exports"][0]["video_url"]
        assert body["srt_url"] == body["exports"][0]["srt_url"]
        assert "Adjust start/end ignored" in body["status"]
        assert "SRT file provided" in body["status"]
    finally:
        server.STATES.pop(token, None)
        video.unlink(missing_ok=True)
        for f in (BASE / "storage" / "outputs").glob(stem + "*"):
            f.unlink(missing_ok=True)


def test_caption_status_honest_without_words():
    src = BASE / "storage" / "test_video.mp4"
    if not src.is_file():
        pytest.skip("test video missing")
    state = {"video": str(src), "words": [],
             "candidates": [{"start": 0.0, "end": 6.0, "score": 9.0,
                             "reason": "a"}],
             "transcript": ""}
    label = "Clip 1 - 0:00 to 0:06 - Score 9.0"
    try:
        _v, srt, status, _t, _c = app_module.handle_export(
            state, [label], "", "", True, "yellow highlight",
            "YouTube Shorts", None, "Left", False, "")
        assert server._unwrap(srt) is None
        assert "no transcript words" in status
        assert "burned in (yellow" not in status
        _v, srt, status, _t, _c = app_module.handle_export(
            state, [label], "", "", False, "yellow highlight",
            "YouTube Shorts", None, "Left", False, "")
        assert "no SRT file" in status
        assert "SRT file provided" not in status
    finally:
        for f in (BASE / "storage" / "outputs").glob("test_video_clip1*"):
            f.unlink(missing_ok=True)


# B8: FFmpeg known-folders finder
def test_ffmpeg_finder_winget_packages_and_links(tmp_path):
    packages = (tmp_path / "Microsoft" / "WinGet" / "Packages"
                / "Gyan.FFmpeg_Microsoft.Winget.Source_8wekyb3d8bbwe"
                / "ffmpeg-7.1-full_build" / "bin")
    packages.mkdir(parents=True)
    (packages / "ffmpeg.exe").write_bytes(b"x")
    (packages / "ffprobe.exe").write_bytes(b"x")
    env = {"LOCALAPPDATA": str(tmp_path)}
    found = app_module.find_ffmpeg_dir(env, which=lambda name: None)
    assert found == str(packages)

    links_root = tmp_path / "links"
    links = links_root / "Microsoft" / "WinGet" / "Links"
    links.mkdir(parents=True)
    (links / "ffmpeg.exe").write_bytes(b"x")
    found = app_module.find_ffmpeg_dir(
        {"LOCALAPPDATA": str(links_root)}, which=lambda name: None)
    assert found == str(links)
    # PATH wins when present.
    found = app_module.find_ffmpeg_dir(
        env, which=lambda name: "/usr/bin/ffmpeg")
    assert found == "/usr/bin"


# Warnings
def test_time_carry_all_modules():
    assert app_module._fmt_srt_time(59.9996) == "00:01:00,000"
    assert server._fmt_srt_time(3599.9996) == "01:00:00,000"
    assert captions_module._srt_time(59.9996) == "00:01:00,000"
    assert captions_module._ass_time(59.999) == "0:01:00.00"


def test_music_amix_normalize_off():
    src = (BASE / "core" / "music.py").read_text(encoding="utf-8")
    assert "amix=inputs=2:duration=first:normalize=0" in src


def test_cover_position_one_clamped(monkeypatch, tmp_path):
    captured = {}
    monkeypatch.setattr(app_module, "_ffmpeg", lambda: "ffmpeg")

    def fake_run(cmd, timeout=600):
        captured["cmd"] = cmd
        Path(cmd[-1]).write_bytes(b"jpg")
        return 0, "", ""

    monkeypatch.setattr(app_module, "_run", fake_run)
    app_module.export_thumbnail(
        "v.mp4", {"start": 10.0, "end": 20.0}, tmp_path / "c.jpg",
        position=1.0)
    seek = float(captured["cmd"][captured["cmd"].index("-ss") + 1])
    assert seek == pytest.approx(19.9)


def test_adjust_mmss_parsing():
    assert app_module.parse_adjust_time("70") == 70.0
    assert app_module.parse_adjust_time("1:10") == 70.0
    assert app_module.parse_adjust_time("1:02:30") == 3750.0
    assert app_module.parse_adjust_time("") is None
    for bad in ("abc", "1:90", "nan", "inf", "-5", "1:2:3:4"):
        with pytest.raises(ValueError, match="mm:ss"):
            app_module.parse_adjust_time(bad, "Adjust start")
    state = {"video": "v.mp4",
             "candidates": [{"start": 0.0, "end": 30.0, "score": 1}]}
    _shown, note = app_module.handle_preview_clip(
        state, ["Clip 1 - x"], start_adj="abc")
    assert "mm:ss" in note


def test_installer_and_requirements():
    iss = (BASE / "installer" / "shorts-maker.iss").read_text(
        encoding="utf-8")
    assert iss.count("--silent --disable-interactivity") == 2
    req = (BASE / "requirements.txt").read_text(encoding="utf-8")
    assert "python-multipart" in req and "pydantic" in req


def test_gemini_key_in_header_not_url(monkeypatch):
    captured = {}

    class FakeResp:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            text = " ".join(["word"] * 60)
            return json.dumps({"candidates": [{"content": {
                "parts": [{"text": text}]}}]}).encode()

    def fake_open(request, timeout=30):
        captured["url"] = request.full_url
        captured["headers"] = dict(request.header_items())
        return FakeResp()

    monkeypatch.setattr(topic_module, "_open", fake_open)
    topic_module._gemini_script("nature", "FAKE-KEY-123", length="short")
    assert "FAKE-KEY-123" not in captured["url"]
    assert captured["headers"].get("X-goog-api-key") == "FAKE-KEY-123"


def test_generate_script_note_never_contains_key(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("failed https://x/?key=FAKE-KEY-123")

    monkeypatch.setattr(topic_module, "_gemini_script", boom)
    _script, note = topic_module.generate_script(
        "nature", "gemini", "FAKE-KEY-123", length="short")
    assert "FAKE-KEY-123" not in note and "key=" not in note


def test_stock_download_safety(monkeypatch, tmp_path):
    assert topic_module._safe_stock_id("../../etc/passwd") == "etcpasswd"
    dest = tmp_path / "x.mp4"
    assert topic_module._download_stock_file(
        "http://example.com/x.mp4", dest) is False
    assert not dest.exists()
    # Pixabay query truncated to 100 chars.
    captured = {}

    def fake_open(request, timeout=30):
        captured["url"] = request.full_url
        raise OSError("offline")

    monkeypatch.setattr(topic_module, "_open", fake_open)
    paths, reason = topic_module.fetch_pixabay(
        "nature " * 40, "FAKE-KEY", count=1)
    assert paths == [] and "FAKE-KEY" not in (reason or "")
    from urllib.parse import parse_qs, urlparse
    query = parse_qs(urlparse(captured["url"]).query)
    assert len(query["q"][0]) <= 100


def test_topic_safe_error_passthrough():
    assert server._safe_topic_error(
        RuntimeError("FFmpeg is not installed or not on PATH.")) == \
        "FFmpeg is not installed or not on PATH."
    assert server._safe_topic_error(
        RuntimeError("boom C:\\Users\\x\\secret.mp4")) == \
        "Topic video failed. Try again."


def test_temp_names_have_uuid_suffix():
    for name in ("app.py", "server.py"):
        src = (BASE / name).read_text(encoding="utf-8")
        for fixed in ('"_speedfade.mp4"', '"_wbw.mp4"',
                      '"_music.mp4"', '"_meme.mp4"', '"_cap.mp4"'):
            assert fixed not in src, (name, fixed)


def test_try_import_logs_module_and_type(capsys):
    assert app_module._try_import("core.does_not_exist_xyz") is None
    err = capsys.readouterr().err
    assert "core.does_not_exist_xyz" in err
    assert "ModuleNotFoundError" in err
