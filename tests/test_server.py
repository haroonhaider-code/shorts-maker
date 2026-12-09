"""Tests for server.py (FastAPI backend for the custom frontend).

Uses fastapi.testclient.TestClient against the app object in server.py;
no real server is started. The shared fixture storage/test_video.mp4
(60 seconds) is NEVER deleted. Anything these tests create in
storage/projects, storage/videos, storage/outputs or storage/cache/uploads
is removed again at the end of the session.
"""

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
