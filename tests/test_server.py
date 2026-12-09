"""Tests for server.py (FastAPI backend for the custom frontend).

Uses fastapi.testclient.TestClient against the app object in server.py;
no real server is started. The shared fixture storage/test_video.mp4
(60 seconds) is NEVER deleted. Anything these tests create in
storage/projects, storage/videos, storage/outputs or storage/cache/uploads
is removed again at the end of the session.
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

# Directories the tests may write into. Snapshot at session start,
# delete anything new at session end.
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
    """Collect the JSON payload of every `data:` line in an SSE stream."""
    events = []
    for line in response.iter_lines():
        if line.startswith("data:"):
            events.append(json.loads(line[5:].strip()))
    return events


def _wait_for_job_done(job_id, timeout=300):
    """Poll the SSE endpoint until the final done event arrives.
    Returns the final event payload."""
    with client.stream("GET", "/api/jobs/%s/events" % job_id,
                       timeout=timeout) as response:
        assert response.status_code == 200
        events = _read_sse_events(response)
    assert events, "SSE stream ended with no events"
    final = events[-1]
    assert final.get("done") is True, "last SSE event is not done: %r" % final
    return final


@pytest.fixture(scope="session")
def find_hooks_result():
    """Run Find Hooks once on the shared test video (audio only, fast)
    and return the final job result dict."""
    assert TEST_VIDEO.is_file(), "missing test fixture %s" % TEST_VIDEO
    with open(TEST_VIDEO, "rb") as f:
        response = client.post(
            "/api/find-hooks",
            files={"file": ("test_video.mp4", f, "video/mp4")},
            data={"platform": "YouTube Shorts",
                  "clip_duration": "30 seconds",
                  "skip_transcription": "true"})
    assert response.status_code == 202
    body = response.json()
    assert body.get("job_id"), "no job_id in %r" % body
    assert body["job_id"] == body["token"]
    final = _wait_for_job_done(body["job_id"])
    assert "error" not in final, "find-hooks job failed: %r" % final
    return final["result"]


def test_health():
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json() == {"ok": True}


def test_index_serves_frontend():
    response = client.get("/")
    assert response.status_code == 200
    assert "Shorts Maker" in response.text or "shorts" in response.text.lower()


def test_config():
    response = client.get("/api/config")
    assert response.status_code == 200
    config = response.json()
    assert config["platforms"] == ["YouTube Shorts", "Instagram Reels",
                                   "TikTok", "Facebook Reels"]
    assert config["platform_rules"]["YouTube Shorts"]["max_seconds"] == 60
    assert config["platform_rules"]["TikTok"]["max_seconds"] == 90
    assert "30 seconds" in config["clip_durations"]
    assert "Accurate - small (best for Urdu, slowest)" in \
        config["transcribe_models"]
    assert "9:16 Reel - 1080x1920" in config["video_sizes"]
    assert "yellow highlight" in config["caption_styles"]
    assert "auto" in config["languages"]
    assert "safe zone" in config["safe_zone_guide"].lower()


def test_find_hooks_returns_two_clips(find_hooks_result):
    # The 60-second test video yields 2 clips at 30 seconds.
    clips = find_hooks_result["clips"]
    assert len(clips) == 2
    first = clips[0]
    assert first["index"] == 0
    assert first["start"] == 0.0
    assert first["end"] == 30.0
    assert first["start_fmt"] == "0:00"
    assert first["end_fmt"] == "0:30"
    assert first["label"].startswith("Clip 1 - 0:00 to 0:30 - Score ")
    assert isinstance(first["score"], float)
    assert find_hooks_result["transcript"] == ""  # audio only, skipped
    video = find_hooks_result["video"]
    assert video["name"].endswith("test_video.mp4")
    assert video["duration"] == pytest.approx(60.0, abs=0.5)


def test_find_hooks_no_input_errors():
    response = client.post("/api/find-hooks", data={})
    assert response.status_code == 202
    final = _wait_for_job_done(response.json()["job_id"])
    assert final.get("done") is True
    assert "error" in final
    assert "upload a video file" in final["error"]


def test_unknown_job_events():
    with client.stream("GET", "/api/jobs/no-such-job/events") as response:
        events = _read_sse_events(response)
    assert events[-1] == {"done": True, "error": "Unknown job."}


def test_preview(find_hooks_result):
    token = find_hooks_result["token"]
    response = client.post("/api/preview", json={
        "token": token, "clip_index": 0, "start_adj": "", "end_adj": ""})
    assert response.status_code == 200
    body = response.json()
    assert "error" not in body, body
    assert body["preview_url"].startswith("/media/")
    assert body["preview_url"].endswith("preview_clip.mp4")
    media = client.get(body["preview_url"])
    assert media.status_code == 200
    assert media.headers["content-type"].startswith("video/")


def test_preview_unknown_token():
    response = client.post("/api/preview", json={
        "token": "no-such-token", "clip_index": 0})
    assert response.status_code == 404
    assert "error" in response.json()


def test_transcript_save(find_hooks_result):
    # Audio-only run has no words, so saving reports "no transcript".
    # The endpoint itself must still answer (not crash / 404).
    response = client.post("/api/transcript", json={
        "token": find_hooks_result["token"], "transcript": "edited"})
    assert response.status_code == 200
    assert "message" in response.json()


def test_export(find_hooks_result):
    token = find_hooks_result["token"]
    response = client.post("/api/export", json={
        "token": token, "clip_indexes": [0], "captions_on": False,
        "caption_style": "yellow highlight", "platform": "YouTube Shorts",
        "photo_side": "Left", "meme_tick": False, "meme_choice": "",
        "cover_tick": True, "video_size": "9:16 Reel - 1080x1920"})
    assert response.status_code == 200
    body = response.json()
    assert "error" not in body, body
    assert body["video_url"].startswith("/media/")
    assert body["video_url"].endswith(".mp4")
    assert body["cover_url"] and body["cover_url"].endswith(".jpg")
    assert "Exported 1 clip" in body["status"]
    assert "Clip 1:" in body["titles"]
    exported = STORAGE_DIR / body["video_url"][len("/media/"):]
    assert exported.is_file(), "exported file missing: %s" % exported
    if shutil.which("ffprobe") is None:
        pytest.skip("ffprobe not on PATH")
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=width,height", "-of", "csv=p=0",
         str(exported)], capture_output=True, text=True)
    assert probe.stdout.strip() == "1080,1920", probe.stdout


def test_export_unknown_token():
    response = client.post("/api/export", json={
        "token": "no-such-token", "clip_indexes": [0]})
    assert response.status_code == 404


def test_meme_endpoints():
    before = client.get("/api/memes")
    assert before.status_code == 200
    assert isinstance(before.json()["memes"], list)
    # A non-video upload must be rejected by the handler.
    response = client.post(
        "/api/memes",
        files={"file": ("notes.txt", b"not a video", "text/plain")})
    assert response.status_code == 200
    assert "Only video memes" in response.json()["note"]


def test_photo_rejects_non_image():
    response = client.post(
        "/api/photo",
        files={"file": ("notes.txt", b"not an image", "text/plain")})
    assert response.status_code == 400
    assert "error" in response.json()


def test_media_rejects_traversal():
    for bad in ("/media/../server.py", "/media/%2e%2e/server.py",
                "/media//etc/passwd"):
        response = client.get(bad)
        assert response.status_code in (400, 404), (bad, response.status_code)


def test_projects_list_load_delete(find_hooks_result):
    listed = client.get("/api/projects")
    assert listed.status_code == 200
    projects = listed.json()["projects"]
    assert projects, "find-hooks should have auto-saved a project"
    # The auto-saved project is the newest one.
    name = projects[0]["name"]
    assert "test_video" in name

    loaded = client.post("/api/projects/%s/load" % name)
    assert loaded.status_code == 200
    body = loaded.json()
    assert "error" not in body, body
    assert body["token"] != find_hooks_result["token"]
    assert len(body["clips"]) == 2
    assert body["video_name"].endswith("test_video.mp4")

    deleted = client.delete("/api/projects/%s" % name)
    assert deleted.status_code == 200
    assert "Deleted" in deleted.json()["message"]
    names = [p["name"] for p in deleted.json()["projects"]]
    assert name not in names
    # The saved video copy goes away with the project; the shared
    # fixture itself must still be there.
    assert TEST_VIDEO.is_file()
    assert not (STORAGE_DIR / "videos" / (name + ".mp4")).exists()


def test_project_name_traversal_rejected():
    # A name containing ".." reaches the route and must be rejected 400.
    response = client.post("/api/projects/a..b/load")
    assert response.status_code == 400
    response = client.delete("/api/projects/a..b")
    assert response.status_code == 400
    # An encoded slash is normalised by the HTTP client before it
    # reaches the route, so it can only ever be a 4xx, never a success.
    response = client.post("/api/projects/..%2Fsecret/load")
    assert response.status_code in (400, 404, 405)
    response = client.delete("/api/projects/..%2Fsecret")
    assert response.status_code in (400, 404, 405)


# ---------------------------------------------------------------------------
# Second page: batch, history, music (and the footer card look).
# ---------------------------------------------------------------------------

def test_batch_page_returns_200():
    response = client.get("/batch")
    assert response.status_code == 200
    assert "Batch" in response.text
    assert "Batch generation" in response.text
    assert "Task history" in response.text
    assert "Background music" in response.text


def test_batch_two_videos():
    assert TEST_VIDEO.is_file(), "missing test fixture %s" % TEST_VIDEO
    data = TEST_VIDEO.read_bytes()
    files = [
        ("files", ("test_video_a.mp4", io.BytesIO(data), "video/mp4")),
        ("files", ("test_video_b.mp4", io.BytesIO(data), "video/mp4")),
    ]
    response = client.post(
        "/api/batch",
        files=files,
        data={"platform": "YouTube Shorts",
              "clip_duration": "30 seconds",
              "skip_transcription": "true"})
    assert response.status_code == 202
    body = response.json()
    assert body.get("job_id"), "no job_id in %r" % body
    final = _wait_for_job_done(body["job_id"])
    assert "error" not in final, "batch job failed: %r" % final
    videos = final["result"]["videos"]
    assert len(videos) == 2
    for video in videos:
        # The 60-second test video yields 2 clips at 30 seconds.
        assert video["error"] is None, video
        assert len(video["clips"]) == 2
        assert video["token"], "batch video has no export token: %r" % video
        assert video["video"]["name"].endswith(".mp4")


def test_batch_no_files_rejected():
    response = client.post("/api/batch", files=[], data={})
    assert response.status_code in (400, 422)


def test_projects_list_has_clips_and_platform():
    listed = client.get("/api/projects")
    assert listed.status_code == 200
    projects = listed.json()["projects"]
    # The batch test above auto-saved projects, so the list is not empty.
    assert projects, "expected at least one saved project (batch test)"
    for project in projects:
        assert "name" in project and "saved_at" in project
        assert "clips" in project, project
        assert "platform" in project, project
        assert isinstance(project["clips"], int)
        assert isinstance(project["platform"], str)


def _make_tone_mp3(path, seconds=2):
    """Generate a small tone file with FFmpeg (sine wave). No fixture
    file is relied on: the music is created fresh for each test."""
    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg not on PATH")
    result = subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi",
         "-i", "sine=frequency=440:duration=%d" % seconds,
         "-c:a", "libmp3lame", str(path)],
        capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert path.is_file(), "tone file not created: %s" % path


def test_music_upload_and_list(tmp_path):
    tone = tmp_path / "tone.mp3"
    _make_tone_mp3(tone)
    with open(tone, "rb") as f:
        response = client.post(
            "/api/music",
            files={"file": ("tone.mp3", f, "audio/mpeg")})
    assert response.status_code == 200
    body = response.json()
    assert "error" not in body, body
    assert body["name"] == "tone.mp3"
    assert body["music_id"] == "tone.mp3"
    assert "tone.mp3" in body["music"]
    listed = client.get("/api/music")
    assert listed.status_code == 200
    assert "tone.mp3" in listed.json()["music"]


def test_music_upload_rejects_non_audio():
    response = client.post(
        "/api/music",
        files={"file": ("notes.txt", b"not audio", "text/plain")})
    assert response.status_code == 400
    assert "error" in response.json()


def _run_find_hooks_once():
    """Run Find Hooks once on the shared test video (audio only, fast)
    and return the job result dict. Self-contained: the session
    fixture's video is deleted by the project delete test, so tests
    that run after it must not reuse that fixture's token."""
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


def test_export_with_music(tmp_path):
    token = _run_find_hooks_once()["token"]
    tone = tmp_path / "tone.mp3"
    _make_tone_mp3(tone)
    with open(tone, "rb") as f:
        uploaded = client.post(
            "/api/music",
            files={"file": ("tone.mp3", f, "audio/mpeg")})
    assert uploaded.status_code == 200
    music_id = uploaded.json()["music_id"]
    response = client.post("/api/export", json={
        "token": token, "clip_indexes": [0],
        "captions_on": False, "caption_style": "yellow highlight",
        "platform": "YouTube Shorts", "photo_side": "Left",
        "meme_tick": False, "meme_choice": "",
        "cover_tick": False, "video_size": "9:16 Reel - 1080x1920",
        "music_tick": True, "music_id": music_id})
    assert response.status_code == 200
    body = response.json()
    assert "error" not in body, body
    assert body["video_url"].startswith("/media/")
    assert body["video_url"].endswith(".mp4")
    assert "Background music added" in body["status"]
    exported = STORAGE_DIR / body["video_url"][len("/media/"):]
    assert exported.is_file(), "exported file missing: %s" % exported
    if shutil.which("ffprobe") is None:
        pytest.skip("ffprobe not on PATH")
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries",
         "stream=codec_type,codec_name", "-of", "csv=p=0",
         str(exported)], capture_output=True, text=True)
    streams = probe.stdout.strip().splitlines()
    # CSV order is codec_name,codec_type ("h264,video").
    assert "h264,video" in streams, probe.stdout
    assert "aac,audio" in streams, probe.stdout


def test_footer_card_look_on_both_pages():
    """Footer tile look (Haroon 2026-12-09): the same card look as
    the step cards on both pages — one shared stylesheet rule, one
    shared footer class, text unchanged."""
    css = client.get("/style.css")
    assert css.status_code == 200
    assert ".footer-card::before" in css.text
    assert "linear-gradient(90deg" in css.text
    assert "#f8fafc" in css.text
    for page in ("/", "/batch"):
        response = client.get(page)
        assert response.status_code == 200
        assert 'class="card footer-card"' in response.text
        assert "Shorts Maker" in response.text
        assert "Developed by Haroon Haider" in response.text
        assert "Free, local, no paid API, v1.0 M1" in response.text


# ---------------------------------------------------------------------------
# Second page only: free voiceover + free topic-to-video.
# ---------------------------------------------------------------------------

def test_voices_endpoint():
    response = client.get("/api/voices")
    assert response.status_code == 200
    voices = response.json()["voices"]
    names = [v["name"] for v in voices]
    assert "en-US-AriaNeural" in names
    assert "en-US-GuyNeural" in names
    assert "en-US-JennyNeural" in names
    assert "en-GB-SoniaNeural" in names
    assert "ur-PK-UzmaNeural" in names
    assert "ur-PK-AsadNeural" in names
    for voice in voices:
        assert voice["label"] and voice["lang"]


def test_voice_list_live():
    """Live Edge TTS voice list, with the SSL patch (needs internet).
    Proves the sandbox egress CA issue is worked around: without the
    patch this fails with CERTIFICATE_VERIFY_FAILED."""
    import asyncio

    from core import voiceover as voiceover_module

    names = asyncio.run(voiceover_module.fetch_live_voices())
    assert "ur-PK-AsadNeural" in names
    assert "ur-PK-UzmaNeural" in names
    assert "en-US-AriaNeural" in names


def test_template_script_mentions_topic():
    from core import topic_video as topic_module

    script = topic_module.build_template_script("morning routine")
    assert "morning routine" in script.lower()
    words = script.split()
    assert 130 <= len(words) <= 180, "template script is %d words" % len(words)


def test_generate_script_falls_back_without_key():
    from core import topic_video as topic_module

    script, note = topic_module.generate_script("morning routine")
    assert "morning routine" in script.lower()
    assert "Template" in note


def test_voiceover_script_validation():
    from core import voiceover as voiceover_module

    assert voiceover_module.validate_script("") is not None
    assert voiceover_module.validate_script("   ") is not None
    assert voiceover_module.validate_script("x" * 2001) is not None
    assert voiceover_module.validate_script("Hello world.") is None


def test_voiceover_synthesis_attempt(tmp_path):
    """ATTEMPT real Edge TTS synthesis and report the true outcome.

    Known sandbox limitation (verified 2026-12-09): synthesis fails
    in this VM because the egress proxy breaks the WebSocket upgrade
    (WSServerHandshakeError 101 'Invalid connection header'), even
    though list_voices() works. That is NOT a code bug: on a laptop
    with direct internet it should work. So a failure here is an
    expected xfail with the sandbox reason, never a faked pass.
    If synthesis works, the test passes for real."""
    import asyncio

    from core import voiceover as voiceover_module

    out_path = tmp_path / "vo.mp3"
    try:
        result = asyncio.run(voiceover_module.generate_voiceover(
            "Hello, this is a short test.", "en-US-AriaNeural",
            str(out_path), timeout=60))
    except RuntimeError as exc:
        pytest.xfail("Edge TTS synthesis failed in this sandbox: %s" % exc)
    assert Path(result).is_file()
    assert Path(result).stat().st_size > 0


def test_topic_video_pipeline_end_to_end(tmp_path):
    """Template script + generated tone file as the voiceover
    stand-in + the shared test video as material -> a real 9:16
    MP4 with audio + an SRT file."""
    from core import topic_video as topic_module

    assert TEST_VIDEO.is_file(), "missing test fixture %s" % TEST_VIDEO
    tone = tmp_path / "voiceover.mp3"
    _make_tone_mp3(tone, seconds=6)
    script = topic_module.build_template_script("morning routine")
    out_path = tmp_path / "topic.mp4"
    video_path, srt_path = topic_module.make_topic_video(
        "morning routine", script, "en-US-AriaNeural",
        [str(TEST_VIDEO)], str(out_path), captions_on=True,
        voiceover_path=str(tone))
    assert Path(video_path).is_file()
    assert srt_path and Path(srt_path).is_file()
    assert Path(srt_path).stat().st_size > 0
    assert "morning" in Path(srt_path).read_text(encoding="utf-8").lower()
    if shutil.which("ffprobe") is None:
        pytest.skip("ffprobe not on PATH")
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=width,height", "-of", "csv=p=0",
         str(video_path)], capture_output=True, text=True)
    assert probe.stdout.strip() == "1080,1920", probe.stdout
    streams = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries",
         "stream=codec_type,codec_name", "-of", "csv=p=0",
         str(video_path)], capture_output=True, text=True)
    lines = streams.stdout.strip().splitlines()
    assert "h264,video" in lines, streams.stdout
    assert "aac,audio" in lines, streams.stdout
    duration = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "csv=p=0", str(video_path)],
        capture_output=True, text=True)
    assert abs(float(duration.stdout.strip()) - 6.0) < 1.0, duration.stdout


def test_topic_video_no_material_errors():
    """Topic video with no material and no Pexels key: the job ends
    with a clear error, not a hang. (Synthesis is never reached.)"""
    response = client.post("/api/topic-video", data={
        "topic": "morning routine",
        "voice": "en-US-AriaNeural",
        "captions_on": "true"})
    assert response.status_code == 202
    final = _wait_for_job_done(response.json()["job_id"])
    assert final.get("done") is True
    assert "error" in final
    assert "No material video" in final["error"]


def test_topic_video_requires_topic():
    response = client.post("/api/topic-video", data={"topic": ""})
    assert response.status_code == 400
    assert "error" in response.json()


def test_voiceover_endpoint_rejects_empty_script():
    response = client.post("/api/voiceover", json={
        "script": "", "voice": "en-US-AriaNeural"})
    assert response.status_code == 400
    assert "error" in response.json()


def test_batch_page_has_voiceover_and_topic_sections():
    response = client.get("/batch")
    assert response.status_code == 200
    assert "Voiceover" in response.text
    assert "Topic video" in response.text
    assert "Second page only" in response.text
    assert "Free Edge TTS, needs internet" in response.text
    assert "never stored" in response.text
    assert "Original-voice mode on the main page is unchanged" in response.text
