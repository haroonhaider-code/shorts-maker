"""Sidebar V11 + Dashboard V22 (code.xr reels, 2026-12-14)."""
from pathlib import Path

WEB = Path(__file__).resolve().parent.parent / "web"
PAGES = ["index", "main", "download", "create", "islamic", "batch",
         "crop", "history", "settings"]
NAV = ["/", "/main", "/download", "/create", "/islamic", "/batch",
       "/crop", "/history", "/settings", "/user-guide.pdf"]


def read(name):
    return (WEB / name).read_text(encoding="utf-8")


def test_every_page_loads_sidebar_and_versioned_assets():
    for page in PAGES:
        html = read(page + ".html")
        assert "sidebar.js?v=20261215d" in html, page
        assert "style.css?v=20261215d" in html, page
        for href in NAV:
            assert f'href="{href}"' in html, (page, href)


def test_sidebar_js_features():
    js = read("sidebar.js")
    for marker in ("nav-pill", "sm-nav-prev", "sessionStorage",
                   "sidebar-collapsed", "localStorage", "Ctrl",
                   "sidebar-search", "KEYWORDS", "/api/projects",
                   "nav-badge", "Haroon Haider", "collapse-btn",
                   "prefers-reduced-motion"):
        assert marker in js, marker
    # Search targets are real pages only.
    for href in NAV:
        assert f'"{href}"' in js, href


def test_v11_v22_css():
    css = read("style.css")
    for marker in ("border-radius: 28px", ".nav-pill", "#fff8ec",
                   "cubic-bezier(.34,1.4,.4,1)", "sidebar-collapsed",
                   ".banner", ".dash-layout", ".capsule-fill",
                   ".calendar-strip .day.today", "translateY(-5px)",
                   "prefers-reduced-motion"):
        assert marker in css, marker
    # Locked colours, no burgundy/green from the reels.
    assert "#0B2A5B" in css.upper() or "#0b2a5b" in css


def test_dashboard_v22_markup_real_data_only():
    html = read("index.html")
    for marker in ('class="card hero banner"', "<em>9:16 Shorts</em>",
                   "banner-stack", "dash-layout", "dash-rail",
                   "calendarStrip", "capsuleChart", "statProjects",
                   "activityList"):
        assert marker in html, marker
    js = read("dashboard.js")
    assert "/api/projects" in js and "saved_at" in js
    assert "1400" in js  # 1-2s count-up
