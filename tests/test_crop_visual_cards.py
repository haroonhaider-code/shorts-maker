"""All-tools cards cache fix + visual crop box (2026-12-14).

Haroon's screenshot: All-tools cards rendered as plain run-together
purple links. Root cause: browser kept the old style.css with the
new page (no cache-busting, no no-cache headers). Fix: versioned
CSS/JS links + Cache-Control: no-cache on pages/CSS/JS.

Crop: drag-and-drop a video + drag/resize the crop box on the video,
synced with X/Y/Width/Height, aspect preset locks while dragging.
"""
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import server

WEB = Path(server.__file__).parent / "web"
client = TestClient(server.app)


def test_pages_and_assets_send_no_cache():
    for path in ("/", "/crop", "/create", "/islamic",
                 "/style.css", "/crop.js", "/app.js"):
        r = client.get(path)
        assert r.status_code == 200, path
        assert r.headers.get("cache-control") == "no-cache", path


def test_css_js_links_are_versioned_on_all_pages():
    for page in WEB.glob("*.html"):
        html = page.read_text(encoding="utf-8")
        assert 'href="style.css?v=' in html, page.name
        assert 'src="crop.js"' not in html
        assert 'src="app.js"' not in html
        assert 'src="batch.js"' not in html


def test_all_tools_cards_markup_and_css_match():
    html = (WEB / "index.html").read_text(encoding="utf-8")
    css = (WEB / "style.css").read_text(encoding="utf-8")
    assert 'class="tool-grid"' in html
    assert html.count('class="tool-card') == 7
    for rule in (".tool-grid { display: grid",
                 ".tool-card { display: flex",
                 "text-decoration: none",
                 ".tool-card:hover", ".tool-card:focus-visible",
                 ".tool-card-accent"):
        assert rule in css, rule


def test_crop_box_markup_and_wiring():
    html = (WEB / "crop.html").read_text(encoding="utf-8")
    js = (WEB / "crop.js").read_text(encoding="utf-8")
    css = (WEB / "style.css").read_text(encoding="utf-8")
    assert 'id="cropStage"' in html and 'id="cropBox"' in html
    for handle in ("nw", "n", "ne", "e", "se", "s", "sw", "w"):
        assert f'data-handle="{handle}"' in html
    assert "drag the box" in html.lower()
    for marker in ("bindCropBox", "pointerdown", "pointermove",
                   "setPointerCapture", "syncBox", "fitStage",
                   "aspectRatio", "drag-over"):
        assert marker in js, marker
    for rule in (".crop-stage", ".crop-box", ".crop-handle",
                 "touch-action: none"):
        assert rule in css, rule


@pytest.mark.skipif(shutil.which("node") is None, reason="no node")
def test_crop_geometry_logic():
    script = """
global.document = { getElementById: () => ({value: 'custom'}),
                    addEventListener: () => {} };
const g = require(process.argv[1]);
const out = {
  move: g.moveRect({x:0,y:0,w:540,h:960}, 100, 50, 1920, 1080),
  moveClamp: g.moveRect({x:1300,y:0,w:540,h:960}, 500, 0, 1920, 1080),
  resizeAspect: g.resizeRect({x:100,y:60,w:540,h:960}, 'se', 90, 0,
                             1920, 1080, 9/16),
  resizeFree: g.resizeRect({x:0,y:0,w:200,h:200}, 'se', 100, 50,
                           1920, 1080, 0),
  resizeMin: g.resizeRect({x:0,y:0,w:200,h:200}, 'nw', 500, 500,
                          1920, 1080, 0),
  clamp: g.clampRect({x:-10,y:2000,w:3000,h:100}, 1920, 1080),
};
console.log(JSON.stringify(out));
"""
    r = subprocess.run(
        ["node", "-e", script, str(WEB / "crop.js")],
        capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout.strip())
    assert out["move"] == {"x": 100, "y": 50, "w": 540, "h": 960}
    # Cannot move outside the video.
    assert out["moveClamp"]["x"] + out["moveClamp"]["w"] == 1920
    # Aspect locked: 630 wide -> 1120 tall, clamped to frame height.
    ra = out["resizeAspect"]
    assert ra["w"] == 630 and ra["y"] + ra["h"] <= 1080
    assert out["resizeFree"] == {"x": 0, "y": 0, "w": 300, "h": 250}
    assert out["resizeMin"]["w"] == 32 and out["resizeMin"]["h"] == 32
    c = out["clamp"]
    assert c["x"] == 0 and c["x"] + c["w"] <= 1920
    assert c["y"] + c["h"] <= 1080
    # Even sizes for video encoding.
    for rect in out.values():
        assert rect["w"] % 2 == 0 and rect["h"] % 2 == 0
