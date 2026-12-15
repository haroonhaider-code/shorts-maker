"""Editor page: own clip edited directly, same Step 2/3 pipeline,
no Find Hooks (Haroon 2026-12-15)."""
import os
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

WEB = os.path.join(os.path.dirname(__file__), "..", "web")


def _read(name):
    with open(os.path.join(WEB, name), encoding="utf-8") as fh:
        return fh.read()


def test_editor_page_wiring():
    html = _read("editor.html")
    for marker in ("edFile", "edSaved", "edTrimStart", "edTrimEnd",
                   "edFilter", "edJumpCuts", "edCaptionsOn",
                   "edTranscribeBtn", "edMusic", "edMemeTick",
                   "edEndCard", "edPreviewBtn", "edExportBtn",
                   "editor.js?v=20261215f"):
        assert marker in html, marker
    for page in ("index.html", "main.html", "download.html",
                 "create.html", "islamic.html", "doodle.html",
                 "batch.html", "crop.html", "history.html",
                 "settings.html"):
        assert 'href="/editor"' in _read(page), page
    assert '"/editor"' in _read("sidebar.js")
    assert 'href="/editor"' in _read("index.html").split("All tools")[1]


def test_colour_filter_presets():
    import server
    assert set(server.COLOUR_FILTERS) == {
        "none", "vivid", "warm", "cool", "soft", "bw"}
    assert server._apply_colour_filter("x.mp4", "none") is False
    assert server._apply_colour_filter("x.mp4", "unknown") is False


def test_editor_open_and_export_pipeline(tmp_path):
    """Real clip -> editor state -> export with filter, no hooks."""
    from fastapi.testclient import TestClient
    import server
    clip = tmp_path / "clip.mp4"
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error",
         "-f", "lavfi", "-i", "testsrc=duration=3:size=320x568:rate=30",
         "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
         "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p",
         "-c:a", "aac", str(clip)], check=True)
    client = TestClient(server.app)
    with open(clip, "rb") as fh:
        resp = client.post("/api/editor/open",
                           files={"file": ("clip.mp4", fh, "video/mp4")})
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["duration"] > 2.5 and data["token"]
    state = server.STATES[data["token"]]
    assert len(state["candidates"]) == 1
    assert state["candidates"][0]["start"] == 0.0
    # Handoff guard: traversal saved_video rejected.
    bad = client.post("/api/editor/open",
                      data={"saved_video": "../server.py"})
    assert bad.status_code == 400
    # Export through the shared pipeline with a colour filter.
    exp = client.post("/api/export", json={
        "token": data["token"], "clip_indexes": [0],
        "start_adj": "0", "end_adj": "2",
        "colour_filter": "vivid", "jump_cuts": "off"})
    assert exp.status_code == 200, exp.text
    body = exp.json()
    assert body.get("video_url"), body
    # Page route serves.
    page = client.get("/editor")
    assert page.status_code == 200 and "Editor" in page.text
