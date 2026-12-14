"""Tests for the second-page features (web/batch.html + server.py).

Music preview + volume slider, Pixabay stock, topic-video length,
review + approve drafts, settings import/export, and the
word-by-word / clip-speed / fade wiring. Uses
fastapi.testclient.TestClient against the app object in server.py;
no real server is started. The shared fixture storage/test_video.mp4
(60 seconds) is NEVER deleted. Anything these tests create in
storage/* is removed again at the end of the session.
"""

import io
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import server

BASE_DIR = Path(__file__).resolve().parent.parent
STORAGE_DIR = BASE_DIR / "storage"
TEST_VIDEO = STORAGE_DIR / "test_video.mp4"

client = TestClient(server.app)

_TRACKED_DIRS = [
    STORAGE_DIR / "projects",
    STORAGE_DIR / "videos",
    STORAGE_DIR / "outputs",
    STORAGE_DIR / "music",
    STORAGE_DIR / "voiceovers",
    STORAGE_DIR / "material",
    STORAGE_DIR / "cache" / "uploads",
]


def _snapshot():
    found = {}
    for d in _TRACKED_DIRS:
        found[d] = set(p.name for p in d.iterdir()) if d.is_dir() else set()
    return found


@pytest.fixture(scope="session", autouse=True)
def _cleanup_created_files():
    before = _snapshot()
    yield
    for d in _TRACKED_DIRS:
        if not d.is_dir():
            continue
        for name in set(p.name for p in d.iterdir()) - before[d]:
            target = d / name
            if target.is_dir():
                shutil.rmtree(target, ignore_errors=True)
            else:
                target.unlink(missing_ok=True)


def _read_sse_events(response):
    events = []
    for line in response.iter_lines():
        if line.startswith("data:"):
            events.append(json.loads(line[5:].strip()))
    return events


def _wait_for_job_done(job_id, timeout=300):
    with client.stream("GET", "/api/jobs/%s/events" % job_id,
                       timeout=timeout) as response:
        assert response.status_code == 200
        events = _read_sse_events(response)
    assert events, "SSE stream ended with no events"
    final = events[-1]
    assert final.get("done") is True, "last SSE event is not done: %r" % final
    return final


def _run_find_hooks_once():
    """Run Find Hooks once on the shared test video (audio only, fast)
    and return the job result dict."""
    assert TEST_VIDEO.is_file(), "missing test fixture %s" % TEST_VIDEO
    with open(TEST_VIDEO, "rb") as f:
        response = client.post(
            "/api/find-hooks",
            files={"file": ("test_video.mp4", f, "video/mp4")},
            data={"platform": "YouTube Shorts",
                  "clip_duration": "30 seconds",
                  "skip_transcription": "true"})
    assert response.status_code == 202
    final = _wait_for_job_done(response.json()["job_id"])
    assert "error" not in final, "find-hooks job failed: %r" % final
    return final["result"]


@pytest.fixture(scope="session")
def export_token():
    """One shared Find Hooks token for the export tests."""
    return _run_find_hooks_once()["token"]


def _make_tone_mp3(path, seconds=2):
    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg not on PATH")
    result = subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi",
         "-i", "sine=frequency=440:duration=%d" % seconds,
         "-c:a", "libmp3lame", str(path)],
        capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert path.is_file(), "tone file not created: %s" % path


def _upload_tone_music(tmp_path):
    tone = tmp_path / "tone.mp3"
    _make_tone_mp3(tone)
    with open(tone, "rb") as f:
        response = client.post(
            "/api/music",
            files={"file": ("tone.mp3", f, "audio/mpeg")})
    assert response.status_code == 200
    assert "error" not in response.json(), response.json()
    return response.json()["music_id"]


def _probe_duration(path):
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "csv=p=0", str(path)],
        capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    return float(result.stdout.strip())


def _volumedetect(path):
    result = subprocess.run(
        ["ffmpeg", "-i", str(path), "-af", "volumedetect",
         "-vn", "-sn", "-dn", "-f", "null", "-"],
        capture_output=True, text=True)
    for line in (result.stderr or "").splitlines():
        if "mean_volume" in line:
            return float(line.split("mean_volume:")[1].split("dB")[0].strip())
    raise AssertionError("no mean_volume in volumedetect output")


def _export(token, **overrides):
    body = {
        "token": token, "clip_indexes": [0],
        "captions_on": False, "caption_style": "yellow highlight",
        "platform": "YouTube Shorts", "photo_side": "Left",
        "meme_tick": False, "meme_choice": "",
        "cover_tick": False, "video_size": "9:16 Reel - 1080x1920",
        "music_tick": False, "music_id": None,
        "clip_speed": 1, "fade_in_out": False,
    }
    body.update(overrides)
    response = client.post("/api/export", json=body)
    assert response.status_code == 200
    return response.json()


# ---------------------------------------------------------------------------
# Music preview + volume slider.
# ---------------------------------------------------------------------------

def test_music_preview_serves_file(tmp_path):
    music_id = _upload_tone_music(tmp_path)
    response = client.get("/api/music/preview", params={"name": music_id})
    assert response.status_code == 200
    assert "audio" in response.headers.get("content-type", "")
    assert len(response.content) > 1000


def test_music_preview_rejects_unknown_and_traversal():
    assert client.get("/api/music/preview",
                      params={"name": "no-such-file.mp3"}).status_code == 404
    assert client.get("/api/music/preview",
                      params={"name": "../test_video.mp4"}).status_code == 404
    assert client.get("/api/music/preview",
                      params={"name": ""}).status_code == 404


def test_music_volume_reaches_export(export_token, tmp_path):
    """The slider value reaches the mix: the same clip exported
    with music_volume 0.05 vs 0.30 must sound clearly louder at
    0.30 (mean volume, FFmpeg volumedetect)."""
    music_id = _upload_tone_music(tmp_path)
    volumes = {}
    for volume in (0.05, 0.30):
        body = _export(export_token, music_tick=True, music_id=music_id,
                       music_volume=volume)
        assert "error" not in body, body
        assert "Background music added" in body["status"]
        path = STORAGE_DIR / body["video_url"][len("/media/"):]
        assert path.is_file()
        volumes[volume] = _volumedetect(path)
    assert volumes[0.30] - volumes[0.05] > 1.0, volumes


# ---------------------------------------------------------------------------
# Settings import / export (keys never in the backup).
# ---------------------------------------------------------------------------

def test_settings_export_strips_keys():
    payload = {
        "platform": "TikTok",
        "clip_speed": 1.5,
        "music_volume": 0.2,
        "pexels_key": "SECRET_PEXELS_123",
        "pixabay_key": "SECRET_PIXABAY_123",
        "groq_key": "SECRET_GROQ_123",
        "gemini_key": "SECRET_GEMINI_123",
        "some_token": "SECRET_TOKEN_123",
    }
    response = client.post("/api/settings/export", json=payload)
    assert response.status_code == 200
    assert "attachment" in response.headers.get("content-disposition", "")
    text = response.text
    for secret in ("SECRET_PEXELS_123", "SECRET_PIXABAY_123",
                   "SECRET_GROQ_123", "SECRET_GEMINI_123",
                   "SECRET_TOKEN_123"):
        assert secret not in text, "secret leaked into export: %s" % secret
    body = response.json()
    assert body["platform"] == "TikTok"
    assert body["clip_speed"] == 1.5
    assert body["music_volume"] == 0.2
    assert body["app"] == "shorts-maker"

    defaults = client.get("/api/settings/export")
    assert defaults.status_code == 200
    assert "attachment" in defaults.headers.get("content-disposition", "")
    assert defaults.json()["platform"] == "YouTube Shorts"


def test_settings_import_round_trip():
    exported = client.post("/api/settings/export", json={
        "platform": "TikTok", "clip_duration": "60 seconds",
        "caption_style": "Word by word", "clip_speed": 2,
        "music_choice": "tone.mp3", "music_volume": 0.25,
        "voice": "ur-PK-AsadNeural", "topic_length": "short",
        "stock_source": "pixabay", "fade_in_out": False,
        "pexels_key": "MUST_NOT_SURVIVE",
    }).json()
    assert "MUST_NOT_SURVIVE" not in json.dumps(exported)
    imported = client.post("/api/settings/import", json=exported)
    assert imported.status_code == 200
    applied = imported.json()["settings"]
    assert applied["platform"] == "TikTok"
    assert applied["clip_duration"] == "60 seconds"
    assert applied["caption_style"] == "Word by word"
    assert applied["clip_speed"] == 2
    assert applied["music_choice"] == "tone.mp3"
    assert applied["music_volume"] == 0.25
    assert applied["voice"] == "ur-PK-AsadNeural"
    assert applied["topic_length"] == "short"
    assert applied["stock_source"] == "pixabay"
    assert applied["fade_in_out"] is False
    assert "pexels_key" not in applied


def test_settings_import_rejects_bad_values():
    imported = client.post("/api/settings/import", json={
        "platform": "Nope",
        "clip_duration": "45 seconds",
        "music_volume": 9,
        "clip_speed": 3,
        "fade_in_out": "yes",
        "unknown_field": "drop me",
        "pixabay_key": "SECRET",
    })
    assert imported.status_code == 200
    body = imported.json()
    applied = body["settings"]
    assert "platform" not in applied
    assert "clip_duration" not in applied
    assert applied["music_volume"] == 0.30
    assert "clip_speed" not in applied
    assert applied["fade_in_out"] is True
    assert "unknown_field" not in applied
    assert "pixabay_key" not in applied
    assert "pixabay_key" in body["ignored"]
    assert "unknown_field" in body["ignored"]


# ---------------------------------------------------------------------------
# Pixabay stock + topic length (core/topic_video.py).
# ---------------------------------------------------------------------------

def test_pixabay_no_key_falls_back_to_own_clips():
    from core import topic_video as topic_module

    paths, note = topic_module.choose_material(
        "morning routine", own_paths=[str(TEST_VIDEO)])
    assert paths == [str(TEST_VIDEO)]
    assert "own clips" in note
    paths, note = topic_module.choose_material(
        "morning routine", stock_source="pixabay",
        own_paths=[str(TEST_VIDEO)])
    assert paths == [str(TEST_VIDEO)]
    assert "Pixabay" in note
    paths, note = topic_module.choose_material(
        "morning routine", stock_source="pixabay",
        pixabay_key="invalid-key-xyz",
        own_paths=[str(TEST_VIDEO)])
    assert paths == [str(TEST_VIDEO)], "bad Pixabay key must fall back"
    assert "own clips" in note
    paths, note = topic_module.choose_material("morning routine")
    assert paths == []
    assert "No material video" in note


class _FakeResponse:
    """Minimal urlopen response stand-in (context manager + read)."""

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


def test_pixabay_wrong_key_says_key_looks_wrong(monkeypatch):
    """HTTP 400 from Pixabay = key rejected. The note must say so
    plainly (Haroon could not tell a wrong key from no internet),
    must never contain the key, and own clips still fall back."""
    import urllib.error

    from core import topic_video as topic_module

    def fake_urlopen(request, timeout=None, context=None):
        raise urllib.error.HTTPError(
            "https://pixabay.com/api/videos/", 400, "Bad Request",
            None, None)

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    paths, note = topic_module.choose_material(
        "nature", stock_source="pixabay",
        pixabay_key="FAKE-KEY-DO-NOT-USE")
    assert paths == []
    assert "Pixabay key looks wrong" in note
    assert "FAKE-KEY-DO-NOT-USE" not in note
    paths, note = topic_module.choose_material(
        "nature", stock_source="pixabay",
        pixabay_key="FAKE-KEY-DO-NOT-USE",
        own_paths=[str(TEST_VIDEO)])
    assert paths == [str(TEST_VIDEO)]
    assert "Pixabay key looks wrong" in note
    assert "own clips" in note


def test_pixabay_no_hits_says_topic_message(monkeypatch):
    from core import topic_video as topic_module

    def fake_urlopen(request, timeout=None, context=None):
        return _FakeResponse(json.dumps({"hits": []}).encode())

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    paths, note = topic_module.choose_material(
        "some very specific topic", stock_source="pixabay",
        pixabay_key="FAKE-KEY-DO-NOT-USE")
    assert paths == []
    assert "Pixabay has no videos for this topic" in note


def test_pixabay_network_error_says_internet_message(monkeypatch):
    import ssl
    import urllib.error

    from core import topic_video as topic_module

    for failure in (urllib.error.URLError("no route to host"),
                    urllib.error.URLError(
                        ssl.SSLError("certificate verify failed")),
                    TimeoutError("timed out")):
        def fake_urlopen(request, timeout=None, context=None,
                         failure=failure):
            raise failure

        monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
        paths, note = topic_module.choose_material(
            "nature", stock_source="pixabay",
            pixabay_key="FAKE-KEY-DO-NOT-USE")
        assert paths == []
        assert "Could not reach Pixabay" in note
        assert "Check your internet" in note


def test_pixabay_success_downloads_clip(monkeypatch, tmp_path):
    """Success path unchanged, and requests carry a normal
    User-Agent plus an SSL context (frozen-app HTTPS fix)."""
    from core import topic_video as topic_module

    monkeypatch.setenv("SHORTS_MAKER_MATERIAL_STORAGE", str(tmp_path))
    seen = []

    def fake_urlopen(request, timeout=None, context=None):
        seen.append((request, context))
        if "pixabay.com/api/videos" in request.full_url:
            payload = {"hits": [{
                "id": 42,
                "videos": {"large": {
                    "url": "https://cdn.example.invalid/clip.mp4"}},
            }]}
            return _FakeResponse(json.dumps(payload).encode())
        return _FakeResponse(b"fake-mp4-bytes")

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    paths, note = topic_module.choose_material(
        "nature", stock_source="pixabay",
        pixabay_key="FAKE-KEY-DO-NOT-USE")
    assert len(paths) == 1
    assert Path(paths[0]).read_bytes() == b"fake-mp4-bytes"
    assert note == "Stock video from Pixabay (1 clip)."
    assert len(seen) == 2
    for request, context in seen:
        assert request.get_header("User-agent")
        assert "Python-urllib" not in request.get_header("User-agent")
        assert context is not None


def test_pexels_wrong_key_says_key_looks_wrong(monkeypatch):
    import urllib.error

    from core import topic_video as topic_module

    def fake_urlopen(request, timeout=None, context=None):
        raise urllib.error.HTTPError(
            "https://api.pexels.com/videos/search", 401,
            "Unauthorized", None, None)

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    paths, note = topic_module.choose_material(
        "nature", stock_source="pexels",
        pexels_key="FAKE-KEY-DO-NOT-USE")
    assert paths == []
    assert "Pexels key looks wrong" in note
    assert "FAKE-KEY-DO-NOT-USE" not in note


def test_topic_length_scripts_differ():
    from core import topic_video as topic_module

    counts = {}
    for length in ("short", "medium", "long"):
        script = topic_module.build_template_script("morning routine",
                                                    length=length)
        counts[length] = len(script.split())
        assert "morning routine" in script.lower()
    assert 30 <= counts["short"] <= 60, counts
    assert 65 <= counts["medium"] <= 95, counts
    assert 130 <= counts["long"] <= 180, counts
    assert counts["short"] < counts["medium"] < counts["long"], counts


def test_topic_video_word_by_word_preset(tmp_path):
    """make_topic_video burns the word_by_word preset when asked:
    the karaoke-fill ASS is used and the video + SRT come out."""
    from core import topic_video as topic_module
    from core import captions as captions_module

    tone = tmp_path / "voiceover.mp3"
    _make_tone_mp3(tone, seconds=6)
    ass = captions_module.generate_ass(
        [{"text": "hello", "start": 0.0, "end": 1.0}],
        preset="word_by_word")
    assert "\\kf" in ass
    script = topic_module.build_template_script("morning routine",
                                                length="short")
    out_path = tmp_path / "topic.mp4"
    video_path, srt_path = topic_module.make_topic_video(
        "morning routine", script, "en-US-AriaNeural",
        [str(TEST_VIDEO)], str(out_path), captions_on=True,
        voiceover_path=str(tone), caption_style="Word by word")
    assert Path(video_path).is_file()
    assert srt_path and Path(srt_path).is_file()


# ---------------------------------------------------------------------------
# Review + approve drafts.
# ---------------------------------------------------------------------------

def _make_draft_record(tmp_path):
    """Render a real draft with a tone stand-in and register it in
    server.DRAFTS the way _run_topic_video does. Returns draft_id."""
    from core import topic_video as topic_module

    tone = tmp_path / "voiceover.mp3"
    _make_tone_mp3(tone, seconds=6)
    script = topic_module.build_template_script("morning routine",
                                                length="short")
    draft_id = "testdraft01"
    drafts_dir = STORAGE_DIR / "outputs" / "drafts"
    drafts_dir.mkdir(parents=True, exist_ok=True)
    draft_path = str(drafts_dir / ("%s_topic.mp4" % draft_id))
    video_path, srt_path = topic_module.make_topic_video(
        "morning routine", script, "en-US-AriaNeural",
        [str(TEST_VIDEO)], draft_path, captions_on=True,
        voiceover_path=str(tone))
    captions_text = ""
    if srt_path:
        captions_text = Path(srt_path).read_text(encoding="utf-8")
    server.DRAFTS[draft_id] = {
        "video_path": video_path,
        "srt_path": srt_path,
        "script": script,
        "script_note": "Template script (no free LLM key given).",
        "captions": captions_text,
        "approved": False,
        "final_path": None,
        "caption_style": "yellow highlight",
        "clip_speed": 1.0,
        "fade_in_out": True,
    }
    return draft_id


def test_topic_video_draft_approve_flow(tmp_path):
    draft_id = _make_draft_record(tmp_path)
    try:
        # Before approval: the export download is blocked.
        download = client.get(
            "/api/topic-video/drafts/%s/download" % draft_id)
        assert download.status_code == 409
        assert download.json()["status"] == "awaiting approval"
        draft = client.get("/api/topic-video/drafts/%s" % draft_id)
        assert draft.status_code == 200
        assert draft.json()["approved"] is False
        assert "Awaiting approval" in draft.json()["status"]

        # Approve: the final export file is produced.
        approved = client.post("/api/topic-video/approve",
                               json={"draft_id": draft_id})
        assert approved.status_code == 200
        body = approved.json()
        assert "Approved" in body["status"]
        assert body["video_url"].startswith("/media/outputs/")
        assert "/drafts/" not in body["video_url"]
        final_path = STORAGE_DIR / body["video_url"][len("/media/"):]
        assert final_path.is_file()

        # After approval: the download serves the file.
        download = client.get(
            "/api/topic-video/drafts/%s/download" % draft_id)
        assert download.status_code == 200
        assert "video" in download.headers.get("content-type", "")

        # Approving twice returns the same final URLs again.
        again = client.post("/api/topic-video/approve",
                            json={"draft_id": draft_id})
        assert again.status_code == 200
        assert "Already approved" in again.json()["status"]
        assert again.json()["video_url"] == body["video_url"]
    finally:
        server.DRAFTS.pop(draft_id, None)


def test_topic_video_approve_unknown_draft():
    assert client.post("/api/topic-video/approve",
                       json={"draft_id": "no-such-draft"}).status_code == 404
    assert client.get(
        "/api/topic-video/drafts/no-such-draft").status_code == 404
    assert client.get(
        "/api/topic-video/drafts/no-such-draft/download").status_code == 404


def test_run_topic_video_returns_draft(monkeypatch, tmp_path):
    """The job result is a DRAFT (draft_id + awaiting approval),
    not a final video. make_topic_video is stubbed so no live Edge
    TTS is needed; everything else is the real wiring."""
    from core import topic_video as topic_module

    def _fake_make_topic_video(topic, script, voice, material_paths,
                               out_path, captions_on=True,
                               voiceover_path=None,
                               caption_style="yellow highlight",
                               scene_weights=None, **_kwargs):
        Path(out_path).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(str(TEST_VIDEO), str(out_path))
        srt_path = str(Path(out_path).with_suffix(".srt"))
        Path(srt_path).write_text(
            "1\n00:00:00,000 --> 00:00:01,000\nhello\n\n",
            encoding="utf-8")
        return str(out_path), srt_path

    monkeypatch.setattr(topic_module, "make_topic_video",
                        _fake_make_topic_video)
    job_id = "testjobdraft01"
    server.JOBS[job_id] = {"progress": 0.0, "stage": "Starting...",
                           "done": False, "result": None, "error": None}
    try:
        server._run_topic_video(
            job_id, "morning routine", "", "en-US-AriaNeural", "", "",
            "", "", "", "auto", "stock", "", "", "cloudflare", "",
            "", "short", [str(TEST_VIDEO)], True,
            caption_style="Word by word", clip_speed=1.5,
            fade_in_out=True)
        job = server.JOBS[job_id]
        assert job["done"] is True
        assert "error" not in job or job.get("error") is None, job
        result = job["result"]
        assert result["draft_id"]
        assert "Awaiting approval" in result["status"]
        assert "SRT times scaled" in result["status"]
        assert result["caption_style"] == "Word by word"
        assert result["clip_speed"] == 1.5
        assert result["captions"].startswith("1\n")
        assert result["draft_id"] in server.DRAFTS
        draft_path = Path(server.DRAFTS[result["draft_id"]]["video_path"])
        assert draft_path.is_file()
        # The draft is sped up: 60s source at 1.5x is ~40s.
        duration = _probe_duration(draft_path)
        assert 38.0 < duration < 42.0, duration
    finally:
        draft_id = (server.JOBS.get(job_id, {}).get("result") or {}).get(
            "draft_id")
        if draft_id:
            server.DRAFTS.pop(draft_id, None)
        server.JOBS.pop(job_id, None)


# ---------------------------------------------------------------------------
# Clip speed + fade + SRT scaling on the batch export path.
# ---------------------------------------------------------------------------

def test_export_with_speed_and_fade(export_token):
    body = _export(export_token, clip_speed=1.5, fade_in_out=True)
    assert "error" not in body, body
    path = STORAGE_DIR / body["video_url"][len("/media/"):]
    assert path.is_file()
    # 30 second clip at 1.5x is ~20 seconds.
    duration = _probe_duration(path)
    assert 19.0 < duration < 21.0, duration


def test_export_invalid_speed_rejected(export_token):
    body = _export(export_token, clip_speed=3)
    assert "error" in body
    assert "Clip speed" in body["error"]


def test_scale_srt_file(tmp_path):
    srt = tmp_path / "test.srt"
    srt.write_text(
        "1\n00:00:10,000 --> 00:00:12,500\nhello world\n\n"
        "2\n00:01:00,000 --> 00:01:02,000\nsecond line\n",
        encoding="utf-8")
    assert server._scale_srt_file(str(srt), 2.0) is True
    text = srt.read_text(encoding="utf-8")
    assert "00:00:05,000 --> 00:00:06,250" in text
    assert "00:00:30,000 --> 00:00:31,000" in text
    assert server._scale_srt_file(str(srt), 1.0) is False
    assert server._scale_srt_file(str(tmp_path / "missing.srt"),
                                  2.0) is False


def test_export_word_by_word_captions(export_token):
    """caption_style "Word by word" burns the karaoke preset
    server-side (app.py has no such map entry). Synthetic words
    are injected into the state so there is something to burn."""
    state = server.STATES[export_token]
    clip = state["candidates"][0]
    original_words = state.get("words", [])
    state["words"] = [
        {"text": "hello", "start": float(clip["start"]),
         "end": float(clip["start"]) + 1.0},
        {"text": "world", "start": float(clip["start"]) + 1.0,
         "end": float(clip["start"]) + 2.0},
    ]
    try:
        body = _export(export_token, captions_on=True,
                       caption_style="Word by word",
                       clip_speed=1, fade_in_out=False)
        assert "error" not in body, body
        assert "Captions burned in (Word by word)" in body["status"], body
        assert body["srt_url"] and body["srt_url"].endswith(".srt")
        path = STORAGE_DIR / body["video_url"][len("/media/"):]
        assert path.is_file()
    finally:
        state["words"] = original_words


# ---------------------------------------------------------------------------
# Second page controls + config.
# ---------------------------------------------------------------------------

def test_batch_page_has_new_controls():
    # Controls now live on their own category pages:
    # Batch (batch/music/settings), Create (topic/voiceover).
    batch = client.get("/batch").text
    create = client.get("/create").text
    for marker in ("musicVolume", "musicPreview", "Music volume",
                   "captionStyle", "Caption style",
                   "clipSpeed", "Clip speed",
                   "fadeToggle", "Fade in and out",
                   "Settings backup",
                   "Export settings", "Import settings"):
        assert marker in batch, "missing from /batch: %s" % marker
    for marker in ("pixabayKey", "stockSource", "Stock source",
                   "topicLength", "Video length",
                   "topicCaptionStyle", "topicClipSpeed",
                   "topicFadeToggle", "approveTopicBtn",
                   "regenerateTopicBtn", "topicCaptionsBox",
                   "Review draft"):
        assert marker in create, "missing from /create: %s" % marker
    js = client.get("/batch.js")
    assert js.status_code == 200
    assert "Word by word" in js.text
    assert "word_by_word_captions" in js.text
    assert "/api/music/preview" in js.text
    assert "/api/topic-video/approve" in js.text
    assert "/api/settings/export" in js.text
    assert "/api/settings/import" in js.text


def test_config_has_new_fields():
    config = client.get("/api/config").json()
    assert config["topic_lengths"] == ["short", "medium", "long"]
    assert config["stock_sources"] == ["auto", "pixabay", "coverr",
                                       "pexels"]
    assert config["music_volume"] == {"min": 0.05, "max": 0.3,
                                      "default": 0.15}
    assert config["word_by_word_captions"] is True
    assert config["clip_speeds"] == [0.5, 1.0, 1.5, 2.0]
    assert config["fade_seconds"] == 0.5
