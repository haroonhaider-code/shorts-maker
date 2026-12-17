"""Windows cp1252 subprocess crash regression (2026-12-17)."""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app as app_module

ROOT = Path(__file__).resolve().parents[1]


def test_all_text_subprocess_utf8_replace():
    files = [ROOT / "app.py", ROOT / "server.py",
             ROOT / "launcher.py"] + list((ROOT / "core").glob("*.py"))
    bad = []
    for f in files:
        for i, line in enumerate(f.read_text().splitlines(), 1):
            if "text=True" in line and \
                    'encoding="utf-8", errors="replace"' not in line:
                bad.append("%s:%d" % (f.name, i))
    assert bad == []


def test_run_decodes_invalid_bytes():
    rc, out, _err = app_module._run(
        [sys.executable, "-c",
         "import sys; sys.stdout.buffer.write(b'ok \\x8f \\xff end')"])
    assert rc == 0
    assert "ok" in out and "end" in out


def test_pythonutf8_env():
    src = (ROOT / "app.py").read_text()
    assert 'PYTHONUTF8' in src and 'reconfigure(encoding="utf-8"' in src
    assert 'PYTHONUTF8' in (ROOT / "launcher.py").read_text()
