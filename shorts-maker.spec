# -*- mode: python ; coding: utf-8 -*-
"""
PyInstaller spec for Shorts Maker (Windows one-click bundle).

Build on Windows with:  build_windows.bat
(or:  pip install pyinstaller  &&  pyinstaller --noconfirm --clean shorts-maker.spec)

Design notes (read before changing):
- onedir, NOT onefile. app.py/server.py use Path(__file__).parent as
  BASE_DIR and CREATE storage/ (projects, videos, outputs, cache)
  under it at runtime. In a onefile bundle __file__ points into a
  read-only temp dir (_MEIPASS) and every write would fail. In onedir
  mode the frozen modules live in _internal/, so storage/ is created
  at _internal/storage next to the bundled code and the app works
  unchanged, no code edits. (Verified in the Linux VM smoke test:
  _internal/storage was created and Find Hooks saved a project there.)
- Entry point is launcher.py (not server.py): it starts uvicorn on
  127.0.0.1:8000 and opens the browser at the main page once ready.
- web/ is bundled as data so the custom frontend + second page work.
  That includes web/user-guide.pdf, linked as "User Guide" from every
  page's nav, so the guide opens offline inside the installed app.
- FFmpeg is NOT bundled: it must be installed on Windows and on PATH
  (same requirement as running from source). The app shows a clear
  error if ffmpeg is missing.
- The Whisper model (~466 MB for small) is downloaded on first run
  (needs internet once), exactly like running from source.
- No built .exe is committed to the repo (too big). Build it locally.
"""
import os

from PyInstaller.utils.hooks import (collect_data_files,
    collect_dynamic_libs, collect_submodules)

block_cipher = None

datas = [
    ("web", "web"),
    # Built-in CC0 music library + bundled Nastaliq font (Urdu
    # captions). core/music.py and core/captions.py look in
    # assets/ next to the bundled code (_internal/assets).
    ("assets", "assets"),
    ("MUSIC_LICENSES.md", "."),
    # certifi's cacert.pem: core/topic_video.py verifies stock/LLM
    # HTTPS calls against it. Without the data file in the bundle,
    # raw urllib in the frozen app can fail certificate
    # verification and stock fetch silently returns nothing.
    *collect_data_files("certifi"),
    # faster-whisper's Silero VAD model (assets/silero_vad_v6.onnx):
    # without it vad_filter transcription fails in the frozen app.
    *collect_data_files("faster_whisper"),
]

# Packages PyInstaller's analysis often misses in this stack.
# NOTE: app.py imports several core modules ONLY through
# importlib.import_module() (_try_import), which PyInstaller
# cannot see statically. Without these entries the frozen bundle
# silently falls back to app.py's built-in implementations
# (fresh Whisper model per run, no transcript cache). List them
# explicitly here.
hiddenimports = [
    "uvicorn",
    "uvicorn.logging",
    "uvicorn.loops",
    "uvicorn.loops.auto",
    "uvicorn.protocols",
    "uvicorn.protocols.http",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.websockets",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.lifespan",
    "uvicorn.lifespan.on",
    "fastapi",
    "starlette",
    "anyio",
    "httpx",
    "pydantic",
    "gradio",
    "faster_whisper",
    "ctranslate2",
    "onnxruntime",
    "librosa",
    "edge_tts",
    "aiohttp",
    *collect_submodules("edge_tts"),
    *collect_submodules("aiohttp"),
    "yt_dlp",
    *collect_submodules("yt_dlp_plugins"),
    # Imported lazily inside core/topic_video._ssl_context, so
    # static analysis cannot see it; list it explicitly.
    "certifi",
    "multipart",
    "sse_starlette",
    "core.probe",
    "core.transcribe",
    "core.hooks",
    "core.clipper",
    "core.audio_extract",
    "core.captions",
    "core.export",
    "core.export_errors",
    "core.meme",
    "core.photo",
    "core.reframe",
    "core.crop",
    "core.batch",
    "core.music",
    "core.settings",
    "core.tasks",
    "core.doodle",
    "core.quran",
    "core.topic_video",
    "core.voiceover",
    "core.effects",
    "core.endcard",
    "core.motion",
    "core.text_blur",
    "core.rtl_text",
    "arabic_reshaper",
    "bidi",
    *collect_submodules("bidi"),
    "PIL",
    "PIL.Image",
    "PIL.ImageDraw",
    "PIL.ImageFont",
    "PIL.ImageFilter",
    "PIL.ImageEnhance",
]

a = Analysis(
    ["launcher.py"],
    pathex=[os.path.abspath(".")],
    binaries=collect_dynamic_libs("PIL"),  # libraqm DLL etc.
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "torch",  # not used; faster-whisper runs on ctranslate2 only
        "tensorflow",
        "matplotlib.tests",
        "tkinter",
    ],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)
pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="ShortsMaker",
    # HM logo (navy tile, white HM, pink play): Desktop / Start
    # Menu / taskbar icon for the exe.
    icon=os.path.join("assets", "shorts-maker.ico"),
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,  # UPX breaks some signed/large DLLs; keep the build reliable
    console=True,  # keep the console so Haroon sees server logs/errors
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="ShortsMaker",
)
