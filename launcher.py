"""One-click launcher for the PyInstaller .exe bundle (Windows).

Double-click ShortsMaker.exe -> starts the FastAPI server on
127.0.0.1:8000 (local only, same as `python server.py`) and opens
the user's default browser at the main page once the server answers.

This file is ONLY the bundle entry point. Running from source,
use `python server.py` as usual - nothing here changes that path.
"""

import os
import sys
import threading

os.environ.setdefault("PYTHONUTF8", "1")
os.environ.setdefault("PYTHONIOENCODING", "utf-8")
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
import time
import urllib.request
import webbrowser

HOST = "127.0.0.1"
PORT = 8000
URL = "http://%s:%d/" % (HOST, PORT)


def _open_browser_when_ready():
    """Wait until the server answers, then open the main page once."""
    for _ in range(60):
        try:
            with urllib.request.urlopen(URL, timeout=1) as resp:
                if resp.status == 200:
                    break
        except Exception:
            time.sleep(0.5)
    else:
        return
    try:
        webbrowser.open(URL)
    except Exception:
        pass


def main():
    import uvicorn
    import server

    threading.Thread(target=_open_browser_when_ready, daemon=True).start()
    uvicorn.run(server.app, host=HOST, port=PORT)


if __name__ == "__main__":
    main()
