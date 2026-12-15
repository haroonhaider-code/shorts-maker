"""Visual bugs from Haroon's Dashboard screenshot (2026-12-14
17:03 PKT, "duble arhi hai"): duplicate sidebar icons,
white-on-white banner text, underlined CTA, clipped sidebar,
stats inside All tools. Regression guards for each."""
import re
from pathlib import Path

WEB = Path(__file__).resolve().parent.parent / "web"
PAGES = ["index", "main", "download", "create", "islamic", "batch",
         "crop", "history", "settings"]
NAV_LABELS = ["Dashboard", "Main", "Download", "Create", "Islamic",
              "Batch", "Crop", "History", "Settings", "User Guide"]
NAV_HREFS = ["/", "/main", "/download", "/create", "/islamic",
             "/batch", "/crop", "/history", "/settings",
             "/user-guide.pdf"]


def read(name):
    return (WEB / name).read_text(encoding="utf-8")


def test_nav_has_exactly_one_icon_source_per_item():
    """CSS ::before is the only nav icon; HTML must not also
    carry a glyph span (that rendered two icons per item)."""
    css = read("style.css")
    for href in NAV_HREFS:
        assert f'.page-nav a[href="{href}"]::before' in css, href
    for page in PAGES:
        html = read(page + ".html")
        nav = re.search(r'<nav class="page-nav".*?</nav>', html, re.S)
        assert nav, page
        assert "&#" not in nav.group(0), page
        for label in NAV_LABELS:
            assert f">{label}</a>" in nav.group(0), (page, label)


def test_sidebar_js_strips_leading_glyph_defensively():
    js = read("sidebar.js")
    assert 'replace(/^[^A-Za-z]+/, "")' in js


def test_banner_light_cards_get_dark_text():
    css = read("style.css")
    assert ".banner .hero-steps li { color: var(--muted); }" in css
    assert ".banner .hero-step-text strong { color: var(--navy); }" in css
    assert ".banner .platform-pills li" in css
    assert "color: var(--navy); }" in css


def test_button_links_not_underlined_cta_white_on_pink_dark():
    css = read("style.css")
    assert "a.btn { text-decoration: none;" in css
    assert ".banner .btn-primary { background: var(--pink-dark);" in css
    assert "color: #ffffff; }" in css


def test_banner_stack_not_over_step_cards():
    css = read("style.css")
    assert ".banner-stack { top: 26px; right: 28px; transform: none; }" in css
    assert "@media (max-width: 1250px) { .banner-stack { display: none; } }" in css


def test_sidebar_not_clipped():
    css = read("style.css")
    assert "overflow-x: hidden; scrollbar-width: thin;" in css
    assert ".sidebar-search, .page-nav, .page-nav a { width: 100%;" in css
    assert ".nav-pill { max-width: 100%; }" in css


def test_stats_own_section_above_all_tools():
    html = read("index.html")
    assert html.index('id="stats-title"') < html.index('id="tools-title"')
    tools = html[html.index('id="tools-title"'):]
    assert 'class="stat-grid"' not in tools.split("</section>")[0]
    for marker in ("statProjects", "statVideos"):
        assert marker in html


def test_tool_icon_glyph_white():
    css = read("style.css")
    assert ".tool-card .tool-icon { color: #ffffff; }" in css


def test_cache_busting_bumped_everywhere():
    for page in PAGES:
        html = read(page + ".html")
        assert "style.css?v=20261215a" in html, page
        assert "sidebar.js?v=20261215a" in html, page
        assert "20261214f" not in html, page


def test_logo_gradient_white_triangle_on_navy_tile():
    """Logo file: navy->pink gradient + white triangle, no gold;
    tile deep navy so triangle is visible in place."""
    from PIL import Image
    im = Image.open(WEB / "logo.png").convert("RGBA")
    px = im.load()
    w, h = im.size
    # Left edge of H is navy, right edge of M is pink.
    left = [px[x, h // 2] for x in range(w) if px[x, h // 2][3] > 200][0]
    right = [px[x, h // 2] for x in range(w - 1, -1, -1)
             if px[x, h // 2][3] > 200][0]
    assert left[2] > left[0] + 30, left          # navy: blue dominant
    assert right[0] > 180 and right[2] > 100, right  # pink
    gold = white = 0
    for r, g, b, a in im.getdata():
        if a > 10 and r > 180 and 100 < g < 200 and b < 90:
            gold += 1
        if a > 10 and r > 245 and g > 245 and b > 245:
            white += 1
    assert gold == 0 and white > 500
    css = read("style.css")
    assert ".logo { background: #071e42;" in css
    for page in PAGES:
        html = read(page + ".html")
        assert 'src="logo.png?v=20261215a"' in html, page
        assert 'href="favicon.ico?v=20261215a"' in html, page
    assert (WEB / "favicon.ico").read_bytes()[:4] == b"\x00\x00\x01\x00"
    ico = WEB.parent / "assets" / "shorts-maker.ico"
    assert ico.read_bytes() == (WEB / "favicon.ico").read_bytes()
