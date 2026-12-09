"""UI tests for Shorts Maker - dev-skills testing skill.
Test behaviour, not implementation. AAA pattern.
Run: python -m pytest tests/test_ui.py -v
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest

import app

try:
    import gradio  # noqa: F401
    HAS_GRADIO = True
except Exception:
    HAS_GRADIO = False


@pytest.mark.skipif(not HAS_GRADIO, reason="Gradio not installed here")
def test_build_demo_returns_demo():
    # Arrange: nothing needed, build_demo is the unit under test.
    # Act
    demo = app.build_demo()
    # Assert
    assert demo is not None
    assert demo.title == "Shorts Maker - Free"


def test_css_has_accessibility_rules():
    # UI UX Pro Max: 44px touch, focus visible, reduced motion,
    # responsive padding, no horizontal scroll (max-width).
    src = Path(app.__file__).read_text(encoding="utf-8")
    assert "min-height:44px" in src
    assert "outline:2px solid #EC4899" in src
    assert "prefers-reduced-motion" in src
    assert "max-width:1200px" in src
    assert "@media (max-width:768px)" in src


def test_no_template_tells_in_ui():
    # Frontend Design: no ALL-CAPS tagline, no middle-dot meta string
    # in the footer, headings in sentence case.
    src = Path(app.__file__).read_text(encoding="utf-8")
    assert "FREE &bull; LOCAL" not in src
    assert "Free, local, no paid API" in src
    assert "Step 1: Upload and find hooks" in src
    assert "Shorts Maker &copy; 2026. Free local tool." in src


def test_header_footer_professional():
    # Header: SVG logo (not emoji), left-aligned app bar, slim,
    # step tracker with nav label, subtitle out of the header.
    # Footer: thin hairline, three zones, not a card box.
    src = Path(app.__file__).read_text(encoding="utf-8")
    assert "<svg" in src
    assert "aria-label='Shorts Maker logo'" in src
    assert "justify-content:space-between" in src
    assert "aria-label='Steps'" in src
    assert "Developed by Haroon Haider" in src
    assert "v1.0 M1" in src
    assert "border-top:2px solid #EC4899" not in src


def test_colour_scheme_v2():
    # Colour scheme v2: Short Video Editor palette, dark studio.
    # Old GharZay navy/orange must NOT be the Shorts Maker scheme.
    src = Path(app.__file__).read_text(encoding="utf-8")
    assert "#0F172A" in src  # background
    assert "#EC4899" in src  # primary pink
    assert "#192134" in src  # card
    assert "#2563EB" in src or "#F9A8D4" in src
    assert "background:#0B2A5B" not in src
    # Pink button uses black text, white on pink fails contrast (3.53).
    assert ".primary{background:#EC4899" in src
    assert "color:#000000" in src


def test_handle_find_hooks_empty_input():
    # Behaviour: no video, no crash, clear error in status.
    state, status, rows, transcript, preview, note = app.handle_find_hooks(
        None, "", "auto", False)
    assert state["video"] is None
    assert "upload a video" in status.lower()
    assert rows == []
