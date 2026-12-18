"""
Shorts Maker - Gradio UI (Team 4, M1).
Free local tool: long video -> hook clips -> 9:16 MP4 ready for Shorts / Reels / TikTok.
CapCut helper, NOT a CapCut replacement. Original voice only, no voiceover, no paid API.

Locked rules:
- Fully free, no paid option.
- Captions OFF by default. The captions toggle only controls whether captions
  are burned into the video. Transcription itself runs ONCE, before hook
  detection, and is cached, because text scoring, sentence-end clip
  boundaries and the SRT file all depend on it.
- Photo is optional, on one side of the frame.
- Meme is optional, from meme-storage/, only when "Add Meme" is ticked.
- Hook scoring is rule-based, no paid LLM.
- Phase 3 faceless explainer module is dropped.

Other teams' core modules (core/probe.py, core/transcribe.py, core/hooks.py,
core/clipper.py, core/reframe.py, core/captions.py, core/export.py,
core/meme.py, core/photo.py) are imported ONLY if they exist. If a module
is missing, this file falls back to a small built-in implementation so the
UI still launches and works. Never crash because a module is missing.
"""

import os
import sys as _sys

# Windows cp1252 crash (Haroon screenshot 2026-12-17):
# UnicodeDecodeError 'charmap' byte 0x8f in subprocess reader
# thread killed Find Hooks after POST 202. Force UTF-8 for
# child processes and console; every text subprocess below
# also passes encoding="utf-8", errors="replace".
os.environ.setdefault("PYTHONUTF8", "1")
os.environ.setdefault("PYTHONIOENCODING", "utf-8")
for _stream in (_sys.stdout, _sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def _sanitize_no_proxy():
    """httpx (used by Gradio) crashes on IPv6 entries such as [::1] in
    NO_PROXY ("Invalid port: ':1]'"), and routes localhost requests
    through the proxy if 127.0.0.1 is missing from NO_PROXY. Keep only
    plain hostnames and IPv4 addresses, so localhost always bypasses
    the proxy and Gradio can start."""
    for key in ("NO_PROXY", "no_proxy"):
        val = os.environ.get(key)
        if not val:
            continue
        parts = [p.strip() for p in val.split(",") if p.strip()]
        kept = [p for p in parts if ":" not in p and not p.startswith("[")]
        if "127.0.0.1" not in kept:
            kept.append("127.0.0.1")
        if "localhost" not in kept:
            kept.append("localhost")
        os.environ[key] = ",".join(kept)


_sanitize_no_proxy()

import errno
import importlib
import json
import hashlib
import math
import re
import shutil
import struct
import subprocess
import sys
import time
import uuid
import wave
from pathlib import Path

# Progress bar (Haroon 2026-12-09): processing ke dauran koi
# completion bar nahi chal rahi thi, sirf spinner tha. Gradio ka
# gr.Progress yahan inject hota hai, taake har stage par bar aage
# badhe. Gradio na ho (system python, tests) to dummy progress,
# jo kuch nahi karta.
try:
    import gradio as _gr
    _DEFAULT_PROGRESS = _gr.Progress(track_tqdm=True)
except Exception:  # noqa: BLE001
    _gr = None

    class _DummyProgress:
        def __call__(self, *args, **kwargs):
            return None

    _DEFAULT_PROGRESS = _DummyProgress()


def _progress(progress, value, desc):
    """Update the Gradio progress bar, never crash the run if the
    progress object is missing or Gradio is not installed."""
    try:
        if progress is not None:
            progress(value, desc=desc)
    except Exception:  # noqa: BLE001
        pass

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))


def find_ffmpeg_dir(environ=None, which=None):
    """Folder holding ffmpeg, or None.

    PATH first. On Windows the installer auto-installs FFmpeg via
    winget, but an already-running app (first launch right after
    install) may not see the updated PATH yet, so the known install
    folders are checked too, mirroring _find_js_runtime for Deno:
    WinGet Packages (Gyan.FFmpeg*/**/bin), WinGet Links,
    %USERPROFILE% folders, Scoop shims, Chocolatey bin and
    C:\\ffmpeg\\bin. environ/which are injectable for tests.
    """
    env = os.environ if environ is None else environ
    which = shutil.which if which is None else which
    found = which("ffmpeg")
    if found:
        return str(Path(found).parent)
    names = ("ffmpeg.exe", "ffmpeg")
    candidates = []
    localappdata = env.get("LOCALAPPDATA")
    if localappdata:
        winget = Path(localappdata) / "Microsoft" / "WinGet"
        packages = winget / "Packages"
        if packages.is_dir():
            for pkg in sorted(packages.glob("Gyan.FFmpeg*")):
                candidates.extend(sorted(pkg.glob("**/bin")))
                candidates.append(pkg)
        candidates.append(winget / "Links")
    userprofile = env.get("USERPROFILE")
    if userprofile:
        home = Path(userprofile)
        candidates += [home / "scoop" / "shims", home / ".local" / "bin",
                       home / "ffmpeg" / "bin"]
    programdata = env.get("ProgramData") or env.get("PROGRAMDATA")
    if programdata:
        candidates.append(Path(programdata) / "chocolatey" / "bin")
    for var in ("ProgramFiles", "ProgramFiles(x86)"):
        if env.get(var):
            candidates.append(Path(env[var]) / "ffmpeg" / "bin")
    system_drive = env.get("SystemDrive")
    if system_drive:
        candidates.append(Path(system_drive + "\\") / "ffmpeg" / "bin")
    for folder in candidates:
        try:
            if any((folder / name).is_file() for name in names):
                return str(folder)
        except OSError:
            continue
    return None


def _ensure_ffmpeg_on_path():
    """Prepend the found FFmpeg folder to PATH once at startup, so
    every literal "ffmpeg"/"ffprobe" call site in core/ works on
    first launch after a winget install. Never raises."""
    try:
        folder = find_ffmpeg_dir()
        if not folder:
            return None
        parts = [p for p in os.environ.get("PATH", "").split(os.pathsep)
                 if p]
        if folder not in parts:
            os.environ["PATH"] = os.pathsep.join([folder] + parts)
        return folder
    except Exception:
        return None


_ensure_ffmpeg_on_path()

STORAGE_DIR = BASE_DIR / "storage"
CACHE_DIR = STORAGE_DIR / "cache"
OUTPUT_DIR = STORAGE_DIR / "outputs"
# Auto-save (Haroon 2026-12-09): projects + a copy of the uploaded
# video, so closing the software does not lose the work. Gradio's
# upload temp files disappear on restart, so the video itself must
# be copied into storage/videos/ too.
PROJECTS_DIR = STORAGE_DIR / "projects"
VIDEOS_DIR = STORAGE_DIR / "videos"
for _d in (CACHE_DIR, OUTPUT_DIR, PROJECTS_DIR, VIDEOS_DIR):
    _d.mkdir(parents=True, exist_ok=True)


def _safe_stem(name):
    stem = Path(str(name)).stem
    return "".join(c if c.isalnum() or c in ("-", "_") else "_"
                   for c in stem) or "video"


def save_project(state, platform="YouTube Shorts", clip_duration="30 seconds",
                 language=None, transcribe_model=None,
                 custom_duration=None, skip_transcription=None):
    """Auto-save a project to storage/projects/<stem>.json.
    Saves video path, words, candidates, transcript and the Find
    Hooks settings (platform, clip duration, language, model,
    custom duration, skip flag) so auto-restore can check the
    settings still match. Missing values fall back to
    state["settings"]. Never raises."""
    if not state or not state.get("video"):
        return None
    try:
        saved_settings = state.get("settings") or {}
        video_path = Path(str(state["video"]))
        size = video_path.stat().st_size if video_path.exists() else 0
        mtime_ns = video_path.stat().st_mtime_ns if video_path.exists() else 0
        data = {
            "video": str(state["video"]),
            "stem": _safe_stem(video_path.name),
            "file_size": size,
            "file_mtime_ns": mtime_ns,
            "platform": platform,
            "clip_duration": clip_duration,
            "language": (language if language is not None
                         else saved_settings.get("language")),
            "transcribe_model": (
                transcribe_model if transcribe_model is not None
                else saved_settings.get("transcribe_model")),
            "custom_duration": (
                custom_duration if custom_duration is not None
                else saved_settings.get("custom_duration")),
            "skip_transcription": (
                skip_transcription if skip_transcription is not None
                else saved_settings.get("skip_transcription")),
            "words": state.get("words", []),
            "candidates": state.get("candidates", []),
            "transcript": state.get("transcript", ""),
            "saved_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        path = PROJECTS_DIR / (data["stem"] + ".json")
        # Atomic write: a concurrent save (or a crash mid-write) must
        # never leave a half-written project file behind.
        tmp_path = path.with_name(path.name + ".tmp")
        tmp_path.write_text(json.dumps(data, ensure_ascii=False, indent=2),
                            encoding="utf-8")
        os.replace(tmp_path, path)
        return str(path)
    except Exception:
        return None


def load_project(video_path):
    """Load an auto-saved project for a video, or None.
    Matches by stem + file size + mtime, so a different video with
    the same name (or the same name re-downloaded) does not restore
    stale clips."""
    try:
        path = Path(str(video_path))
        project_file = PROJECTS_DIR / (_safe_stem(path.name) + ".json")
        if not project_file.exists():
            return None
        data = json.loads(project_file.read_text(encoding="utf-8"))
        if path.exists():
            if data.get("file_size") and int(data["file_size"]) != int(path.stat().st_size):
                return None
            if data.get("file_mtime_ns") and int(data["file_mtime_ns"]) != int(path.stat().st_mtime_ns):
                return None
        if not data.get("candidates"):
            return None
        return data
    except Exception:
        return None


def list_saved_projects():
    """Names of auto-saved projects, newest first."""
    try:
        files = sorted(PROJECTS_DIR.glob("*.json"),
                       key=lambda p: p.stat().st_mtime, reverse=True)
        return [p.stem for p in files]
    except Exception:
        return []

# Meme storage: shorts-maker/meme-storage/
# BUG FIX 2026-12-09: old code checked BASE_DIR.parent first.
# In the GitHub repo app.py is at the repo root, so parent was
# D:\meme-storage on Haroon's laptop, WRONG. Correct folder is
# D:\shorts-maker\meme-storage, i.e. BASE_DIR / "meme-storage".
# Now check BASE_DIR first, then parent, and create it if missing,
# so the upload button below always has a place to save to.
MEME_DIR = BASE_DIR / "meme-storage"
if not MEME_DIR.exists() and (BASE_DIR.parent / "meme-storage").exists():
    MEME_DIR = BASE_DIR.parent / "meme-storage"
MEME_DIR.mkdir(parents=True, exist_ok=True)

LANGUAGES = ["auto", "Urdu", "Hindi", "English"]
CAPTION_STYLES = ["yellow highlight", "white", "green",
                  "pink highlight", "orange highlight", "blue highlight",
                  "cyan highlight", "red highlight", "yellow all",
                  "punchy big (3 words)", "pill words (blue active)",
                  "word by word"]
# UI label -> core/captions.py preset key.
CAPTION_STYLE_MAP = {
    "yellow highlight": "yellow_highlight",
    "white": "white",
    "green": "green",
    "pink highlight": "pink_highlight",
    "orange highlight": "orange_highlight",
    "blue highlight": "blue_highlight",
    "cyan highlight": "cyan_highlight",
    "red highlight": "red_highlight",
    "yellow all": "yellow_all",
    # Preview ke liye: export par server isay alag burn karta hai,
    # magar preview mein bhi wahi style dikhna chahiye.
    "word by word": "word_by_word",
    "punchy big (3 words)": "punchy",
    "pill words (blue active)": "pill",
}
PLATFORMS = ["YouTube Shorts", "Instagram Reels", "TikTok",
             "Facebook Reels"]
CLIP_DURATIONS = ["15 seconds", "30 seconds", "60 seconds",
                  "90 seconds", "120 seconds (2 minutes)",
                  "180 seconds (3 minutes)", "Custom"]
MAX_CLIP_SECONDS = 300
# Video sizes (Haroon 2026-12-09): 9:16 is the ASPECT RATIO for
# Reels, not the frame rate (frame rate is 30 fps). Facebook Page
# Reels use the same 9:16, Page feed video uses 16:9 or 1:1.
VIDEO_SIZES = {
    "9:16 Reel - 1080x1920": (1080, 1920),
    "9:16 Small - 720x1280": (720, 1280),
    "16:9 Feed - 1920x1080": (1920, 1080),
    "1:1 Square - 1080x1080": (1080, 1080),
    "4:5 Portrait - 1080x1350": (1080, 1350),
}
# Platform first (Haroon 2026-12-09): platform select pehle.
# Haroon 2026-12-16: 3 minute clip chahiye, is liye har platform
# par presets 180s (3 min) tak aur Custom 5-300s (5 min) tak.
PLATFORM_RULES = {
    name: {
        "max_seconds": MAX_CLIP_SECONDS,
        "durations": list(CLIP_DURATIONS),
        "note": "%s: 9:16, 1080x1920, clips up to 300 seconds "
                "(5 minutes). 180 seconds = 3 minutes." % name}
    for name in PLATFORMS
}
PLATFORM_RULES["Facebook Reels"]["note"] += (
    " Safe zone: text in top 70% and centre.")


def platform_durations(platform):
    """Clip durations allowed for a platform."""
    rule = PLATFORM_RULES.get(platform)
    if rule is None:
        return CLIP_DURATIONS
    return rule["durations"]
SAFE_ZONE_GUIDE = (
    "Facebook safe zone: keep text in the top 70% and centre. "
    "Bottom 20% is covered by the caption and buttons, right side "
    "is covered by Like, Comment and Share. Do not put titles or "
    "captions there.")
PHOTO_SIDES = ["Left", "Right"]

KEYWORDS_EN = ["secret", "mistake", "never", "stop", "free", "best", "worst",
               "amazing", "truth", "hidden", "warning", "important"]
KEYWORDS_URDU = ["raaz", "ghalti", "kabhi nahi", "mat karo", "muft", "behtareen",
                 "sach", "chhupa", "zaroori", "dekhna", "suno"]


# ---------------------------------------------------------------------------
# Optional imports: core modules from other teams, and heavy libraries.
# Everything is guarded so the UI launches even when they are missing.
# ---------------------------------------------------------------------------
def _try_import(name):
    try:
        return importlib.import_module(name)
    except Exception as exc:  # noqa: BLE001 - optional module
        # Module + exception type only: no paths, no secrets.
        print("Shorts Maker: optional module %s not loaded (%s)."
              % (name, type(exc).__name__), file=sys.stderr)
        return None


core_probe = _try_import("core.probe")
core_transcribe = _try_import("core.transcribe")
core_hooks = _try_import("core.hooks")
core_reframe = _try_import("core.reframe")
core_captions = _try_import("core.captions")
core_export = _try_import("core.export")
core_meme = _try_import("core.meme")
core_photo = _try_import("core.photo")
core_music = _try_import("core.music")
core_effects = _try_import("core.effects")
core_endcard = _try_import("core.endcard")

try:
    import numpy as np
except Exception:  # noqa: BLE001 - numpy is optional for the fallback path
    np = None


def _run(cmd, timeout=600):
    """Run a command, return (returncode, stdout, stderr). Never raises."""
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=timeout)
        return proc.returncode, proc.stdout, proc.stderr
    except FileNotFoundError as exc:
        return 127, "", str(exc)
    except subprocess.TimeoutExpired:
        return 124, "", "Command timed out."


def _ffmpeg():
    return shutil.which("ffmpeg")


def _ffprobe():
    return shutil.which("ffprobe")


# ---------------------------------------------------------------------------
# Step 1 - probe, audio extraction, transcription (cached), hook scoring.
# ---------------------------------------------------------------------------
def probe_video(path):
    """Return dict with duration, width, height, has_audio. Raises ValueError
    with a clear message on bad input."""
    path = str(path)
    if not os.path.isfile(path):
        raise ValueError("Video file not found. Please upload a video first.")
    if core_probe is not None and hasattr(core_probe, "probe"):
        try:
            info = core_probe.probe(path)
            return {
                "duration": float(info.get("duration", 0)),
                "width": int(info.get("width", 0)),
                "height": int(info.get("height", 0)),
                "has_audio": bool(info.get("has_audio", True)),
            }
        except Exception:
            pass  # fall through to the built-in probe
    if _ffprobe() is None:
        raise ValueError("FFmpeg is not installed or not on PATH. "
                         "Install FFmpeg and try again.")
    ext = Path(path).suffix.lower()
    supported = {".mp4", ".mov", ".mkv", ".webm", ".m4v", ".avi",
                 ".mpg", ".mpeg", ".wmv", ".flv", ".3gp", ".ts",
                 ".mts", ".m2ts"}
    if ext and ext not in supported:
        raise ValueError(
            "Unsupported video format (%s). Use MP4, MOV, MKV, WebM, "
            "M4V or AVI." % ext)
    rc, out, err = _run([_ffprobe(), "-v", "error", "-show_format",
                         "-show_streams", "-of", "json", path], timeout=120)
    if rc != 0 or not out.strip():
        raise ValueError(
            "Could not read this video file. It may be corrupt, "
            "incomplete (download/upload did not finish), or use a "
            "codec FFmpeg cannot decode. Re-copy the full file and "
            "try again.")
    try:
        data = json.loads(out)
    except ValueError:
        raise ValueError("Could not read this video file (bad probe "
                         "output). Re-copy the full file and try again.")
    duration = 0.0
    width = height = 0
    has_audio = False
    video_codec = audio_codec = pix_fmt = ""
    fps = avg_fps = r_fps = 0.0
    def _rate(value):
        try:
            if "/" in str(value):
                a, b = str(value).split("/", 1)
                return float(a) / float(b) if float(b) else 0.0
            return float(value or 0)
        except (TypeError, ValueError, ZeroDivisionError):
            return 0.0
    for stream in data.get("streams", []):
        if stream.get("codec_type") == "video" and not video_codec:
            width = int(stream.get("width", 0) or 0)
            height = int(stream.get("height", 0) or 0)
            video_codec = str(stream.get("codec_name") or "").lower()
            pix_fmt = str(stream.get("pix_fmt") or "").lower()
            avg_fps = _rate(stream.get("avg_frame_rate"))
            r_fps = _rate(stream.get("r_frame_rate"))
            fps = avg_fps or r_fps
        if stream.get("codec_type") == "audio" and not has_audio:
            has_audio = True
            audio_codec = str(stream.get("codec_name") or "").lower()
    if not video_codec:
        raise ValueError("This file has no video stream. Upload a "
                         "video file, not only audio.")
    fmt = data.get("format", {})
    try:
        duration = float(fmt.get("duration", 0) or 0)
    except (TypeError, ValueError):
        duration = 0.0
    is_vfr = bool(avg_fps and r_fps and
                  abs(avg_fps - r_fps) / max(avg_fps, r_fps) > 0.02)
    if not is_vfr:
        # Phone VFR can report avg ~= r frame rate. Sample the
        # first 300 packet timestamps: CFR gaps are equal, VFR
        # gaps vary. Cheap, and only the head of the file.
        try:
            rc2, out2, _ = _run(
                [_ffprobe(), "-v", "error", "-select_streams", "v:0",
                 "-read_intervals", "%+#300", "-show_entries",
                 "packet=pts_time", "-of", "csv=p=0", path],
                timeout=30)
            pts = sorted(float(x) for x in out2.split()
                         if x.replace(".", "", 1).replace("-", "", 1).isdigit())
            gaps = [round(b - a, 4) for a, b in zip(pts, pts[1:])
                    if b > a]
            if len(gaps) >= 20:
                common = max(set(gaps), key=gaps.count)
                odd = sum(1 for g in gaps
                          if abs(g - common) > common * 0.25)
                is_vfr = odd >= max(3, len(gaps) // 10)
        except Exception:
            pass
    return {"duration": duration, "width": width, "height": height,
            "has_audio": has_audio, "video_codec": video_codec,
            "is_vfr": is_vfr,
            "audio_codec": audio_codec, "pix_fmt": pix_fmt,
            "fps": fps, "avg_frame_rate": avg_fps,
            "r_frame_rate": r_fps}


def extract_wav(video_path, wav_path):
    """FFmpeg first: librosa cannot read MP4 directly (prototype fix)."""
    if _ffmpeg() is None:
        raise ValueError("FFmpeg is not installed or not on PATH.")
    rc, _, err = _run([_ffmpeg(), "-y", "-v", "error", "-i", str(video_path),
                       "-vn", "-ac", "1", "-ar", "16000", str(wav_path)])
    if rc != 0 or not os.path.isfile(wav_path):
        # FFmpeg stderr can contain the local file path; keep the
        # message generic.
        raise ValueError("Could not extract audio from the video. "
                         "The file may be corrupt or in an unsupported format.")
    return str(wav_path)


def rms_per_second(wav_path):
    """RMS loudness per 1-second window. Plain floats only (prototype fix:
    NumPy float32 values are not JSON serialisable)."""
    with wave.open(str(wav_path), "rb") as wav:
        n_channels = wav.getnchannels()
        rate = wav.getframerate()
        n_frames = wav.getnframes()
        raw = wav.readframes(n_frames)
    if np is not None:
        samples = np.frombuffer(raw, dtype=np.int16).astype(float)
        if n_channels > 1:
            samples = samples.reshape(-1, n_channels).mean(axis=1)
        windows = []
        per_sec = rate
        for i in range(0, len(samples), per_sec):
            chunk = samples[i:i + per_sec]
            if len(chunk) == 0:
                continue
            windows.append(float(np.sqrt(np.mean(chunk ** 2))))
        return windows
    # Pure-Python fallback if numpy is missing.
    total = len(raw) // 2
    values = struct.unpack("<%dh" % total, raw[:total * 2])
    windows = []
    per_sec = rate
    for i in range(0, total, per_sec):
        chunk = values[i:i + per_sec]
        if not chunk:
            continue
        windows.append(float(math.sqrt(sum(v * v for v in chunk) / len(chunk))))
    return windows


# Transcription models: tiny is fastest but less accurate, small
# is best for Urdu / Roman Urdu. Default is Auto. Haroon
# 2026-12-15: a 23-minute video was still very slow because the
# old 30-minute switch kept it on small (~3x slower than base on
# the VM profile: small 30.0s vs base 9.9s for 300s of audio).
# Auto now keeps small only up to 10 minutes and uses base
# above that, so 10-30 minute videos are genuinely fast.
# Accurate (small) stays an explicit choice with a time warning
# in the UI for anyone who wants best Urdu and accepts the wait.
AUTO_MODEL_LABEL = "Auto - smart (recommended)"
TRANSCRIBE_MODELS = {
    AUTO_MODEL_LABEL: "auto",
    "Fast - tiny (fastest, less accurate)": "tiny",
    "Balanced - base (fast)": "base",
    "Accurate - small (best for Urdu, slowest)": "small",
}
# Auto switch point: up to 10 minutes small, longer than that base.
AUTO_SMALL_MAX_SECONDS = 10 * 60


def resolve_model_size(transcribe_model, duration_seconds=None):
    """UI label (or short id) -> concrete faster-whisper size."""
    size = TRANSCRIBE_MODELS.get(transcribe_model, transcribe_model)
    if size not in ("auto", "tiny", "base", "small"):
        size = "auto"
    if size == "auto":
        if duration_seconds and duration_seconds > AUTO_SMALL_MAX_SECONDS:
            return "base"
        return "small"
    return size


def _transcript_cache_file(video_path, language, model_size):
    """Cache file for one video + language + model size.

    Keyed by stem + file size + mtime + normalised language +
    model size (same fingerprinting as core/transcribe.py).
    A stem-only name is WRONG: a different video with the same
    name, or a language / model switch, would silently reuse a
    stale transcript.
    """
    try:
        st = Path(video_path).stat()
        fingerprint = "%s|%d|%d" % (os.path.abspath(str(video_path)),
                                    st.st_size, st.st_mtime_ns)
    except OSError:
        fingerprint = os.path.abspath(str(video_path))
    lang_code = {"Urdu": "ur", "Hindi": "hi",
                 "English": "en"}.get(language, "auto")
    key = hashlib.sha256(
        ("%s|%s|%s" % (fingerprint, lang_code, model_size)).encode()
    ).hexdigest()[:12]
    stem = _safe_stem(Path(video_path).name)
    return CACHE_DIR / ("%s_%s.transcript.json" % (stem, key))


def _write_cache_atomic(path, data):
    """Write a JSON cache file atomically (temp file + replace), so
    a concurrent reader never sees a half-written file."""
    tmp_path = Path(str(path) + ".tmp")
    tmp_path.write_text(json.dumps(data), encoding="utf-8")
    os.replace(tmp_path, path)


_FALLBACK_MODELS = {}


def _fallback_whisper_model(model_size):
    """Fallback-path Whisper model, cached per size. Loading the
    model on every Find Hooks click is far too slow, and a second
    load would also waste ~2 GB of RAM. Only used when
    core.transcribe cannot be imported at all."""
    if model_size in _FALLBACK_MODELS:
        return _FALLBACK_MODELS[model_size]
    from faster_whisper import WhisperModel
    model = WhisperModel(model_size, device="cpu", compute_type="int8",
                         cpu_threads=max(1, os.cpu_count() or 1))
    _FALLBACK_MODELS[model_size] = model
    return model


def _wav_to_array(wav_path):
    """Decode a 16 kHz mono 16-bit WAV (as extract_wav produces it)
    to a float32 NumPy array, for faster-whisper. The model must
    NEVER be given a file path: faster-whisper's file decoding uses
    av, which breaks on the pinned versions (see core/transcribe.py).
    """
    with wave.open(str(wav_path), "rb") as wav:
        n_channels = wav.getnchannels()
        rate = wav.getframerate()
        raw = wav.readframes(wav.getnframes())
    if np is None:
        raise RuntimeError("numpy is not available for transcription.")
    samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if n_channels > 1:
        samples = samples.reshape(-1, n_channels).mean(axis=1)
    if rate != 16000:
        raise RuntimeError("Expected a 16 kHz WAV file.")
    return samples.astype(np.float32)


def transcribe_cached(video_path, language, model_size="small",
                      progress=None, wav_path=None):
    """Transcribe once, cache per video. Returns (words, note).
    words: list of {"start": float, "end": float, "text": str}.
    Never crashes if Whisper is missing - returns ([], note) instead."""
    cache_file = _transcript_cache_file(video_path, language, model_size)
    # Legacy cache: older runs saved stem.transcript.json /
    # stem_transcript.json keyed on the bare stem only. Those files
    # are deliberately NOT read any more: a different video with
    # the same name would silently reuse the wrong transcript.
    # Only the fingerprinted file below is trusted.
    if cache_file.exists():
        try:
            data = json.loads(cache_file.read_text(encoding="utf-8"))
            words = [{"start": float(w["start"]), "end": float(w["end"]),
                      "text": str(w.get("text") or w.get("word") or "")}
                     for w in data.get("words", [])]
            if words:
                return words, "Transcript loaded from cache."
        except Exception:
            pass
    if core_transcribe is not None and hasattr(core_transcribe, "transcribe"):
        try:
            words = core_transcribe.transcribe(str(video_path), language,
                                               model_size=model_size,
                                               progress=progress,
                                               wav_path=wav_path)
            words = [{"start": float(w["start"]), "end": float(w["end"]),
                      "text": str(w["text"])} for w in words]
            _write_cache_atomic(cache_file, {"words": words})
            return words, "Transcribed with core.transcribe."
        except Exception as exc:  # noqa: BLE001
            msg = str(exc)
            # Model download / RAM / disk / missing software:
            # retrying the same model in the fallback only repeats
            # the same failure and wastes minutes. Audio-only with
            # the exact reason instead.
            if any(k in msg.lower() for k in (
                    "could not download", "not enough ram",
                    "disk is full", "software is missing")):
                return [], msg
            note = "core.transcribe failed. "
        else:
            note = ""
    else:
        note = ""
    try:
        from faster_whisper import WhisperModel  # noqa: F401 - import check
    except Exception:
        return [], (note + "Whisper model is not available yet. "
                   "Hook scoring will use audio only. "
                   "Install faster-whisper and run once with internet "
                   "to download the small model, then try again.")
    try:
        lang = None if language == "auto" else {"Urdu": "ur", "Hindi": "hi",
                                                 "English": "en"}.get(language)
        model = _fallback_whisper_model(model_size)
        # Same VAD speed-up as core/transcribe (audit 2026-12-10):
        # guarded, because vad_filter needs onnxruntime.
        try:
            import onnxruntime  # noqa: F401
            _use_vad = True
        except ImportError:
            _use_vad = False
        # Extract the WAV first and pass a NumPy array, never the
        # video file path (see _wav_to_array).
        own_wav = not (wav_path and os.path.isfile(str(wav_path)))
        if own_wav:
            wav_path = CACHE_DIR / ("fallback_%s.wav"
                                    % uuid.uuid4().hex[:8])
        try:
            if own_wav:
                extract_wav(video_path, wav_path)
            audio = _wav_to_array(wav_path)
            # Same fast decode as core.transcribe (beam 1, single
            # temperature pass, no fallback re-decodes).
            fast_kwargs = getattr(core_transcribe, "FAST_DECODE_KWARGS",
                                  {"beam_size": 1, "temperature": 0}) \
                if core_transcribe is not None else \
                {"beam_size": 1, "temperature": 0}
            segments, _ = model.transcribe(
                audio, language=lang, word_timestamps=True,
                vad_filter=_use_vad,
                condition_on_previous_text=False, **fast_kwargs)
            words = []
            total_sec = max(1.0, len(audio) / 16000.0)
            for seg in segments:
                if progress is not None:
                    try:
                        progress(min(1.0, float(seg.end) / total_sec))
                    except Exception:
                        pass
                for w in (seg.words or []):
                    words.append({"start": float(w.start), "end": float(w.end),
                                  "text": str(w.word).strip()})
        finally:
            if own_wav:
                try:
                    Path(wav_path).unlink(missing_ok=True)
                except Exception:
                    pass
        _write_cache_atomic(cache_file, {"words": words})
        return words, note + "Transcribed with faster-whisper (small)."
    except Exception as exc:  # noqa: BLE001 - Whisper download can fail
        detail = (type(exc).__name__ + " " + str(exc)).lower()
        if isinstance(exc, MemoryError) or "out of memory" in detail:
            reason = ("Transcription model could not load: not "
                      "enough RAM. Close other apps, choose Fast - "
                      "tiny, then try again. ")
        elif getattr(exc, "errno", None) == errno.ENOSPC or "no space" in detail:
            reason = ("Transcription model could not download: "
                      "disk is full. Free some space, then try "
                      "again. ")
        elif any(k in detail for k in ("connection", "timeout",
                 "timed out", "dns", "ssl", "huggingface",
                 "download", "network", "proxy")):
            reason = ("Transcription model could not download "
                      "(first run needs internet once). Check "
                      "internet, then run Find Hooks again. ")
        else:
            reason = ("Transcription stopped (%s). Choose Fast - "
                      "tiny and try again. " % type(exc).__name__)
        return [], (note + reason +
                   "Hook scoring used audio only, so captions "
                   "may be empty.")


def _text_score(words, start, end):
    """Rule-based text score 0-100 for one window."""
    if not words:
        return 0.0
    text = " ".join(w["text"] for w in words if w["start"] >= start
                    and w["end"] <= end).lower()
    if not text:
        return 0.0
    score = 0.0
    if text.strip().endswith("?") or "?" in text[:80]:
        score += 25
    if any(ch.isdigit() for ch in text):
        score += 15
    for kw in KEYWORDS_EN + KEYWORDS_URDU:
        if kw in text:
            score += 12
    words_count = len(text.split())
    if 5 <= words_count <= 25:
        score += 10  # short, punchy sentences
    return min(100.0, float(score))


def _clip_reason(words, start, end, audio):
    """Reason string for one clip: the text signals that picked it
    plus the audio signal, so reasons actually differ per clip.

    Before this fix every clip said only "Loud opening" or
    "Steady audio" (one loudness threshold), so on a loud video
    all 10 clips showed the identical reason. The text reasons
    already existed in core/hooks.py text_score_for_window
    ("Opens with a question", "Contains a number",
    "Strong keyword: '...'", "Short opening line",
    "Short punchy sentences", "Emphatic delivery",
    "Plain statement opening") but were never surfaced.
    Scores are NOT changed here: _text_score still supplies the
    numeric text score, this only builds the display string."""
    audio_label = "Loud opening" if audio >= 60 else "Steady audio"
    if not words:
        return audio_label
    text_reasons = []
    if core_hooks is not None and hasattr(
            core_hooks, "text_score_for_window"):
        try:
            _score, text_reasons = core_hooks.text_score_for_window(
                words, start, end)
        except Exception:
            text_reasons = []
    text_reasons = [str(r) for r in (text_reasons or [])
                    if r and str(r) != "No speech in this window"]
    if not text_reasons:
        # No usable text signal (e.g. core/hooks missing): keep the
        # old "+ strong words" suffix so the reason still says
        # something about the words.
        if _text_score(words, start, end) >= 25:
            return audio_label + " + strong words"
        return audio_label
    return " + ".join(text_reasons[:2] + [audio_label])


def _audio_for_window(rms, start, end):
    """Audio value 0-100 for one window, from per-second RMS.

    Mean RMS inside the window, normalised by the loudest second
    of the whole video, with the first 3 seconds weighted 0.4
    (a hook lives or dies in its opening). Same formula score_clips
    always used; factored out so a saved project can recompute its
    audio value on load (see _refresh_reasons) with identical
    numbers."""
    if not rms:
        return 0.0
    max_rms = max(rms)
    if max_rms <= 0:
        return 0.0
    seg = rms[int(start):int(end)]
    if not seg:
        return 0.0
    first3 = rms[int(start):int(start) + 3]
    base = sum(seg) / len(seg) / max_rms * 100
    first = (sum(first3) / len(first3) / max_rms * 100) if first3 else base
    return min(100.0, 0.6 * base + 0.4 * first)


def _refresh_reasons(state):
    """Recompute clip reasons on load, so a project saved before the
    reason fix (every clip "Loud opening" / "Steady audio") shows
    the new text reasons when it is re-opened, without re-running
    Find Hooks.

    Candidates saved WITH the audio value refresh straight from it.
    Older saves without it get the audio value recomputed from the
    saved video itself (extract the WAV once, RMS per second, same
    formula as scoring) - one slow load for an old project, then
    the caller re-saves it so later loads are instant. Returns True
    when it filled in a missing audio value (the caller re-saves
    the project then), False otherwise. A project whose video file
    is gone keeps its stored reasons."""
    words = state.get("words") or []
    candidates = state.get("candidates") or []
    filled = False
    rms = None
    missing = [c for c in candidates if c.get("audio") is None]
    if missing:
        video = state.get("video") or ""
        if video and os.path.isfile(str(video)):
            try:
                wav_path = CACHE_DIR / (Path(str(video)).stem + ".wav")
                extract_wav(video, wav_path)
                rms = rms_per_second(wav_path)
            except Exception:
                rms = None
    for cand in candidates:
        audio = cand.get("audio")
        if audio is None:
            if not rms:
                continue
            try:
                audio = _audio_for_window(
                    rms, float(cand["start"]), float(cand["end"]))
            except Exception:
                continue
            cand["audio"] = float(round(audio, 1))
            filled = True
        try:
            cand["reason"] = _clip_reason(
                words, float(cand["start"]), float(cand["end"]),
                float(audio))
        except Exception:
            continue
    return filled


def score_clips(duration, rms, words, want=10, clip_len=30.0):
    """Rule-based hook scoring. Audio 50% + text 50% when a transcript
    exists, audio only otherwise. Non-overlapping, greedy by score."""
    if core_hooks is not None and hasattr(core_hooks, "score_clips"):
        try:
            out = core_hooks.score_clips(duration, rms, words)
            return [{"start": float(c["start"]), "end": float(c["end"]),
                     "score": float(c["score"]),
                     "reason": str(c.get("reason", ""))} for c in out]
        except Exception:
            pass
    if duration <= 0:
        return []
    if duration < max(15.0, float(clip_len or 0)):
        # Shorter than the chosen clip (e.g. 40s video, 180s
        # chosen): one whole-video clip, never an error.
        return [{"start": 0.0, "end": float(duration), "score": 50.0,
                 "reason": "Video is shorter than the chosen clip "
                           "length, one whole-video clip only.",
                 "audio": float(round(_audio_for_window(
                     rms, 0.0, duration), 1))}]
    step = 10.0 if clip_len <= 60 else 30.0
    length = min(clip_len, duration)
    starts = []
    s = 0.0
    while s + 15 <= duration:
        starts.append(s)
        s += step
    if not starts:
        starts = [0.0]
    scored = []
    for s in starts:
        e = min(s + length, duration)
        if e - s < 15:
            continue
        audio = _audio_for_window(rms, s, e)
        text = _text_score(words, s, e)
        if words:
            total = 0.5 * audio + 0.5 * text
        else:
            total = audio
        reason = _clip_reason(words, s, e, audio)
        scored.append({"start": float(s), "end": float(e),
                       "score": float(round(total, 1)), "reason": reason,
                       # Stored so a saved project can recompute its
                       # reasons on load (see _refresh_reasons): the
                       # audio value is what picks "Loud opening" vs
                       # "Steady audio". Extra key, ignored by the
                       # table and by export.
                       "audio": float(round(audio, 1))})
    # Pick the set of non-overlapping clips with the HIGHEST TOTAL
    # score (weighted interval scheduling), not greedy single-best.
    # Greedy by score alone has a real flaw: one strong middle window
    # can block every other window. On a 60-second video with 30-second
    # clips, window 20-50 scoring 32.1 blocked both 0-30 (27.4) and
    # 30-60 (26.8), so transcription returned ONE clip while
    # audio-only returned TWO. Maximising the total picks the pair
    # (10-40 + 40-60 = 59.4 here) instead: more clips, higher total.
    scored.sort(key=lambda c: (c["end"], c["start"]))
    n = len(scored)
    # p[i] = index of the last window ending at or before scored[i]
    # starts, or -1 when there is none.
    ends = [c["end"] for c in scored]
    p = []
    for i, cand in enumerate(scored):
        lo, hi, best = 0, i - 1, -1
        while lo <= hi:
            mid = (lo + hi) // 2
            if ends[mid] <= cand["start"]:
                best = mid
                lo = mid + 1
            else:
                hi = mid - 1
        p.append(best)
    # dp[i] = best total score using scored[0..i]. Keep the choice.
    dp = [0.0] * n
    take = [False] * n
    for i, cand in enumerate(scored):
        include = cand["score"] + (dp[p[i]] if p[i] >= 0 else 0.0)
        exclude = dp[i - 1] if i > 0 else 0.0
        if include > exclude:
            dp[i] = include
            take[i] = True
        else:
            dp[i] = exclude
    picked = []
    i = n - 1
    while i >= 0:
        if take[i]:
            picked.append(scored[i])
            i = p[i]
        else:
            i -= 1
    # want caps the count: keep the highest-scored picks, still
    # non-overlapping by construction.
    if len(picked) > want:
        picked = sorted(picked, key=lambda c: c["score"], reverse=True)[:want]
    picked.sort(key=lambda c: c["start"])
    return picked


# ---------------------------------------------------------------------------
# Step 2 - SRT, titles + hashtags, 9:16 export, photo / meme options.
# ---------------------------------------------------------------------------
def _fmt_srt_time(seconds):
    total_ms = int(round(max(0.0, float(seconds)) * 1000))
    h, rem = divmod(total_ms, 3600000)
    m, rem = divmod(rem, 60000)
    s, ms = divmod(rem, 1000)
    return "%02d:%02d:%02d,%03d" % (h, m, s, ms)


def parse_adjust_time(value, label="Adjust"):
    """Adjust start/end value to seconds (float), or None if empty.

    Accepts plain seconds ("70", "70.5"), mm:ss ("1:10") and
    hh:mm:ss ("1:02:30"), like the crop page Trim fields. Raises
    ValueError with a plain message for anything else."""
    if value is None or str(value).strip() == "":
        return None
    raw = str(value).strip()
    plain_error = ValueError(
        "%s must be seconds (like 70) or mm:ss (like 1:10)."
        % label)
    if ":" not in raw:
        try:
            seconds = float(raw)
        except ValueError:
            raise plain_error
        if not math.isfinite(seconds) or seconds < 0:
            raise plain_error
        return seconds
    parts = raw.split(":")
    if len(parts) not in (2, 3):
        raise plain_error
    total = 0.0
    for i, part in enumerate(parts):
        part = part.strip()
        if not re.fullmatch(r"\d+(\.\d+)?", part):
            raise plain_error
        number = float(part)
        if i > 0 and number >= 60:
            raise plain_error
        total = total * 60 + number
    if not math.isfinite(total):
        raise plain_error
    return total


def remap_edited_words(words, edited_text):
    """Edited transcript text on the original word timestamps.

    Same word count: each edited word keeps its timestamp. A
    different count: edited words are spread proportionally
    (by word length) over the original span. No words or no
    edited text: []. This is what SRT, titles and burned
    captions consume, so an edit really changes the output."""
    tokens = str(edited_text or "").split()
    clean = []
    for w in words or []:
        try:
            clean.append({"start": float(w["start"]),
                          "end": float(w["end"]),
                          "text": str(w["text"])})
        except (KeyError, TypeError, ValueError):
            continue
    if not tokens or not clean:
        return []
    if len(tokens) == len(clean):
        return [{"start": w["start"], "end": w["end"], "text": token}
                for w, token in zip(clean, tokens)]
    span_start = clean[0]["start"]
    span_end = max(clean[-1]["end"], span_start + 0.1)
    weights = [len(token) + 1 for token in tokens]
    total_weight = float(sum(weights))
    remapped = []
    cursor = span_start
    for token, weight in zip(tokens, weights):
        duration = (span_end - span_start) * weight / total_weight
        remapped.append({"start": cursor,
                         "end": max(cursor + 0.01, cursor + duration),
                         "text": token})
        cursor += duration
    remapped[-1]["end"] = max(remapped[-1]["end"], span_end)
    return remapped


def write_srt(words, start, end, out_path):
    """SRT for one clip, from the cached transcript. Words are grouped
    into short lines. Returns the path, or None if there are no words."""
    clip_words = [w for w in words if w["end"] > start and w["start"] < end]
    if not clip_words:
        return None
    lines = []
    group = []
    group_start = None
    for w in clip_words:
        if group_start is None:
            group_start = max(start, w["start"])
        group.append(w)
        text = " ".join(g["text"] for g in group)
        if len(text) >= 40 or w["end"] - group_start >= 2.0:
            lines.append((group_start, w["end"], text))
            group, group_start = [], None
    if group:
        lines.append((group_start, group[-1]["end"],
                      " ".join(g["text"] for g in group)))
    with open(out_path, "w", encoding="utf-8") as f:
        for i, (s, e, text) in enumerate(lines, 1):
            f.write("%d\n%s --> %s\n%s\n\n" % (
                i, _fmt_srt_time(s - start), _fmt_srt_time(e - start), text))
    return str(out_path)


_TITLE_STOPWORDS = set("""
the a an and or but if then so to of in on for with is are was were be
this that it you your we our they he she i me my do does did not no yes
hai hain tha thi ka ki ke ko se mein ne aur ya bhi ye wo is us ek
kya kyun kaise kab kahan nahi kar raha rahi karo hota hoti hoga
ہے ہیں تھا تھی کا کی کے کو سے میں نے اور یا بھی یہ وہ اس ایک کیا
کیوں کیسے کب کہاں نہیں کر رہا رہی ہوتا ہوتی ہوگا جو تو پر ان
""".split())


def _title_phrase(text, limit=70):
    text = " ".join(str(text or "").split()).strip(" -–—")
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0].strip()
    return cut or text[:limit].strip()


def titles_and_hashtags(words, clip):
    """Titles + hashtags from the clip's ACTUAL spoken words.

    Haroon 2026-12-16: output said "Best Moment - Watch Till The
    End!" with generic hashtags and a Facebook safe-zone note
    inside the copy box. Cause: no transcript words matched the
    clip, and the old fallback invented "Best Moment". Now titles
    are real phrases from the transcript (Urdu or English, as
    spoken); with no transcript a plain note says so instead of
    fake titles. Safe-zone guidance is a UI hint only and never
    appears in this copy output.
    """
    start = float(clip.get("start") or 0)
    end = float(clip.get("end") or 0)
    # Overlap, not strict containment: words touching the clip
    # edges are spoken in the clip and must count.
    clip_words = [w for w in (words or [])
                  if float(w.get("end") or 0) > start
                  and float(w.get("start") or 0) < end]
    text = " ".join(" ".join(str(w.get("text") or "")
                             for w in clip_words).split())
    if len(text.split()) < 3:
        return {"titles": [], "facebook": "", "tiktok": "",
                "note": ("Titles nahi bane: is clip ka transcript "
                         "nahi mila. Pehle captions/transcript banao "
                         "(Make captions from voice), phir export "
                         "karo, titles asal alfaaz se banein ge.")}
    # Sentences in Urdu or English punctuation.
    sentences = [x.strip() for x in
                 re.split(r"(?<=[.!?؟۔])\s+", text) if x.strip()]
    if not sentences:
        sentences = [text]
    # Keyword frequency, stopwords out, script preserved.
    counts = {}
    order = []
    for raw in text.split():
        clean = "".join(c for c in raw if c.isalnum())
        key = clean.lower()
        if len(clean) >= 3 and key not in _TITLE_STOPWORDS:
            if key not in counts:
                counts[key] = [0, clean]
                order.append(key)
            counts[key][0] += 1
    keywords = [counts[k][1] for k in
                sorted(order, key=lambda k: -counts[k][0])][:5]
    # Three distinct real titles: the hook (first/question
    # sentence), a middle phrase, and a closing phrase.
    question = next((x for x in sentences
                     if x.rstrip().endswith(("?", "؟"))), "")
    candidates = []
    if question:
        candidates.append(question)
    candidates.append(sentences[0])
    if len(sentences) > 2:
        candidates.append(sentences[len(sentences) // 2])
    candidates.append(sentences[-1])
    # Short spoken phrases from different parts of the clip.
    spoken = text.split()
    third = max(1, len(spoken) // 3)
    for i in (0, third, 2 * third):
        candidates.append(" ".join(spoken[i:i + 7]))
    titles = []
    seen = set()
    for cand in candidates:
        title = _title_phrase(cand)
        key = title.lower()
        if len(title.split()) >= 3 and key not in seen:
            seen.add(key)
            titles.append(title)
        if len(titles) == 3:
            break
    # Very short transcript: keyword phrase as the extra title.
    if len(titles) < 3 and keywords:
        phrase = " ".join(keywords[:4])
        if phrase.lower() not in seen:
            titles.append(phrase)
    topic_tags = []
    for kw in keywords:
        tag = "#" + "".join(c for c in kw if c.isalnum())
        if len(tag) > 2 and tag.lower() not in [t.lower() for t in topic_tags]:
            topic_tags.append(tag)
    fb_tags = (topic_tags + ["#shorts", "#facebookreels"])[:8]
    tt_tags = (topic_tags + ["#shorts", "#tiktok", "#fyp"])[:8]
    return {"titles": titles[:3], "facebook": " ".join(fb_tags),
            "tiktok": " ".join(tt_tags), "note": ""}

def export_clip(video_path, clip, out_path, captions_on, words,
                photo_path=None, photo_side="Left",
                video_size="9:16 Reel - 1080x1920",
                caption_style="yellow highlight",
                caption_colour="", caption_font=""):
    """Cut one clip and convert to the chosen size, H.264 + AAC, CRF 24.
    Default 9:16 1080x1920 for Reels. Uses core modules only for the
    default size (their signature has no size), otherwise the
    built-in FFmpeg path below. When captions are ON and words exist,
    the chosen caption style is burned in with an ASS file."""
    # Burn-in captions: build the ASS file for this clip's words.
    ass_path = None
    if captions_on and words and core_captions is not None:
        try:
            preset = CAPTION_STYLE_MAP.get(str(caption_style or "").strip().lower(),
                                           "yellow_highlight")
            clip_words = [{"start": max(0.0, float(w["start"]) - float(clip["start"])),
                           "end": float(w["end"]) - float(clip["start"]),
                           "text": str(w["text"])}
                          for w in words
                          if float(w["end"]) > float(clip["start"])
                          and float(w["start"]) < float(clip["end"])]
            if clip_words and preset != "pill":
                ass_text = core_captions.generate_ass(
                    clip_words, preset=preset,
                    colour=caption_colour or None,
                    font=caption_font or None)
                ass_path = str(Path(out_path).with_suffix(".ass"))
                Path(ass_path).write_text(ass_text, encoding="utf-8")
        except Exception:
            ass_path = None
    target_w, target_h = VIDEO_SIZES.get(
        video_size, (1080, 1920))
    # NOTE: the export goes through the built-in FFmpeg path below,
    # not core/export.py: core/export.py always outputs 1080x1920
    # and its export_clip() takes a different signature
    # (input_path, output_path, start, end, ...), so the old call
    # here always raised TypeError and fell through silently.
    # The built-in path handles every video size. Meme insertion
    # is a post-step in handle_export (core/meme.insert_meme),
    # not part of this function.
    if _ffmpeg() is None:
        raise ValueError("FFmpeg is not installed or not on PATH.")
    start = float(clip["start"])
    end = float(clip["end"])
    duration = end - start
    filters = []
    scale = ("scale=%d:%d:force_original_aspect_ratio=increase,"
             "crop=%d:%d" % (target_w, target_h, target_w, target_h))
    fit = ("scale=%d:%d:force_original_aspect_ratio=decrease"
           % (target_w, target_h))
    if photo_path and os.path.isfile(str(photo_path)):
        # Photo on one side of the frame (optional). Photo strip is
        # one third of the frame width, full height.
        if core_photo is not None and hasattr(core_photo, "apply"):
            try:
                return core_photo.apply(str(video_path), clip, str(out_path),
                                        str(photo_path), photo_side)
            except Exception:
                pass
        photo_w = target_w // 3
        x = "0" if photo_side == "Left" else str(target_w - photo_w)
        vf = ("[0:v]%s,gblur=sigma=20[bg];"
              "[0:v]%s[fg];"
              "[bg][fg]overlay=(W-w)/2:(H-h)/2[v];"
              "[1:v]scale=%d:%d[ph];[v][ph]overlay=x=%s:y=0[out]"
              % (scale, fit, photo_w, target_h, x))
        cmd = [_ffmpeg(), "-y", "-v", "error", "-ss", str(start),
               "-t", str(duration), "-i", str(video_path),
               "-i", str(photo_path), "-filter_complex", vf,
               "-map", "[out]", "-map", "0:a?",
               "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "24",
               "-preset", "veryfast", "-threads", "0",
               "-c:a", "aac", str(out_path)]
    else:
        vf = ("[0:v]%s,gblur=sigma=20[bg];"
              "[0:v]%s[fg];"
              "[bg][fg]overlay=(W-w)/2:(H-h)/2[out]" % (scale, fit))
        cmd = [_ffmpeg(), "-y", "-v", "error", "-ss", str(start),
               "-t", str(duration), "-i", str(video_path),
               "-filter_complex", vf,
               "-map", "[out]", "-map", "0:a?",
               "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "24",
               "-preset", "veryfast", "-threads", "0",
               "-c:a", "aac", str(out_path)]
    if ass_path:
        # Burn the chosen caption style in. The ass filter needs the
        # path escaped (core/captions.py) and a new output label.
        # ass_filter path quote karta hai aur bundled Nastaliq
        # font ka fontsdir bhi deta hai (Urdu captions ke liye).
        ass_filt = "ass='%s'" % ass_path
        if core_captions is not None and hasattr(core_captions,
                                                 "ass_filter"):
            try:
                ass_filt = core_captions.ass_filter(ass_path)
            except Exception:
                ass_filt = "ass='%s'" % ass_path
        cmd[cmd.index("-filter_complex") + 1] = (
            cmd[cmd.index("-filter_complex") + 1]
            + ";[out]%s[out2]" % ass_filt)
        cmd[cmd.index("[out]")] = "[out2]"
    rc, _, err = _run(cmd)
    if rc != 0 or not os.path.isfile(out_path):
        # FFmpeg stderr can contain the local file path; keep it generic.
        from core.export_errors import plain_export_error
        raise ValueError(plain_export_error(err, "cutting/encoding the clip" + (" with captions" if ass_path else "")))
    if captions_on and words and core_captions is not None and \
            CAPTION_STYLE_MAP.get(str(caption_style or "").strip().lower()) == "pill":
        clip_words = [{"start": max(0.0, float(w["start"]) - start),
                       "end": float(w["end"]) - start,
                       "text": str(w["text"])} for w in words
                      if float(w["end"]) > start and float(w["start"]) < end]
        if clip_words:
            tmp_path = str(Path(str(out_path)).with_name(
                Path(str(out_path)).stem + "_pill.mp4"))
            core_captions.burn_pill_captions_image(
                str(out_path), clip_words, tmp_path)
            os.replace(tmp_path, str(out_path))
    return str(out_path)


def list_memes():
    """Meme files in meme-storage/. Empty list if the folder is missing."""
    if not MEME_DIR.exists():
        return []
    exts = {".mp4", ".mov", ".mkv", ".webm"}
    return sorted(p.name for p in MEME_DIR.iterdir()
                  if p.is_file() and p.suffix.lower() in exts)


def handle_upload_meme(meme_file):
    """Save an uploaded meme video into meme-storage/ and refresh
    the meme dropdown. Returns (dropdown update, note)."""
    if not meme_file:
        return gr_update_meme_dropdown(), "Choose a meme video first."
    try:
        # Team D fix: sanitise the filename. Path().name already strips
        # directories (no path traversal), but Gradio's file_types is
        # UI-only, so enforce the video allowlist here too and strip
        # characters that are unsafe on Windows / in FFmpeg filters.
        raw_name = Path(str(meme_file)).name
        name = "".join(
            c for c in raw_name if c.isalnum() or c in ("-", "_", ".")
        ).strip(".")
        if not name or Path(name).suffix.lower() not in {
                ".mp4", ".mov", ".mkv", ".webm"}:
            return (gr_update_meme_dropdown(),
                    "Only video memes are allowed (.mp4, .mov, .mkv, .webm).")
        dest = MEME_DIR / name
        # No duplicate upload: same name already in storage.
        if dest.exists():
            memes = list_memes()
            return (gr_update_meme_dropdown(memes),
                    "%s is already in meme-storage, not uploaded again. "
                    "%d meme(s) in storage." % (name, len(memes)))
        shutil.copy(str(meme_file), str(dest))
        memes = list_memes()
        return (gr_update_meme_dropdown(memes),
                "Saved %s to meme-storage. %d meme(s) now in storage."
                % (name, len(memes)))
    except Exception:  # noqa: BLE001 - UI must never crash
        return gr_update_meme_dropdown(), "Could not save meme. Try again."


def gr_update_meme_dropdown(memes=None):
    """Dropdown update for the meme list. Imported here to avoid
    a Gradio import at module load (Gradio is optional).
    Team C fix: the gr.update() call itself is also guarded, so a
    missing or renamed gr.update never crashes the meme handler."""
    try:
        import gradio as gr
        if memes is None:
            memes = list_memes()
        if memes:
            return gr.update(choices=memes, value=memes[-1])
        return gr.update(choices=["(no memes in meme-storage)"],
                         value="(no memes in meme-storage)")
    except Exception:
        return None


def _find_js_runtime():
    """Find a JavaScript runtime for yt-dlp. Returns (name, path)
    for deno (preferred) or node, or None if neither exists.

    PATH is checked first. On Windows the installer auto-installs
    Deno via winget, but an already-running app process may not see
    the updated PATH yet, so Deno's known install folders are
    checked too: %USERPROFILE%\\.deno\\bin (Deno's own installer)
    and the WinGet packages folder (winget install)."""
    found = shutil.which("deno")
    if found:
        return ("deno", found)
    userprofile = os.environ.get("USERPROFILE")
    if userprofile:
        cand = Path(userprofile) / ".deno" / "bin" / "deno.exe"
        if cand.is_file():
            return ("deno", str(cand))
    localappdata = os.environ.get("LOCALAPPDATA")
    if localappdata:
        packages = (Path(localappdata) / "Microsoft" / "WinGet"
                    / "Packages")
        if packages.is_dir():
            for cand in sorted(packages.glob("DenoLand.Deno_*/deno.exe")):
                if cand.is_file():
                    return ("deno", str(cand))
    found = shutil.which("node")
    if found:
        return ("node", found)
    return None


# Pinterest country domains: explicit allowlist only. A pattern
# like pinterest.<anything> also accepted pinterest.evil.co and
# pinterest.local, which are not Pinterest at all.
_PINTEREST_SUFFIXES = {
    "com", "co.uk", "ca", "de", "fr", "es", "it", "nl", "com.au",
    "co.jp", "co.nz", "com.br", "com.mx", "se", "ch", "at", "be",
    "dk", "no", "fi", "ie", "pt", "pl", "co.kr", "com.tw", "in",
    "co.in", "com.sg", "com.hk", "com.ar", "com.co", "cl", "pe",
    "hu", "cz", "ro", "gr", "tr", "ru", "id", "ph", "th", "vn",
    "my", "za", "ng", "ke", "eg", "sa", "ae", "il", "ua",
}


def _download_service(url):
    """Which supported service a download URL belongs to, or None.

    Strict allowlist (Team D fix): a URL from any other site could
    make yt-dlp download arbitrary files from arbitrary sites, and
    a URL starting with "-" could be parsed as a yt-dlp option.
    Accept only http(s) URLs on exact hosts: YouTube, Snapchat
    Spotlight (snapchat.com/spotlight/<id> only, public videos,
    no login), TikTok (incl. vm/vt short links, public videos
    only, no login), and Pinterest (allowlisted country domains
    + pin.it short links, public pins only, no login).
    Playlist / channel / profile / board pages are rejected:
    one video link only. Returns "YouTube", "Snapchat",
    "TikTok", "Pinterest" or None.
    """
    from urllib.parse import urlparse
    parsed = urlparse(str(url or "").strip())
    if parsed.scheme not in ("http", "https"):
        return None
    if parsed.username or parsed.password:
        return None
    try:
        port = parsed.port
    except ValueError:
        return None
    # Hostname-based check: an explicit :443 (or :80) is fine,
    # any other port is not a normal video link. A trailing dot
    # (youtube.com.) is the same host.
    if port not in (None, 80, 443):
        return None
    host = (parsed.hostname or "").lower().rstrip(".")
    # removeprefix, not lstrip: lstrip("www.") strips any leading
    # w/./letters, so "w.youtube.com" or "ww.youtube.com" would
    # also pass. Only the exact "www." prefix is stripped here.
    host = host.removeprefix("www.")
    parts = [part for part in parsed.path.split("/") if part]
    if host in ("youtube.com", "youtu.be", "m.youtube.com",
                "music.youtube.com"):
        if host == "youtu.be":
            return "YouTube" if len(parts) == 1 else None
        if not parts:
            return None
        # One video only, not a playlist/channel/profile page.
        if parts[0] in ("playlist", "channel", "c", "user", "feed",
                        "results", "hashtag") or parts[0].startswith("@"):
            return None
        if parts[0] == "watch":
            from urllib.parse import parse_qs
            return "YouTube" if parse_qs(parsed.query).get("v") else None
        if parts[0] in ("shorts", "live", "embed", "v") \
                and len(parts) >= 2:
            return "YouTube"
        return None
    if host == "snapchat.com":
        # Spotlight only, mirroring yt-dlp's SnapchatSpotlight
        # extractor: /spotlight/<id>. Profile/story links need
        # login and are out of scope. IDs may contain - and _.
        if (len(parts) == 2 and parts[0] == "spotlight"
                and re.fullmatch(r"[A-Za-z0-9_-]+", parts[1])):
            return "Snapchat"
        return None
    if host in ("vm.tiktok.com", "vt.tiktok.com"):
        return "TikTok" if parts else None
    if host == "tiktok.com":
        # One video only: /@user/video/<id>, not a profile page.
        if (len(parts) >= 3 and parts[0].startswith("@")
                and parts[1] in ("video", "photo")):
            return "TikTok"
        if parts and parts[0] in ("video", "photo") and len(parts) >= 2:
            return "TikTok"
        return None
    if host == "pin.it":
        return "Pinterest" if parts else None
    if host.startswith("pinterest."):
        suffix = host[len("pinterest."):]
        if suffix in _PINTEREST_SUFFIXES:
            # One pin only: /pin/<id>/..., not a profile/board.
            if len(parts) >= 2 and parts[0] == "pin":
                return "Pinterest"
            return None
    return None


# One plain message for a link that is not a supported public
# video. Shared by download_video_url below and the Download
# page endpoint in server.py, so both pages say the same thing.
DOWNLOAD_LINK_ERROR = (
    "Please paste a YouTube URL (youtube.com or youtu.be), a "
    "Snapchat Spotlight link (snapchat.com/spotlight/...), a "
    "TikTok link (tiktok.com) or a Pinterest link "
    "(pinterest.com), or upload a video file.")


def _plain_download_reason(service, exc):
    """Plain-English download failure reason (Haroon 2026-12-13:
    URL Find Hooks just did not make the video, with no useful
    reason shown). Maps yt-dlp's error text to a short reason the
    user can act on. Never includes local paths or the raw text."""
    text = str(exc).lower()
    # Certificate/SSL first: yt-dlp's generic boilerplate contains
    # "confirm you are on the latest version", which otherwise
    # misreports a connection problem as a sign-in wall.
    if "certificate" in text or "ssl" in text:
        return ("%s download failed: could not make a secure "
                "connection to the site. Check your internet "
                "connection and try again." % service)
    if "429" in text or "too many requests" in text or \
            "rate limit" in text or "rate-limit" in text:
        return ("%s download failed: the site is limiting "
                "downloads right now. Wait a while and try again."
                % service)
    if "private" in text:
        return ("%s download failed: this video is private. "
                "Use a public video link." % service)
    if "age" in text or "sign in" in text or "login" in text \
            or "not a bot" in text or "confirm you" in text:
        return ("%s download failed: YouTube ne bot-check laga "
                "diya hai. Login ki zaroorat nahi, app ne saare "
                "public tareeqay try kar liye. Thodi der baad "
                "dobara try karo, ya video file upload kar do."
                % service)
    if "unavailable" in text or "removed" in text \
            or "does not exist" in text or "404" in text:
        return ("%s download failed: this video is not "
                "available (removed or wrong link). Check the "
                "link and try again." % service)
    if "requested format" in text or "no video formats" in text:
        return ("%s download failed: no downloadable video "
                "format was found for this link. Try another "
                "link, or upload the video file." % service)
    if "timed out" in text or "timeout" in text \
            or "network" in text or "connection" in text \
            or "urlopen" in text or "getaddrinfo" in text:
        return ("%s download failed: could not reach the site. "
                "Check your internet connection and try again."
                % service)
    if "copyright" in text or "blocked" in text or \
            "not available in your country" in text or \
            "members-only" in text or "members only" in text or \
            "join this channel" in text:
        return ("%s download failed: this video is blocked or "
                "members-only, so the app cannot download it. "
                "Try another public video, or upload the file "
                "instead." % service)
    if "live" in text and ("not started" in text or
                            "upcoming" in text):
        return ("%s download failed: this live video has not "
                "started yet. Try again after it finishes."
                % service)
    if "ffmpeg" in text:
        return ("%s download failed: FFmpeg is needed to join "
                "the video and audio. Restart Shorts Maker, or "
                "upload the video file instead." % service)
    return ("%s download failed. Use your own or permitted "
            "public videos only, check the link, or upload the "
            "video file instead." % service)


# Sleep between download retries; tests replace it with a no-op.
_DOWNLOAD_SLEEP = None


def _download_sleep(seconds):
    if _DOWNLOAD_SLEEP is not None:
        _DOWNLOAD_SLEEP(seconds)
        return
    import time as _time
    _time.sleep(seconds)


def _is_transient_download_error(exc):
    text = str(exc).lower()
    return any(k in text for k in (
        "timed out", "timeout", "network", "connection", "urlopen",
        "getaddrinfo", "temporary", "503", "502", "429",
        "eof occurred", "reset by peer"))


def _format_selectors(service, format_choice):
    """Ordered yt-dlp format selectors, best first (Haroon
    2026-12-14: "download lazmi" - a missing format or a failed
    merge must fall back, never kill the download)."""
    choice = str(format_choice or "best").strip().lower()
    if choice == "mp3":
        return ["ba/b"]
    if service == "TikTok":
        # No watermark (Haroon 2026-12-15): TikTok's watermarked
        # format id contains "download"; prefer clean formats
        # first, plain best only as last fallback (the caller
        # marks that case watermark_possible, never silent).
        return [
            "b[ext=mp4][format_id!~=(?i)(download|watermark)]",
            "b[format_id!~=(?i)(download|watermark)]",
            "b[ext=mp4]/b",
        ]
    if service != "YouTube":
        return ["b[ext=mp4]/b", "b"]
    if choice.isdigit():
        h = int(choice)
        return [
            "bv*[height<=%d][ext=mp4]+ba[ext=m4a]/"
            "b[height<=%d][ext=mp4]" % (h, h),
            "bv*[height<=%d]+ba/b[height<=%d]" % (h, h),
            "b[height<=%d]/b" % h,
            "b",
        ]
    return [
        "bv*[ext=mp4]+ba[ext=m4a]/b[ext=mp4]",
        "bv*+ba/b",
        "b",
        "bv*[height<=720]+ba/b[height<=720]/b[height<=480]/b",
    ]


# Public, no-login YouTube player clients tried when the default
# client hits a bot/sign-in/format wall. No cookies, ever.
# No login/cookies ever (Haroon 2026-12-16): public player
# clients hi try hote hain, ek bot-check de to agla.
_YOUTUBE_PLAYER_CLIENTS = [None, ["tv"], ["tv_embedded"],
                           ["web_embedded"], ["mweb"],
                           ["android_vr"], ["android"], ["ios"],
                           ["web_safari"]]


def _download_attempts(service, format_choice):
    """(selector, player_client) attempts in order."""
    selectors = _format_selectors(service, format_choice)
    attempts = [(sel, None) for sel in selectors]
    if service == "YouTube":
        for client in _YOUTUBE_PLAYER_CLIENTS[1:]:
            attempts.append((selectors[0], client))
            attempts.append(("b", client))
    return attempts


# --- No-login YouTube fallbacks (Haroon 2026-12-17: bot-check
# still on v16k, login/cookies explicitly refused). Order after
# yt-dlp player clients: nightly yt-dlp exe (if user updated),
# Cobalt public instances, Invidious, Piped. Public instances can
# be down/rate-limited; final message says so honestly.
_COBALT_INSTANCES = [
    "https://cobaltapi.kittycat.boo",
    "https://api.cobalt.liubquanti.click",
    "https://cobaltapi.squair.xyz",
    "https://api.cobalt.tools",
]
_INVIDIOUS_FALLBACK = [
    "https://yt.chocolatemoo53.com",
    "https://inv.nadeko.net",
    "https://invidious.nerdvpn.de",
    "https://invidious.tiekoetter.com",
]
_PIPED_INSTANCES = [
    "https://pipedapi.kavin.rocks",
    "https://pipedapi.adminforge.de",
    "https://api.piped.yt",
    "https://pipedapi.drgns.space",
]
_DOWNLOAD_UA = "ShortsMaker/1.0 (local desktop app)"


def _youtube_video_id(url):
    from urllib.parse import parse_qs, urlparse
    parsed = urlparse(str(url or ""))
    host = (parsed.hostname or "").lower().removeprefix("www.")
    parts = [p for p in parsed.path.split("/") if p]
    vid = None
    if host == "youtu.be" and parts:
        vid = parts[0]
    elif parts and parts[0] == "watch":
        vid = (parse_qs(parsed.query).get("v") or [None])[0]
    elif len(parts) >= 2 and parts[0] in ("shorts", "live", "embed", "v"):
        vid = parts[1]
    return vid if vid and re.fullmatch(r"[A-Za-z0-9_-]{6,20}", vid) else None


def _http_open(req, timeout=20):
    import ssl
    import urllib.request
    try:
        import certifi
        ctx = ssl.create_default_context(cafile=certifi.where())
    except Exception:
        ctx = ssl.create_default_context()
    return urllib.request.urlopen(req, timeout=timeout, context=ctx)


def _http_json(url, payload=None, timeout=20):
    import urllib.request
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, headers={
        "User-Agent": _DOWNLOAD_UA, "Accept": "application/json",
        **({"Content-Type": "application/json"} if data else {})})
    with _http_open(req, timeout=timeout) as resp:
        return json.loads(resp.read(4 * 1024 * 1024).decode(
            "utf-8", "replace"))


def _stream_to_file(url, dest, progress=None, stage="Downloading"):
    """Stream an https media URL to dest, 500 MB cap, progress."""
    import urllib.request
    if not str(url).startswith("https://"):
        raise ValueError("insecure stream url")
    req = urllib.request.Request(url, headers={
        "User-Agent": _DOWNLOAD_UA})
    done = 0
    with _http_open(req, timeout=60) as resp, open(dest, "wb") as out:
        total = int(resp.headers.get("Content-Length") or 0)
        if total > 500 * 1024 * 1024:
            raise ValueError("file over 500 MB")
        while True:
            chunk = resp.read(1024 * 1024)
            if not chunk:
                break
            done += len(chunk)
            if done > 500 * 1024 * 1024:
                raise ValueError("file over 500 MB")
            out.write(chunk)
            if progress is not None and total:
                progress(0.02 + 0.20 * min(1.0, done / total),
                         "%s... %d%%" % (stage, done * 100 // total))
    if done == 0:
        raise ValueError("empty stream")
    return str(dest)


def _merge_av(video_url, audio_url, dest, progress=None, stage=""):
    """Download separate video+audio streams and merge with FFmpeg."""
    if _ffmpeg() is None:
        raise ValueError("FFmpeg needed to merge streams")
    tmp_v = Path(str(dest) + ".video.part")
    tmp_a = Path(str(dest) + ".audio.part")
    try:
        _stream_to_file(video_url, tmp_v, progress, stage)
        _stream_to_file(audio_url, tmp_a, progress, stage)
        rc, _o, _e = _run(
            [_ffmpeg(), "-y", "-v", "error", "-i", str(tmp_v),
             "-i", str(tmp_a), "-c", "copy",
             "-movflags", "+faststart", str(dest)], timeout=1800)
        if rc != 0 or not Path(dest).is_file():
            # Codec copy can fail (webm+opus): re-encode audio.
            rc, _o, _e = _run(
                [_ffmpeg(), "-y", "-v", "error", "-i", str(tmp_v),
                 "-i", str(tmp_a), "-c:v", "copy", "-c:a", "aac",
                 "-movflags", "+faststart", str(dest)], timeout=1800)
        if rc != 0 or not Path(dest).is_file() or \
                Path(dest).stat().st_size == 0:
            raise ValueError("merge failed")
        return str(dest)
    finally:
        tmp_v.unlink(missing_ok=True)
        tmp_a.unlink(missing_ok=True)


def _pick_height(streams, choice, height_keys=("height",)):
    def h_of(s):
        for k in height_keys:
            try:
                if s.get(k):
                    return int(str(s[k]).rstrip("p"))
            except (TypeError, ValueError):
                pass
        m = re.search(r"(\d{3,4})p", str(s.get("quality") or
                                         s.get("qualityLabel") or
                                         s.get("resolution") or ""))
        return int(m.group(1)) if m else 0
    streams = [s for s in streams if s.get("url")]
    if not streams:
        return None
    if str(choice).isdigit():
        under = [s for s in streams if 0 < h_of(s) <= int(choice)]
        if under:
            return max(under, key=h_of)
    return max(streams, key=h_of)


def _cobalt_download(url, dest, choice, progress=None):
    quality = choice if str(choice).isdigit() else "1080"
    payload = {"url": url, "videoQuality": quality,
               "downloadMode": "audio" if choice == "mp3" else "auto",
               "audioFormat": "mp3", "filenameStyle": "basic"}
    errors = []
    for base in _COBALT_INSTANCES:
        try:
            if progress is not None:
                progress(0.05, "YouTube bot-check: Cobalt public "
                               "server try ho raha hai...")
            data = _http_json(base.rstrip("/") + "/", payload,
                              timeout=30)
            status = str(data.get("status") or "")
            if status in ("tunnel", "redirect", "stream") and \
                    data.get("url"):
                return _stream_to_file(data["url"], dest, progress,
                                       "Cobalt se download")
            if status == "picker" and data.get("picker"):
                item = next((i for i in data["picker"]
                             if i.get("type") == "video" and
                             i.get("url")), None)
                if item:
                    return _stream_to_file(item["url"], dest,
                                           progress,
                                           "Cobalt se download")
            errors.append(status or "no url")
        except Exception as exc:  # noqa: BLE001 - next instance
            errors.append(type(exc).__name__)
    raise ValueError("cobalt failed: " + ",".join(errors[:4]))


def _invidious_instances():
    try:
        data = _http_json(
            "https://api.invidious.io/instances.json?sort_by=health",
            timeout=10)
        out = []
        for _name, info in data:
            if isinstance(info, dict) and info.get("api") and \
                    info.get("type") == "https" and info.get("uri"):
                out.append(str(info["uri"]).rstrip("/"))
        if out:
            return out[:5]
    except Exception:
        pass
    return list(_INVIDIOUS_FALLBACK)


def _invidious_download(vid, dest, choice, progress=None):
    for base in _invidious_instances():
        try:
            if progress is not None:
                progress(0.05, "Invidious public server try ho "
                               "raha hai...")
            data = _http_json(
                "%s/api/v1/videos/%s?fields=title,formatStreams,"
                "adaptiveFormats" % (base, vid), timeout=20)
            if choice == "mp3":
                audio = [f for f in data.get("adaptiveFormats") or []
                         if str(f.get("type") or "").startswith("audio")]
                best = max(audio, key=lambda f: int(
                    f.get("bitrate") or 0), default=None)
                if best:
                    return _stream_to_file(best["url"], dest,
                                           progress, "Invidious")
                continue
            combined = _pick_height(data.get("formatStreams") or [],
                                    choice)
            adaptive_v = [f for f in data.get("adaptiveFormats") or []
                          if str(f.get("type") or "").startswith("video")]
            adaptive_a = [f for f in data.get("adaptiveFormats") or []
                          if str(f.get("type") or "").startswith("audio")]
            best_v = _pick_height(adaptive_v, choice)
            # Prefer adaptive HD when it beats combined (720p cap).
            def _h(s):
                if not s:
                    return 0
                m = re.search(r"(\d{3,4})", str(
                    s.get("resolution") or s.get("qualityLabel") or ""))
                return int(m.group(1)) if m else 0
            if best_v and adaptive_a and _h(best_v) > _h(combined):
                best_a = max(adaptive_a, key=lambda f: int(
                    f.get("bitrate") or 0))
                return _merge_av(best_v["url"], best_a["url"], dest,
                                 progress, "Invidious")
            if combined:
                return _stream_to_file(combined["url"], dest,
                                       progress, "Invidious")
        except Exception:  # noqa: BLE001 - next instance
            continue
    raise ValueError("invidious failed")


def _piped_download(vid, dest, choice, progress=None):
    for base in _PIPED_INSTANCES:
        try:
            if progress is not None:
                progress(0.05, "Piped public server try ho raha hai...")
            data = _http_json("%s/streams/%s" % (base, vid),
                              timeout=20)
            if choice == "mp3":
                audio = data.get("audioStreams") or []
                best = max(audio, key=lambda f: int(
                    f.get("bitrate") or 0), default=None)
                if best and best.get("url"):
                    return _stream_to_file(best["url"], dest,
                                           progress, "Piped")
                continue
            videos = data.get("videoStreams") or []
            combined = [v for v in videos if not v.get("videoOnly")]
            best_c = _pick_height(combined, choice)
            best_v = _pick_height(videos, choice)
            audio = data.get("audioStreams") or []
            def _h(s):
                return int(s.get("height") or 0) if s else 0
            if best_v and best_v.get("videoOnly") and audio and \
                    _h(best_v) > _h(best_c):
                best_a = max(audio, key=lambda f: int(
                    f.get("bitrate") or 0))
                return _merge_av(best_v["url"], best_a["url"], dest,
                                 progress, "Piped")
            if best_c:
                return _stream_to_file(best_c["url"], dest, progress,
                                       "Piped")
            if best_v and audio:
                best_a = max(audio, key=lambda f: int(
                    f.get("bitrate") or 0))
                return _merge_av(best_v["url"], best_a["url"], dest,
                                 progress, "Piped")
        except Exception:  # noqa: BLE001 - next instance
            continue
    raise ValueError("piped failed")


def _pot_extractor_args():
    """bgutil PO-token provider args when available.

    Plugin ships in requirements (bgutil-ytdlp-pot-provider).
    Provider server: local HTTP server on 4416 if running, or a
    bundled/user server folder for script mode. No token, no
    login, no cookies are stored by Shorts Maker."""
    args = {}
    try:
        import yt_dlp_plugins.extractor.getpot_bgutil_http  # noqa
        args["youtubepot-bgutilhttp"] = {
            "base_url": ["http://127.0.0.1:4416"]}
    except Exception:
        pass
    for cand in (BASE_DIR / "assets" / "bgutil-pot-provider" / "server",
                 STORAGE_DIR / "tools" / "bgutil-pot-provider" / "server"):
        if cand.is_dir():
            args["youtubepot-bgutilscript"] = {
                "server_home": [str(cand)]}
            break
    return args


def _ytdlp_nightly_exe():
    cand = STORAGE_DIR / "tools" / "yt-dlp.exe"
    return cand if cand.is_file() and cand.stat().st_size > 1000000 \
        else None


def update_ytdlp_nightly():
    """Download latest yt-dlp nightly exe into storage/tools.

    Windows only (the .exe); returns plain status dict."""
    if os.name != "nt":
        return {"ok": False, "message": "Nightly update button "
                "Windows par hai. Is build mein yt-dlp pehle se "
                "latest hai."}
    dest_dir = STORAGE_DIR / "tools"
    dest_dir.mkdir(parents=True, exist_ok=True)
    tmp = dest_dir / "yt-dlp.exe.tmp"
    url = ("https://github.com/yt-dlp/yt-dlp-nightly-builds/"
           "releases/latest/download/yt-dlp.exe")
    try:
        _stream_to_file(url, tmp)
        head = tmp.read_bytes()[:2]
        if head != b"MZ" or tmp.stat().st_size < 1000000:
            raise ValueError("bad download")
        os.replace(tmp, dest_dir / "yt-dlp.exe")
    except Exception as exc:  # noqa: BLE001
        tmp.unlink(missing_ok=True)
        return {"ok": False, "message": "yt-dlp update nahi hua "
                "(%s). Internet check karke dobara try karo."
                % type(exc).__name__}
    version = ""
    try:
        proc = subprocess.run([str(dest_dir / "yt-dlp.exe"),
                               "--version"], capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=30)
        version = proc.stdout.strip()
    except Exception:
        pass
    return {"ok": True, "message": "yt-dlp nightly update ho gaya"
            + (" (%s)" % version if version else "") +
            ". Ab dobara Download try karo."}


def _nightly_download(url, dest_template, choice, js_name, js_path,
                      progress=None):
    exe = _ytdlp_nightly_exe()
    if exe is None:
        raise ValueError("no nightly exe")
    selectors = _format_selectors("YouTube", choice)
    for client in (None, ["tv"], ["mweb"], ["android_vr"]):
        cmd = [str(exe), "--no-playlist", "--max-filesize", "500M",
               "--socket-timeout", "30", "--retries", "5",
               "--fragment-retries", "5", "--continue",
               "--merge-output-format", "mp4",
               "-f", selectors[0], "-o", str(dest_template)]
        if js_name:
            cmd += ["--js-runtimes", "%s:%s" % (js_name, js_path),
                    "--remote-components", "ejs:github"]
        if client:
            cmd += ["--extractor-args",
                    "youtube:player_client=" + ",".join(client)]
        ffmpeg_dir = find_ffmpeg_dir()
        if ffmpeg_dir:
            cmd += ["--ffmpeg-location", ffmpeg_dir]
        if choice == "mp3":
            cmd += ["-x", "--audio-format", "mp3"]
        cmd.append(url)
        if progress is not None:
            progress(0.05, "yt-dlp nightly try ho raha hai...")
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=3600)
        if proc.returncode == 0:
            return True
    raise ValueError("nightly failed")


def _youtube_public_fallbacks(url, token, choice, js_name, js_path,
                              progress=None):
    """Cobalt -> Invidious -> Piped -> nightly. Returns path."""
    vid = _youtube_video_id(url)
    ext = ".mp3" if choice == "mp3" else ".mp4"
    dest = STORAGE_DIR / ("downloaded_%s%s" % (token, ext))
    tried = []
    # Nightly first when the user pressed update: newest fixes.
    try:
        _nightly_download(
            url, STORAGE_DIR / ("downloaded_%s.%%(ext)s" % token),
            choice, js_name, js_path, progress)
        for cand_ext in (".mp3", ".mp4", ".mkv", ".webm"):
            cand = STORAGE_DIR / ("downloaded_%s%s" % (token, cand_ext))
            if cand.is_file() and cand.stat().st_size > 0:
                return str(cand)
        tried.append("yt-dlp nightly")
    except Exception:
        if _ytdlp_nightly_exe() is not None:
            tried.append("yt-dlp nightly")
    for name, fn in (
            ("Cobalt", lambda: _cobalt_download(url, dest, choice,
                                                progress)),
            ("Invidious", lambda: _invidious_download(
                vid, dest, choice, progress) if vid else (_ for _ in ()).throw(ValueError("no id"))),
            ("Piped", lambda: _piped_download(
                vid, dest, choice, progress) if vid else (_ for _ in ()).throw(ValueError("no id")))):
        try:
            path = fn()
            if Path(path).is_file() and Path(path).stat().st_size > 0:
                return path
        except Exception:  # noqa: BLE001 - next fallback
            tried.append(name)
            try:
                dest.unlink(missing_ok=True)
            except OSError:
                pass
    raise ValueError(
        "YouTube download failed: bot-check hai aur saare "
        "no-login tareeqay try ho gaye (%s). Login ki zaroorat "
        "nahi hai, lekin kuch videos par YouTube phir bhi rok "
        "deta hai. Download page par 'Update yt-dlp' dabao, "
        "thodi der baad dobara try karo, ya video file upload "
        "kar do." % ", ".join(tried or ["public servers"]))


def fetch_video_info(url):
    """SaveFrom-style step 1: title/thumbnail/duration + the
    quality choices actually available. Same strict allowlist,
    public only. Raises ValueError with a plain reason."""
    url = (url or "").strip()
    service = _download_service(url)
    if service is None:
        raise ValueError(DOWNLOAD_LINK_ERROR)
    try:
        import yt_dlp
    except Exception:
        raise ValueError("Video download is not available in this "
                         "build. Upload a video file instead.")
    opts = {"quiet": True, "no_warnings": True, "noplaylist": True,
            "encoding": "utf-8",
            "socket_timeout": 30, "skip_download": True}
    if service == "YouTube":
        js_runtime = _find_js_runtime()
        if js_runtime is not None:
            opts["js_runtimes"] = {js_runtime[0]:
                                   {"path": js_runtime[1]}}
            opts["remote_components"] = ["ejs:github"]
    info = None
    last_exc = None
    clients = (_YOUTUBE_PLAYER_CLIENTS if service == "YouTube"
               else [None])
    for client in clients:
        attempt_opts = dict(opts)
        ea = _pot_extractor_args()
        if client:
            ea["youtube"] = {"player_client": client}
        if ea:
            attempt_opts["extractor_args"] = ea
        try:
            with yt_dlp.YoutubeDL(attempt_opts) as ydl:
                info = ydl.extract_info(url, download=False)
            break
        except Exception as exc:  # noqa: BLE001 - try next client
            last_exc = exc
            if not _is_transient_download_error(exc) and \
                    client is clients[-1]:
                break
    if not info:
        if service == "YouTube" and _youtube_video_id(url):
            # Bot-check on info too: still offer quality choices;
            # download itself runs the public fallback chain.
            return {"service": service, "title": "YouTube video",
                    "duration": None, "thumbnail": None,
                    "uploader": None,
                    "options": [
                        {"choice": "best",
                         "label": "MP4 - Best quality (video + audio)",
                         "height": None, "size_bytes": None},
                        {"choice": "720",
                         "label": "MP4 - 720p (video + audio)",
                         "height": 720, "size_bytes": None},
                        {"choice": "480",
                         "label": "MP4 - 480p (video + audio)",
                         "height": 480, "size_bytes": None},
                        {"choice": "mp3", "label": "MP3 - Audio only",
                         "height": None, "size_bytes": None}]}
        raise ValueError(_plain_download_reason(service, last_exc))
    formats = info.get("formats") or []
    heights = {}
    audio_size = 0
    for fmt in formats:
        size = fmt.get("filesize") or fmt.get("filesize_approx") or 0
        if fmt.get("vcodec") in (None, "none"):
            audio_size = max(audio_size, size)
            continue
        h = fmt.get("height")
        if h:
            heights[h] = max(heights.get(h, 0), size)
    options = [{"choice": "best", "label": "MP4 - Best quality (video + audio)",
                "height": max(heights) if heights else None,
                "size_bytes": (max(heights.values()) + audio_size)
                if heights else None}]
    for h in sorted(heights, reverse=True):
        if h == max(heights):
            continue
        options.append({
            "choice": str(h), "label": "MP4 - %dp (video + audio)" % h,
            "height": h,
            "size_bytes": (heights[h] + audio_size) or None})
    options.append({"choice": "mp3", "label": "MP3 - Audio only",
                    "height": None,
                    "size_bytes": audio_size or None})
    return {
        "service": service,
        "title": info.get("title") or "Video",
        "duration": info.get("duration"),
        "thumbnail": info.get("thumbnail"),
        "uploader": info.get("uploader") or info.get("channel"),
        "options": options,
    }


def download_video_url(url, progress=None, format_choice=None):
    path, _info = download_video_url_info(
        url, progress=progress, format_choice=format_choice)
    return path


def download_video_url_info(url, progress=None, format_choice=None):
    """Download a YouTube / Snapchat Spotlight / TikTok / Pinterest
    URL with yt-dlp, only for own / permitted videos. Returns the
    local path, or raises ValueError with a clear message.

    Failure-proof (Haroon 2026-12-14: "error jo bi ayaa us ko solve
    kr ka download lazmi kerha"): format fallback chain, alternate
    public YouTube player clients on bot/sign-in walls, retries
    with backoff on transient errors, resume of partial files.
    Only private / login-only videos still cannot download.
    progress(fraction, stage) shows movement while downloading."""
    url = (url or "").strip()
    if not url:
        raise ValueError("Please paste a YouTube, Snapchat "
                         "Spotlight, TikTok or Pinterest link, or "
                         "upload a video file.")
    service = _download_service(url)
    if service is None:
        raise ValueError(DOWNLOAD_LINK_ERROR)
    try:
        import yt_dlp
    except Exception:
        raise ValueError("Video download is not available in this "
                         "build. Upload a video file instead.")
    choice = str(format_choice or "best").strip().lower()
    if choice not in ("best", "mp3") and not (
            choice.isdigit() and 144 <= int(choice) <= 4320):
        choice = "best"
    js_name = js_path = None
    if service == "YouTube":
        js_runtime = _find_js_runtime()
        if js_runtime is not None:
            js_name, js_path = js_runtime
    token = uuid.uuid4().hex[:12]
    out_path = STORAGE_DIR / ("downloaded_%s.%%(ext)s" % token)

    def _hook(status):
        try:
            if status.get("status") == "downloading":
                total = (status.get("total_bytes")
                         or status.get("total_bytes_estimate"))
                done = status.get("downloaded_bytes") or 0
                if total:
                    frac = min(0.95, done / float(total))
                    progress(0.02 + 0.20 * frac,
                             "Downloading video... %d%%"
                             % int(frac * 100))
                else:
                    progress(0.05, "Downloading video...")
            elif status.get("status") == "finished":
                progress(0.22, "Download complete. "
                               "Checking video...")
        except Exception:
            pass

    def _opts(selector, client):
        opts = {
            "format": selector,
            "merge_output_format": "mp4",
            "outtmpl": str(out_path),
            "noplaylist": True,
            "max_filesize": 500 * 1024 * 1024,
            "socket_timeout": 30,
            "encoding": "utf-8",
            "quiet": True,
            "no_warnings": True,
            "noprogress": True,
            "retries": 5,
            "fragment_retries": 5,
            "continuedl": True,
        }
        if js_name:
            opts["js_runtimes"] = {js_name: {"path": js_path}}
            opts["remote_components"] = ["ejs:github"]
        ea = _pot_extractor_args()
        if client:
            ea["youtube"] = {"player_client": client}
        if ea:
            opts["extractor_args"] = ea
        ffmpeg_dir = find_ffmpeg_dir()
        if ffmpeg_dir:
            opts["ffmpeg_location"] = ffmpeg_dir
        if choice == "mp3":
            opts["postprocessors"] = [{
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": "192",
            }]
        if progress is not None:
            opts["progress_hooks"] = [_hook]
        return opts

    def _found():
        for ext in (".mp3", ".mp4", ".mkv", ".webm", ".mov"):
            cand = STORAGE_DIR / ("downloaded_%s%s" % (token, ext))
            if cand.exists() and cand.stat().st_size > 0:
                return str(cand)
        return None

    if progress is not None:
        progress(0.02, "Downloading video...")
    last_exc = None
    attempts = _download_attempts(service, choice)
    for index, (selector, client) in enumerate(attempts):
        for retry in range(3):
            try:
                with yt_dlp.YoutubeDL(
                        _opts(selector, client)) as ydl:
                    ydl.download([url])
                found = _found()
                if found:
                    # TikTok last fallback may carry watermark.
                    wm = service == "TikTok" and index >= 2
                    return found, {"service": service,
                                   "watermark_possible": wm}
                raise RuntimeError("no video file was found")
            except Exception as exc:  # noqa: BLE001 - fallback chain
                last_exc = exc
                text = str(exc).lower()
                if "private" in text:
                    # No fallback can open a private video.
                    _clean_partials(token)
                    raise ValueError(
                        _plain_download_reason(service, exc))
                if _is_transient_download_error(exc) and retry < 2:
                    if progress is not None:
                        progress(0.05, "Connection dropped. "
                                       "Trying again...")
                    _download_sleep(2 * (retry + 1))
                    continue
                break
        if progress is not None and index < len(attempts) - 1:
            progress(0.05, "That way did not work. "
                           "Trying another way...")
    _clean_partials(token)
    if service == "YouTube":
        path = _youtube_public_fallbacks(
            url, token, choice, js_name, js_path, progress)
        return path, {"service": service,
                      "watermark_possible": False}
    raise ValueError(_plain_download_reason(service, last_exc))


def _clean_partials(token):
    """Remove partial download files after final failure."""
    try:
        for path in STORAGE_DIR.glob("downloaded_%s*" % token):
            path.unlink(missing_ok=True)
    except OSError:
        pass



# ---------------------------------------------------------------------------
# Bulk profile download (Haroon 2026-12-15: TikTok profile, FULL).
# Explicit Bulk mode only; single-video allowlist above unchanged.
# Public profiles only, no login/cookies.
# ---------------------------------------------------------------------------
BULK_LINK_ERROR = (
    "Bulk download works with a public TikTok profile link "
    "(tiktok.com/@name) or a YouTube channel link "
    "(youtube.com/@name). Snapchat and Pinterest profiles are "
    "not supported for bulk download.")


def bulk_profile_service(url):
    """(service, profile_name) for a bulk profile link, or None."""
    from urllib.parse import urlparse
    parsed = urlparse(str(url or "").strip())
    if parsed.scheme not in ("http", "https"):
        return None
    if parsed.username or parsed.password:
        return None
    try:
        port = parsed.port
    except ValueError:
        return None
    if port not in (None, 80, 443):
        return None
    host = (parsed.hostname or "").lower().rstrip(".")
    host = host.removeprefix("www.")
    parts = [part for part in parsed.path.split("/") if part]
    if host == "tiktok.com":
        if len(parts) == 1 and parts[0].startswith("@") \
                and len(parts[0]) > 1:
            return "TikTok", parts[0][1:]
        return None
    if host in ("youtube.com", "m.youtube.com"):
        if len(parts) == 1 and parts[0].startswith("@") \
                and len(parts[0]) > 1:
            return "YouTube", parts[0][1:]
        if len(parts) == 2 and parts[0] in ("channel", "c", "user"):
            return "YouTube", parts[1]
        if len(parts) == 2 and parts[0].startswith("@") \
                and parts[1] in ("videos", "shorts"):
            return "YouTube", parts[0][1:]
        return None
    return None


def fetch_profile_videos(url):
    """List a public profile's videos (flat, no download yet).
    Returns {service, profile, count, videos:[{id,title,url,
    thumbnail,duration}]}. Raises ValueError plain reason."""
    url = (url or "").strip()
    found = bulk_profile_service(url)
    if found is None:
        raise ValueError(BULK_LINK_ERROR)
    service, profile = found
    try:
        import yt_dlp
    except Exception:
        raise ValueError("Video download is not available in "
                         "this build. Upload a video file instead.")
    opts = {"quiet": True, "no_warnings": True,
            "socket_timeout": 30, "skip_download": True,
            "extract_flat": "in_playlist", "ignoreerrors": True}
    if service == "YouTube":
        js_runtime = _find_js_runtime()
        if js_runtime is not None:
            opts["js_runtimes"] = {js_runtime[0]:
                                   {"path": js_runtime[1]}}
            opts["remote_components"] = ["ejs:github"]
        if "/videos" not in url and "/shorts" not in url:
            url = url.rstrip("/") + "/videos"
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception as exc:  # noqa: BLE001 - plain reason
        raise ValueError(_plain_download_reason(service, exc))
    entries = (info or {}).get("entries") or []
    videos = []
    seen = set()
    for entry in entries:
        if not entry:
            continue
        vid = str(entry.get("id") or "")
        link = entry.get("url") or entry.get("webpage_url") or ""
        if service == "TikTok" and vid and "/video/" not in link:
            link = "https://www.tiktok.com/@%s/video/%s" % (
                profile, vid)
        if service == "YouTube" and vid and "watch" not in link:
            link = "https://www.youtube.com/watch?v=%s" % vid
        if not link or (vid and vid in seen):
            continue
        if _download_service(link) is None:
            continue
        seen.add(vid)
        thumbs = entry.get("thumbnails") or []
        videos.append({
            "id": vid,
            "title": entry.get("title") or "Video",
            "url": link,
            "thumbnail": entry.get("thumbnail") or (
                thumbs[-1].get("url") if thumbs else None),
            "duration": entry.get("duration"),
        })
    if not videos:
        raise ValueError(
            "%s profile: no public videos found. The profile "
            "may be private, empty, or the site is blocking "
            "the list. Check the link and try again." % service)
    return {"service": service, "profile": profile,
            "count": len(videos), "videos": videos,
            "total_duration": sum(v["duration"] or 0
                                  for v in videos) or None}


def download_youtube(url):
    """Backwards-compatible alias for download_video_url."""
    return download_video_url(url)


# ---------------------------------------------------------------------------
# Gradio handlers (session state lives in gr.State, never in globals).
# ---------------------------------------------------------------------------
def _fmt_time(seconds):
    seconds = int(float(seconds))
    return "%d:%02d" % (seconds // 60, seconds % 60)


# Estimated transcription time as a multiple of video length, on CPU.
# Measured: tiny ~0.4x, base ~0.8x, small ~1.2x realtime.
TRANSCRIBE_TIME_FACTOR = {"tiny": 0.08, "base": 0.18, "small": 0.45}


def parse_clip_duration(clip_duration, custom_duration=None):
    """Preset/Custom label -> seconds float, ya None agar Custom khaali.
    '180 seconds (3 minutes)' jaisay label se pehla number leta hai."""
    if str(clip_duration or "").strip().lower() == "custom":
        if custom_duration is None or str(custom_duration).strip() == "":
            return None
        return float(custom_duration)
    m = re.search(r"(\d+(?:\.\d+)?)", str(clip_duration or ""))
    return float(m.group(1)) if m else 30.0


def estimate_time(video_file, transcribe_model, skip_transcription,
                  clip_duration="30 seconds", custom_duration=None):
    """Completion estimate line, so the user knows when it will finish.
    Returns a plain string for the Estimate textbox."""
    if not video_file:
        return ("Upload a video first, then the estimated time will "
                "show here.")
    try:
        info = probe_video(video_file)
        duration = float(info.get("duration") or 0)
    except Exception:
        return "Could not read the video duration yet."
    if duration <= 0:
        return "Could not read the video duration yet."
    if skip_transcription:
        transcribe_sec = 2
    else:
        model_size = resolve_model_size(transcribe_model, duration)
        factor = TRANSCRIBE_TIME_FACTOR.get(model_size, 0.55)
        transcribe_sec = int(duration * factor) + 10
    try:
        clip_len = parse_clip_duration(clip_duration, custom_duration) or 30.0
    except Exception:
        clip_len = 30.0
    export_sec = int(clip_len) + 5
    total = transcribe_sec + export_sec
    return ("Estimated: transcription about %d seconds, export about "
            "%d seconds per clip, total about %d seconds (%d:%02d). "
            "First run is slower, second run on the same video uses "
            "the cache and is fast."
            % (transcribe_sec, export_sec, total,
               total // 60, total % 60))


def _completion_line(status):
    """Completion line for the Completion box, from the Find Hooks
    status text (which already carries the real time taken).
    Haroon 2026-12-09: replaced the old estimate box (processing
    count under the pasted link)."""
    text = str(status or "")
    if text.startswith("Found"):
        clips = re.search(r"Found (\d+) clips", text)
        secs = re.search(r"Completed in (\d+) seconds", text)
        if clips and secs:
            return ("Completed in %s seconds - %s clips found."
                    % (secs.group(1), clips.group(1)))
        return "Completed."
    if "No clips found" in text:
        return "Completed - no clips found."
    if text.startswith("Error:"):
        return "Not completed - see status."
    return "Not completed yet."


def _plain_find_hooks_error(exc, stage):
    """Exact plain Find Hooks failure: step + cause + next step.

    Never leaks local paths. Replaces the old generic
    the old generic message (Haroon dragged an MP4 in,
    2026-12-17, and got no usable reason)."""
    stage = stage or "processing the video"
    detail = (type(exc).__name__ + " " + str(exc)).lower()
    if isinstance(exc, MemoryError) or "out of memory" in detail \
            or "cannot allocate" in detail:
        return ("Find Hooks stopped at %s: not enough RAM. Close "
                "other apps, choose Fast - tiny or Skip "
                "transcription, then try again." % stage)
    if getattr(exc, "errno", None) == errno.ENOSPC or \
            "no space" in detail or "disk full" in detail:
        return ("Find Hooks stopped at %s: disk is full. Free "
                "space on this drive (a large video needs room "
                "for its copy, audio and clips), then try again."
                % stage)
    if isinstance(exc, PermissionError) or \
            getattr(exc, "errno", None) in (errno.EACCES, errno.EPERM):
        return ("Find Hooks stopped at %s: Windows would not let "
                "Shorts Maker write its working files. Close the "
                "video in other apps, check the install folder is "
                "writable, then try again." % stage)
    if isinstance(exc, FileNotFoundError):
        return ("Find Hooks stopped at %s: the video file was "
                "not found. It may have been moved or deleted "
                "during upload. Drag it in again." % stage)
    if isinstance(exc, subprocess.TimeoutExpired) or "timed out" in detail:
        return ("Find Hooks stopped at %s: this step timed out. "
                "The file may be corrupt or very large. Try a "
                "shorter part (Crop page split) or Skip "
                "transcription." % stage)
    if isinstance(exc, ValueError):
        msg = str(exc).strip()
        # Plain handler messages pass through; anything carrying a
        # local path is replaced by the step message below.
        if msg and "\\\\" not in msg and ":/" not in msg and \
                "/home/" not in msg and "/users/" not in msg.lower():
            return msg if msg.startswith("Error:") else "Error: " + msg
    return ("Find Hooks stopped at %s (%s). Try Skip "
            "transcription once; if it stops at the same step, "
            "send a screenshot of this exact message."
            % (stage, type(exc).__name__))


def _needs_conversion(info):
    """(needed, reason) for browser/export-safe H.264/AAC CFR.

    HEVC/AV1/VP9 MP4s drag in fine but preview/export break in
    many browsers; VFR phone videos drift caption timing."""
    codec = str(info.get("video_codec") or "").lower()
    audio = str(info.get("audio_codec") or "").lower()
    pix = str(info.get("pix_fmt") or "").lower()
    avg = float(info.get("avg_frame_rate") or 0)
    rfr = float(info.get("r_frame_rate") or 0)
    vfr = bool(info.get("is_vfr")) or bool(
        avg and rfr and abs(avg - rfr) / max(avg, rfr) > 0.02)
    if codec and codec != "h264":
        return True, codec.upper()
    if "10" in pix or "12" in pix:
        return True, "10-bit colour"
    if vfr:
        return True, "variable frame rate"
    if audio and audio not in ("aac", "mp3"):
        return True, audio.upper() + " audio"
    return False, ""


def _ensure_compatible_video(video_path, info, progress=None):
    """Auto-convert HEVC/AV1/VFR/etc to H.264/AAC CFR MP4 once.

    Cached by source size+mtime; original never modified."""
    needed, reason = _needs_conversion(info)
    if not needed:
        return str(video_path), ""
    if _ffmpeg() is None:
        raise ValueError(
            "This video uses %s, which needs conversion, but "
            "FFmpeg is not installed or not on PATH. Install "
            "FFmpeg, restart Shorts Maker, then try again." % reason)
    src = Path(str(video_path))
    try:
        st = src.stat()
        fingerprint = hashlib.sha256(
            ("%s|%d|%d" % (src.resolve(), st.st_size,
                           st.st_mtime_ns)).encode()).hexdigest()[:12]
    except OSError:
        fingerprint = uuid.uuid4().hex[:12]
    dest = VIDEOS_DIR / ("%s_converted_%s.mp4"
                         % (_safe_stem(src.name), fingerprint))
    if dest.is_file() and dest.stat().st_size > 0:
        return str(dest), ("Converted %s video to H.264 (saved "
                           "copy reused). " % reason)
    _progress(progress, 0.07,
              "Video %s hai, H.264 mein convert ho rahi hai "
              "(sirf pehli baar)..." % reason)
    fps = float(info.get("avg_frame_rate") or info.get("fps") or 30)
    fps = max(1.0, min(30.0, fps or 30.0))
    tmp = dest.with_name(dest.name + ".tmp-%s.mp4" % uuid.uuid4().hex[:8])
    cmd = [_ffmpeg(), "-y", "-v", "error", "-i", str(src),
           "-map", "0:v:0", "-map", "0:a:0?",
           "-vf", "fps=%.3f,format=yuv420p" % fps,
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
           "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart",
           str(tmp)]
    rc, _out, _err = _run(cmd, timeout=6 * 3600)
    if rc != 0 or not tmp.is_file() or tmp.stat().st_size == 0:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise ValueError(
            "Could not convert this %s video to H.264. The file "
            "may be corrupt. Try exporting it as MP4 (H.264) from "
            "the phone/app that made it, then drag it in again."
            % reason)
    os.replace(tmp, dest)
    return str(dest), ("Converted %s video to H.264 MP4 so "
                       "preview and export work. " % reason)



def handle_find_hooks(video_file, youtube_url, language, captions_on,
                      clip_duration="30 seconds", custom_duration=None,
                      platform="YouTube Shorts",
                      transcribe_model=AUTO_MODEL_LABEL,
                      skip_transcription=False,
                      progress=_DEFAULT_PROGRESS, use_in_place=False):
    """Step 1: get the video, probe it, transcribe once and cache, score.
    Clip duration: 15-180 seconds presets, or Custom (5-300 seconds).
    180 seconds = 3 minutes.
    Platform is selected FIRST, before upload, and the clip is cut
    for that platform. Transcription is the slow step on CPU: tiny
    is ~4x faster than small, small is best for Urdu. Skip
    transcription = audio-only hook scoring, seconds not minutes."""
    # Concrete size is resolved after probing the duration, so
    # Auto can pick small for short and base for long videos.
    model_size = resolve_model_size(transcribe_model)
    stage = "checking the clip duration"
    convert_note = ""
    started = time.time()
    state = {"video": None, "words": [], "candidates": [], "transcript": ""}
    try:
        try:
            clip_len = parse_clip_duration(clip_duration, custom_duration)
        except (TypeError, ValueError):
            clip_len = -1
        if clip_len is None:
            return (state, "Error: Custom duration chosen, "
                    "please enter seconds (5 to 300, "
                    "180 = 3 minutes).",
                    [], "", None, "Enter custom duration first.")
        if clip_len < 5 or clip_len > MAX_CLIP_SECONDS:
            return (state, "Error: Custom duration must be "
                    "5 to 300 seconds (180 = 3 minutes).",
                    [], "", None,
                    "Custom duration must be 5 to 300 seconds.")
        rule = PLATFORM_RULES.get(platform)
        if rule is not None and clip_len > rule["max_seconds"]:
            return (state, "Error: %s allows up to %d seconds. "
                    "Choose %d seconds or less."
                    % (platform, rule["max_seconds"],
                       rule["max_seconds"]),
                    [], "", None,
                    "%s allows up to %d seconds."
                    % (platform, rule["max_seconds"]))
        if video_file is not None:
            stage = "reading the uploaded video"
            video_path = video_file
            src_file = Path(str(video_path))
            if not src_file.is_file():
                return (state, "Error: the uploaded video was not "
                        "found. It may have been moved during "
                        "upload. Drag it in again.",
                        [], "", None, "Upload not found.")
            if src_file.stat().st_size == 0:
                return (state, "Error: the uploaded video is "
                        "empty (0 bytes). The copy did not finish. "
                        "Drag the full file in again.",
                        [], "", None, "Empty upload.")
        elif youtube_url and youtube_url.strip():
            stage = "downloading the video from the link"
            _progress(progress, 0.02, "Downloading video...")
            video_path = download_video_url(
                youtube_url,
                progress=lambda frac, stage: _progress(
                    progress, frac, stage))
        else:
            return (state, "Please upload a video file or paste a "
                    "YouTube, Snapchat Spotlight, TikTok or "
                    "Pinterest link.",
                    [], "", None, "No video yet.")
        # Auto-save: copy the uploaded video into storage/videos/,
        # so it survives a restart (Gradio temp uploads do not).
        # YouTube downloads are already in storage/, keep them there.
        stage = "saving the uploaded video"
        if use_in_place:
            # Bari file, disk kam (Haroon 2026-12-18): file wahin
            # rehti hai jahan hai, copy nahi banti. Sirf choti
            # audio/cache files storage mein banti hain.
            video_path = str(Path(str(video_path)).resolve())
        try:
            src = Path(str(video_path))
            saved_copy = VIDEOS_DIR / src.name
            if (not use_in_place and src.exists() and
                    src.resolve() != saved_copy.resolve()):
                same_size = (saved_copy.exists() and
                             saved_copy.stat().st_size ==
                             src.stat().st_size)
                if not same_size:
                    # Large dragged MP4 (Haroon 2026-12-17): the
                    # server already saved the upload once, so
                    # MOVE it into storage/videos instead of a
                    # second full copy. Copying doubled disk use
                    # and a full disk then failed later with no
                    # clear reason.
                    in_uploads = False
                    try:
                        in_uploads = (CACHE_DIR.resolve() in
                                      src.resolve().parents)
                    except OSError:
                        pass
                    if in_uploads:
                        try:
                            os.replace(src, saved_copy)
                        except OSError:
                            shutil.move(str(src), str(saved_copy))
                    else:
                        free = shutil.disk_usage(
                            str(VIDEOS_DIR)).free
                        need = src.stat().st_size + 200 * 1024 * 1024
                        if free < need:
                            return (state,
                                    "Error: not enough disk space "
                                    "to save this video (needs "
                                    "about %.1f GB free, %.1f GB "
                                    "available). Free space, then "
                                    "drag it in again."
                                    % (need / 1e9, free / 1e9),
                                    [], "", None, "Disk full.")
                        tmp_copy = saved_copy.with_name(
                            saved_copy.name + ".tmp-%s"
                            % uuid.uuid4().hex[:8])
                        shutil.copy(str(src), str(tmp_copy))
                        os.replace(tmp_copy, saved_copy)
                video_path = str(saved_copy)
        except Exception as exc:
            raise RuntimeError(_plain_find_hooks_error(exc, stage))
        stage = "checking the video file"
        _progress(progress, 0.05, "Video check ho rahi hai...")
        # Auto-save restore: same video already processed? Load the
        # saved clips instead of transcribing again (seconds, not minutes).
        saved = load_project(video_path)
        # Auto-restore only when the Find Hooks settings match the
        # saved project. Changing clip duration, platform, language
        # or model must re-score, not silently restore old clips.
        # Old projects without the stored fields do not match.
        if saved is not None and not (
                saved.get("platform") == platform
                and saved.get("clip_duration") == clip_duration
                and saved.get("language") == language
                and saved.get("transcribe_model") == transcribe_model
                and str(saved.get("custom_duration") or "")
                == str(custom_duration or "")
                and bool(saved.get("skip_transcription"))
                == bool(skip_transcription)):
            saved = None
        if saved is not None:
            _progress(progress, 1.0, "Complete - saved project restored.")
            words = saved.get("words", [])
            candidates = saved.get("candidates", [])
            transcript_text = saved.get("transcript", "")
            state.update({"video": str(video_path), "words": words,
                          "candidates": candidates,
                          "transcript": transcript_text,
                          "settings": {
                              "platform": platform,
                              "clip_duration": clip_duration,
                              "language": language,
                              "transcribe_model": transcribe_model,
                              "custom_duration": custom_duration,
                              "skip_transcription": skip_transcription}})
            # Saved before the reason fix? Recompute the reasons
            # from the stored audio + words (no re-transcription).
            # A filled-in audio value is saved back, so the next
            # load of this project is instant.
            if _refresh_reasons(state):
                save_project(state, platform, clip_duration)
            rows = [[i + 1, _fmt_time(c["start"]), _fmt_time(c["end"]),
                     c["score"], c["reason"]]
                    for i, c in enumerate(candidates)]
            status = ("Project restored from auto-save (%s). Found %d "
                      "clips. No re-transcription needed."
                      % (saved.get("saved_at", ""), len(candidates)))
            return (state, status, rows, transcript_text, video_path,
                    "Select clips below, then export.")
        info = probe_video(video_path)
        if info["duration"] <= 0:
            return (state, "Error: could not read the video "
                    "duration. The file may be corrupt or "
                    "incomplete. Re-copy the full file and try "
                    "again.", [], "", None,
                    "Could not read this video.")
        if info["duration"] < 1:
            return (state, "Error: this video is under 1 second "
                    "long, too short for a clip. Upload a longer "
                    "video.", [], "", None, "Video too short.")
        if not info["has_audio"]:
            return (state, "Error: this video has no audio track, "
                    "so hooks and captions cannot be made from "
                    "voice. Upload the version with sound, or add "
                    "audio in the Editor first.",
                    [], "", None, "No audio in this video.")
        stage = "converting the video codec"
        video_path, convert_note = _ensure_compatible_video(
            video_path, info, progress=progress)
        if convert_note:
            info = probe_video(video_path)
        model_size = resolve_model_size(transcribe_model,
                                        info["duration"])
        stage = "extracting the audio"
        _progress(progress, 0.10, "Audio extract ho raha hai...")
        # Unique WAV per run: the old fixed <stem>.wav meant two
        # Find Hooks runs on same-named videos overwrote each
        # other's audio mid-run.
        wav_path = CACHE_DIR / ("%s_%s.wav"
                                % (_safe_stem(Path(video_path).name),
                                   uuid.uuid4().hex[:8]))
        extract_wav(video_path, wav_path)
        stage = "measuring the audio loudness"
        rms = rms_per_second(wav_path)
        if skip_transcription:
            words, note = [], ("Transcription skipped (audio only). "
                               "Hook scoring used audio energy only, "
                               "no text. SRT will be empty.")
            _progress(progress, 0.60, "Audio analysis ho raha hai...")
        else:
            # Transcription is the long step: show the estimate in
            # the bar text, so the user knows it is working and how
            # long it may take. The bar stays at 25% during it,
            # Whisper does not report per-second progress.
            est = estimate_time(video_path, transcribe_model, False,
                                clip_duration, custom_duration)
            if _transcript_cache_file(
                    video_path, language, model_size).exists():
                # Cache reuse must be visible, not silent: the user
                # should see why this run is fast (Haroon
                # 2026-12-15 speed round).
                _progress(progress, 0.65,
                          "Saved transcript mil gaya (cache) - "
                          "dobara transcription nahi hogi, "
                          "seedha hooks score honge.")
            else:
                _progress(progress, 0.25,
                          "Transcription chal rahi hai (%s model)... %s"
                          % (model_size, est))
            # Live transcription progress (Haroon 2026-12-13): the
            # bar used to sit at 25% for the whole transcription,
            # so a long video looked stuck. Map segment progress
            # onto 25% -> 70% with the position in the video.
            _transcribe_started = [time.time()]

            def _transcribe_progress(frac):
                # Rough remaining time from the measured rate so
                # far, not a guess: elapsed / done * left.
                stage = ("Transcription chal rahi hai (%s model)... "
                         "%d%%" % (model_size, int(frac * 100)))
                if frac >= 0.03:
                    elapsed = time.time() - _transcribe_started[0]
                    eta = elapsed / frac * (1.0 - frac)
                    if eta >= 20:
                        stage += (" - takreeban %d min baaki"
                                  % max(1, round(eta / 60)))
                    elif eta >= 3:
                        stage += (" - takreeban %d sec baaki"
                                  % int(eta))
                _progress(progress, 0.25 + 0.45 * frac, stage)
            stage = "transcribing the voice (captions)"
            words, note = transcribe_cached(
                video_path, language, model_size,
                progress=_transcribe_progress, wav_path=wav_path)
            _progress(progress, 0.70, "Transcription complete. "
                                       "Hooks score ho rahe hain...")
        if not skip_transcription and not words:
            loud = max(rms) if rms else 0
            if loud <= 0:
                note = (note + " No speech or sound was found in "
                        "the audio track (it is silent), so clips "
                        "were picked by position only and captions "
                        "will be empty. Check the video volume. ")
            elif "could not download" not in note and \
                    "not enough RAM" not in note:
                note = (note + " No speech was recognised (music, "
                        "noise, or very quiet voice), so clips "
                        "were picked from audio loudness only and "
                        "captions will be empty. Check the "
                        "language choice and volume. ")
        stage = "scoring the hook clips"
        candidates = score_clips(info["duration"], rms, words,
                                 clip_len=clip_len)
        stage = "saving the project"
        _progress(progress, 0.90, "Project auto-save ho raha hai...")
        if not candidates:
            return (state,
                    "No clips found: the video is %.0f seconds "
                    "and the chosen clip is %.0f seconds. Choose "
                    "a shorter clip duration and try again."
                    % (info["duration"], clip_len),
                    [], "", None, "No clips found.")
        transcript_text = " ".join(w["text"] for w in words) if words else ""
        state.update({"video": str(video_path), "words": words,
                      "candidates": candidates,
                      "transcript": transcript_text,
                      "settings": {
                          "platform": platform,
                          "clip_duration": clip_duration,
                          "language": language,
                          "transcribe_model": transcribe_model,
                          "custom_duration": custom_duration,
                          "skip_transcription": skip_transcription}})
        save_project(state, platform, clip_duration)
        rows = [[i + 1, _fmt_time(c["start"]), _fmt_time(c["end"]),
                 c["score"], c["reason"]] for i, c in enumerate(candidates)]
        labels = ["Clip %d - %s to %s - Score %s" % (i + 1, _fmt_time(c["start"]),
                                                      _fmt_time(c["end"]),
                                                      c["score"])
                  for i, c in enumerate(candidates)]
        status = ("Found %d clips of %s seconds for %s from a %s video "
                  "(%dx%d). Completed in %d seconds. Project auto-saved. "
                  "%s %s"
                  % (len(candidates), int(round(candidates[0]["end"]-candidates[0]["start"])) if candidates else int(clip_len), platform,
                     _fmt_time(info["duration"]),
                     info["width"], info["height"],
                     int(time.time() - started), convert_note + note,
                     ("Captions are ON, so captions will be burned in."
                      if words else
                      "Captions cannot be burned in: no transcript "
                      "words. SRT will be empty.")
                     if captions_on else
                     "Captions are OFF (default), so captions will "
                     "NOT be burned in."))
        _progress(progress, 1.0, "Complete - %d clips found."
                  % len(candidates))
        return (state, status, rows, transcript_text, video_path,
                "Select clips below, then export.")
    except Exception as exc:  # noqa: BLE001 - UI must never crash
        msg = _plain_find_hooks_error(exc, stage)
        return (state, msg, [], "", None, "Error. See status.")


def handle_save_transcript(state, edited_text):
    """Save the edited transcript text. The edited words are
    remapped onto the word timestamps (see remap_edited_words),
    so SRT, titles and burned captions all use the edited text.
    Also auto-saves the project, so the edit survives closing
    the software."""
    if not state or not state.get("video"):
        return state, "No transcript to save yet. Run Find Hooks first."
    if not state.get("words"):
        # Skip-transcription (or no speech found): there are no
        # timestamps to put edited words on, so say so plainly
        # instead of claiming the SRT will use the edit.
        return state, ("No transcript words to edit. Transcription "
                       "was skipped or no speech was found, so "
                       "captions and SRT stay empty. Run Find "
                       "Hooks without Skip transcription first.")
    state = dict(state)
    edited = str(edited_text or "")
    state["transcript"] = edited
    state["words"] = remap_edited_words(state.get("words"), edited)
    settings = state.get("settings") or {}
    save_project(state,
                 settings.get("platform", "YouTube Shorts"),
                 settings.get("clip_duration", "30 seconds"))
    if not edited.strip():
        return state, ("Transcript cleared and project auto-saved. "
                       "Captions and SRT will be empty.")
    return state, ("Transcript saved and project auto-saved. The "
                   "edited text will be used for captions, SRT "
                   "and titles.")


def handle_load_project(project_name):
    """Load a saved project by name. Returns (state, status, rows,
    transcript, preview video, preview note)."""
    empty = ({"video": None, "words": [], "candidates": [], "transcript": ""},
             "Select a saved project first.", [], "", None, "No project loaded.")
    if not project_name:
        return empty
    try:
        data = json.loads((PROJECTS_DIR / (str(project_name) + ".json"))
                          .read_text(encoding="utf-8"))
    except Exception:
        return empty[0], "Could not load that project.", [], "", None, "Load failed."
    state = {"video": data.get("video"), "words": data.get("words", []),
             "candidates": data.get("candidates", []),
             "transcript": data.get("transcript", ""),
             "settings": {
                 "platform": data.get("platform", "YouTube Shorts"),
                 "clip_duration": data.get("clip_duration",
                                           "30 seconds"),
                 "language": data.get("language"),
                 "transcribe_model": data.get("transcribe_model"),
                 "custom_duration": data.get("custom_duration"),
                 "skip_transcription":
                     data.get("skip_transcription")}}
    # Saved before the reason fix? Recompute the reasons from the
    # stored audio + words (no re-transcription). A filled-in audio
    # value is saved back, so the next load is instant.
    if _refresh_reasons(state):
        save_project(state, data.get("platform", "YouTube Shorts"),
                     data.get("clip_duration", "30 seconds"))
    rows = [[i + 1, _fmt_time(c["start"]), _fmt_time(c["end"]),
             c["score"], c["reason"]]
            for i, c in enumerate(state["candidates"])]
    status = ("Loaded saved project %s (%s). %d clips ready."
              % (project_name, data.get("saved_at", ""),
                 len(state["candidates"])))
    # Preview stays hidden (None) until the user previews a clip:
    # showing the full video there was confusing.
    return (state, status, rows, state["transcript"], None,
            "Select clips below, then export.")


def handle_delete_project(project_name):
    """Delete a saved project (Haroon 2026-12-09: delete option bhi).
    Deletes the project JSON and the saved video copy in
    storage/videos/ (the user's original file is untouched).
    Exported clips in storage/outputs/ are NOT deleted.
    Returns (dropdown update, note)."""
    if not project_name:
        return gr_update_project_dropdown(), "Select a saved project to delete first."
    try:
        project_file = PROJECTS_DIR / (str(project_name) + ".json")
        video_name = None
        if project_file.exists():
            try:
                data = json.loads(project_file.read_text(encoding="utf-8"))
                video_name = Path(str(data.get("video", ""))).name
            except Exception:
                video_name = None
            project_file.unlink()
        if video_name:
            # Sirf storage/videos wali copy delete hoti hai.
            # Use-in-place wali asal file (bahar) kabhi delete nahi.
            video_copy = VIDEOS_DIR / video_name
            if video_copy.exists():
                video_copy.unlink()
        return (gr_update_project_dropdown(),
                "Deleted saved project %s. Exported clips were kept."
                % project_name)
    except Exception:  # noqa: BLE001
        return gr_update_project_dropdown(), "Could not delete. Try again."


def gr_update_project_dropdown():
    """Dropdown update for the saved projects list."""
    try:
        import gradio as gr
        projects = list_saved_projects()
        if projects:
            return gr.update(choices=projects, value=projects[0])
        return gr.update(choices=["(no saved projects)"],
                         value="(no saved projects)")
    except Exception:
        return None


def _apply_voice_and_jump(path, clip, words, voice_preset, jump_cuts):
    """Voice pitch + jump cuts ek file par lagao (preview/export dono).

    Order: pehle jump cuts (sirf video framing, duration waisi),
    phir voice pitch (sirf original voice). Yeh music mix se PEHLE
    chalta hai, is liye background music par pitch nahi lagti.
    Default Original/Off par kuch nahi hota, purana behaviour
    bilkul waisa rehta hai. Ghalat value par plain ValueError.
    """
    voice_preset = voice_preset or "original"
    jump_cuts = jump_cuts or "off"
    if core_effects is None:
        if str(voice_preset).strip().lower() not in ("", "original") \
                or str(jump_cuts).strip().lower() not in ("", "off"):
            raise ValueError("Voice / jump cuts are not available "
                             "(effects module missing).")
        return
    # Pehle validate, phir kaam: ghalat value aadhe export ke baad
    # nahi phat-ni chahiye.
    core_effects.voice_semitones(voice_preset)
    core_effects.jump_cut_interval(jump_cuts)
    boundaries = core_effects.word_boundaries(
        words, clip["start"], clip["end"])
    core_effects.apply_jump_cuts(
        str(path), jump_cuts, boundaries=boundaries,
        ffmpeg=_ffmpeg() or "ffmpeg")
    core_effects.apply_voice_pitch(
        str(path), voice_preset, ffmpeg=_ffmpeg() or "ffmpeg")


def _validate_caption_and_card(captions_on, caption_colour,
                               caption_font, end_card,
                               end_card_text, end_card_preset,
                               end_card_duration):
    """Caption colour/font aur end card values pehle check karo.

    Ghalat value par plain ValueError, taake aadhe export ke baad
    generic error na aaye. Tick off ho to us feature ki values
    check nahi hotin (purana behaviour bilkul waisa).
    """
    if captions_on and core_captions is not None:
        core_captions.parse_colour(caption_colour or None)
        core_captions.validate_font(caption_font or None)
    if end_card:
        if core_endcard is None:
            raise ValueError("End card is not available "
                             "(end card module missing).")
        core_endcard.validate_preset(end_card_preset)
        core_endcard.validate_duration(end_card_duration)
        text = core_endcard.validate_text(end_card_text)
        if not text and not core_endcard.current_logo():
            raise ValueError(
                "End card needs a logo or some text. Add one, or "
                "untick End card.")


def _burn_preview_captions(path, clip, words, caption_style,
                           caption_colour, caption_font):
    """Preview clip par captions burn karo, export jaisay hi.

    Words clip-relative hote hain. Words na hon to kuch nahi
    hota. Urdu script ho to Nastaliq font khud lag jata hai
    (core/captions.py), preview aur export dono mein ek jaisa.
    """
    if core_captions is None or not words:
        return
    clip_words = [{"start": max(0.0, float(w["start"]) - float(clip["start"])),
                   "end": float(w["end"]) - float(clip["start"]),
                   "text": str(w["text"])}
                  for w in words
                  if float(w["end"]) > float(clip["start"])
                  and float(w["start"]) < float(clip["end"])]
    if not clip_words:
        return
    preset = CAPTION_STYLE_MAP.get(
        str(caption_style or "").strip().lower(), "yellow_highlight")
    if preset == "pill":
        tmp_path = str(Path(str(path)).with_name(
            Path(str(path)).stem + "_pill_%s.mp4" % uuid.uuid4().hex[:8]))
        try:
            core_captions.burn_pill_captions_image(
                str(path), clip_words, tmp_path)
            os.replace(tmp_path, str(path))
        finally:
            Path(tmp_path).unlink(missing_ok=True)
        return
    ass_text = core_captions.generate_ass(
        clip_words, preset=preset, colour=caption_colour or None,
        font=caption_font or None)
    ass_path = str(Path(str(path)).with_suffix(".ass"))
    tmp_path = str(Path(str(path)).with_name(
        Path(str(path)).stem + "_cap_%s.mp4" % uuid.uuid4().hex[:8]))
    try:
        Path(ass_path).write_text(ass_text, encoding="utf-8")
        core_captions.burn_captions(str(path), ass_path, tmp_path)
        os.replace(tmp_path, str(path))
    finally:
        Path(ass_path).unlink(missing_ok=True)
        Path(tmp_path).unlink(missing_ok=True)


def _apply_end_card(path, end_card_text, end_card_preset,
                    end_card_duration):
    """Saved logo (ho to) + text wala end card clip ke baad jodo."""
    core_endcard.append_end_card(
        str(path), text=end_card_text, preset=end_card_preset,
        duration=end_card_duration,
        logo_path=core_endcard.current_logo())



def handle_preview_clip(state, selected, start_adj=None, end_adj=None,
                        voice_preset="original", jump_cuts="off",
                        captions_on=False,
                        caption_style="yellow highlight",
                        caption_colour="", caption_font="",
                        music_path=None, music_volume=0.15,
                        end_card=False, end_card_text="",
                        end_card_preset="pop", end_card_duration=2.0):
    """Preview the selected clip range in the preview player.
    Bug fix (Haroon 2026-12-09): this used to return the FULL source
    video path, so Gradio showed the same video from the start and
    the preview looked like nothing happened. Now it cuts the actual
    clip (start to end) with FFmpeg and returns that file, so the
    player shows only the clip."""
    if not state or not state.get("video") or not selected:
        return None, "Select a clip first."
    # Voice / jump cuts ki value pehle check karo, taake ghalat
    # value par saaf message mile, generic preview error nahi.
    if core_effects is not None:
        try:
            core_effects.voice_semitones(voice_preset or "original")
            core_effects.jump_cut_interval(jump_cuts or "off")
        except ValueError as exc:
            return None, str(exc)
    try:
        _validate_caption_and_card(
            captions_on, caption_colour, caption_font, end_card,
            end_card_text, end_card_preset, end_card_duration)
    except ValueError as exc:
        return None, str(exc)
    try:
        idx = int(selected[0].split()[1]) - 1
        clip = dict(state["candidates"][idx])
        start_val = parse_adjust_time(start_adj, "Adjust start")
        if start_val is not None:
            clip["start"] = max(0.0, start_val)
        end_val = parse_adjust_time(end_adj, "Adjust end")
        if end_val is not None:
            clip["end"] = min(end_val, clip["end"] + 90)
        if clip["end"] - clip["start"] < 1:
            return None, "Clip is too short to preview."
        if _ffmpeg() is None:
            return None, "FFmpeg is not installed, preview is not available."
        # Unique preview file per call: the old fixed
        # preview_clip.mp4 meant two previews (main + batch page,
        # or two tabs) overwrote each other mid-stream.
        preview_path = CACHE_DIR / ("preview_%s.mp4" % uuid.uuid4().hex[:8])
        duration = float(clip["end"]) - float(clip["start"])
        rc, _, err = _run([_ffmpeg(), "-y", "-v", "error",
                           "-ss", str(float(clip["start"])),
                           "-t", str(duration),
                           "-i", str(state["video"]),
                           "-c:v", "libx264", "-pix_fmt", "yuv420p",
                           "-preset", "veryfast", "-crf", "24",
                           "-c:a", "aac", str(preview_path)])
        if rc != 0 or not preview_path.exists():
            return None, "Preview failed. Try again."
        # Preview mein wahi sab dikhai/sunai de jo export mein
        # hoga, usi order mein: captions burn, jump cuts, voice
        # pitch, end card, phir music (card par fade out hoti hai).
        # Tick off wali cheez preview mein bhi nahi aati aur us ka
        # processing time bhi nahi lagta.
        if captions_on:
            _burn_preview_captions(
                preview_path, clip, state.get("words", []),
                caption_style, caption_colour, caption_font)
        _apply_voice_and_jump(preview_path, clip, state.get("words", []),
                              voice_preset, jump_cuts)
        if end_card:
            _apply_end_card(preview_path, end_card_text,
                            end_card_preset, end_card_duration)
        if music_path and core_music is not None:
            mixed_path = preview_path.with_name(
                preview_path.stem + "_music_%s.mp4"
                % uuid.uuid4().hex[:8])
            core_music.mix_music(str(preview_path), music_path,
                                 str(mixed_path),
                                 music_volume=music_volume)
            os.replace(str(mixed_path), str(preview_path))
        # Show the player now (it is hidden until a preview exists).
        try:
            import gradio as gr
            shown = gr.update(value=str(preview_path), visible=True)
        except Exception:  # noqa: BLE001
            shown = str(preview_path)
        return shown, ("Clip %d: %s to %s. Previewing only "
                       "this clip in the player above."
                       % (idx + 1, _fmt_time(clip["start"]),
                          _fmt_time(clip["end"])))
    except ValueError as exc:
        return None, str(exc)
    except Exception:
        return None, "Could not read the selected clip."


def export_thumbnail(video_path, clip, out_path,
                     video_size="9:16 Reel - 1080x1920", position=0.5):
    """Save one JPG cover frame from a clip, same size as the export.
    Facebook Reels cover: use this as the cover image at upload time.
    position is the fraction through the clip (0 = first frame,
    0.5 = middle, 1 = last frame) so the user can regenerate the
    cover from a different moment when the middle frame looks odd
    (blink, blur, mid-word)."""
    if _ffmpeg() is None:
        raise ValueError("FFmpeg is not installed or not on PATH.")
    target_w, target_h = VIDEO_SIZES.get(video_size, (1080, 1920))
    try:
        position = float(position)
    except (TypeError, ValueError):
        position = 0.5
    position = max(0.0, min(1.0, position))
    start = float(clip["start"])
    end = float(clip["end"])
    frame_time = start + position * (end - start)
    # Position 1.0 is exactly the clip end, where there may be no
    # frame left to grab: stay 0.1s inside the clip.
    if end - start > 0.1:
        frame_time = min(frame_time, end - 0.1)
    frame_time = max(start, frame_time)
    rc, _, err = _run([_ffmpeg(), "-y", "-v", "error", "-ss",
                       str(frame_time),
                       "-i", str(video_path), "-vframes", "1",
                       "-vf", ("scale=%d:%d:force_original_aspect_ratio"
                               "=increase,crop=%d:%d"
                               % (target_w, target_h, target_w, target_h)),
                       str(out_path)])
    if rc != 0 or not os.path.isfile(out_path):
        raise ValueError("Cover thumbnail failed. Try again.")
    return str(out_path)


def handle_export(state, selected, start_adj, end_adj, captions_on,
                  caption_style, platform, photo_file, photo_side,
                  meme_tick, meme_choice, cover_tick=False,
                  video_size="9:16 Reel - 1080x1920",
                  music_tick=False, music_path=None,
                  cover_position=0.5,
                  voice_preset="original", jump_cuts="off",
                  caption_colour="", caption_font="",
                  music_volume=0.15,
                  end_card=False, end_card_text="",
                  end_card_preset="pop", end_card_duration=2.0,
                  progress=_DEFAULT_PROGRESS, exports_out=None):
    """Step 2: cut the selected clips, convert to the chosen size,
    export MP4 + SRT. Returns (video, srt, status, titles, cover)
    for the FIRST clip (Gradio shows one). When exports_out is a
    list, one {"clip_index", "video", "srt", "cover"} dict per
    exported clip is appended, so multi-clip export can offer
    every file, not just the first video + last SRT. Adjust
    start/end is absolute, so it applies only to a single clip;
    with several clips it is ignored and the status says so.
    Background music (optional, default OFF): when music_tick is
    True, the user's own music file is mixed UNDER the original
    voice at low volume (0.15). The original voice is never replaced
    and no voiceover is ever added."""
    if not state or not state.get("video"):
        return None, None, "No video yet. Run Find Hooks first.", "", None
    if not selected:
        return None, None, "Select at least one clip to export.", "", None
    # Voice / jump cuts: validate before any export work starts.
    if core_effects is not None:
        try:
            core_effects.voice_semitones(voice_preset or "original")
            core_effects.jump_cut_interval(jump_cuts or "off")
        except ValueError as exc:
            return None, None, "Error: " + str(exc), "", None
    try:
        _validate_caption_and_card(
            captions_on, caption_colour, caption_font, end_card,
            end_card_text, end_card_preset, end_card_duration)
    except ValueError as exc:
        return None, None, "Error: " + str(exc), "", None
    # Background music: validate before any export work starts.
    # Built-in library track seedha assets se chalta hai, storage
    # mein copy nahi hota (warna user ki apni list mein ghus
    # jayega). User ki apni file pehle jaisay save hoti hai.
    stored_music = None
    if music_tick:
        if core_music is None:
            return (None, None,
                    "Error: Background music is not available "
                    "(music module missing).", "", None)
        try:
            if music_path and core_music.is_builtin_path(music_path):
                error = core_music.validate_music(music_path)
                if error is not None:
                    raise ValueError(error)
                stored_music = str(music_path)
            else:
                stored_music = core_music.save_music(music_path)
        except ValueError as exc:
            return None, None, "Error: " + str(exc), "", None
    try:
        started = time.time()
        try:
            free_gb = shutil.disk_usage(str(OUTPUT_DIR)).free / 1e9
            if free_gb < 0.3:
                return None, None, ("Error: Export stopped: disk "
                    "mein sirf %.1f GB jagah bachi hai. Pehle jagah "
                    "khaali karo (Disk safai), phir export karo."
                    % free_gb), "", None
        except Exception:
            pass
        video_path = state["video"]
        words = state.get("words", [])
        stem = Path(video_path).stem
        exported = []
        export_stage = "starting export"
        srt_path = None
        cover_path = None
        any_srt = False
        captions_burned_any = False
        titles_text = ""
        meme_applied_any = False
        meme_failed = ""
        for n, label in enumerate(selected):
            try:
                idx = int(label.split()[1]) - 1
            except Exception:
                continue
            _progress(progress, 0.1 + 0.8 * n / max(len(selected), 1),
                      "Exporting clip %d of %d..."
                      % (n + 1, len(selected)))
            clip = dict(state["candidates"][idx])
            # Adjust is an absolute time, so single clip only.
            # Seconds or mm:ss; nan/inf and typos get a plain error.
            if len(selected) == 1:
                try:
                    start_val = parse_adjust_time(
                        start_adj, "Adjust start")
                    end_val = parse_adjust_time(end_adj, "Adjust end")
                except ValueError as exc:
                    return None, None, "Error: " + str(exc), "", None
                if start_val is not None:
                    clip["start"] = max(0.0, start_val)
                if end_val is not None:
                    clip["end"] = min(end_val, clip["end"] + 90)
            # Editor clips can be short (Haroon 2026-12-15):
            # 1s minimum, same as preview, not the old 5s.
            if clip["end"] - clip["start"] < 1:
                continue
            size_w, size_h = VIDEO_SIZES.get(video_size, (1080, 1920))
            out_name = "%s_clip%d_%dx%d.mp4" % (stem, idx + 1, size_w, size_h)
            out_path = OUTPUT_DIR / out_name
            photo = photo_file if photo_file else None
            export_stage = "cutting/encoding clip %d" % (n + 1)
            export_clip(video_path, clip, out_path, captions_on, words,
                        photo_path=photo, photo_side=photo_side,
                        video_size=video_size,
                        caption_style=caption_style,
                        caption_colour=caption_colour,
                        caption_font=caption_font)
            # Meme insert, tick-gated: cut the chosen meme in at
            # 3 seconds (core/meme.insert_meme). The meme is scaled
            # to this export's own size, so it works for 1:1 and
            # 16:9 too, not just 9:16. A failed insert never fails
            # the export itself; the note below says so plainly.
            if meme_tick and meme_choice and core_meme is not None:
                meme_file = MEME_DIR / Path(str(meme_choice)).name
                if meme_file.is_file():
                    try:
                        meme_out = out_path.with_name(
                            out_path.stem + "_meme_%s.mp4"
                            % uuid.uuid4().hex[:8])
                        _, meme_ok = core_meme.insert_meme(
                            str(out_path), str(meme_file), str(meme_out),
                            ticked=True, width=size_w, height=size_h)
                        if meme_ok:
                            os.replace(str(meme_out), str(out_path))
                            meme_applied_any = True
                        else:
                            meme_failed = "the meme file could not be used"
                    except Exception as exc:  # noqa: BLE001
                        meme_failed = str(exc)[:120]
            # Jump cuts + voice pitch, music mix se PEHLE: jump cuts
            # sirf framing badalte hain (poori duration, captions
            # timing waisi), pitch sirf original voice par lagti
            # hai, background music par nahi.
            export_stage = "voice/jump cuts"
            _apply_voice_and_jump(out_path, clip, words,
                                  voice_preset, jump_cuts)
            # End card clip ke baad, music se pehle: music card par
            # bhi chalti hai aur aakhir mein fade out hoti hai.
            # Cover thumbnail clip se banta hai, card se nahi.
            if end_card:
                export_stage = "end card"
                _apply_end_card(out_path, end_card_text,
                                end_card_preset, end_card_duration)
            # Background music, tick-gated: built-in track ya user
            # ki apni file, voice ke neeche halki si.
            if music_tick and stored_music:
                mixed_path = out_path.with_name(
                    out_path.stem + "_music_%s.mp4"
                    % uuid.uuid4().hex[:8])
                export_stage = "background music"
                core_music.mix_music(str(out_path), stored_music,
                                     str(mixed_path),
                                     music_volume=music_volume)
                os.replace(str(mixed_path), str(out_path))
            exported.append(str(out_path))
            clip_cover = None
            if cover_tick:
                cover_name = "%s_clip%d_cover.jpg" % (stem, idx + 1)
                export_stage = "cover thumbnail"
                clip_cover = export_thumbnail(
                    video_path, clip, OUTPUT_DIR / cover_name,
                    video_size=video_size, position=cover_position)
                if cover_path is None:
                    cover_path = clip_cover
            # SRT file for CapCut, from the edited transcript words.
            clip_srt = None
            if words:
                srt_name = "%s_clip%d.srt" % (stem, idx + 1)
                clip_srt = write_srt(words, clip["start"], clip["end"],
                                     OUTPUT_DIR / srt_name)
            if clip_srt:
                any_srt = True
                if srt_path is None:
                    srt_path = clip_srt
            if captions_on and any(
                    float(w["end"]) > clip["start"]
                    and float(w["start"]) < clip["end"]
                    for w in words):
                captions_burned_any = True
            if exports_out is not None:
                exports_out.append({
                    "clip_index": idx,
                    "video": str(out_path),
                    "srt": clip_srt,
                    "cover": clip_cover,
                    "start": clip["start"],
                    "end": clip["end"],
                })
            th = titles_and_hashtags(words, clip)
            if th.get("note"):
                titles_text += "Clip %d:\n%s\n\n" % (idx + 1, th["note"])
            else:
                lines = ["Clip %d:" % (idx + 1), "Titles:"]
                lines += ["%d. %s" % (i + 1, t)
                          for i, t in enumerate(th["titles"])]
                lines.append("Facebook hashtags: %s" % th["facebook"])
                lines.append("TikTok hashtags: %s" % th["tiktok"])
                titles_text += "\n".join(lines) + "\n\n"
        if not exported:
            return None, None, ("Export failed: clip length is too short "
                                "after adjustment."), "", None
        note = ""
        if meme_tick:
            if meme_applied_any:
                note = " Meme inserted at 3 seconds."
            elif meme_failed:
                note = " Meme insert failed: %s." % meme_failed
            elif meme_choice:
                note = (" Meme ticked but %s was not found in "
                        "meme-storage, so no meme was added." % meme_choice)
            else:
                note = (" Meme ticked but no meme was chosen from "
                        "meme-storage, so no meme was added.")
        if captions_on and captions_burned_any:
            caption_note = "burned in (" + caption_style + ")"
        elif captions_on:
            caption_note = ("ON but no transcript words, so no "
                            "captions were burned in")
        elif any_srt:
            caption_note = "OFF, SRT file provided for CapCut"
        else:
            caption_note = ("OFF, no SRT file (no transcript words)")
        adjust_note = ""
        if len(selected) > 1 and (
                str(start_adj or "").strip()
                or str(end_adj or "").strip()):
            adjust_note = (" Adjust start/end ignored: it applies "
                           "to one clip only.")
        status = ("Exported %d clip(s) for %s, %s, H.264 + AAC, "
                  "CRF 24. Completed in %d seconds. Captions %s. "
                  "Original voice only, no voiceover."
                  "%s%s%s%s%s%s%s"
                  % (len(exported), platform, video_size,
                     int(time.time() - started), caption_note,
                     note,
                     " Cover thumbnail saved." if cover_path else "",
                     " Background music added (quiet, under the "
                     "original voice)." if music_tick else "",
                     " End card added (%s)." % str(
                         end_card_preset).replace("_", " ")
                     if end_card else "",
                     " Voice: %s." % str(voice_preset).replace("_", " ")
                     if str(voice_preset or "original").strip().lower()
                     not in ("", "original") else "",
                     " Jump cuts: %s (full duration kept)."
                     % jump_cuts
                     if str(jump_cuts or "off").strip().lower()
                     not in ("", "off") else "",
                     adjust_note))
        _progress(progress, 1.0, "Complete - export done.")
        # Show the result boxes now (they are hidden until an
        # export exists). Without Gradio, return plain values.
        try:
            import gradio as gr
            return (gr.update(value=exported[0], visible=True),
                    gr.update(value=srt_path, visible=True) if srt_path
                    else gr.update(visible=False),
                    status,
                    gr.update(value=titles_text, visible=True),
                    gr.update(value=cover_path, visible=True) if cover_path
                    else gr.update(visible=False))
        except Exception:  # noqa: BLE001
            return exported[0], srt_path, status, titles_text, cover_path
    except ValueError as exc:
        return None, None, "Error: " + str(exc), "", None
    except Exception as exc:  # noqa: BLE001 - UI must never crash
        from core.export_errors import plain_export_error
        return None, None, "Error: " + plain_export_error(
            str(exc), locals().get("export_stage", "export")), "", None


# ---------------------------------------------------------------------------
# Gradio UI
# ---------------------------------------------------------------------------
def build_demo():
    try:
        import gradio as gr
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(
            "Gradio is not installed. Run: pip install -r requirements.txt"
            " (%s)" % exc)
    memes = list_memes()
    # Colour scheme v3 (2026-12-09, Haroon: frontend looked mixed).
    # Root cause: custom dark CSS forced dark colours on Gradio's
    # light native components (dropdowns, file upload, video player,
    # dataframe stayed light), so the page was half dark, half light.
    # Fix (UI UX Pro Max + Frontend Design): STOP fighting the
    # framework. Use Gradio's own Soft theme, one consistent system,
    # light, with pink as primary. Minimal custom CSS only.
    # Tokens: bg white, card #FFFFFF, border #E2E8F0, text #0F172A
    # (17.85:1), muted #64748B (4.76:1), pink #DB2777 text (4.6:1),
    # pink button #EC4899 with BLACK text (5.95:1).
    # Old dark scheme dropped. GharZay navy/orange still NOT used here.
    # Theme (2026-12-09, Haroon screenshot): Soft with pink primary
    # made EVERY label a pink highlighted chip, the whole page looked
    # pink and messy. Fix: neutral slate theme for Gradio's own
    # components, pink stays ONLY in our header logo / FREE badge /
    # primary buttons (explicit CSS below), where it is intentional.
    try:
        theme = gr.themes.Soft(
            primary_hue="slate", secondary_hue="blue",
            neutral_hue="slate",
            font=[gr.themes.GoogleFont("Plus Jakarta Sans"),
                  "system-ui", "sans-serif"])
    except Exception:
        theme = None
    ui_css = (
        # Typography (Haroon 2026-12-09, typography-font topics):
        # headings + logo in Outfit, body in Plus Jakarta Sans.
        "@import url('https://fonts.googleapis.com/css2?"
        "family=Outfit:wght@700;800&display=swap');"
        "h1,h2,h3,.sm-header{font-family:'Outfit','Plus Jakarta Sans',"
        "system-ui,sans-serif;}"
        ".gradio-container{font-family:'Plus Jakarta Sans',system-ui,"
        "sans-serif;font-size:16px;line-height:1.5;max-width:1200px;"
        "margin:0 auto;padding:16px;}"
        "@media (max-width:768px){.gradio-container{padding:12px;}"
        "h2{font-size:20px !important;}}"
        "@media (min-width:1024px){.gradio-container{padding:24px;}}"
        "@media (prefers-reduced-motion:reduce){"
        "*{transition:none !important;animation:none !important;}}"
        "button{min-height:44px !important;cursor:pointer;}"
        # Primary button text: black on pink #EC4899, 5.95:1.
        # Gradio Soft default could be white on pink (3.53:1, fail),
        # so set it explicitly here.
        "button.primary{background:#EC4899 !important;color:#000000 "
        "!important;border-color:#EC4899 !important;font-weight:700 "
        "!important;border-radius:8px !important;}"
        "button.primary:hover{background:#F472B6 !important;"
        "border-color:#F472B6 !important;}"
        # Secondary buttons must look like buttons, never blank white
        # tiles (Haroon screenshots 2026-12-09: Preview Selected Clip,
        # Save Edited Transcript, Save Meme to Storage looked like
        # empty white cards). Soft default is white bg + 0px border,
        # so give them a tinted bg, a visible 1.5px border and bold
        # navy text, plus a hover state.
        "button.secondary{background:#F1F5F9 !important;color:#0F172A "
        "!important;border:1.5px solid #CBD5E1 !important;"
        "font-weight:700 !important;border-radius:8px !important;}"
        "button.secondary:hover{background:#E2E8F0 !important;"
        "border-color:#94A3B8 !important;}"
        "button:focus-visible,input:focus-visible,select:focus-visible,"
        "textarea:focus-visible{outline:2px solid #DB2777 !important;"
        "outline-offset:2px !important;}"
        # Labels must be plain dark text, never a pink highlighted
        # chip. Gradio 6 paints labels with the accent colour via the
        # --block-label-background-fill theme variable (pink soft from
        # primary_hue). Element selectors alone did NOT kill it (the
        # chip was still there in Haroon's screenshot 2026-12-09),
        # so override the VARIABLE itself, plus the elements.
        ":root,.gradio-container{--block-label-background-fill:transparent "
        "!important;--block-label-text-color:#0F172A !important;"
        "--block-label-border-color:transparent !important;"
        "--block-label-shadow:none !important;"
        # Borders Soft leaves invisible (Haroon screenshots 2026-12-09:
        # dropdowns and drop zones looked like plain white tiles).
        # Soft sets block-border-width 0px, so the dashed drop-zone
        # border is 0px wide, and input-border-color to neutral_50
        # (near-white). Restore visible borders here.
        "--block-border-width:1px !important;"
        "--block-border-color:#CBD5E1 !important;"
        "--input-border-color:#CBD5E1 !important;"
        "--border-color-primary:#CBD5E1 !important;"
        "--button-secondary-background-fill:#F1F5F9 !important;"
        "--button-secondary-background-fill-hover:#E2E8F0 !important;"
        "--button-secondary-border-color:#CBD5E1 !important;"
        "--button-secondary-border-color-hover:#94A3B8 !important;"
        "--button-secondary-text-color:#0F172A !important;"
        "--checkbox-border-color:#CBD5E1 !important;}"
        # Gradio 6 labels are white-space:nowrap by default, so a long
        # label overflows its block and is cut off at the card edge
        # (.sm-step-card has overflow:hidden). Let labels wrap.
        "label,.label-wrap,span.label,.block-label{background:transparent "
        "!important;color:#0F172A !important;box-shadow:none !important;"
        "border-color:transparent !important;white-space:normal "
        "!important;line-height:1.4 !important;}"
        ".sm-header{position:sticky;top:0;z-index:10;}"
        # Nav steps are spans, not links: they show the workflow,
        # they do not navigate anywhere.
        ".sm-nav span{padding:9px 17px;border-radius:5px;}"
        ".sm-pill{display:inline-block;background:#F1F5F9;color:#0F172A;"
        "font-size:13px;font-weight:600;padding:4px 10px;border-radius:999px;"
        "margin:4px 4px 0 0;}"
        # Step cards polish (Haroon 2026-12-09): soft card look with
        # a shadow, rounded corners and a gentle hover lift, so the
        # 4 steps look like designed cards, not plain text columns.
        ".sm-step-card{background:#F8FAFC;border:1px solid #E2E8F0;"
        "border-radius:12px;padding:16px;position:relative;overflow:hidden;"
        "box-shadow:0 1px 3px rgba(15,23,42,0.08);"
        "transition:transform 0.15s ease,box-shadow 0.15s ease;}"
        ".sm-step-card:hover{transform:translateY(-2px);"
        "box-shadow:0 6px 16px rgba(15,23,42,0.12);}"
        # Card design (Haroon 2026-12-09, card-design topics): a thin
        # gradient strip on top of each card, accent not background.
        ".sm-step-card::before{content:'';position:absolute;top:0;left:0;"
        "right:0;height:3px;background:linear-gradient(90deg,#EC4899,"
        "#0B2A5B);}"
        # Step sections (Haroon 2026-12-09, screenshot): the Step 1-4
        # sections below use the SAME card look as the hero step
        # cards (gradient strip, soft shadow, rounded corners).
        # A big section must NOT lift on hover, only the small hero
        # cards do that.
        ".sm-step-section{padding:20px;}"
        ".sm-step-section:hover{transform:none;"
        "box-shadow:0 1px 3px rgba(15,23,42,0.08);}"
        # File drop zones must read as "drop here", not blank white
        # space (Haroon screenshot 5). The dashed border is restored
        # by --block-border-width above; tint + compact height here.
        # .placeholder is Gradio's upload drop zone (File / Video).
        ".placeholder{background:#F8FAFC !important;}"
        # .sm-drop marks the File components: their upload area is
        # 240px tall by default, far too much empty white space.
        ".sm-drop .wrap{min-height:140px !important;}"
        # Long info text must wrap, never clip (Haroon screenshot 6:
        # the Video size info was cut off at the top).
        ".info-text{white-space:normal !important;}"
        # Read-only boxes (Status, Platform rules, estimates) are
        # disabled inputs: tint them so they read as output, not as
        # empty white fields waiting for typing.
        "textarea:disabled,input[type=text]:disabled,"
        "input[type=url]:disabled,select:disabled{"
        "background:#F8FAFC !important;color:#64748B !important;}"
    )
    with gr.Blocks(title="Shorts Maker - Free", theme=theme,
                   css=ui_css) as demo:
        # Professional app header (2026-12-09 fix, Haroon: old header
        # did not look professional). UI UX Pro Max + Frontend Design:
        # app shell, not a hero block. Left: SVG logo mark + name +
        # FREE badge. Right: compact 4-step tracker.
        # Subtitle moved out of the header, into a quiet intro line
        # below, so the header is slim, min-height 70px, left-aligned.
        # Header + frontpage, learned from Footer-and-Header-design-
        # Challenge (Geeky-star): Responsive Header with Nav bar And
        # Footer template. Header: 70px, sticky, flex space-between,
        # logo bold, nav links padding 9px 17px radius 5px.
        # Footer v6 is a simple credit bar, NOT the v5 4-column dark
        # footer (removed: Gradio overrode its text to unreadable
        # dark blue on dark bg).
        # Header: professional graphics look (Haroon 2026-12-09, rated
        # the old look 1/10). Navy gradient bar, white text, pink play
        # logo and FREE badge. All colours explicit so Gradio cannot
        # override them.
        gr.HTML(
            "<header class='sm-header' style='background:linear-gradient("
            "90deg,#0B2A5B 0%,#1E3A8A 60%,#DB2777 100%);"
            "border-radius:12px;padding:12px 20px;"
            "min-height:70px;display:flex;align-items:center;"
            "justify-content:space-between;gap:16px;flex-wrap:wrap;'>"
            "<div style='display:flex;align-items:center;gap:12px;'>"
            "<svg width='36' height='36' viewBox='0 0 36 36' role='img' "
            "aria-label='Shorts Maker logo'><rect x='2' y='2' width='32' "
            "height='32' rx='8' fill='#EC4899'/><path d='M14 12 L26 18 "
            "L14 24 Z' fill='#000000'/></svg>"
            "<div><div style='font-size:24px;font-weight:800;color:#ffffff;"
            "line-height:1.2;'>Shorts Maker</div>"
            "<div style='font-size:13px;color:#DBEAFE;line-height:1.2;'>"
            "Free, local, no paid API</div></div>"
            "<span style='background:#EC4899;color:#000000;font-size:13px;"
            "font-weight:800;padding:4px 8px;border-radius:6px;'>FREE</span>"
            "</div>"
            "<nav class='sm-nav' aria-label='Steps' style='display:flex;"
            "align-items:center;gap:4px;font-size:15px;color:#ffffff;"
            "font-weight:600;'>"
            "<span style='color:#ffffff;'>1 Upload</span>"
            "<span style='color:#FBCFE8;'>&rarr; 2 Find hooks</span>"
            "<span style='color:#FBCFE8;'>&rarr; 3 Preview</span>"
            "<span style='color:#FBCFE8;'>&rarr; 4 Export</span>"
            "</nav></header>"
            "<section style='background:#ffffff;border:1px solid #E2E8F0;"
            "border-radius:12px;padding:20px;margin-top:16px;'>"
            "<h2 style='font-size:22px;color:#0F172A;margin:0 0 4px;'>"
            "Long video in, 9:16 Shorts out.</h2>"
            "<p style='font-size:14px;color:#64748B;margin:0 0 8px;'>"
            "CapCut helper, original voice only. No paid API.</p>"
            "<div style='margin-bottom:16px;'>"
            "<span class='sm-pill'>YouTube Shorts</span>"
            "<span class='sm-pill'>Instagram Reels</span>"
            "<span class='sm-pill'>TikTok</span>"
            "<span class='sm-pill'>Facebook Reels</span></div>"
            "<div style='display:flex;gap:16px;flex-wrap:wrap;'>"
            "<div class='sm-step-card' style='flex:1;min-width:180px;'>"
            "<div style='width:32px;height:32px;border-radius:50%;"
            "background:#EC4899;color:#000000;font-weight:800;"
            "display:flex;align-items:center;justify-content:center;"
            "margin-bottom:8px;'>1</div>"
            "<div style='font-weight:700;color:#0F172A;'>Upload</div>"
            "<div style='font-size:13px;color:#64748B;'>"
            "Upload a long video or paste a YouTube, Snapchat "
            "Spotlight, TikTok or Pinterest link.</div></div>"
            "<div class='sm-step-card' style='flex:1;min-width:180px;'>"
            "<div style='width:32px;height:32px;border-radius:50%;"
            "background:#0B2A5B;color:#ffffff;font-weight:800;"
            "display:flex;align-items:center;justify-content:center;"
            "margin-bottom:8px;'>2</div>"
            "<div style='font-weight:700;color:#0F172A;'>"
            "Find hooks</div>"
            "<div style='font-size:13px;color:#64748B;'>"
            "Transcription runs once, best moments are scored.</div></div>"
            "<div class='sm-step-card' style='flex:1;min-width:180px;'>"
            "<div style='width:32px;height:32px;border-radius:50%;"
            "background:#0B2A5B;color:#ffffff;font-weight:800;"
            "display:flex;align-items:center;justify-content:center;"
            "margin-bottom:8px;'>3</div>"
            "<div style='font-weight:700;color:#0F172A;'>"
            "Preview</div>"
            "<div style='font-size:13px;color:#64748B;'>"
            "Watch only that clip. Check if it is correct, "
            "adjust the start or end if it is not.</div></div>"
            "<div class='sm-step-card' style='flex:1;min-width:180px;'>"
            "<div style='width:32px;height:32px;border-radius:50%;"
            "background:#0B2A5B;color:#ffffff;font-weight:800;"
            "display:flex;align-items:center;justify-content:center;"
            "margin-bottom:8px;'>4</div>"
            "<div style='font-weight:700;color:#0F172A;'>"
            "Export 9:16</div>"
            "<div style='font-size:13px;color:#64748B;'>"
            "MP4 + SRT for CapCut, titles and hashtags included.</div>"
            "</div></div></section>")
        # The "How to use (4 steps)" text block was removed
        # (Haroon 2026-12-09: "4 steps hi fazool hai"). The hero
        # already shows the 4 steps as numbered circles, and each
        # step has its own short guide, so the long list was
        # redundant text taking up space.
        state = gr.State({"video": None, "words": [], "candidates": [],
                          "transcript": ""})

        with gr.Row():
            with gr.Column(elem_classes="sm-step-card sm-step-section"):
                gr.Markdown("## Step 1: Upload and find hooks")
                gr.Markdown("Do this first: select the platform, upload "
                            "your video, then click **Find Hooks**. "
                            "The progress bar shows each stage. "
                            "When it finishes, go to Step 2.")
                # Platform FIRST (Haroon 2026-12-09): select the platform
                # before uploading, the video is edited for that platform.
                platform = gr.Dropdown(
                    choices=PLATFORMS, value="YouTube Shorts",
                    label="Platform (select first - video is edited "
                          "for this platform)")
                platform_note = gr.Textbox(
                    label="Platform rules", lines=1, interactive=False,
                    value=PLATFORM_RULES["YouTube Shorts"]["note"])
                video_input = gr.File(
                    label="Upload video (MP4, MOV, MKV, WebM)",
                    file_types=[".mp4", ".mov", ".mkv", ".webm"],
                    elem_classes="sm-drop")
                # Saved projects (auto-save) tucked away: most of the
                # time the user does not need them, they made Step 1
                # very long (Haroon screenshot 2026-12-09, rated 1/10).
                with gr.Accordion("Saved projects (auto-save)",
                                  open=False):
                    saved_projects = list_saved_projects()
                    project_choice = gr.Dropdown(
                        choices=saved_projects if saved_projects
                        else ["(no saved projects)"],
                        value=saved_projects[0] if saved_projects
                        else "(no saved projects)",
                        label="Saved projects (auto-save)")
                    with gr.Row():
                        load_project_btn = gr.Button("Load Saved Project")
                        delete_project_btn = gr.Button("Delete Saved Project")
                    project_note = gr.Textbox(
                        label="Saved project", lines=2, interactive=False,
                        value="Projects auto-save when Find Hooks finishes. "
                              "Close the software, reopen it, load the project.")
                # Completion line (Haroon 2026-12-09): the old
                # estimate box showed a processing count under the
                # pasted link. Replaced with a completion line: it
                # stays "Not started yet" until Find Hooks finishes,
                # then shows the real time taken.
                completion_box = gr.Textbox(
                    label="Completion",
                    lines=2, interactive=False,
                    value="Not started yet. Press Find Hooks.")
                youtube_input = gr.Textbox(
                    label=("Or YouTube, Snapchat Spotlight, TikTok "
                           "or Pinterest link (your own or permitted "
                           "videos only)"),
                    placeholder=("https://www.youtube.com/watch?v=... "
                                 "or snapchat.com/spotlight/... "
                                 "or tiktok.com/... "
                                 "or pinterest.com/pin/..."))
                gr.Markdown("Use your own content or content you have "
                            "permission to use. Downloading other creators' "
                            "videos may break platform rules.")
                # Settings tucked away in an accordion: the main flow
                # is platform + upload + Find Hooks, settings are used
                # rarely and made the page very long and confusing.
                with gr.Accordion(
                        "Settings - language, speed, captions, duration",
                        open=False):
                    language = gr.Dropdown(
                        choices=LANGUAGES, value="auto",
                        label="Video language")
                    transcribe_model = gr.Dropdown(
                        choices=list(TRANSCRIBE_MODELS.keys()),
                        value=AUTO_MODEL_LABEL,
                        label="Transcription speed (processing slow? choose Fast)",
                        info="Tiny is about 4x faster on CPU but less "
                             "accurate. Small is best for Urdu. First run on "
                             "a video is slow, second run uses the cache and "
                             "is fast.")
                    skip_transcription = gr.Checkbox(
                        label="Skip transcription (fastest - audio only)",
                        value=False,
                        info="Tick this if processing is stuck or too slow. "
                             "Hooks are found from audio energy only, no "
                             "text, no SRT. A 2:41 video finishes in seconds.")
                    captions_on = gr.Checkbox(
                        label="Captions ON (burn captions into the video)",
                        value=False,
                        info="Default OFF. OFF means no captions are burned in. "
                             "Transcription still runs once for hook detection.")
                    caption_style = gr.Dropdown(
                        choices=CAPTION_STYLES, value="yellow highlight",
                        interactive=False,
                        label="Caption style (only used when captions are ON)")
                    clip_duration = gr.Dropdown(
                        choices=CLIP_DURATIONS, value="30 seconds",
                        label="Clip duration")
                    # Textbox, not Number: Gradio 6 renders Number with
                    # value=None as 0 (seen in Haroon's screenshot).
                    custom_duration = gr.Textbox(
                        label="Custom duration in seconds (5 to 300, 180 = 3 minutes)",
                        placeholder="e.g. 180 for 3 minutes", interactive=False,
                        info="Only used when Clip duration is Custom. "
                             "180 seconds = 3 minutes, max 300 seconds.")
                find_btn = gr.Button("Find Hooks", variant="primary")
                status = gr.Textbox(label="Status", lines=3, interactive=False)

            with gr.Column(elem_classes="sm-step-card sm-step-section"):
                gr.Markdown("## Step 2: Clips - check and preview")
                gr.Markdown(
                    "This table shows the best moments from your video. "
                    "**Clip** is the clip number. **Start** and **End** are "
                    "where the clip begins and ends in the video. "
                    "**Score / 100** is how strong the hook is, higher is "
                    "better. **Reason** says why this moment was picked. "
                    "Pick the highest score first.")
                clip_table = gr.Dataframe(
                    headers=["Clip", "Start", "End", "Score / 100", "Reason"],
                    label="Hook clips found - higher Score means a stronger hook",
                    interactive=False, wrap=True)
                clip_select = gr.CheckboxGroup(
                    label="Select clips to preview or export (one or more)",
                    info="Tick one clip to preview it. Tick the clips you "
                         "want to export. No tick, no export.",
                    choices=[])
                with gr.Row():
                    # Textbox, not Number: Gradio 6 renders Number with
                    # value=None as 0, which looked wrong and confusing.
                    # Empty means "keep the detected start / end".
                    start_adj = gr.Textbox(label="Adjust start (seconds or mm:ss)",
                                           placeholder="e.g. 70, empty = keep",
                                           info="Only change this if the "
                                                "preview looks wrong.")
                    end_adj = gr.Textbox(label="Adjust end (seconds or mm:ss)",
                                         placeholder="e.g. 100, empty = keep",
                                         info="Only change this if the "
                                              "preview looks wrong.")
                preview_btn = gr.Button("Preview Selected Clip",
                                        variant="primary")
                preview_note = gr.Textbox(label="Preview", lines=2,
                                          interactive=False)
                # Clip preview player lives HERE, in Step 2 next to the
                # preview button (Haroon: preview yahin hona chahiye,
                # taake pata chale video yahan se sahi hai ya nahi).
                # It used to be in Step 1 as "Source video preview",
                # far from the button, so users missed it.
                # Hidden until a preview is actually made: empty
                # players made the page very long (Haroon 2026-12-09).
                preview = gr.Video(
                    label="Clip preview - check if this clip is correct "
                          "before export",
                    visible=False)
                # Preview guide (Haroon 2026-12-09): the preview was
                # confusing, so how it works is written under it.
                gr.Markdown(
                    "### How preview works\n"
                    "1. Tick **one** clip above.\n"
                    "2. Click **Preview Selected Clip**.\n"
                    "3. The player above shows **only that clip**, not the "
                    "whole video. Example: Clip 2 plays only 1:10 to 1:40.\n"
                    "4. Watch it. If the clip starts too early or ends too "
                    "late, change **Adjust start** or **Adjust end** and "
                    "click Preview again.\n"
                    "5. When the clip looks right, go to Step 4 and click "
                    "**Export**. Do not export before previewing.")
                transcript_box = gr.Textbox(
                    label="Transcript (edit before export - Urdu and Roman "
                          "Urdu often need correction)",
                    lines=5)
                save_transcript_btn = gr.Button("Save Edited Transcript")
                save_note = gr.Textbox(label="Transcript status", lines=1,
                                       interactive=False)

        with gr.Row():
            with gr.Column(elem_classes="sm-step-card sm-step-section"):
                gr.Markdown("## Step 3: Optional extras")
                gr.Markdown("Skip this step if you do not need a photo or a "
                            "meme. Everything here is optional.")
                photo_input = gr.File(
                    label="Optional photo (placed on one side of the frame)",
                    file_types=[".jpg", ".jpeg", ".png"],
                    elem_classes="sm-drop")
                photo_side = gr.Dropdown(choices=PHOTO_SIDES, value="Left",
                                         label="Photo side")
                meme_tick = gr.Checkbox(
                    label="Add Meme (uses meme-storage folder)",
                    value=False,
                    info="Ticked = meme is added. Not ticked = no meme.")
                meme_upload = gr.File(
                    label="Upload meme video",
                    file_types=[".mp4", ".mov", ".mkv", ".webm"],
                    elem_classes="sm-drop")
                meme_upload_btn = gr.Button("Save Meme to Storage")
                meme_upload_note = gr.Textbox(
                    label="Meme storage", lines=2, interactive=False,
                    value="Memes are stored in: %s" % MEME_DIR)
                meme_choice = gr.Dropdown(
                    choices=memes if memes else ["(no memes in meme-storage)"],
                    value=memes[0] if memes else "(no memes in meme-storage)",
                    label="Meme video (from meme-storage)")
                if not memes:
                    gr.Markdown("No memes found in meme-storage yet. "
                                "Upload a meme video above, or copy meme "
                                "videos into the meme-storage folder.")
                # Background music (MoneyPrinterTurbo feature, free
                # version): optional, default OFF. The user's OWN
                # music file, mixed quietly UNDER the original voice
                # at export. No voiceover, no download, no paid API.
                music_tick = gr.Checkbox(
                    label="Add background music (optional, under your voice)",
                    value=False,
                    info="Ticked = your music plays quietly under the "
                         "original voice. Not ticked = no music.")
                music_upload = gr.File(
                    label="Upload your own music file (MP3, WAV)",
                    file_types=[".mp3", ".wav", ".ogg", ".m4a", ".flac"])
            with gr.Column(elem_classes="sm-step-card sm-step-section"):
                gr.Markdown("## Step 4: Export")
                gr.Markdown("Last step: tick the clips in Step 2, preview "
                            "them first, then click **Export**. You get a "
                            "9:16 MP4 + SRT for CapCut, plus titles and "
                            "hashtags for Facebook and TikTok.")
                # Platform was selected in Step 1, it is used here.
                video_size = gr.Dropdown(
                    choices=list(VIDEO_SIZES.keys()),
                    value="9:16 Reel - 1080x1920",
                    label="Video size (aspect ratio)",
                    info="9:16 is the aspect ratio for Reels, not the "
                         "frame rate (30 fps). "
                         "720p is smaller for fast upload.")
                cover_tick = gr.Checkbox(
                    label="Save cover thumbnail (JPG, middle frame)",
                    value=False,
                    info="Facebook Reels cover. Use this JPG as the "
                         "cover image at upload time.")
                gr.Markdown("**Facebook safe zone:** keep text in the "
                            "top 70% and centre. Bottom 20% is covered "
                            "by the caption and buttons, right side is "
                            "covered by Like, Comment and Share.")
                export_btn = gr.Button("Export Selected Clips",
                                       variant="primary")
                export_status = gr.Textbox(label="Export status", lines=3,
                                           interactive=False)
                # Hidden until an export exists: empty boxes made the
                # page very long (Haroon screenshot 2026-12-09).
                output_video = gr.Video(label="Exported clip", visible=False)
                srt_file = gr.File(label="SRT file for CapCut", visible=False)
                cover_file = gr.File(label="Cover thumbnail (JPG)",
                                     visible=False)
                titles_box = gr.Textbox(
                    label="Titles and SEO hashtags for upload time",
                    lines=10, interactive=False, visible=False)

        def _refresh_choices(rows_state):
            labels = []
            if rows_state and rows_state.get("candidates"):
                for i, c in enumerate(rows_state["candidates"]):
                    labels.append("Clip %d - %s to %s - Score %s"
                                  % (i + 1, _fmt_time(c["start"]),
                                     _fmt_time(c["end"]), c["score"]))
            return gr.CheckboxGroup(choices=labels)

        # Progressive disclosure: caption style only matters when
        # captions are ON. Dev-skills code-review: do not show a control
        # that does nothing in the current state.
        captions_on.change(
            fn=lambda on: gr.update(interactive=bool(on)),
            inputs=[captions_on], outputs=[caption_style])

        # Completion line: updated after Find Hooks finishes, from
        # the status text (which already carries the real time taken).
        # The old estimate box was removed (Haroon 2026-12-09).
        # _completion_line is defined at module level (next to
        # estimate_time) so tests can call it directly.

        # Platform first: changing the platform changes the clip
        # durations allowed and the platform rules shown.
        def _platform_changed(selected_platform):
            rule = PLATFORM_RULES.get(selected_platform)
            if rule is None:
                return (gr.update(choices=CLIP_DURATIONS,
                                  value="30 seconds"),
                        PLATFORM_RULES["YouTube Shorts"]["note"])
            return (gr.update(choices=rule["durations"],
                              value="30 seconds"),
                    rule["note"])

        platform.change(
            fn=_platform_changed,
            inputs=[platform], outputs=[clip_duration, platform_note])

        # Custom duration box only when Custom is chosen.
        clip_duration.change(
            fn=lambda d: gr.update(interactive=(d == "Custom")),
            inputs=[clip_duration], outputs=[custom_duration])

        find_btn.click(
            fn=handle_find_hooks,
            inputs=[video_input, youtube_input, language, captions_on,
                    clip_duration, custom_duration, platform,
                    transcribe_model, skip_transcription],
            outputs=[state, status, clip_table, transcript_box, preview,
                     preview_note],
            show_progress="full").then(
            fn=_refresh_choices, inputs=[state], outputs=[clip_select]).then(
            fn=_completion_line, inputs=[status], outputs=[completion_box])

        save_transcript_btn.click(
            fn=handle_save_transcript,
            inputs=[state, transcript_box],
            outputs=[state, save_note])

        load_project_btn.click(
            fn=handle_load_project,
            inputs=[project_choice],
            outputs=[state, status, clip_table, transcript_box, preview,
                     preview_note]).then(
            fn=_refresh_choices, inputs=[state], outputs=[clip_select])

        delete_project_btn.click(
            fn=handle_delete_project,
            inputs=[project_choice],
            outputs=[project_choice, project_note])

        meme_upload_btn.click(
            fn=handle_upload_meme,
            inputs=[meme_upload],
            outputs=[meme_choice, meme_upload_note])

        preview_btn.click(
            fn=handle_preview_clip,
            inputs=[state, clip_select, start_adj, end_adj],
            outputs=[preview, preview_note])

        export_btn.click(
            fn=handle_export,
            inputs=[state, clip_select, start_adj, end_adj, captions_on,
                    caption_style, platform, photo_input, photo_side,
                    meme_tick, meme_choice, cover_tick, video_size,
                    music_tick, music_upload],
            outputs=[output_video, srt_file, export_status, titles_box,
                     cover_file])

        # Footer v6 (2026-12-09, Haroon screenshot).
        # v5 dark 4-column footer was unreadable in Gradio: Gradio
        # overrode the #bbbbbb text to dark blue on dark bg, see
        # screenshot. Haroon: no need for those columns, remove them.
        # Simple credit footer only, light, matching header, every
        # span has an EXPLICIT colour so Gradio cannot override it.
        # Footer tile look (Haroon 2026-12-09, screenshot): the footer
        # gets the SAME card look as the step tiles - soft card
        # background, 3px gradient strip on top, soft shadow.
        gr.HTML(
            "<footer style='margin-top:32px;background:#F8FAFC;"
            "border:1px solid #E2E8F0;border-radius:12px;padding:16px 20px;"
            "position:relative;overflow:hidden;"
            "box-shadow:0 1px 3px rgba(15,23,42,0.08);"
            "display:flex;align-items:center;justify-content:space-between;"
            "gap:12px;flex-wrap:wrap;font-size:14px;line-height:1.5;'>"
            "<div style='position:absolute;top:0;left:0;right:0;height:3px;"
            "background:linear-gradient(90deg,#EC4899,#0B2A5B);'></div>"
            "<span style='color:#0F172A;font-weight:700;'>"
            "Shorts Maker &copy; 2026</span>"
            "<span style='color:#0F172A;font-weight:600;'>"
            "Developed by Haroon Haider</span>"
            "<span style='color:#64748B;'>"
            "Free, local, no paid API, v1.0 M1</span>"
            "</footer>")
    return demo


if __name__ == "__main__":
    demo = build_demo()
    demo.launch(server_name="127.0.0.1", server_port=7860, share=False)
