import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from PIL import Image  # noqa: E402
from core import motion  # noqa: E402


def test_palette_and_style_save(tmp_path):
    img = Image.new("RGB", (200, 200), (7, 30, 66))
    for x in range(100, 200):
        for y in range(200):
            img.putpixel((x, y), (236, 72, 153))
    p = tmp_path / "ref.png"
    img.save(p)
    palette = motion.extract_palette(p)
    assert palette
    style = motion.style_from_palette("Mera Style", palette)
    assert style["id"] == "mera-style"
    store = tmp_path / "styles.json"
    motion.save_style(store, style)
    ids = [s["id"] for s in motion.load_styles(store)]
    assert ids[0] == "default" and "mera-style" in ids


def test_scenes_and_frames():
    scenes = motion.split_scenes("Pehli line yahan\nDusri line yahan")
    assert len(scenes) == 2
    for template in motion.TEMPLATES:
        frame = motion.render_frame("5 Tools", scenes, 0, 2,
                                    template, motion.DEFAULT_STYLE)
        assert frame.size == (1080, 1920)


def test_export_motion(tmp_path):
    out = tmp_path / "motion.mp4"
    motion.export_motion("Test", "Ek do teen\nChaar paanch",
                         "kinetic_headline", motion.DEFAULT_STYLE, out)
    assert out.is_file() and out.stat().st_size > 10000


def test_motion_page_wiring():
    root = Path(__file__).resolve().parent.parent
    html = (root / "web" / "motion.html").read_text(encoding="utf-8")
    server = (root / "server.py").read_text(encoding="utf-8")
    assert "Numbered cards" in html and "/motion" in html
    assert "/api/motion/reference" in server
    assert "/api/motion/export" in server
    assert "v2026.12.20a" in html
