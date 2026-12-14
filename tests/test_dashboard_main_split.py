"""Dashboard separate, Main page separate (Haroon 2026-12-14).

"bahut acha but main page hi bhar diya, dashboard bana do separate
aur main page separate" — / is Dashboard (hero, stats, All tools,
Activity), /main is the Find Hooks workflow only.
"""
from pathlib import Path

from fastapi.testclient import TestClient

import server

WEB = Path(server.__file__).parent / "web"
client = TestClient(server.app)
PAGES = ["index.html", "main.html", "download.html", "create.html",
         "islamic.html", "batch.html", "crop.html", "history.html",
         "settings.html"]
NAV_HREFS = ['href="/"', 'href="/main"', 'href="/download"',
             'href="/create"', 'href="/islamic"', 'href="/batch"',
             'href="/crop"', 'href="/history"',
             'href="/settings"', 'href="/user-guide.pdf"']


def test_dashboard_and_main_routes_exist():
    r = client.get("/")
    assert r.status_code == 200
    assert "Dashboard" in r.text
    r = client.get("/main")
    assert r.status_code == 200
    assert 'id="findHooksBtn"' in r.text


def test_dashboard_has_no_workflow_form():
    html = (WEB / "index.html").read_text(encoding="utf-8")
    for marker in ("All tools", 'id="activityList"',
                   'id="statProjects"', 'href="/main"'):
        assert marker in html, marker
    for marker in ('id="findHooksBtn"', 'id="videoInput"',
                   'id="exportBtn"', "step-tracker"):
        assert marker not in html, marker


def test_main_has_workflow_no_dashboard_clutter():
    html = (WEB / "main.html").read_text(encoding="utf-8")
    for marker in ('id="findHooksBtn"', 'id="videoInput"',
                   'id="exportBtn"', "step-tracker"):
        assert marker in html, marker
    for marker in ("All tools", 'id="activityList"',
                   'id="statProjects"'):
        assert marker not in html, marker


def test_nav_on_all_pages_with_dashboard_and_main():
    for page in PAGES:
        html = (WEB / page).read_text(encoding="utf-8")
        for href in NAV_HREFS:
            assert href in html, (page, href)
        assert "> Dashboard</a>" in html, page
        assert "> Main</a>" in html, page


def test_handoffs_land_on_main():
    for js in ("download.js", "crop.js"):
        text = (WEB / js).read_text(encoding="utf-8")
        assert '"/main?saved_video="' in text, js
        assert '"/?saved_video="' not in text, js


def test_dashboard_js_served_and_versioned():
    r = client.get("/dashboard.js")
    assert r.status_code == 200
    assert "/api/activity" in r.text
    html = (WEB / "index.html").read_text(encoding="utf-8")
    assert 'src="dashboard.js?v=' in html
    assert 'src="app.js' not in html
