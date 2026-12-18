"""
Shorts Maker - FastAPI backend for the custom frontend (plain HTML/CSS/JS).

Free, local only. No paid API. The main page is original voice
only; the SECOND page (Batch & History) adds free voiceover
(Edge TTS, no key) and free topic-to-video (Groq / Gemini free
key or template script, free stock key or own clips).
Serves the static frontend in web/, plus a JSON + SSE API that reuses
all business logic from app.py (Gradio handlers). Nothing here
re-implements hook scoring, transcription or export: it only adapts
app.py's handlers to HTTP.

Locked rules:
- Bind 127.0.0.1 port 8000 only, never 0.0.0.0, no share / public URL.
- Long work (Find Hooks) runs in a background thread and reports
  progress over Server-Sent Events, so the browser never blocks.
- app.py is imported FIRST: its module-level code sanitises NO_PROXY
  (httpx / Gradio crash on IPv6 entries such as [::1]) before anything
  else imports httpx. Do not move the `import app` below the FastAPI
  imports.
"""

import json
import mimetypes
import inspect
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

# Import app.py first (see module docstring: NO_PROXY sanitising).
BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import app as app_module  # noqa: E402  (app.py, the Gradio engine)

from core import batch as batch_module  # noqa: E402
from core import crop as crop_module  # noqa: E402
from core import doodle as doodle_module  # noqa: E402
from core import effects as effects_module  # noqa: E402
from core import endcard as endcard_module  # noqa: E402
from core import motion as motion_module  # noqa: E402
from core import music as music_module  # noqa: E402
from core import quran as quran_module  # noqa: E402
from core import settings as settings_module  # noqa: E402
from core import tasks as tasks_module  # noqa: E402
from core import text_blur as text_blur_module  # noqa: E402
from core import topic_video as topic_module  # noqa: E402
from core import voiceover as voiceover_module  # noqa: E402

# core/captions.py and core/export.py are imported guarded: the
# word-by-word preset and the export_clip speed/fade kwargs are
# sibling work that may land after this file. When a piece is
# missing, the second page falls back gracefully instead of
# crashing at import time.
try:
    from core import captions as captions_module  # noqa: E402
except Exception:  # noqa: BLE001
    captions_module = None
try:
    from core import export as export_module  # noqa: E402
except Exception:  # noqa: BLE001
    export_module = None

from fastapi import FastAPI, File, Form, Request, UploadFile  # noqa: E402
from fastapi.responses import (  # noqa: E402
    FileResponse,
    JSONResponse,
    PlainTextResponse,
    StreamingResponse,
)
from fastapi.staticfiles import StaticFiles  # noqa: E402
from pydantic import BaseModel  # noqa: E402

STORAGE_DIR = app_module.STORAGE_DIR
UPLOADS_DIR = app_module.CACHE_DIR / "uploads"
UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
WEB_DIR = BASE_DIR / "web"

# app.py's handle_export mixes music at a fixed 0.15 today. A later
# app.py may accept a music_volume kwarg: then POST /api/export
# passes the slider value straight through instead of mixing the
# music itself afterwards. Checked once, at import time.
_HANDLE_EXPORT_ACCEPTS_MUSIC_VOLUME = (
    "music_volume" in inspect.signature(
        app_module.handle_export).parameters)

# Word-by-word captions: core/captions.py STYLE_PRESETS gains a
# "word_by_word" preset (sibling work). When it is there, the
# batch page offers "Word by word" and burns it server-side (see
# _burn_word_by_word_captions); when it is not, the option is
# hidden and "yellow highlight" is used instead.
_WORD_BY_WORD_AVAILABLE = bool(
    captions_module is not None
    and "word_by_word" in getattr(captions_module, "STYLE_PRESETS", {}))

# Clip speed + fade: core/export.py export_clip() gains speed= and
# fade_seconds= kwargs (sibling work, verified present). app.py's
# handle_export has no such params to pass through, so the second
# page applies speed + fade as a post-process with the same FFmpeg
# filters (see _apply_speed_and_fade). The flags below record what
# the running core supports; the post-process uses core's
# _atempo_chain when available so the audio filter matches exactly.
try:
    _EXPORT_CLIP_ACCEPTS_SPEED_FADE = bool(
        export_module is not None
        and hasattr(export_module, "export_clip")
        and "speed" in inspect.signature(
            export_module.export_clip).parameters
        and "fade_seconds" in inspect.signature(
            export_module.export_clip).parameters)
except (TypeError, ValueError):
    _EXPORT_CLIP_ACCEPTS_SPEED_FADE = False
_VALID_SPEEDS = tuple(getattr(export_module, "VALID_SPEEDS",
                              (0.5, 1.0, 1.5, 2.0)))

# STATES[token] = app.py state dict (video, words, candidates, transcript).
# JOBS[job_id] = {"progress", "stage", "done", "result", "error"}.
# PHOTOS[photo_id] = saved photo path (server-side only).
# MUSIC[music_id] = saved music path (server-side only). The music_id
# is the stored file name in storage/music/, so the batch page can
# pass a name from GET /api/music straight to POST /api/export.
# DRAFTS[draft_id] = a rendered topic-video draft awaiting approval:
# {"video_path", "srt_path", "script", "script_note", "captions",
# "approved", "final_path"}. The draft lives in
# storage/outputs/drafts/; the FINAL export file is only produced
# (moved to storage/outputs/) when POST /api/topic-video/approve
# is called. Nothing is exported before approval.
# Tokens and job ids are the same uuid4 hex string.
STATES = {}
JOBS = {}
PHOTOS = {}
MUSIC = {}
DRAFTS = {}
_JOBS_LOCK = threading.Lock()

CANCEL_MESSAGE = ("Cancelled. Nothing was saved. "
                  "Press the button again to re-run.")


class _JobCancelled(Exception):
    """Raised at the next progress tick after Cancel is pressed."""


def _is_cancelled(job_id):
    with _JOBS_LOCK:
        job = JOBS.get(job_id)
        return bool(job and job.get("cancelled"))
_DRAFTS_LOCK = threading.Lock()


def _new_token():
    return uuid.uuid4().hex


def _safe_filename(name):
    """Same sanitising as app_module.handle_upload_meme: alphanumerics plus
    -, _, . only; strip leading dots (no path traversal, no hidden
    files). Returns "" when nothing safe is left."""
    return "".join(
        c for c in Path(str(name)).name
        if c.isalnum() or c in ("-", "_", ".", " ")
    ).strip(". ")


def _save_upload(upload, dest_dir):
    """Save an UploadFile to dest_dir/<uuid>_<safe name>. Returns the
    path as a string. Never trusts the client-supplied filename.

    Large dragged MP4 (Haroon 2026-12-17): stream in 8 MB chunks
    (never whole file in RAM), keep Urdu letters and spaces in the
    name, and fail with an exact disk message instead of a later
    generic error. No artificial size cap: the real limit is the
    free disk, checked up front when the size is known."""
    safe = _safe_filename(upload.filename or "file") or "file"
    dest = dest_dir / ("%s_%s" % (uuid.uuid4().hex[:8], safe))
    size = getattr(upload, "size", None)
    if size:
        try:
            free = shutil.disk_usage(str(dest_dir)).free
        except OSError:
            free = None
        if free is not None and free < int(size) + 200 * 1024 * 1024:
            raise OSError(
                28, "Not enough disk space for this upload "
                "(file %.1f GB, free %.1f GB). Free space, then "
                "drag it in again." % (int(size) / 1e9, free / 1e9))
    try:
        upload.file.seek(0)
    except Exception:
        pass
    try:
        with open(dest, "wb") as out:
            while True:
                chunk = upload.file.read(8 * 1024 * 1024)
                if not chunk:
                    break
                out.write(chunk)
    except OSError:
        try:
            dest.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return str(dest)


def _unwrap(value):
    """Gradio gr.update() dicts come back as {"value": ..., ...}.
    Plain values pass through unchanged. Missing "value" means the
    control was hidden, so None."""
    if isinstance(value, dict):
        return value.get("value")
    return value


def _media_url(path):
    """Path (str or Path) under STORAGE_DIR -> /media/<relative path>,
    or None when the path is absent or outside STORAGE_DIR."""
    if not path:
        return None
    try:
        rel = Path(str(path)).resolve().relative_to(STORAGE_DIR.resolve())
    except (ValueError, OSError):
        return None
    return "/media/" + rel.as_posix()


def _clip_label(candidate, index):
    """Same label format as app.py, so handle_preview_clip and
    handle_export can parse the clip number back out of it."""
    return "Clip %d - %s to %s - Score %s" % (
        index + 1,
        app_module._fmt_time(candidate["start"]),
        app_module._fmt_time(candidate["end"]),
        candidate["score"],
    )


def _project_name_for_state(state):
    """Auto-save project name for a state: the safe stem of the
    saved video copy (the same name save_project writes as
    storage/projects/<stem>.json). The Main page stores this in
    localStorage after Find Hooks, so a return visit can restore
    the same project without re-transcription."""
    video = (state or {}).get("video") or ""
    if not video:
        return ""
    return app_module._safe_stem(Path(str(video)).name)


def _clips_from_state(state):
    """Clips payload for the frontend, built from state["candidates"]
    (floats), not from the Gradio table rows."""
    clips = []
    for i, c in enumerate(state.get("candidates") or []):
        clips.append({
            "index": i,
            "label": _clip_label(c, i),
            "start": float(c["start"]),
            "end": float(c["end"]),
            "score": float(c["score"]),
            "reason": str(c.get("reason", "")),
            "start_fmt": app_module._fmt_time(c["start"]),
            "end_fmt": app_module._fmt_time(c["end"]),
        })
    return clips


def _video_info(state):
    """{name, duration, width, height} for the state's video.
    probe failures give 0s, they never fail the job."""
    video = state.get("video") or ""
    info = {"name": Path(str(video)).name if video else "",
            "duration": 0, "width": 0, "height": 0}
    if video:
        try:
            probed = app_module.probe_video(video)
            info["duration"] = float(probed.get("duration") or 0)
            info["width"] = int(probed.get("width") or 0)
            info["height"] = int(probed.get("height") or 0)
        except Exception:
            pass
    return info


def _projects_list():
    """[{"name", "saved_at", "clips", "platform"}] from
    PROJECTS_DIR/*.json, newest first. Unreadable files are skipped,
    never crash the list. "clips" is the number of saved candidates,
    "platform" the platform the project was saved for ("" when the
    file does not record one)."""
    projects = []
    try:
        files = sorted(app_module.PROJECTS_DIR.glob("*.json"),
                       key=lambda p: p.stat().st_mtime, reverse=True)
    except Exception:
        return []
    for path in files:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            projects.append({
                "name": path.stem,
                "saved_at": str(data.get("saved_at", "")),
                "clips": len(data.get("candidates") or []),
                "platform": str(data.get("platform") or ""),
            })
        except Exception:
            continue
    return projects


def _check_project_name(name):
    """Project names reach the filesystem. Reject separators and
    parent-directory traversal. Returns an error string or None."""
    if not name or "/" in name or "\\" in name or ".." in name:
        return "Invalid project name."
    return None


class _ProgressRecorder:
    """Callable passed as progress= to app_module.handle_find_hooks. Gradio
    calls progress(value, desc=...); we only record the latest
    numbers into the job record, so the SSE endpoint can stream them."""

    def __init__(self, job_id):
        self.job_id = job_id

    def __call__(self, value, desc=None):
        try:
            progress = float(value)
        except (TypeError, ValueError):
            return
        if _is_cancelled(self.job_id):
            raise _JobCancelled()
        with _JOBS_LOCK:
            job = JOBS.get(self.job_id)
            if job is not None:
                job["progress"] = progress
                job["stage"] = str(desc or "")


def _run_find_hooks(job_id, token, video_path, youtube_url, language,
                    captions_on, clip_duration, custom_duration, platform,
                    transcribe_model, skip_transcription, use_in_place=False):
    """Background thread for POST /api/find-hooks. Calls the Gradio
    handler, stores the state, and writes the final result (or error)
    into the job record. Never raises out of the thread."""
    recorder = _ProgressRecorder(job_id)
    try:
        (state, status, _rows, transcript_text, _video_path,
         _note) = app_module.handle_find_hooks(
            video_path, youtube_url, language, captions_on,
            clip_duration, custom_duration or None, platform,
            transcribe_model, skip_transcription, progress=recorder,
            use_in_place=use_in_place)
    except Exception as exc:  # noqa: BLE001 - job must end, not hang
        # Exact step from the last progress stage, no raw paths.
        with _JOBS_LOCK:
            job = JOBS.get(job_id)
            if job is not None:
                job["done"] = True
                if job.get("cancelled"):
                    job["error"] = CANCEL_MESSAGE
                else:
                    job["error"] = app_module._plain_find_hooks_error(
                        exc, job.get("stage") or "processing")
        return
    with _JOBS_LOCK:
        job = JOBS.get(job_id)
        if job is None or job.get("cancelled"):
            return
        # A job is a success only when a video was found AND clips
        # were scored. handle_find_hooks reports user errors as a
        # plain status string ("Please upload a video...", "No clips
        # found.", "Error: ..."), so check the state, not the prefix.
        if not state.get("video") or not state.get("candidates"):
            job["done"] = True
            job["error"] = status or "Find Hooks failed."
            job["progress"] = 1.0
            return
        STATES[token] = state
        job["done"] = True
        job["progress"] = 1.0
        job["stage"] = "Complete."
        job["result"] = {
            "token": token,
            "status": status,
            "clips": _clips_from_state(state),
            "transcript": transcript_text,
            "video": _video_info(state),
            # Last-project restore (2026-12-11): the Main page
            # remembers this name and auto-loads the project on
            # the next visit, so navigating away and back keeps
            # the video + clips table.
            "project": _project_name_for_state(state),
        }


def _run_batch(job_id, video_paths, options):
    """Background thread for POST /api/batch. Runs core.batch.run_batch
    (one video at a time, a failed video never stops the batch) and
    writes the final result into the job record. Never raises out of
    the thread. Each successful video gets a fresh token in STATES,
    so its best clip can be exported from the batch page."""
    def _progress(index, total, value, desc):
        try:
            overall = (index + float(value)) / max(1, total)
        except (TypeError, ValueError):
            overall = index / max(1, total)
        if _is_cancelled(job_id):
            raise _JobCancelled()
        with _JOBS_LOCK:
            job = JOBS.get(job_id)
            if job is not None:
                job["progress"] = max(0.0, min(1.0, overall))
                job["stage"] = ("Video %d of %d: %s"
                                % (index + 1, total, desc or ""))

    try:
        results = batch_module.run_batch(video_paths, options,
                                         progress_cb=_progress)
    except Exception:  # noqa: BLE001 - job must end, not hang
        with _JOBS_LOCK:
            job = JOBS.get(job_id)
            if job is not None:
                job["done"] = True
                job["error"] = "Batch failed. Try again."
        return
    videos = []
    for record in results:
        state = record.get("state")
        entry = {
            "name": record.get("name", ""),
            "status": record.get("status", ""),
            "clips": [],
            "transcript": record.get("transcript", "") or "",
            "token": None,
            "video": None,
            "error": record.get("error"),
        }
        if state and state.get("video") and state.get("candidates"):
            token = _new_token()
            STATES[token] = state
            entry["token"] = token
            entry["clips"] = _clips_from_state(state)
            entry["video"] = _video_info(state)
            entry["project"] = _project_name_for_state(state)
        videos.append(entry)
    with _JOBS_LOCK:
        job = JOBS.get(job_id)
        if job is None:
            return
        job["done"] = True
        job["progress"] = 1.0
        job["stage"] = "Complete."
        job["result"] = {"videos": videos}


def _probe_duration(path):
    """Media duration in seconds (float), via core/export.py's
    get_duration when available, else core/topic_video.py's."""
    getter = None
    if export_module is not None:
        getter = getattr(export_module, "get_duration", None)
    if getter is None:
        getter = topic_module.get_duration
    return float(getter(str(path)))


def _has_audio_stream(path):
    """True when ffprobe sees an audio stream in the file."""
    try:
        result = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries",
             "stream=codec_type", "-of", "csv=p=0", str(path)],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return "audio" in (result.stdout or "")


def _atempo_chain(speed):
    """atempo filter(s) for a speed, from core/export.py when
    available so the filter matches exactly, else the plain form."""
    if export_module is not None:
        chain = getattr(export_module, "_atempo_chain", None)
        if callable(chain):
            return chain(float(speed))
    return "atempo=%s" % (float(speed),)


def _apply_speed_and_fade(video_path, speed=1.0, fade_seconds=0.0):
    """Post-process an exported clip: clip speed + fade in/out.

    Same FFmpeg filters core/export.py's export_clip() uses in its
    final pass (setpts/atempo + fade/afade): the video and the
    audio are sped up together, so burned-in captions stay in sync,
    and the audio pitch stays natural (atempo). app.py's
    handle_export has no speed/fade params, so this runs on the
    exported file instead of inside the export. No-op when speed
    is 1.0 and the fade is 0.0. The file is replaced in place.
    Raises RuntimeError on FFmpeg failure.
    """
    try:
        speed = float(speed)
    except (TypeError, ValueError):
        raise RuntimeError("Clip speed must be a number.")
    if speed not in _VALID_SPEEDS:
        raise RuntimeError(
            "Clip speed must be one of %s, got %r."
            % (", ".join(str(s) for s in _VALID_SPEEDS), speed))
    fade_seconds = max(0.0, float(fade_seconds or 0.0))
    if speed == 1.0 and fade_seconds == 0.0:
        return str(video_path)
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        raise RuntimeError("FFmpeg is not installed or not on PATH.")
    video_path = str(video_path)
    duration = _probe_duration(video_path)
    if duration <= 0:
        raise RuntimeError("Could not read the exported clip.")
    out_duration = duration / speed
    has_audio = _has_audio_stream(video_path)
    video_filters = []
    audio_filters = []
    if speed != 1.0:
        video_filters.append("setpts=PTS/%s" % (speed,))
        if has_audio:
            audio_filters.append(_atempo_chain(speed))
    if fade_seconds > 0:
        v_fade = min(fade_seconds, out_duration / 2.0)
        if v_fade > 0:
            video_filters.append("fade=t=in:st=0:d=%s" % (v_fade,))
            video_filters.append(
                "fade=t=out:st=%s:d=%s" % (out_duration - v_fade, v_fade))
        if has_audio:
            a_fade = min(fade_seconds, out_duration / 2.0)
            if a_fade > 0:
                audio_filters.append("afade=t=in:st=0:d=%s" % (a_fade,))
                audio_filters.append(
                    "afade=t=out:st=%s:d=%s" % (out_duration - a_fade,
                                               a_fade))
    tmp_path = str(Path(video_path).with_name(
        Path(video_path).stem + "_speedfade_%s.mp4" % uuid.uuid4().hex[:8]))
    cmd = [ffmpeg, "-y", "-v", "error", "-i", video_path]
    if video_filters:
        cmd += ["-vf", ",".join(video_filters)]
    if audio_filters:
        cmd += ["-af", ",".join(audio_filters)]
    cmd += ["-map", "0:v"]
    if has_audio:
        cmd += ["-map", "0:a"]
    cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset",
            "veryfast"]
    if has_audio:
        cmd += ["-c:a", "aac" if audio_filters else "copy"]
    else:
        cmd += ["-an"]
    cmd += [tmp_path]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                                timeout=600)
    except subprocess.TimeoutExpired:
        raise RuntimeError("Speed / fade pass timed out.")
    if result.returncode != 0 or not Path(tmp_path).is_file():
        raise RuntimeError("Speed / fade pass failed. Try again.")
    os.replace(tmp_path, video_path)
    return video_path



COLOUR_FILTERS = {
    "none": None,
    "vivid": "eq=saturation=1.35:contrast=1.08",
    "warm": "eq=saturation=1.15:gamma_r=1.08:gamma_b=0.92",
    "cool": "eq=saturation=1.05:gamma_r=0.94:gamma_b=1.10",
    "soft": "eq=saturation=0.85:contrast=0.95:brightness=0.03",
    "bw": "hue=s=0,eq=contrast=1.10",
}


def _apply_colour_filter(path, preset):
    """Editor/Main colour filter preset, applied in place (temp +
    replace). Unknown/none = no-op. Raises RuntimeError plainly."""
    vf = COLOUR_FILTERS.get(str(preset or "none").strip().lower())
    if not vf:
        return False
    src = Path(str(path))
    tmp = src.with_name(src.stem + "_filter_%s.mp4" % uuid.uuid4().hex[:8])
    cmd = [shutil.which("ffmpeg") or "ffmpeg", "-y", "-i", str(src), "-vf", vf,
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
           "-c:a", "copy", str(tmp)]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0 or not tmp.is_file():
        tmp.unlink(missing_ok=True)
        raise RuntimeError("Colour filter failed. Try None filter.")
    os.replace(str(tmp), str(src))
    return True


def _burn_captions_remapped(path, state, clip, keeps, caption_style,
                            caption_colour, caption_font, word_by_word=False):
    """Silence removal ke BAAD captions burn karo, remapped timing par.
    Pehle burn karne se caption purani timing par reh jata tha aur
    voice se sync bigad jata tha (Haroon 2026-12-16)."""
    words = effects_module.remap_words_to_keeps(
        state.get("words", []), keeps, clip_start=float(clip["start"]))
    if not words:
        return False
    new_dur = sum(max(0.0, e - s) for s, e in keeps)
    new_clip = {"start": 0.0, "end": new_dur}
    if word_by_word:
        return _burn_word_by_word_captions(
            path, {"words": words}, new_clip,
            caption_colour=caption_colour, caption_font=caption_font)
    app_module._burn_preview_captions(
        path, new_clip, words, caption_style, caption_colour,
        caption_font)
    return True


def _burn_word_by_word_captions(video_path, state, clip,
                                caption_colour="", caption_font=""):
    """Burn word-by-word captions onto an exported clip.

    app.py's CAPTION_STYLE_MAP has no "Word by word" entry, so
    handle_export would silently fall back to yellow highlight.
    This burns the word_by_word karaoke preset from
    core/captions.py instead, when that preset exists. Words are
    clipped to the clip range and shifted to clip-relative times,
    the same way app.py's export_clip does it. Returns True when
    captions were burned, False when there was nothing to burn
    (no words in range, or the preset is missing). Raises
    RuntimeError when the FFmpeg burn fails.
    """
    if not _WORD_BY_WORD_AVAILABLE:
        return False
    words = state.get("words") or []
    start = float(clip["start"])
    end = float(clip["end"])
    clip_words = [{"start": max(0.0, float(w["start"]) - start),
                   "end": float(w["end"]) - start,
                   "text": str(w["text"])}
                  for w in words
                  if float(w["end"]) > start and float(w["start"]) < end]
    if not clip_words:
        return False
    ass_text = captions_module.generate_ass(
        clip_words, preset="word_by_word",
        colour=caption_colour or None, font=caption_font or None)
    ass_path = str(Path(str(video_path)).with_suffix(".ass"))
    tmp_path = str(Path(str(video_path)).with_name(
        Path(str(video_path)).stem + "_wbw_%s.mp4" % uuid.uuid4().hex[:8]))
    try:
        Path(ass_path).write_text(ass_text, encoding="utf-8")
        captions_module.burn_captions(str(video_path), ass_path,
                                      tmp_path)
    finally:
        try:
            Path(ass_path).unlink(missing_ok=True)
        except Exception:
            pass
    if not Path(tmp_path).is_file():
        raise RuntimeError("Word by word caption burn failed.")
    os.replace(tmp_path, str(video_path))
    return True


_SRT_TIME_RE = re.compile(
    r"^(\d+):(\d+):(\d+)[,.](\d+)\s*-->\s*"
    r"(\d+):(\d+):(\d+)[,.](\d+)$")


def _srt_seconds(hours, minutes, seconds, millis):
    return (int(hours) * 3600 + int(minutes) * 60 + int(seconds)
            + int(millis) / 1000.0)


def _fmt_srt_time(seconds):
    """Seconds (float) to SRT time HH:MM:SS,mmm."""
    total_ms = int(round(max(0.0, float(seconds)) * 1000))
    hours, rem = divmod(total_ms, 3600000)
    minutes, rem = divmod(rem, 60000)
    secs, millis = divmod(rem, 1000)
    return "%02d:%02d:%02d,%03d" % (hours, minutes, secs, millis)


def _scale_srt_file(path, speed):
    """Scale every SRT timestamp by 1/speed, in place.

    Core-engine contract (2026-12-09): the separate SRT file is NOT
    time-scaled when speed != 1.0 (burned-in ASS captions stay in
    sync, but the SRT times won't match a sped-up video). This
    scales the SRT instead of omitting it, so the CapCut file stays
    usable. Both export SRTs are clip-relative (they start near
    00:00:00), so scaling every timestamp by 1/speed is exactly
    right. Returns True when at least one timestamp was scaled,
    False when the file is missing or has no timestamps. Never
    raises: a bad SRT must not fail an otherwise good export.
    """
    try:
        speed = float(speed)
        if speed <= 0 or speed == 1.0:
            return False
        path = Path(str(path))
        if not path.is_file():
            return False
        text = path.read_text(encoding="utf-8")
    except (TypeError, ValueError, OSError):
        return False
    scaled = 0
    out_lines = []
    for line in text.splitlines():
        match = _SRT_TIME_RE.match(line.strip())
        if match:
            start = _srt_seconds(*match.groups()[:4]) / speed
            end = _srt_seconds(*match.groups()[4:]) / speed
            out_lines.append("%s --> %s" % (_fmt_srt_time(start),
                                            _fmt_srt_time(end)))
            scaled += 1
        else:
            out_lines.append(line)
    if not scaled:
        return False
    try:
        path.write_text("\n".join(out_lines) + "\n", encoding="utf-8")
    except OSError:
        return False
    return True


_SAFE_TOPIC_ERRORS = {
    "Write a topic first.",
    "FFmpeg is not installed or not on PATH.",
    "FFmpeg failed. Try again.",
    "Could not read the duration of this file.",
    "Voiceover duration is 0, cannot build video.",
    "Voiceover has no duration, cannot build video.",
    "Caption burn-in failed. Try again.",
    "FFmpeg failed. Try again with a different video.",
    "No video stream found in this file.",
    "Bundled Urdu font missing.",
    "No caption words.",
    "Word by word caption burn failed.",
}
_SAFE_TOPIC_PREFIXES = (
    "Voiceover failed",
    "Voiceover could not connect",
    "The free voice service refused",
    "No audio came back",
    "Script is too",
    "Unknown voice",
    "No material",
    "Write a script first",
    "Edge TTS is not installed",
    "Voiceover timed out",
    "FFmpeg is needed",
    "Could not list Edge TTS voices",
    "Only JPG, PNG or WebP",
    "One image",
    "One file is not a real",
    "Upload at least one image",
    "Upload the generated images",
    "Upload your own clips",
    "Cloudflare",
    "Could not reach Cloudflare",
    "Add your free Cloudflare",
    "OpenAI",
    "Gemini",
    "Add your own OpenAI",
    "Add your own Gemini",
    "Pixabay", "Coverr", "Pexels",
    "No stock", "Stock video",
    "Groq", "LLM returned",
    "Background music",
    "Unknown caption preset",
)


def _safe_topic_error(exc, stage=""):
    message = str(exc or "").strip()
    # Strip any local path / URL tail so a plain reason with a
    # path in it still reaches the user instead of generic text.
    clean = re.sub(r"\(?[A-Za-z]:\\[^\s)]+\)?", "", message)
    clean = re.sub(r"\(?/(?:home|Users|tmp|var)/[^\s)]+\)?", "", clean)
    clean = " ".join(clean.split())[:220]
    if clean in _SAFE_TOPIC_ERRORS:
        plain = clean
    elif clean.startswith(_SAFE_TOPIC_PREFIXES):
        plain = clean
    elif isinstance(exc, TimeoutError) or "timed out" in clean.lower():
        plain = "It took too long and timed out. Check internet and try again."
    elif isinstance(exc, (ConnectionError, OSError)):
        plain = "Internet ya file ka masla hua. Internet check karke dobara try karo."
    else:
        plain = ("Topic video failed [%s: %s]. Diagnostic log: "
                 "storage/voiceover-diagnostic.log"
                 % (type(exc).__name__, clean or "no detail"))
    if stage:
        advice = ""
        if "stock" in stage.lower() or "material" in stage.lower():
            advice = " Dobara try karo, ya apni background clip upload karo."
        elif "caption" in stage.lower():
            advice = " Dobara try karo."
        elif "voiceover" in stage.lower():
            advice = (" Internet check karo, laptop ki date/time "
                      "automatic rakho.")
        return "%s Step: %s%s" % (plain, stage, advice)
    if False:
        low = stage.lower()
        if "voiceover" in low:
            advice = ("Internet check karo, laptop ki date/time "
                      "automatic rakho, phir dobara try karo.")
        elif "stock" in low or "material" in low:
            advice = ("Dobara try karo, ya apni background clip "
                      "upload karke dekho.")
        else:
            advice = "Dobara try karo."
        return "Topic video failed at this step: %s %s" % (
            stage, advice)
    return plain


def _run_topic_video(job_id, topic, script, voice, llm_provider,
                     llm_key, pexels_key, pixabay_key, coverr_key,
                     stock_source, material_mode,
                     cloudflare_account_id, cloudflare_token,
                     image_provider, openai_key, gemini_key,
                     length, material_paths, captions_on,
                     caption_style="yellow highlight", clip_speed=1.0,
                     fade_in_out=False, role_voices=None,
                     voice_style="normal", preset="", reference="", image_style=""):
    """Background thread for POST /api/topic-video. Same job record
    shape as the batch job, so the existing SSE endpoint streams it
    unchanged. Keys (llm_key, pexels_key, pixabay_key, coverr_key,
    cloudflare_token, openai_key, gemini_key) live only in
    this call's arguments: they are never stored in JOBS or DRAFTS,
    never logged, and never written to any file. Never raises out
    of the thread.

    Review + approve: the pipeline renders a DRAFT into
    storage/outputs/drafts/ and the job result carries draft_id +
    status "awaiting approval" instead of a final video. The final
    export file is produced ONLY by POST /api/topic-video/approve.
    """
    current_stage = ["Starting"]
    def _set(progress, stage):
        if _is_cancelled(job_id):
            raise _JobCancelled()
        current_stage[0] = stage
        with _JOBS_LOCK:
            job = JOBS.get(job_id)
            if job is not None:
                job["progress"] = progress
                job["stage"] = stage

    def _fail(message):
        with _JOBS_LOCK:
            job = JOBS.get(job_id)
            if job is not None:
                job["done"] = True
                job["error"] = message

    try:
        _set(0.05, "Writing script...")
        if script:
            used_script = script
            script_note = "Your script was used as written."
        else:
            used_script, script_note = topic_module.generate_script(
                topic, llm_provider, llm_key, length=length)
        _set(0.15, "Finding stock video (Pixabay, then Coverr, "
                   "then Pexels)..." if material_mode == "stock"
             else "Finding material...")
        # Image prompts for this script (shown in the review
        # draft, and used by the AI image modes). A free LLM key
        # already given may improve them; templates otherwise.
        scenes, image_prompts, _prompt_note = (
            topic_module.build_image_prompts(
                topic, used_script,
                llm_provider if material_mode in
                ("ai_images", "ai_generate") else "",
                llm_key if material_mode in
                ("ai_images", "ai_generate") else "",
                style=image_style))
        weights = topic_module.scene_weights(scenes)
        if material_mode == "ai_images":
            paths = [str(path) for path in (material_paths or [])]
            if not paths:
                _fail("Upload the generated images first, then "
                      "press Generate Topic Video.")
                return
            for path in paths:
                error = topic_module.validate_image_file(path)
                if error:
                    _fail(error)
                    return
            if len(paths) < len(scenes):
                material_note = (
                    "Your %d image%s used for %d scenes; images "
                    "repeat in order where needed."
                    % (len(paths), "s" if len(paths) != 1 else "",
                       len(scenes)))
            elif len(paths) > len(scenes):
                material_note = (
                    "All %d images used, sharing the video time."
                    % len(paths))
            else:
                material_note = ("Your images used, one per scene "
                                 "(%d scenes)." % len(scenes))
        elif material_mode == "ai_generate":
            _set(0.18, "Generating AI images...")
            # Free Cloudflare by default; ChatGPT/Gemini only
            # with the user's own paid key. A Gemini script key
            # already given doubles as the Gemini image key.
            effective_gemini_key = gemini_key or (
                llm_key if llm_provider == "gemini" else "")
            paths, reason, label = topic_module.generate_ai_images(
                image_provider, image_prompts,
                cloudflare_account_id=cloudflare_account_id,
                cloudflare_token=cloudflare_token,
                openai_key=openai_key,
                gemini_key=effective_gemini_key)
            if not paths:
                _fail(reason or "AI images could not be made. "
                                "Try again.")
                return
            material_note = ("AI images from %s (%d image%s)."
                             % (label, len(paths),
                                "s" if len(paths) != 1 else ""))
        elif material_mode == "own":
            paths = [str(path) for path in (material_paths or [])
                     if Path(str(path)).is_file()]
            if not paths:
                _fail("Upload your own clips first.")
                return
            material_note = "Using your own clips."
        else:
            paths, material_note = topic_module.choose_material(
                topic, stock_source=stock_source,
                pexels_key=pexels_key, pixabay_key=pixabay_key,
                coverr_key=coverr_key, own_paths=material_paths)
            if not paths:
                _fail(material_note)
                return
        islamic_preset = preset == "islamic_hadees"
        if islamic_preset:
            # Islamic Hadees page: reverent voice, 2-3 word
            # yellow-highlight captions in the middle, soft
            # filter + low music after render (below).
            voice_style = "islamic"
            caption_style = "Yellow highlight"
            # Captions are the point of this page: never let a
            # missing/false flag silently export without them
            # (Haroon 2026-12-14: "caption nhi ahi").
            captions_on = True
        _set(0.30, "Generating voiceover (Edge, offline fallback ready)...")
        draft_id = uuid.uuid4().hex[:12]
        out_name = "%s_topic.mp4" % draft_id
        drafts_dir = STORAGE_DIR / "outputs" / "drafts"
        drafts_dir.mkdir(parents=True, exist_ok=True)
        draft_path = str(drafts_dir / out_name)
        video_path, srt_path = topic_module.make_topic_video(
            topic, used_script, voice, paths, draft_path,
            captions_on=captions_on, caption_style=caption_style,
            scene_weights=weights, role_voices=role_voices,
            voice_style=voice_style,
            caption_words_per_line=7 if islamic_preset else 8,
            caption_position="middle" if islamic_preset else "bottom",
            # 58 x5 Nastaliq multiplier in captions.py = 290px
            # nominal (~313 after the one-size fit), about 1.65x
            # the gold reference footer Haroon called perfect.
            # 72 was giant/thin/scattered (his photo 2026-12-15).
            caption_font_size=58 if islamic_preset else 48,
            reference=reference if islamic_preset else None,
            soft_filter=islamic_preset, progress=_set)
        # Clip speed + fade (second page controls): same post-process
        # as the batch export, on the draft, so the preview shows
        # exactly what approval will export. Video + audio speed up
        # together, so the voiceover stays in sync; the SRT times
        # stay in the original time base (same caveat as
        # core/export.py).
        try:
            speed = float(clip_speed)
        except (TypeError, ValueError):
            speed = 1.0
        fade_seconds = 0.5 if fade_in_out else 0.0
        if speed != 1.0 or fade_seconds > 0:
            _apply_speed_and_fade(video_path, speed, fade_seconds)
        # Retention editing by default in the AI-images path,
        # no extra steps: hook line over the first seconds,
        # end card when the user has set a logo, built-in music
        # low under the voiceover. Each step is best-effort: a
        # failure never loses the finished video. Ken Burns,
        # fade transitions and zoom pulse are in the image
        # render; captions default to word-by-word in the page.
        if islamic_preset:
            # Soft filter folded into the caption burn encode
            # (no extra full re-encode; speed 2026-12-16).
            material_note += " Soft colour filter added."
            try:
                builtin = music_module.list_builtin()
                if builtin:
                    track = music_module.resolve_builtin(
                        builtin[0]["id"])
                    music_out = str(Path(video_path).with_name(
                        "%s_music_%s.mp4"
                        % (Path(video_path).stem,
                           uuid.uuid4().hex[:8])))
                    music_module.mix_music(
                        video_path, track, music_out,
                        music_volume=0.08)
                    shutil.move(music_out, video_path)
                    material_note += " Low background music added."
            except Exception:
                pass
        if material_mode in ("ai_images", "ai_generate"):
            retention = []
            try:
                hook_text = scenes[0] if scenes else topic
                if topic_module.apply_hook_overlay(
                        video_path, hook_text,
                        seconds=topic_module.AI_IMAGE_DEFAULTS[
                            "hook_seconds"]):
                    retention.append("hook text")
            except Exception:
                pass
            try:
                logo = endcard_module.current_logo()
                if logo:
                    endcard_module.append_end_card(
                        video_path, text="", preset="pop",
                        duration=2.0, logo_path=logo)
                    retention.append("end card")
            except Exception:
                pass
            try:
                builtin = music_module.list_builtin()
                if builtin:
                    track = music_module.resolve_builtin(
                        builtin[0]["id"])
                    music_out = str(Path(video_path).with_name(
                        "%s_music_%s.mp4"
                        % (Path(video_path).stem,
                           uuid.uuid4().hex[:8])))
                    music_module.mix_music(
                        video_path, track, music_out,
                        music_volume=topic_module
                        .AI_IMAGE_DEFAULTS["music_volume"])
                    shutil.move(music_out, video_path)
                    retention.append("background music")
            except Exception:
                pass
            if retention:
                material_note += (" Retention editing added: "
                                  + ", ".join(retention) + ".")
        if speed != 1.0 and srt_path:
            # SRT times are scaled to the clip speed (see
            # _scale_srt_file) BEFORE the captions text is read, so
            # the review panel shows the scaled times.
            _scale_srt_file(str(srt_path), speed)
        captions_text = ""
        if srt_path:
            try:
                captions_text = Path(srt_path).read_text(
                    encoding="utf-8")
            except OSError:
                captions_text = ""
        with _DRAFTS_LOCK:
            DRAFTS[draft_id] = {
                "video_path": video_path,
                "srt_path": srt_path,
                "script": used_script,
                "script_note": script_note,
                "captions": captions_text,
                "approved": False,
                "final_path": None,
                "caption_style": caption_style,
                "clip_speed": speed,
                "fade_in_out": bool(fade_in_out),
            }
        _set(1.0, "Complete.")
        with _JOBS_LOCK:
            job = JOBS.get(job_id)
            if job is None:
                return
            job["done"] = True
            job["progress"] = 1.0
            job["stage"] = "Complete."
            status = ("Awaiting approval. Review the draft, "
                      "then approve to export.")
            if speed != 1.0:
                status += " SRT times scaled to the clip speed."
            job["result"] = {
                "draft_id": draft_id,
                "video_url": _media_url(video_path),
                "srt_url": _media_url(srt_path),
                "script": used_script,
                "script_note": script_note,
                "material_note": material_note,
                "image_prompts": image_prompts,
                "scenes": scenes,
                "captions": captions_text,
                "caption_style": caption_style,
                "clip_speed": speed,
                "fade_in_out": bool(fade_in_out),
                "status": status,
            }
    except Exception as exc:  # noqa: BLE001 - job must end, not hang
        # Known-safe plain messages pass through (they tell the
        # user what to fix); anything else stays generic because
        # str(exc) can contain local paths and raw library errors.
        _fail(_safe_topic_error(exc, current_stage[0]))


# ---------------------------------------------------------------------------
# Request bodies (JSON endpoints).
# ---------------------------------------------------------------------------
class VoiceoverRequest(BaseModel):
    script: str = ""
    voice: str = "en-US-AriaNeural"
    # Optional per-role voice overrides for multi-role scripts
    # ([Child] / [Man] / [Old Man] / [Woman]): {role: voice name}.
    role_voices: dict = {}
    # "normal" (default) or "islamic" (soft, slow, respectful).
    voice_style: str = "normal"
class PreviewRequest(BaseModel):
    token: str
    clip_index: int
    start_adj: str | None = ""
    end_adj: str | None = ""
    # Voice pitch + jump cuts (2026-12-12): preview mein bhi wahi
    # sunai/dikhai de jo export hoga. Default = purana behaviour.
    voice_preset: str = "original"
    jump_cuts: str = "off"
    # Captions / music / end card (2026-12-12): preview mein wahi
    # dikhe jo export hoga. Sab optional, default = feature off.
    captions_on: bool = False
    caption_style: str = "yellow highlight"
    caption_colour: str = ""
    caption_font: str = ""
    # music_track: "" = none, "builtin:<id>" = library track,
    # "uploaded:<name>" = user ki apni saved file.
    music_track: str = ""
    music_volume: float = 0.15
    end_card: bool = False
    end_card_text: str = ""
    end_card_preset: str = "pop"
    end_card_duration: float = 2.0
    colour_filter: str = "none"
    silence_removal: bool = False
    hook_effect: str = "none"
    # Blur text already in the video (old captions/title):
    # off / auto / bottom / top / top_bottom. Default off taake
    # Main/Editor purana behaviour waisa rahe; Auto Editor page
    # Auto detect bhejta hai.
    blur_text: str = "off"


class CoverPreviewRequest(BaseModel):
    token: str
    clip_index: int
    # Fraction through the clip (0 = first frame, 0.5 = middle,
    # 1 = last frame). Regenerate cycles through positions.
    position: float = 0.5
    video_size: str = "9:16 Reel - 1080x1920"


class TranscriptRequest(BaseModel):
    token: str
    transcript: str = ""


class ExportRequest(BaseModel):
    token: str
    clip_indexes: list[int] = []
    start_adj: str | None = ""
    end_adj: str | None = ""
    captions_on: bool = False
    caption_style: str = "yellow highlight"
    platform: str = "YouTube Shorts"
    photo_id: str | None = None
    photo_side: str = "Left"
    meme_tick: bool = False
    meme_choice: str = ""
    cover_tick: bool = False
    # Fraction through the clip for the cover frame (0.5 = middle);
    # the Step 4 cover preview / Regenerate button sets this so the
    # exported cover JPG matches the frame the user last saw.
    cover_position: float = 0.5
    video_size: str = "9:16 Reel - 1080x1920"
    music_id: str | None = None
    music_tick: bool = False
    music_volume: float = 0.15
    clip_speed: float = 1.0
    fade_in_out: bool = False
    # Voice pitch (original voice patli/moti, TTS nahi) aur jump
    # cuts (visible cuts, poori duration). Default off/original.
    voice_preset: str = "original"
    jump_cuts: str = "off"
    # Caption colour/font, music library, end card (2026-12-12).
    caption_colour: str = ""
    caption_font: str = ""
    music_track: str = ""
    end_card: bool = False
    end_card_text: str = ""
    end_card_preset: str = "pop"
    end_card_duration: float = 2.0
    colour_filter: str = "none"
    silence_removal: bool = False
    hook_effect: str = "none"
    # Blur text already in the video (old captions/title):
    # off / auto / bottom / top / top_bottom. Default off taake
    # Main/Editor purana behaviour waisa rahe; Auto Editor page
    # Auto detect bhejta hai.
    blur_text: str = "off"


class DownloadRequest(BaseModel):
    # Download page: one public video link (YouTube / Snapchat
    # Spotlight / TikTok / Pinterest). Validated against the same
    # strict allowlist as the main-page link box.
    url: str = ""
    # SaveFrom-style quality choice: "best", a height like "720",
    # or "mp3". Validated again in the download engine.
    format_choice: str = "best"


class BulkDownloadRequest(BaseModel):
    # Bulk mode only: public TikTok profile / YouTube channel.
    url: str = ""
    limit: int = 0  # 0 = all (Haroon chose FULL), else cap


class CropRequest(BaseModel):
    video_id: str = ""
    x: int = 0
    y: int = 0
    w: int = 0
    h: int = 0
    # Trim (seconds, crop page only): empty / null = full video.
    start: float | None = None
    end: float | None = None
    # Clean frame (2026-12-12): logo/branding hatana bina object
    # kaate. Sab fields optional hain, default = feature off, taake
    # purani requests waisi ki waisi chalein. clean_mode: "off",
    # "blur" (corner boxes, poora frame rehta hai) ya "edges"
    # (percent edges kaat kar aspect centre mein fit).
    clean_mode: str = "off"
    logo_corners: list[str] = []
    logo_size: str = "medium"
    edge_left: float = 0
    edge_right: float = 0
    edge_top: float = 0
    edge_bottom: float = 0
    # Aspect preset for "edges" mode; "custom" keeps the remaining
    # area as it is.
    clean_aspect: str = "custom"


# ---------------------------------------------------------------------------
# App.
# ---------------------------------------------------------------------------
app = FastAPI(title="Shorts Maker API")

# Local-only guard: the server binds 127.0.0.1, but any website
# the user visits could still POST to it (CSRF / DNS rebinding).
# Only our own Host values are served, and cross-site POST/DELETE
# requests are rejected. "testserver" is FastAPI TestClient's
# default host, allowed so the test suite can call the app; it
# never occurs from a real browser on this machine.
_ALLOWED_HOSTS = {"127.0.0.1:8000", "localhost:8000", "testserver"}
_ALLOWED_ORIGINS = {"http://127.0.0.1:8000", "http://localhost:8000",
                    "http://testserver"}



class SplitRequest(BaseModel):
    video_id: str = ""
    part_minutes: int = 30


@app.middleware("http")
async def _local_only_guard(request: Request, call_next):
    host = (request.headers.get("host") or "").strip().lower()
    if host not in _ALLOWED_HOSTS:
        return JSONResponse(status_code=403,
                            content={"error": "Local use only."})
    if request.method in ("POST", "DELETE", "PUT", "PATCH"):
        origin = (request.headers.get("origin") or "").strip().lower()
        if origin and origin not in _ALLOWED_ORIGINS:
            return JSONResponse(status_code=403,
                                content={"error": "Local use only."})
        fetch_site = (request.headers.get("sec-fetch-site")
                      or "").strip().lower()
        if fetch_site == "cross-site":
            return JSONResponse(status_code=403,
                                content={"error": "Local use only."})
    response = await call_next(request)
    # Cache fix (Haroon screenshot 2026-12-14): after installing an
    # update over the old version, the browser kept the OLD style.css
    # with the NEW page, so the All-tools cards rendered as plain
    # run-together links. Pages/CSS/JS must always revalidate; the
    # ?v= version in the HTML links is the second line of defence.
    path = request.url.path
    if path in ("/", "/main", "/batch", "/create", "/islamic", "/doodle",
                "/editor", "/auto-editor", "/motion", "/settings", "/history",
                "/crop", "/download") or path.endswith(
                    (".html", ".css", ".js")):
        response.headers["Cache-Control"] = "no-cache"
    return response


@app.exception_handler(Exception)
async def _unexpected_error(request: Request, exc: Exception):
    """Unexpected exceptions are JSON {"error": ...} with status 500,
    never an HTML stack trace. The message is generic on purpose:
    str(exc) can contain local file paths and raw library errors."""
    return JSONResponse(status_code=500,
                        content={"error": "Something went wrong. "
                                 "Try again."})


@app.get("/api/health")
def health():
    return {"ok": True}


@app.get("/api/config")
def config():
    """Everything the frontend needs to build its controls, copied
    straight from app.py constants (single source of truth)."""
    return {
        "platforms": list(app_module.PLATFORMS),
        "platform_rules": app_module.PLATFORM_RULES,
        "clip_durations": list(app_module.CLIP_DURATIONS),
        "transcribe_models": list(app_module.TRANSCRIBE_MODELS.keys()),
        "video_sizes": list(app_module.VIDEO_SIZES.keys()),
        "caption_styles": list(app_module.CAPTION_STYLES),
        "languages": list(app_module.LANGUAGES),
        "safe_zone_guide": app_module.SAFE_ZONE_GUIDE,
        "topic_lengths": list(topic_module.TOPIC_LENGTHS),
        "topic_length_labels": dict(topic_module.TOPIC_LENGTH_LABELS),
        "stock_sources": list(topic_module.STOCK_SOURCES),
        "music_volume": {
            "min": settings_module.MUSIC_VOLUME_MIN,
            "max": settings_module.MUSIC_VOLUME_MAX,
            "default": settings_module.MUSIC_VOLUME_DEFAULT,
        },
        "word_by_word_captions": _WORD_BY_WORD_AVAILABLE,
        "caption_colours": list(
            getattr(captions_module, "CAPTION_COLOURS", {}).keys())
        if captions_module else [],
        "caption_fonts": list(
            getattr(captions_module, "CAPTION_FONTS", []))
        if captions_module else [],
        "builtin_music": music_module.list_builtin(),
        "end_card_presets": [
            {"id": key, "label": label}
            for key, label in endcard_module.PRESET_LABELS.items()],
        "clip_speeds": list(_VALID_SPEEDS),
        "fade_seconds": 0.5,
    }


@app.get("/media/{path:path}")
def media(path: str):
    """Files from STORAGE_DIR only: outputs/*.mp4, cache/preview_*.mp4,
    videos/*.mp4. Anything outside storage, or with "..", is rejected.
    This is NOT a general file server."""
    if ".." in path.split("/") or path.startswith("/"):
        return JSONResponse(status_code=400,
                            content={"error": "Invalid media path."})
    try:
        full = (STORAGE_DIR / path).resolve()
    except (ValueError, OSError):
        return JSONResponse(status_code=400,
                            content={"error": "Invalid media path."})
    if full != STORAGE_DIR.resolve() and \
            STORAGE_DIR.resolve() not in full.parents:
        return JSONResponse(status_code=400,
                            content={"error": "Invalid media path."})
    if not full.is_file():
        return JSONResponse(status_code=404,
                            content={"error": "Not found."})
    media_type, _ = mimetypes.guess_type(str(full))
    return FileResponse(str(full),
                        media_type=media_type or "application/octet-stream")



# --- Bari file, disk kam (Haroon 2026-12-18): 4.2 GB file, 3.8 GB
# free. Use-in-place: file copy nahi hoti, wahin se use hoti hai.
_VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".m4v", ".avi",
               ".mpg", ".mpeg", ".wmv", ".flv", ".3gp", ".ts", ".mts"}


def _local_video_path(raw):
    """Paste kiya gaya local path check karo. Sirf asal video file."""
    text = (raw or "").strip().strip('"').strip("'")
    if not text:
        return None, "Pehle video ka path likho, masalan D:\\Videos\\video.mp4"
    path = Path(text).expanduser()
    try:
        path = path.resolve()
    except OSError:
        return None, "Ye path samajh nahi aaya. Sahi path likho."
    if not path.is_file():
        return None, ("Ye file nahi mili: %s. Path check karke "
                      "dobara likho." % path.name)
    if path.suffix.lower() not in _VIDEO_EXTS:
        return None, ("Ye video file nahi lagti (%s). MP4, MOV, "
                      "MKV ya WebM file chuno." % path.suffix)
    if path.stat().st_size == 0:
        return None, "Ye file khaali hai (0 bytes)."
    return path, ""


def _fmt_gb(n):
    return "%.1f GB" % (n / 1e9) if n >= 1e9 else "%.0f MB" % (n / 1e6)


def _cleanup_items(limit=15):
    """Purani exports / saved videos / uploads, size ke saath.
    Sirf storage ke andar ki files, bahar ki asal files kabhi nahi."""
    groups = [("export", app_module.OUTPUT_DIR, "Purani export"),
              ("saved_video", app_module.VIDEOS_DIR, "Saved video copy"),
              ("upload", UPLOADS_DIR, "Purani upload copy")]
    items = []
    for kind, folder, label in groups:
        try:
            files = [f for f in folder.rglob("*") if f.is_file()]
        except OSError:
            files = []
        for f in files:
            try:
                size = f.stat().st_size
            except OSError:
                continue
            if size < 1024 * 1024:
                continue
            items.append({
                "kind": kind, "label": label,
                "name": f.relative_to(folder).as_posix(),
                "size": size, "size_text": _fmt_gb(size)})
    items.sort(key=lambda x: -x["size"])
    return items[:limit]


def _disk_payload():
    try:
        free = shutil.disk_usage(str(STORAGE_DIR)).free
    except OSError:
        free = 0
    items = _cleanup_items()
    return {"free": free, "free_text": _fmt_gb(free),
            "items": items,
            "cleanup_total_text": _fmt_gb(
                sum(i["size"] for i in items))}


@app.get("/api/disk-cleanup")
def disk_cleanup():
    return _disk_payload()


@app.post("/api/disk-cleanup/delete")
def disk_cleanup_delete(kind: str = Form(""), name: str = Form("")):
    folders = {"export": app_module.OUTPUT_DIR,
               "saved_video": app_module.VIDEOS_DIR,
               "upload": UPLOADS_DIR}
    folder = folders.get(kind)
    if folder is None or not name.strip():
        return JSONResponse(status_code=400,
                            content={"error": "Galat file."})
    target = (folder / name).resolve()
    if folder.resolve() not in target.parents or not target.is_file():
        return JSONResponse(status_code=400, content={
            "error": "Ye file storage ke andar nahi, delete nahi hogi."})
    size = target.stat().st_size
    target.unlink()
    payload = _disk_payload()
    payload["message"] = ("Delete ho gayi, %s jagah khaali hui."
                          % _fmt_gb(size))
    return payload


@app.get("/api/local-browse")
def local_browse(path: str = ""):
    """Server file browser: folders + video files, copy kiye baghair
    chunnay ke liye. App sirf 127.0.0.1 par chalti hai."""
    if path.strip():
        folder = Path(path.strip().strip('"')).expanduser()
    else:
        folder = Path.home()
    try:
        folder = folder.resolve()
    except OSError:
        return JSONResponse(status_code=400,
                            content={"error": "Folder nahi mila."})
    if not folder.is_dir():
        return JSONResponse(status_code=400,
                            content={"error": "Folder nahi mila."})
    dirs, videos = [], []
    try:
        entries = sorted(folder.iterdir(),
                         key=lambda e: e.name.lower())
    except OSError:
        return JSONResponse(status_code=400, content={
            "error": "Is folder ko parh nahi sakte."})
    for entry in entries[:400]:
        try:
            if entry.is_dir() and not entry.name.startswith("."):
                dirs.append({"name": entry.name,
                             "path": str(entry)})
            elif (entry.is_file()
                  and entry.suffix.lower() in _VIDEO_EXTS):
                size = entry.stat().st_size
                videos.append({"name": entry.name,
                               "path": str(entry), "size": size,
                               "size_text": _fmt_gb(size)})
        except OSError:
            continue
    parent = str(folder.parent) if folder.parent != folder else ""
    return {"folder": str(folder), "parent": parent,
            "dirs": dirs, "videos": videos}


@app.post("/api/local-file/check")
def local_file_check(local_path: str = Form("")):
    path, err = _local_video_path(local_path)
    if err:
        return JSONResponse(status_code=400, content={"error": err})
    size = path.stat().st_size
    return {"ok": True, "name": path.name, "path": str(path),
            "size": size, "size_text": _fmt_gb(size),
            "message": ("%s (%s) wahin se use hogi, copy nahi "
                        "banegi, disk nahi bharegi."
                        % (path.name, _fmt_gb(size)))}


@app.post("/api/find-hooks", status_code=202)
def find_hooks(
    file: UploadFile | None = File(None),
    youtube_url: str = Form(""),
    saved_video: str = Form(""),
    local_path: str = Form(""),
    language: str = Form("auto"),
    captions_on: bool = Form(False),
    clip_duration: str = Form("30 seconds"),
    custom_duration: str = Form(""),
    platform: str = Form("YouTube Shorts"),
    transcribe_model: str = Form(
        app_module.AUTO_MODEL_LABEL),
    skip_transcription: bool = Form(False),
):
    """Start Find Hooks in a background thread. Returns 202 with the
    job id (which is also the state token). Progress and the final
    result come from GET /api/jobs/{job_id}/events. No file and no
    download link (YouTube / Snapchat Spotlight / TikTok /
    Pinterest, carried in the youtube_url field) is NOT
    pre-validated here:
    handle_find_hooks produces that error itself, so the message
    stays identical to the Gradio UI."""
    token = _new_token()
    saved_path = None
    use_in_place = False
    if file is not None and file.filename:
        try:
            saved_path = _save_upload(file, UPLOADS_DIR)
        except OSError as exc:
            msg = str(exc)
            if getattr(exc, "errno", None) == 28 or "disk" in msg.lower():
                return JSONResponse(status_code=507, content={
                    "error": ("Upload stopped: " + msg + " Bari file "
                              "ke liye neeche 'Use file in place' "
                              "mein us ka path likh do, copy nahi "
                              "banegi."),
                    "disk": _disk_payload()})
            return JSONResponse(status_code=400, content={
                "error": "Upload could not be saved (%s). Check "
                         "disk space and drag the file in again."
                         % type(exc).__name__})
    elif local_path.strip() and not youtube_url.strip():
        path, err = _local_video_path(local_path)
        if err:
            return JSONResponse(status_code=400,
                                content={"error": err})
        saved_path = str(path)
        use_in_place = True
    elif saved_video.strip() and not youtube_url.strip():
        # "Use in Shorts Maker" from the Download page: the video
        # is already saved in storage/videos/ (same folder the
        # Crop page lists). Only a plain filename inside that
        # folder is accepted, never a path from the client.
        saved = _crop_video_path(saved_video)
        if saved is None:
            return JSONResponse(
                status_code=400,
                content={"error": "That downloaded video was not "
                                  "found. Download it again on "
                                  "the Download page."})
        saved_path = str(saved)
    with _JOBS_LOCK:
        JOBS[token] = {"progress": 0.0, "stage": "Starting...",
                       "done": False, "result": None, "error": None,
                       "started_at": time.time()}
    thread = threading.Thread(
        target=_run_find_hooks,
        args=(token, token, saved_path, youtube_url, language,
              captions_on, clip_duration, custom_duration, platform,
              transcribe_model, skip_transcription, use_in_place),
        daemon=True)
    thread.start()
    return {"job_id": token, "token": token}


@app.post("/api/batch", status_code=202)
def batch(
    files: list[UploadFile] = File(...),
    language: str = Form("auto"),
    captions_on: bool = Form(False),
    clip_duration: str = Form("30 seconds"),
    custom_duration: str = Form(""),
    platform: str = Form("YouTube Shorts"),
    transcribe_model: str = Form(
        app_module.AUTO_MODEL_LABEL),
    skip_transcription: bool = Form(False),
):
    """Start batch Find Hooks in a background thread. Same job record
    shape as /api/find-hooks, so the existing SSE endpoint
    GET /api/jobs/{job_id}/events streams it unchanged. The final
    result is {"videos": [...]} with one entry per uploaded video;
    a failed video carries its error and never fails the batch."""
    saved_paths = []
    for upload in files or []:
        if upload is not None and upload.filename:
            saved_paths.append(_save_upload(upload, UPLOADS_DIR))
    if not saved_paths:
        return JSONResponse(
            status_code=400,
            content={"error": "Upload at least one video file."})
    job_id = _new_token()
    with _JOBS_LOCK:
        JOBS[job_id] = {"progress": 0.0, "stage": "Starting...",
                        "done": False, "result": None, "error": None,
                        "started_at": time.time()}
    options = {
        "language": language,
        "captions_on": captions_on,
        "clip_duration": clip_duration,
        "custom_duration": custom_duration or None,
        "platform": platform,
        "transcribe_model": transcribe_model,
        "skip_transcription": skip_transcription,
    }
    thread = threading.Thread(target=_run_batch,
                              args=(job_id, saved_paths, options),
                              daemon=True)
    thread.start()
    return {"job_id": job_id}


# ---------------------------------------------------------------------------
# Download page (separate page: /download). Paste a public video
# link, download it, save the MP4 or send it to the main page.
# This reuses app.py's download engine exactly (strict allowlist,
# public videos only, no login/cookies, size cap, timeouts) - the
# same code behind the main-page Step 1 link box, which keeps
# working as before. The downloaded file is moved into
# storage/videos/, the same saved-videos folder the Crop page
# lists, so "Use in Shorts Maker" and Crop can both pick it up.
# ---------------------------------------------------------------------------
def _run_download(job_id, url, service, format_choice="best"):
    """Background thread for POST /api/download. Never raises out
    of the thread; plain ValueError messages from the download
    engine pass through, anything else stays generic."""
    def _set(progress, stage):
        if _is_cancelled(job_id):
            raise _JobCancelled()
        with _JOBS_LOCK:
            job = JOBS.get(job_id)
            if job is not None:
                job["progress"] = progress
                job["stage"] = stage

    def _fail(message):
        with _JOBS_LOCK:
            job = JOBS.get(job_id)
            if job is not None:
                job["done"] = True
                job["progress"] = 1.0
                job["error"] = message

    try:
        _set(0.1, "Downloading from %s..." % service)
        dl_path, dl_info = app_module.download_video_url_info(
            url, format_choice=format_choice,
            progress=lambda frac, stage: _set(
                0.1 + 0.8 * frac, stage))
        downloaded = Path(dl_path)
        videos_dir = app_module.VIDEOS_DIR
        videos_dir.mkdir(parents=True, exist_ok=True)
        dest = videos_dir / downloaded.name
        if downloaded.resolve() != dest.resolve():
            # Same name already saved: keep both, never overwrite
            # a video an earlier project may still point at.
            if dest.exists():
                dest = videos_dir / ("%s_%s%s" % (
                    downloaded.stem, uuid.uuid4().hex[:6],
                    downloaded.suffix))
            shutil.move(str(downloaded), str(dest))
        info = {}
        try:
            info = crop_module.probe_video(str(dest))
        except (RuntimeError, ValueError, OSError):
            info = {}
        result = {
            "service": service,
            "video_id": dest.name,
            "filename": dest.name,
            "size_bytes": dest.stat().st_size,
            "duration": info.get("duration"),
            "width": info.get("width"),
            "height": info.get("height"),
            "url": _media_url(str(dest)),
            "download_url": _media_url(str(dest)),
            "is_audio": dest.suffix.lower() == ".mp3",
            "watermark_possible": bool(
                dl_info.get("watermark_possible")),
        }
    except _JobCancelled:
        _fail(CANCEL_MESSAGE)
        return
    except ValueError as exc:
        _fail(str(exc))
        return
    except Exception:  # noqa: BLE001 - job must end, not hang
        _fail("Download failed. Try again, or upload a video "
              "file instead.")
        return
    if _is_cancelled(job_id):
        try:
            Path(result["video_id"]).unlink(missing_ok=True)
        except Exception:
            pass
        _fail(CANCEL_MESSAGE)
        return
    with _JOBS_LOCK:
        job = JOBS.get(job_id)
        if job is not None:
            job["done"] = True
            job["progress"] = 1.0
            job["stage"] = "Download complete."
            job["result"] = result


@app.post("/api/download/update-ytdlp")
def update_ytdlp():
    """Update yt-dlp nightly button (no login/cookies)."""
    result = {}
    def _run():
        result.update(app_module.update_ytdlp_nightly())
    thread = threading.Thread(target=_run, daemon=True)
    thread.start(); thread.join(timeout=180)
    if thread.is_alive():
        return JSONResponse(status_code=504, content={
            "ok": False, "message": "Update mein time lag raha "
            "hai. Internet check karke dobara try karo."})
    return result


@app.post("/api/download/info")
def download_info(body: DownloadRequest):
    """SaveFrom-style step 1: thumbnail, title, duration and the
    quality choices actually available for this link. Same strict
    allowlist; plain errors. Runs in a thread so a slow site does
    not block the server."""
    url = (body.url or "").strip()
    service = app_module._download_service(url)
    if service is None:
        return JSONResponse(
            status_code=400,
            content={"error": app_module.DOWNLOAD_LINK_ERROR})
    result = {}

    def _fetch():
        try:
            result["info"] = app_module.fetch_video_info(url)
        except ValueError as exc:
            result["error"] = str(exc)
        except Exception:  # noqa: BLE001 - plain message only
            result["error"] = ("Could not read this link. Check "
                               "the link and your internet, then "
                               "try again.")

    thread = threading.Thread(target=_fetch, daemon=True)
    thread.start()
    thread.join(timeout=90)
    if thread.is_alive():
        return JSONResponse(
            status_code=504,
            content={"error": "The site is taking too long. "
                              "Check your internet and try again, "
                              "or press Download directly."})
    if "error" in result:
        return JSONResponse(status_code=400,
                            content={"error": result["error"]})
    return result["info"]


@app.post("/api/download", status_code=202)
def download_video(body: DownloadRequest):
    """Start a Download-page download in a background thread.
    The link is checked against app.py's strict allowlist first,
    so a playlist/channel/profile/board link or an unsupported
    site is refused at once with the same plain message as the
    main page. Progress and the result come from
    GET /api/jobs/{job_id}/events, like Find Hooks."""
    url = (body.url or "").strip()
    service = app_module._download_service(url)
    if service is None:
        return JSONResponse(
            status_code=400,
            content={"error": app_module.DOWNLOAD_LINK_ERROR})
    job_id = _new_token()
    with _JOBS_LOCK:
        JOBS[job_id] = {"progress": 0.0, "stage": "Starting...",
                        "done": False, "result": None, "error": None,
                        "started_at": time.time()}
    choice = str(body.format_choice or "best").strip().lower()
    if choice not in ("best", "mp3") and not (
            choice.isdigit() and 144 <= int(choice) <= 4320):
        choice = "best"
    thread = threading.Thread(target=_run_download,
                              args=(job_id, url, service, choice),
                              daemon=True)
    thread.start()
    return {"job_id": job_id, "service": service}



def _bulk_folder(service, profile):
    safe = "".join(c for c in str(profile)
                   if c.isalnum() or c in ("-", "_")) or "profile"
    folder = app_module.VIDEOS_DIR / ("%s-%s" % (
        service.lower(), safe))
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _run_bulk_download(job_id, url, limit):
    """Sequential bulk download. Skip by video id (resume),
    stop plainly on rate limit, per-video failures collected."""
    def _set(progress, stage):
        if _is_cancelled(job_id):
            raise _JobCancelled()
        with _JOBS_LOCK:
            job = JOBS.get(job_id)
            if job is not None:
                job["progress"] = progress
                job["stage"] = stage

    def _finish(result=None, error=None):
        with _JOBS_LOCK:
            job = JOBS.get(job_id)
            if job is not None:
                job["done"] = True
                job["progress"] = 1.0
                job["result"] = result
                job["error"] = error

    try:
        _set(0.02, "Reading profile videos...")
        listing = app_module.fetch_profile_videos(url)
        videos = listing["videos"]
        if limit and limit > 0:
            videos = videos[:limit]
        folder = _bulk_folder(listing["service"],
                              listing["profile"])
        manifest_path = folder / "downloaded.json"
        manifest = {}
        if manifest_path.is_file():
            try:
                manifest = json.loads(
                    manifest_path.read_text(encoding="utf-8"))
            except (ValueError, OSError):
                manifest = {}
        downloaded, skipped, failed = [], [], []
        total = len(videos)
        stopped = None
        for index, video in enumerate(videos):
            if _is_cancelled(job_id):
                raise _JobCancelled()
            vid = str(video.get("id") or "")
            existing = manifest.get(vid) if vid else None
            if existing and (folder / existing).is_file():
                skipped.append({"id": vid,
                                "title": video.get("title"),
                                "filename": existing})
                _set((index + 1) / max(total, 1),
                     "Video %d of %d: already downloaded, "
                     "skipped." % (index + 1, total))
                continue
            _set(index / max(total, 1),
                 "Downloading video %d of %d: %s" % (
                     index + 1, total,
                     (video.get("title") or "Video")[:60]))
            try:
                dl_path, dl_info = \
                    app_module.download_video_url_info(
                        video["url"], format_choice="best",
                        progress=lambda frac, stage, i=index:
                        _set((i + min(frac, 1.0)) / max(total, 1),
                             "Video %d of %d: %s" % (
                                 i + 1, total, stage)))
            except ValueError as exc:
                message = str(exc)
                failed.append({"id": vid,
                               "title": video.get("title"),
                               "error": message})
                if "limiting downloads" in message:
                    stopped = message
                    break
                continue
            src = Path(dl_path)
            safe_title = "".join(
                c for c in str(video.get("title") or "video")
                if c.isalnum() or c in (" ", "-", "_")).strip()
            safe_title = (safe_title[:60].strip() or "video")
            dest = folder / ("%s_%s%s" % (
                vid or uuid.uuid4().hex[:8], safe_title,
                src.suffix or ".mp4"))
            if dest.exists():
                dest = folder / ("%s_%s_%s%s" % (
                    vid or "video", safe_title,
                    uuid.uuid4().hex[:6], src.suffix or ".mp4"))
            shutil.move(str(src), str(dest))
            if vid:
                manifest[vid] = dest.name
                try:
                    manifest_path.write_text(
                        json.dumps(manifest),
                        encoding="utf-8")
                except OSError:
                    pass
            downloaded.append({
                "id": vid, "title": video.get("title"),
                "filename": dest.name,
                "video_id": "%s/%s" % (folder.name, dest.name),
                "size_bytes": dest.stat().st_size,
                "url": _media_url(str(dest)),
                "watermark_possible": bool(
                    dl_info.get("watermark_possible")),
            })
        result = {
            "service": listing["service"],
            "profile": listing["profile"],
            "folder": folder.name,
            "total": total,
            "downloaded": downloaded,
            "skipped": skipped,
            "failed": failed,
            "stopped_reason": stopped,
            "remaining": total - len(downloaded) - len(skipped)
            - len(failed),
        }
        _finish(result=result)
    except _JobCancelled:
        _finish(error=("Cancelled. Videos downloaded so far are "
                       "saved in the profile folder. Press Bulk "
                       "download again to continue where it "
                       "stopped."))
    except ValueError as exc:
        _finish(error=str(exc))
    except Exception:  # noqa: BLE001
        _finish(error="Bulk download failed. Try again.")


@app.post("/api/download/bulk/info")
def bulk_download_info(body: BulkDownloadRequest):
    """Step 1: count + titles, confirm before downloading."""
    url = (body.url or "").strip()
    if app_module.bulk_profile_service(url) is None:
        return JSONResponse(
            status_code=400,
            content={"error": app_module.BULK_LINK_ERROR})
    result = {}

    def _fetch():
        try:
            result["info"] = app_module.fetch_profile_videos(url)
        except ValueError as exc:
            result["error"] = str(exc)
        except Exception:  # noqa: BLE001
            result["error"] = ("Could not read this profile. "
                               "Check the link and internet.")

    thread = threading.Thread(target=_fetch, daemon=True)
    thread.start()
    thread.join(timeout=180)
    if thread.is_alive():
        return JSONResponse(
            status_code=504,
            content={"error": "The site is taking too long to "
                              "list this profile. Try again."})
    if "error" in result:
        return JSONResponse(status_code=400,
                            content={"error": result["error"]})
    return result["info"]


@app.post("/api/download/bulk", status_code=202)
def bulk_download(body: BulkDownloadRequest):
    url = (body.url or "").strip()
    if app_module.bulk_profile_service(url) is None:
        return JSONResponse(
            status_code=400,
            content={"error": app_module.BULK_LINK_ERROR})
    limit = int(body.limit or 0)
    if limit not in (0, 20, 50, 100):
        limit = 0
    job_id = _new_token()
    with _JOBS_LOCK:
        JOBS[job_id] = {"progress": 0.0, "stage": "Starting...",
                        "done": False, "result": None,
                        "error": None, "started_at": time.time()}
    thread = threading.Thread(target=_run_bulk_download,
                              args=(job_id, url, limit),
                              daemon=True)
    thread.start()
    return {"job_id": job_id}


# ---------------------------------------------------------------------------
# Second page only: free voiceover + free topic-to-video.
# The main page and Gradio app.py stay original-voice-only.
# ---------------------------------------------------------------------------
def _clean_role_voices(raw):
    """Validate a role-voice override map from the UI.

    Accepts a dict or a JSON string. Returns (clean_dict, error):
    only known roles with curated voice names survive; anything
    else is a plain error, never a crash. Empty means defaults.
    """
    if raw in (None, "", {}):
        return {}, None
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return {}, "Role voices were not understood. Try again."
    if not isinstance(raw, dict):
        return {}, "Role voices were not understood. Try again."
    clean = {}
    for role, voice in raw.items():
        if role not in voiceover_module.ROLES:
            return {}, "Unknown role: " + str(role)
        if voice in (None, "", "auto"):
            continue
        if voice not in voiceover_module.voice_names():
            return {}, "Unknown voice: " + str(voice)
        clean[role] = voice
    return clean, None


@app.get("/api/voices")
def list_voices():
    """The curated free Edge TTS voice list (hardcoded, no network),
    plus the multi-role defaults so the page can label the role
    dropdowns (Child / Man / Old Man / Woman)."""
    return {"voices": voiceover_module.list_voices(),
            "roles": [{"role": role,
                       "label": voiceover_module.ROLE_LABELS[role]}
                      for role in voiceover_module.ROLES],
            "role_defaults": {
                "ur": voiceover_module.role_voice_defaults("ur"),
                "en": voiceover_module.role_voice_defaults("en")}}


@app.post("/api/voice/test")
def voice_test(body: VoiceoverRequest):
    """2-sec voice sample with exact result (Islamic page)."""
    import asyncio
    voice = body.voice or "ur-PK-AsadNeural"
    if voice not in voiceover_module.voice_names():
        return {"ok": False, "message": "Unknown voice: " + str(voice)}
    result = asyncio.run(voiceover_module.test_voice(voice))
    if result.get("audio_path"):
        result["audio_url"] = _media_url(result.pop("audio_path"))
    else:
        result.pop("audio_path", None)
    return result


@app.post("/api/voiceover")
def voiceover(body: VoiceoverRequest):
    """Synthesise a script to MP3 with free Edge TTS (second page
    only). Runs in this request's worker thread via asyncio.run.
    Returns {"audio_url", "duration"} or {"error": ...} with HTTP
    200, so the frontend shows the message instead of a crash
    page. Synthesis needs internet; a failure says so plainly."""
    import asyncio

    error = voiceover_module.validate_script(body.script)
    if error is not None:
        return JSONResponse(status_code=400, content={"error": error})
    if body.voice not in voiceover_module.voice_names():
        return JSONResponse(status_code=400,
                            content={"error": "Unknown voice: "
                                     + str(body.voice)})
    role_voices, error = _clean_role_voices(body.role_voices)
    if error is not None:
        return JSONResponse(status_code=400, content={"error": error})
    if (body.voice_style or "normal") not in voiceover_module.VOICE_STYLES:
        return JSONResponse(
            status_code=400,
            content={"error": "Unknown voice style: "
                     + str(body.voice_style)})
    out_path = voiceover_module.new_voiceover_path()
    try:
        asyncio.run(voiceover_module.generate_role_voiceover(
            body.script, body.voice, out_path,
            role_voices=role_voices, style=body.voice_style))
    except Exception as exc:  # noqa: BLE001 - clear message, not a crash
        return {"error": str(exc)}
    try:
        duration = topic_module.get_duration(out_path)
    except Exception:
        duration = 0.0
    return {"audio_url": _media_url(out_path), "duration": duration}



@app.post("/api/topic-prompts")
def topic_prompts(
    topic: str = Form(""),
    script: str = Form(""),
    length: str = Form("long"),
    llm_provider: str = Form(""),
    llm_key: str = Form(""),
    image_style: str = Form(""),
):
    """Image prompts for a topic video, before any video is made.

    The user copies one prompt per scene to any AI platform,
    uploads the images back, and presses Generate: the app then
    makes voiceover + video by itself. The returned script is
    put in the script box by the page, so the prompts and the
    final video use the same script. Template prompts are free
    with no key; a free Groq/Gemini key already given may
    improve them. The key is used only inside this request,
    never stored, never logged.
    """
    topic = (topic or "").strip()
    if not topic and not (script or "").strip():
        return JSONResponse(
            status_code=400,
            content={"error": "Write a topic first."})
    length = (length or "long").strip().lower()
    if length not in topic_module.TOPIC_LENGTHS:
        length = "long"
    if (script or "").strip():
        used_script = script.strip()
        script_note = "Your script was used as written."
    else:
        used_script, script_note = topic_module.generate_script(
            topic, llm_provider, llm_key, length=length)
    scenes, prompts, prompt_note = topic_module.build_image_prompts(
        topic, used_script, llm_provider, llm_key, style=image_style)
    return {"script": used_script, "script_note": script_note,
            "scenes": scenes, "image_prompts": prompts,
            "prompt_note": prompt_note}


@app.post("/api/topic-video", status_code=202)
def topic_video(
    files: list[UploadFile] | None = File(None),
    topic: str = Form(""),
    script: str = Form(""),
    voice: str = Form("en-US-AriaNeural"),
    llm_provider: str = Form(""),
    llm_key: str = Form(""),
    pexels_key: str = Form(""),
    pixabay_key: str = Form(""),
    coverr_key: str = Form(""),
    stock_source: str = Form("auto"),
    material_mode: str = Form("stock"),
    cloudflare_account_id: str = Form(""),
    cloudflare_token: str = Form(""),
    image_provider: str = Form("cloudflare"),
    openai_key: str = Form(""),
    gemini_key: str = Form(""),
    length: str = Form("long"),
    captions_on: bool = Form(True),
    caption_style: str = Form("yellow highlight"),
    clip_speed: str = Form("1"),
    fade_in_out: bool = Form(False),
    role_voices: str = Form(""),
    voice_style: str = Form("normal"),
    preset: str = Form(""),
    reference: str = Form(""),
    image_style: str = Form(""),
):
    """Start a topic video in a background thread. Same job record
    shape as /api/batch, so the existing SSE endpoint
    GET /api/jobs/{job_id}/events streams it unchanged. The final
    result is a DRAFT: {"draft_id", "video_url", "srt_url",
    "script", "script_note", "material_note", "captions",
    "caption_style", "clip_speed", "fade_in_out",
    "status": "Awaiting approval..."}. The final export file is
    produced ONLY by POST /api/topic-video/approve. length is
    "short" (~15s) / "medium" (~30s) / "long" (~60s); stock_source
    is "auto" (Pixabay, then Coverr, then Pexels, then own
    clips) / "pixabay" / "coverr" / "pexels". caption_style is
    the UI label ("Word by word" burns
    the word_by_word karaoke preset); clip_speed is 0.5 / 1 / 1.5 /
    2; fade_in_out adds a 0.5 second fade at both ends.
    material_mode is "stock" (default) / "own" / "ai_images"
    (uploaded generated images) / "ai_generate" (free Cloudflare
    images). Keys (llm_key, pexels_key, pixabay_key, coverr_key,
    cloudflare_token, openai_key, gemini_key) are used ONLY
    inside this
    one request's worker thread, never stored, never logged."""
    topic = (topic or "").strip()
    if not topic:
        return JSONResponse(
            status_code=400,
            content={"error": "Write a topic first."})
    if voice not in voiceover_module.voice_names():
        return JSONResponse(
            status_code=400,
            content={"error": "Unknown voice: " + str(voice)})
    clean_role_voices, error = _clean_role_voices(role_voices)
    if error is not None:
        return JSONResponse(status_code=400, content={"error": error})
    if (voice_style or "normal") not in voiceover_module.VOICE_STYLES:
        return JSONResponse(
            status_code=400,
            content={"error": "Unknown voice style: "
                     + str(voice_style)})
    preset = (preset or "").strip().lower()
    if preset not in ("", "islamic_hadees"):
        return JSONResponse(
            status_code=400,
            content={"error": "Unknown preset: " + str(preset)})
    length = (length or "long").strip().lower()
    if length not in topic_module.TOPIC_LENGTHS:
        return JSONResponse(
            status_code=400,
            content={"error": "Unknown length: " + str(length)
                     + ". Use short, medium or long."})
    image_provider = (image_provider or "cloudflare").strip().lower()
    if image_provider not in topic_module.IMAGE_PROVIDERS:
        return JSONResponse(
            status_code=400,
            content={"error": "Unknown AI image provider: "
                     + str(image_provider) + "."})
    material_mode = (material_mode or "stock").strip().lower()
    if material_mode not in topic_module.MATERIAL_MODES:
        return JSONResponse(
            status_code=400,
            content={"error": "Unknown material option: "
                     + str(material_mode) + "."})
    stock_source = (stock_source or "auto").strip().lower()
    if stock_source not in topic_module.STOCK_SOURCES:
        return JSONResponse(
            status_code=400,
            content={"error": "Unknown stock source: "
                     + str(stock_source)
                     + ". Use auto, pixabay, coverr or pexels."})
    if script:
        error = voiceover_module.validate_script(script)
        if error is not None:
            return JSONResponse(status_code=400,
                                content={"error": error})
    try:
        speed = float(clip_speed)
    except (TypeError, ValueError):
        speed = 1.0
    if speed not in _VALID_SPEEDS:
        return JSONResponse(
            status_code=400,
            content={"error": "Clip speed must be one of %s."
                     % ", ".join(str(s) for s in _VALID_SPEEDS)})
    saved_paths = []
    for upload in files or []:
        if upload is not None and upload.filename:
            saved_paths.append(_save_upload(upload, UPLOADS_DIR))
    job_id = _new_token()
    with _JOBS_LOCK:
        JOBS[job_id] = {"progress": 0.0, "stage": "Starting...",
                        "done": False, "result": None, "error": None,
                        "started_at": time.time()}
    thread = threading.Thread(
        target=_run_topic_video,
        args=(job_id, topic, script or "", voice, llm_provider,
              llm_key, pexels_key, pixabay_key, coverr_key,
              stock_source, material_mode, cloudflare_account_id,
              cloudflare_token, image_provider, openai_key,
              gemini_key,
              length, saved_paths, captions_on,
              caption_style, speed, fade_in_out,
              clean_role_voices, voice_style, preset,
              (reference or "").strip()[:120], image_style),
        daemon=True)
    thread.start()
    return {"job_id": job_id}


class ApproveRequest(BaseModel):
    draft_id: str = ""


@app.post("/api/topic-video/approve")
def approve_topic_video(body: ApproveRequest):
    """Approve a topic-video draft and produce the final export.

    The draft video + SRT are MOVED from storage/outputs/drafts/
    to storage/outputs/ (the final export), and the draft is
    marked approved. Before approval there is no export file:
    GET /api/topic-video/drafts/{draft_id}/download answers 409
    "awaiting approval". Approving twice returns the same final
    URLs again. No auto-posting anywhere: approval only saves the
    file, it never uploads it.
    """
    draft_id = (body.draft_id or "").strip()
    # Whole approve (lookup + approved-check + rename + mark) runs
    # under one lock: two concurrent approves of the same draft
    # used to both pass the "already approved" check, then the
    # second rename failed with a 500 even though the first had
    # already exported the file.
    with _DRAFTS_LOCK:
        draft = DRAFTS.get(draft_id)
        if draft is None:
            return JSONResponse(status_code=404,
                                content={"error": "Draft not found."})
        if draft.get("approved"):
            return {
                "video_url": _media_url(draft.get("final_path")),
                "srt_url": _media_url(draft.get("final_srt_path")),
                "script": draft.get("script", ""),
                "status": "Already approved. Topic video exported.",
            }
        video_path = Path(str(draft["video_path"]))
        srt_path = draft.get("srt_path")
        final_video = STORAGE_DIR / "outputs" / video_path.name
        final_srt = None
        try:
            # shutil.move, not Path.rename: rename fails across
            # filesystems (EXDEV), move falls back to copy + delete.
            shutil.move(str(video_path), str(final_video))
        except OSError:
            return JSONResponse(
                status_code=500,
                content={"error": "Could not save the export. Try again."})
        if srt_path:
            srt_source = Path(str(srt_path))
            if srt_source.is_file():
                final_srt = STORAGE_DIR / "outputs" / srt_source.name
                try:
                    shutil.move(str(srt_source), str(final_srt))
                except OSError:
                    final_srt = None
        draft["approved"] = True
        draft["final_path"] = str(final_video)
        draft["final_srt_path"] = (str(final_srt) if final_srt else None)
    return {
        "video_url": _media_url(str(final_video)),
        "srt_url": _media_url(str(final_srt)) if final_srt else None,
        "script": draft.get("script", ""),
        "status": "Approved. Topic video exported.",
    }


@app.get("/api/topic-video/drafts/{draft_id}")
def get_topic_draft(draft_id: str):
    """One draft's review state: preview URLs, script, captions
    and whether it is approved yet. Unknown ids are a 404."""
    with _DRAFTS_LOCK:
        draft = DRAFTS.get(draft_id)
    if draft is None:
        return JSONResponse(status_code=404,
                            content={"error": "Draft not found."})
    return {
        "draft_id": draft_id,
        "video_url": _media_url(draft.get("video_path")),
        "srt_url": _media_url(draft.get("srt_path")),
        "script": draft.get("script", ""),
        "script_note": draft.get("script_note", ""),
        "captions": draft.get("captions", ""),
        "caption_style": draft.get("caption_style",
                                   "yellow highlight"),
        "clip_speed": draft.get("clip_speed", 1.0),
        "fade_in_out": draft.get("fade_in_out", False),
        "approved": bool(draft.get("approved")),
        "status": ("Approved. Topic video exported."
                   if draft.get("approved")
                   else "Awaiting approval. Review the draft, "
                        "then approve to export."),
        "final_video_url": (_media_url(draft.get("final_path"))
                            if draft.get("approved") else None),
    }


@app.get("/api/topic-video/drafts/{draft_id}/download")
def download_topic_draft(draft_id: str):
    """The export download for a topic video. Before approval this
    is NOT a file: it answers 409 with status "awaiting approval".
    After approval it serves the final exported MP4."""
    with _DRAFTS_LOCK:
        draft = DRAFTS.get(draft_id)
    if draft is None:
        return JSONResponse(status_code=404,
                            content={"error": "Draft not found."})
    if not draft.get("approved"):
        return JSONResponse(
            status_code=409,
            content={"error": "Awaiting approval. Review the draft "
                     "first, then approve to export.",
                     "status": "awaiting approval"})
    final_path = draft.get("final_path")
    if not final_path or not Path(str(final_path)).is_file():
        return JSONResponse(status_code=404,
                            content={"error": "Export file not found."})
    return FileResponse(str(final_path), media_type="video/mp4",
                        filename=Path(str(final_path)).name)



def _resolve_music_track(music_track):
    """Main page music_track value ko file path banao.

    "" = koi music nahi (None, None). "builtin:<id>" = library
    track, "uploaded:<name>" = user ki saved file. Ghalat value
    par (None, plain error). Client kabhi seedha path nahi bhejta.
    """
    value = str(music_track or "").strip()
    if not value:
        return None, None
    if value.startswith("builtin:"):
        try:
            return music_module.resolve_builtin(value[8:]), None
        except ValueError as exc:
            return None, str(exc)
    if value.startswith("uploaded:"):
        name = Path(value[9:]).name
        candidate = music_module.music_storage_dir() / name
        if (candidate.is_file()
                and candidate.suffix.lower() in music_module.MUSIC_EXTS):
            return str(candidate), None
        return None, "That music file was not found. Upload it again."
    return None, "Unknown music choice. Pick one from the list."


@app.get("/api/music")
def list_music():
    """User ki apni saved files + built-in CC0 library."""
    return {"music": music_module.list_music(),
            "builtin": music_module.list_builtin()}


@app.post("/api/music")
def upload_music(file: UploadFile = File(...)):
    """Save the user's own music file into storage/music/. A bad
    file (wrong type, no audio track) is a 400, not a crash."""
    temp_path = _save_upload(file, UPLOADS_DIR)
    # save_music keeps the source file's name, and _save_upload
    # prefixes a uuid: drop the prefix first, so the stored music
    # keeps the user's file name ("tone.mp3", not "a22a4dbc_tone.mp3").
    # The plain name is only used when it is free, so a concurrent
    # upload of the same name can never clobber this staging file.
    safe = _safe_filename(file.filename or "")
    if safe:
        plain = UPLOADS_DIR / safe
        if not plain.exists():
            try:
                Path(temp_path).rename(plain)
                temp_path = str(plain)
            except OSError:
                pass
    try:
        saved = music_module.save_music(temp_path)
    except ValueError as exc:
        return JSONResponse(status_code=400,
                            content={"error": str(exc)})
    finally:
        try:
            Path(temp_path).unlink(missing_ok=True)
        except Exception:
            pass
    name = Path(saved).name
    MUSIC[name] = saved
    return {"music": music_module.list_music(), "name": name,
            "music_id": name}


@app.get("/api/music/preview")
def preview_music(name: str = ""):
    """Stream one saved music file so the batch page can play it
    before export. Only names from GET /api/music are served, so
    no path can escape storage/music/ (no "..", no separators).
    Unknown names are a 404."""
    safe = (name or "").strip()
    if (not safe or "/" in safe or "\\" in safe or ".." in safe
            or safe not in music_module.list_music()):
        return JSONResponse(status_code=404,
                            content={"error": "Music file not found."})
    path = music_module.music_storage_dir() / safe
    if not path.is_file():
        return JSONResponse(status_code=404,
                            content={"error": "Music file not found."})
    media_type, _ = mimetypes.guess_type(str(path))
    return FileResponse(str(path),
                        media_type=media_type or "audio/mpeg")


@app.get("/api/music/library/preview")
def preview_builtin_music(track_id: str = ""):
    """Built-in track sunne ke liye stream karo (export se pehle)."""
    try:
        path = music_module.resolve_builtin(track_id)
    except ValueError:
        return JSONResponse(status_code=404,
                            content={"error": "Music track not found."})
    return FileResponse(path, media_type="audio/mpeg")


@app.get("/api/endcard/logo")
def get_endcard_logo():
    """Saved end-card logo ki info (preview ke liye)."""
    path = endcard_module.current_logo()
    return {"logo": Path(path).name if path else None,
            "logo_url": "/api/endcard/logo/preview" if path else None}


@app.post("/api/endcard/logo")
def upload_endcard_logo(file: UploadFile = File(...)):
    """End-card logo save karo; purana logo badal jata hai."""
    temp_path = _save_upload(file, UPLOADS_DIR)
    try:
        saved = endcard_module.save_logo(temp_path)
    except ValueError as exc:
        return JSONResponse(status_code=400,
                            content={"error": str(exc)})
    finally:
        try:
            Path(temp_path).unlink(missing_ok=True)
        except Exception:
            pass
    return {"logo": Path(saved).name,
            "logo_url": "/api/endcard/logo/preview"}


@app.get("/api/endcard/logo/preview")
def preview_endcard_logo():
    path = endcard_module.current_logo()
    if not path:
        return JSONResponse(status_code=404,
                            content={"error": "No logo saved."})
    media_type, _ = mimetypes.guess_type(path)
    return FileResponse(path, media_type=media_type or "image/png")


@app.delete("/api/endcard/logo")
def delete_endcard_logo():
    return {"removed": endcard_module.remove_logo()}


# ---------------------------------------------------------------------------
# Second page only: settings import / export (core/settings.py).
# A backup never contains a key: core/settings.py strips any
# key/token/secret/password field before it leaves the server.
# ---------------------------------------------------------------------------
@app.get("/api/settings/export")
def export_settings_defaults():
    """Download the default settings as JSON. The file carries
    only known settings fields plus "app" / "settings_version"
    metadata - no keys, ever. To export the CURRENT page
    settings, POST them to this same path instead."""
    payload = settings_module.export_settings(
        settings_module.DEFAULT_SETTINGS)
    return JSONResponse(
        content=payload,
        headers={"Content-Disposition":
                 'attachment; filename="shorts-maker-settings.json"'})


@app.post("/api/settings/export")
async def export_settings_current(request: Request):
    """Download the settings the page sends, cleaned first: only
    known fields with valid values survive, and any key-like
    field is stripped. The browser POSTs its current control
    values here and downloads the response as
    shorts-maker-settings.json."""
    try:
        body = await request.json()
    except Exception:
        return JSONResponse(status_code=400,
                            content={"error": "Send JSON settings."})
    payload = settings_module.export_settings(body)
    return JSONResponse(
        content=payload,
        headers={"Content-Disposition":
                 'attachment; filename="shorts-maker-settings.json"'})


class KeyTestRequest(BaseModel):
    provider: str = ""
    key: str = ""
    account_id: str = ""


@app.post("/api/settings/test-key")
def test_settings_key(body: KeyTestRequest):
    """Test one API key from the Settings page (Haroon
    2026-12-15: test karke batao sai hai ya nahi). The key is
    used only inside this one validation call to its own
    provider, never stored, logged, or echoed back. The
    Host/Origin guard middleware covers this POST like every
    other write."""
    return topic_module.test_api_key(
        body.provider, body.key, account_id=body.account_id)


@app.post("/api/settings/import")
async def import_settings(request: Request):
    """Apply an imported settings file. Accepts the flat export
    dict or a {"settings": {...}} wrapper. Returns the settings
    that were applied, plus the keys that were ignored (unknown,
    invalid, or key-like - a key can never sneak back in through
    an edited backup file). Nothing is stored server-side: the
    browser applies the returned settings to its controls."""
    try:
        body = await request.json()
    except Exception:
        return JSONResponse(status_code=400,
                            content={"error": "Send JSON settings."})
    applied = settings_module.import_settings(body)
    raw = body if isinstance(body, dict) else {}
    if isinstance(raw.get("settings"), dict):
        raw = raw["settings"]
    ignored = sorted(
        k for k in (raw or {})
        if k not in applied and k not in ("app", "settings_version"))
    return {"settings": applied, "ignored": ignored}


def _eta_seconds(progress, elapsed):
    """Rough remaining seconds from the measured progress rate.

    Haroon 2026-12-15 (Find Hooks slow): progress must show how
    long is left, not just a bar. Rate-based only: no estimate
    until 5% is done (early ticks are download/probe noise), and
    none once effectively complete. Returns int seconds or None.
    """
    try:
        progress = float(progress)
        elapsed = float(elapsed)
    except (TypeError, ValueError):
        return None
    if progress < 0.05 or progress >= 0.99 or elapsed < 3:
        return None
    return int(elapsed / progress * (1.0 - progress))


@app.post("/api/jobs/{job_id}/cancel")
def job_cancel(job_id: str):
    """Cancel a running task (Haroon: "cancel ka option bhi do").
    Sets the cooperative flag; the worker stops at its next
    progress tick and partial results are discarded. The page
    returns to ready state at once and can re-run immediately.
    Host/Origin guard middleware applies to this POST."""
    with _JOBS_LOCK:
        job = JOBS.get(job_id)
        if job is None:
            return {"done": True, "error": "Unknown job."}
        if not job.get("done"):
            job["cancelled"] = True
            job["done"] = True
            job["error"] = CANCEL_MESSAGE
            job["stage"] = "Cancelled."
    return {"done": True, "cancelled": True,
            "error": CANCEL_MESSAGE}


@app.get("/api/jobs/{job_id}/events")
async def job_events(job_id: str):
    """Server-Sent Events for one Find Hooks job. Yields
    {"progress", "stage"} whenever they change, then one final
    {"done": true, "result": {...}} or {"done": true, "error": "..."}
    and ends the stream. Unknown job ids end immediately with an
    error event. The stream stays open for very long jobs (a
    2-hour video transcription); the heartbeat keeps it alive."""
    headers = {"Cache-Control": "no-cache",
               "X-Accel-Buffering": "no",
               "Connection": "keep-alive"}

    async def _generate():
        import asyncio

        # Haroon 2026-12-14: a 1.5-hour video ran about an hour,
        # then the page showed a "30 minute" message and stopped.
        # That was this deadline declaring failure while the job
        # was still working. Long videos are supported now, so
        # the stream cap is 6 hours, far past any real job.
        deadline = time.time() + 6 * 60 * 60
        last_sent = (None, None)
        last_beat = time.time()
        while time.time() < deadline:
            with _JOBS_LOCK:
                job = JOBS.get(job_id)
                snapshot = dict(job) if job is not None else None
            if snapshot is None:
                yield ('data: %s\n\n'
                       % json.dumps({"done": True,
                                     "error": "Unknown job."}))
                return
            if snapshot["done"]:
                if snapshot.get("error"):
                    payload = {"done": True, "error": snapshot["error"]}
                else:
                    payload = {"done": True, "result": snapshot["result"]}
                yield 'data: %s\n\n' % json.dumps(payload)
                return
            current = (snapshot.get("progress"), snapshot.get("stage"))
            # Heartbeat + elapsed (Haroon 2026-12-13: URL Find
            # Hooks "video nhi bnti", upload "bhuut time"): during
            # a long download/transcription the progress value can
            # sit unchanged for minutes. Sending nothing let the
            # browser drop the stream and the page declared
            # failure while the job was still running. Send an
            # update at least every 5 seconds with elapsed time,
            # so the page always shows it is alive and working.
            if current != last_sent or time.time() - last_beat >= 5:
                last_sent = current
                last_beat = time.time()
                started = snapshot.get("started_at") or time.time()
                elapsed = int(time.time() - started)
                yield ('data: %s\n\n'
                       % json.dumps({
                           "progress": current[0],
                           "stage": current[1],
                           "elapsed": elapsed,
                           "eta": _eta_seconds(current[0], elapsed)}))
            await asyncio.sleep(0.25)
        yield ('data: %s\n\n'
               % json.dumps({"done": True,
                             "error": "Job timed out after 6 hours."}))

    return StreamingResponse(_generate(), media_type="text/event-stream",
                             headers=headers)


@app.get("/api/jobs/{job_id}")
def job_status(job_id: str):
    """Polling fallback for one job (same payload as the SSE
    stream). The pages switch to polling if the event stream
    drops, instead of declaring failure while the job is still
    running (Haroon 2026-12-13)."""
    with _JOBS_LOCK:
        job = JOBS.get(job_id)
        snapshot = dict(job) if job is not None else None
    if snapshot is None:
        return {"done": True, "error": "Unknown job."}
    if snapshot["done"]:
        if snapshot.get("error"):
            return {"done": True, "error": snapshot["error"]}
        return {"done": True, "result": snapshot["result"]}
    started = snapshot.get("started_at") or time.time()
    elapsed = int(time.time() - started)
    return {"progress": snapshot.get("progress"),
            "stage": snapshot.get("stage"),
            "elapsed": elapsed,
            "eta": _eta_seconds(snapshot.get("progress"), elapsed)}


@app.post("/api/preview")
def preview(body: PreviewRequest):
    """Cut the selected clip with FFmpeg and return its /media/ URL.
    The preview player shows ONLY that clip, never the whole video."""
    state = STATES.get(body.token)
    if state is None:
        return JSONResponse(
            status_code=404,
            content={"error": "Project not found. Run Find Hooks first."})
    candidates = state.get("candidates") or []
    if body.clip_index < 0 or body.clip_index >= len(candidates):
        return JSONResponse(status_code=400,
                            content={"error": "Invalid clip index."})
    label = _clip_label(candidates[body.clip_index], body.clip_index)
    music_path, music_error = _resolve_music_track(body.music_track)
    if music_error:
        return JSONResponse(status_code=200,
                            content={"error": music_error})
    try:
        music_volume = float(body.music_volume)
    except (TypeError, ValueError):
        music_volume = music_module.MUSIC_VOLUME
    music_volume = max(0.05, min(0.30, music_volume))
    # Blur text: purana text pehle blur, hamare captions baad
    # mein burn — warna naye captions bhi blur ho jayenge.
    try:
        blur_mode = text_blur_module.normalise_mode(body.blur_text)
    except ValueError as exc:
        return JSONResponse(status_code=200, content={"error": str(exc)})
    shown, note = app_module.handle_preview_clip(
        state, [label], body.start_adj, body.end_adj,
        voice_preset=body.voice_preset, jump_cuts=body.jump_cuts,
        captions_on=body.captions_on and blur_mode == "off" and not body.silence_removal,
        caption_style=body.caption_style,
        caption_colour=body.caption_colour,
        caption_font=body.caption_font,
        music_path=music_path, music_volume=music_volume,
        end_card=body.end_card, end_card_text=body.end_card_text,
        end_card_preset=body.end_card_preset,
        end_card_duration=body.end_card_duration)
    if shown is None:
        return JSONResponse(status_code=200,
                            content={"error": note or "Preview failed."})
    path = _unwrap(shown)
    try:
        _apply_colour_filter(path, body.colour_filter)
        if blur_mode != "off":
            text_blur_module.apply_text_blur(path, blur_mode)
            if body.captions_on and not body.silence_removal:
                clip = dict(candidates[body.clip_index])
                for key, adj in (("start", body.start_adj),
                                 ("end", body.end_adj)):
                    try:
                        clip[key] = float(adj)
                    except (TypeError, ValueError):
                        pass
                app_module._burn_preview_captions(
                    path, clip, state.get("words", []),
                    body.caption_style, body.caption_colour,
                    body.caption_font)
        if body.silence_removal:
            _removed, keeps = effects_module.remove_silences_with_map(path)
            if body.captions_on:
                clip = dict(candidates[body.clip_index])
                for key, adj in (("start", body.start_adj),
                                 ("end", body.end_adj)):
                    try:
                        clip[key] = float(adj)
                    except (TypeError, ValueError):
                        pass
                _burn_captions_remapped(
                    path, state, clip, keeps, body.caption_style,
                    body.caption_colour, body.caption_font,
                    word_by_word=("word by word" in str(
                        body.caption_style or "").lower()))
        effects_module.apply_hook_effect(path, body.hook_effect)
    except RuntimeError as exc:
        return JSONResponse(status_code=200, content={"error": str(exc)})
    url = _media_url(path)
    if url is None:
        return JSONResponse(status_code=200,
                            content={"error": "Preview failed."})
    return {"preview_url": url, "note": note}


@app.post("/api/cover-preview")
def cover_preview(body: CoverPreviewRequest):
    """Generate the cover JPG for the selected clip at the given
    position (fraction through the clip) and return its /media/
    URL, so Step 4 can preview it and Regenerate can try another
    frame before export. Unique filename per call: the browser
    must never show a cached older preview."""
    state = STATES.get(body.token)
    if state is None:
        return JSONResponse(
            status_code=404,
            content={"error": "Project not found. Run Find Hooks first."})
    candidates = state.get("candidates") or []
    if body.clip_index < 0 or body.clip_index >= len(candidates):
        return JSONResponse(status_code=400,
                            content={"error": "Invalid clip index."})
    try:
        position = float(body.position)
    except (TypeError, ValueError):
        position = -1.0
    if not (0.0 <= position <= 1.0):
        return JSONResponse(
            status_code=400,
            content={"error": "Cover position must be between 0 and 1."})
    out_dir = app_module.OUTPUT_DIR
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / ("cover_preview_%s.jpg" % uuid.uuid4().hex[:8])
    try:
        app_module.export_thumbnail(
            state["video"], candidates[body.clip_index], out_path,
            video_size=body.video_size, position=position)
    except ValueError as exc:
        return JSONResponse(status_code=200,
                            content={"error": str(exc)})
    url = _media_url(out_path)
    if url is None:
        return JSONResponse(status_code=200,
                            content={"error": "Cover preview failed."})
    return {"cover_url": url, "position": position}


@app.post("/api/transcript")
def save_transcript(body: TranscriptRequest):
    """Save the edited transcript text (SRT uses the edited text).
    Word timestamps stay as transcribed."""
    state = STATES.get(body.token)
    if state is None:
        return JSONResponse(
            status_code=404,
            content={"error": "Project not found. Run Find Hooks first."})
    new_state, note = app_module.handle_save_transcript(
        state, body.transcript)
    if new_state is not None:
        # The edited words must replace the stored state, or
        # export/captions/SRT keep using the old transcript.
        STATES[body.token] = new_state
    return {"message": note}


@app.post("/api/photo")
def upload_photo(file: UploadFile = File(...)):
    """Optional photo for one side of the frame. Stored server-side
    under a photo_id; the export call references the id, never a path.
    Images only (.jpg / .jpeg / .png)."""
    safe = _safe_filename(file.filename or "")
    if not safe or Path(safe).suffix.lower() not in {".jpg", ".jpeg",
                                                     ".png"}:
        return JSONResponse(
            status_code=400,
            content={"error": "Only .jpg, .jpeg and .png photos are allowed."})
    photo_id = _new_token()
    PHOTOS[photo_id] = _save_upload(file, UPLOADS_DIR)
    return {"photo_id": photo_id, "name": safe}


@app.get("/api/memes")
def get_memes():
    return {"memes": app_module.list_memes()}


@app.post("/api/memes")
def upload_meme(file: UploadFile = File(...)):
    """Save a meme video into meme-storage/ via app_module.handle_upload_meme.
    The file is staged in cache/uploads first because the handler
    takes a filesystem path, not an upload object. Its Gradio dropdown
    update (first return value) is ignored here. The uuid prefix
    _save_upload adds is stripped first (same as /api/music): without
    this the handler saw the prefixed name, so its "already in
    meme-storage" check never matched and every re-upload saved a
    second copy under a new uuid name."""
    temp_path = _save_upload(file, UPLOADS_DIR)
    safe = _safe_filename(file.filename or "")
    if safe:
        plain = UPLOADS_DIR / safe
        if not plain.exists():
            try:
                Path(temp_path).rename(plain)
                temp_path = str(plain)
            except OSError:
                pass
    try:
        _update, note = app_module.handle_upload_meme(temp_path)
    finally:
        try:
            Path(temp_path).unlink(missing_ok=True)
        except Exception:
            pass
    return {"memes": app_module.list_memes(), "note": note}


@app.post("/api/export")
def export(body: ExportRequest):
    """Export the selected clips. Expected user errors (no clips,
    clip too short, FFmpeg failure) come back as {"error": ...} with
    HTTP 200, so the frontend shows them in the status box instead
    of a crash page. Only unknown tokens are a 404."""
    state = STATES.get(body.token)
    if state is None:
        return JSONResponse(
            status_code=404,
            content={"error": "Project not found. Run Find Hooks first."})
    candidates = state.get("candidates") or []
    selected = []
    for idx in body.clip_indexes:
        if 0 <= idx < len(candidates):
            selected.append(_clip_label(candidates[idx], idx))
    photo_path = None
    if body.photo_id:
        photo_path = PHOTOS.get(body.photo_id)
    music_path = None
    music_tick = bool(body.music_tick)
    if str(body.music_track or "").strip():
        # Main page choice: library track ya uploaded file. Yeh
        # legacy music_id/music_tick (second page) se upar hai.
        music_path, music_error = _resolve_music_track(body.music_track)
        if music_error:
            return {"error": music_error}
        music_tick = music_path is not None
    if body.music_id and music_path is None:
        music_path = MUSIC.get(body.music_id)
        if music_path is None:
            # Server restarted after the upload: the file is still
            # in storage/music/, resolve it from there by name.
            candidate = (music_module.music_storage_dir()
                         / Path(str(body.music_id)).name)
            if (candidate.is_file() and candidate.suffix.lower()
                    in music_module.MUSIC_EXTS):
                music_path = str(candidate)
                MUSIC[body.music_id] = music_path
    # Caption style "Word by word": app.py's CAPTION_STYLE_MAP has no
    # such entry, so handle_export would silently fall back to yellow
    # highlight. When the word_by_word preset exists in
    # core/captions.py, export WITHOUT burned captions here and burn
    # them server-side afterwards instead (see
    # _burn_word_by_word_captions). Any other style goes through
    # handle_export unchanged.
    if body.captions_on and captions_module is not None:
        try:
            captions_module.parse_colour(body.caption_colour or None)
            captions_module.validate_font(body.caption_font or None)
        except ValueError as exc:
            return {"error": str(exc)}
    try:
        blur_mode = text_blur_module.normalise_mode(body.blur_text)
    except ValueError as exc:
        return {"error": str(exc)}
    word_by_word = (
        bool(body.captions_on)
        and " ".join(str(body.caption_style or "").split())
            .strip().lower() == "word by word"
        and _WORD_BY_WORD_AVAILABLE)
    # Clip speed + fade: handle_export has no such params, so they
    # are applied to the exported file afterwards (see
    # _apply_speed_and_fade). An invalid speed is a user error.
    try:
        clip_speed = float(body.clip_speed)
    except (TypeError, ValueError):
        clip_speed = 1.0
    if clip_speed not in _VALID_SPEEDS:
        return {"error": "Clip speed must be one of %s."
                % ", ".join(str(s) for s in _VALID_SPEEDS)}
    fade_seconds = 0.5 if body.fade_in_out else 0.0
    # Music volume (second page slider, 0.05-0.30, default 0.15).
    # handle_export mixes at a fixed 0.15, so the slider value
    # reaches the export one of two ways: when handle_export
    # accepts a music_volume kwarg it is passed straight through;
    # otherwise the export runs WITHOUT music and this endpoint
    # mixes it afterwards at the slider volume with
    # core/music.py mix_music. Either way the exported file
    # carries the slider volume, never a second 0.15 mix on top.
    try:
        music_volume = float(body.music_volume)
    except (TypeError, ValueError):
        music_volume = music_module.MUSIC_VOLUME
    music_volume = max(0.05, min(0.30, music_volume))
    music_mix_after = False
    if music_tick and music_path:
        error = music_module.validate_music(music_path)
        if error is not None:
            return {"error": "Background music: " + error}
        music_mix_after = not _HANDLE_EXPORT_ACCEPTS_MUSIC_VOLUME
    export_kwargs = {}
    if _HANDLE_EXPORT_ACCEPTS_MUSIC_VOLUME:
        export_kwargs["music_volume"] = music_volume
    # Cover frame position from the Step 4 preview (fraction
    # through the clip); anything invalid falls back to the middle.
    try:
        cover_position = float(body.cover_position)
    except (TypeError, ValueError):
        cover_position = 0.5
    if not (0.0 <= cover_position <= 1.0):
        cover_position = 0.5
    exports = []
    (video, srt, status, titles, cover) = app_module.handle_export(
        state, selected, body.start_adj, body.end_adj,
        body.captions_on and not word_by_word and blur_mode == "off" and not body.silence_removal,
        body.caption_style,
        body.platform,
        photo_path, body.photo_side, body.meme_tick, body.meme_choice,
        body.cover_tick, body.video_size,
        music_tick=(music_tick and not music_mix_after),
        music_path=(music_path if not music_mix_after else None),
        cover_position=cover_position,
        # Pitch handle_export ke andar music mix se pehle lagti hai,
        # is liye server-side music mix par bhi pitch nahi lagti.
        voice_preset=body.voice_preset, jump_cuts=body.jump_cuts,
        caption_colour=body.caption_colour,
        caption_font=body.caption_font,
        end_card=body.end_card, end_card_text=body.end_card_text,
        end_card_preset=body.end_card_preset,
        end_card_duration=body.end_card_duration,
        exports_out=exports,
        **export_kwargs)
    if isinstance(status, str) and status.startswith("Error:"):
        return {"error": status}
    # Per-clip exports: every selected clip gets its own video,
    # SRT and cover, and the post-steps below (word-by-word burn,
    # speed/fade, music) run on EACH clip, not only the first.
    # The flat video_url/srt_url/cover_url fields stay for older
    # clients and always describe the first clip.
    if not exports and _unwrap(video):
        exports = [{"clip_index": body.clip_indexes[0]
                    if body.clip_indexes else 0,
                    "video": _unwrap(video), "srt": _unwrap(srt),
                    "cover": _unwrap(cover)}]
    if word_by_word and exports and blur_mode == "off" and not body.silence_removal:
        burned_any = False
        for item in exports:
            idx = item.get("clip_index")
            if idx is None or not (0 <= idx < len(candidates)):
                continue
            clip = dict(candidates[idx])
            if item.get("start") is not None:
                clip["start"] = item["start"]
                clip["end"] = item["end"]
            try:
                burned = _burn_word_by_word_captions(
                    str(item["video"]), state, clip,
                    caption_colour=body.caption_colour,
                    caption_font=body.caption_font)
            except RuntimeError as exc:
                return {"error": str(exc)}
            burned_any = burned_any or burned
        if burned_any:
            status = re.sub(
                r"Captions [^.]*\.",
                "Captions burned in (Word by word).",
                status or "", count=1)
    if exports and blur_mode != "off":
        # Purana text blur pehle, hamare captions us ke baad —
        # naye captions saaf rahenge. Word-by-word upar already
        # burn ho chuka hota to wo bhi blur hota, is liye blur
        # mode mein captions yahin burn hote hain.
        for item in exports:
            try:
                text_blur_module.apply_text_blur(
                    str(item["video"]), blur_mode)
            except RuntimeError as exc:
                return {"error": str(exc)}
            if body.captions_on and not body.silence_removal:
                idx = item.get("clip_index")
                if idx is None or not (0 <= idx < len(candidates)):
                    continue
                clip = dict(candidates[idx])
                if item.get("start") is not None:
                    clip["start"] = item["start"]
                    clip["end"] = item["end"]
                try:
                    if word_by_word:
                        _burn_word_by_word_captions(
                            str(item["video"]), state, clip,
                            caption_colour=body.caption_colour,
                            caption_font=body.caption_font)
                    else:
                        app_module._burn_preview_captions(
                            str(item["video"]), clip,
                            state.get("words", []),
                            body.caption_style, body.caption_colour,
                            body.caption_font)
                except RuntimeError as exc:
                    return {"error": str(exc)}
        status = ((status or "") + " Purana text blur kar diya.")
    if exports and str(body.colour_filter or "none").lower() != "none":
        for item in exports:
            try:
                _apply_colour_filter(str(item["video"]), body.colour_filter)
            except RuntimeError as exc:
                return {"error": str(exc)}
    if exports and (body.silence_removal or str(body.hook_effect or "none") != "none"):
        for item in exports:
            try:
                if body.silence_removal:
                    _removed, keeps = effects_module.remove_silences_with_map(
                        str(item["video"]))
                    if body.captions_on:
                        idx = item.get("clip_index")
                        if idx is not None and 0 <= idx < len(candidates):
                            clip = dict(candidates[idx])
                            if item.get("start") is not None:
                                clip["start"] = item["start"]
                                clip["end"] = item["end"]
                            _burn_captions_remapped(
                                str(item["video"]), state, clip, keeps,
                                body.caption_style, body.caption_colour,
                                body.caption_font,
                                word_by_word=word_by_word)
                effects_module.apply_hook_effect(str(item["video"]), body.hook_effect)
            except RuntimeError as exc:
                return {"error": str(exc)}
        if body.silence_removal and body.captions_on:
            status = ((status or "") + " Silence removed, captions re-synced to the voice.")
    if exports and (clip_speed != 1.0 or fade_seconds > 0):
        scaled_any = False
        for item in exports:
            try:
                _apply_speed_and_fade(str(item["video"]), clip_speed,
                                      fade_seconds)
            except RuntimeError as exc:
                return {"error": str(exc)}
            if clip_speed != 1.0 and item.get("srt"):
                if _scale_srt_file(str(item["srt"]), clip_speed):
                    scaled_any = True
        if scaled_any:
            status = ((status or "")
                      + " SRT times scaled to the clip speed.")
    if music_mix_after and exports:
        for item in exports:
            mixed_path = Path(str(item["video"])).with_name(
                Path(str(item["video"])).stem
                + "_music_%s.mp4" % uuid.uuid4().hex[:8])
            try:
                music_module.mix_music(str(item["video"]), music_path,
                                       str(mixed_path),
                                       music_volume=music_volume)
            except RuntimeError as exc:
                return {"error": str(exc)}
            os.replace(str(mixed_path), str(item["video"]))
        status = ((status or "")
                  + " Background music added (quiet, under the "
                    "original voice).")
    exports_payload = [{
        "clip_index": item.get("clip_index"),
        "video_url": _media_url(item.get("video")),
        "srt_url": _media_url(item.get("srt")),
        "cover_url": _media_url(item.get("cover")),
    } for item in exports]
    first = exports_payload[0] if exports_payload else {}
    return {
        "video_url": first.get("video_url")
        or _media_url(_unwrap(video)),
        "srt_url": first.get("srt_url"),
        "cover_url": first.get("cover_url"),
        "exports": exports_payload,
        "status": status,
        "titles": _unwrap(titles) or "",
    }



# --- Editor page (Haroon 2026-12-15): his own clips, edited
# directly with the same Step 2/3 pipeline, no Find Hooks. The
# clip becomes a one-candidate state so /api/preview, /api/export,
# /api/transcript, photo/meme/music/end-card all reuse unchanged.
@app.post("/api/editor/open")
def editor_open(file: UploadFile | None = File(None),
                saved_video: str = Form(""),
                local_path: str = Form("")):
    if file is not None and file.filename:
        path = _save_upload(file, UPLOADS_DIR)
    elif local_path.strip():
        found, err = _local_video_path(local_path)
        if err:
            return JSONResponse(status_code=400,
                                content={"error": err})
        path = str(found)
    elif saved_video.strip():
        saved = _crop_video_path(saved_video)
        if saved is None:
            return JSONResponse(status_code=400, content={
                "error": "That saved video was not found."})
        path = str(saved)
    else:
        return JSONResponse(status_code=400, content={
            "error": "Choose a clip first."})
    duration = _probe_duration(path)
    if not duration or duration <= 0:
        return JSONResponse(status_code=400, content={
            "error": "Could not read this clip. Try an MP4 video."})
    token = _new_token()
    STATES[token] = {
        "video": str(path), "words": [], "transcript": "",
        "candidates": [{"start": 0.0, "end": float(duration),
                        "score": 100, "reason": "Your clip"}],
    }
    return {"token": token, "duration": float(duration),
            "video_url": _media_url(path),
            "name": Path(str(path)).name}


@app.post("/api/editor/transcribe", status_code=202)
def editor_transcribe(token: str = Form(""),
                      language: str = Form("auto")):
    """Transcribe the editor clip for captions/SRT/titles. Paste
    text path uses /api/transcript instead."""
    state = STATES.get(token)
    if state is None:
        return JSONResponse(status_code=404, content={
            "error": "Clip not found. Upload it again."})

    def work(_set):
        _set(0.1, "Listening to your clip...")
        duration = _probe_duration(state["video"])
        model = app_module.resolve_model_size(None, duration)
        result = app_module.core_transcribe.transcribe_video(
            state["video"], language=language or "auto",
            model_size=model)
        if not result.get("ok"):
            raise ValueError(result.get("error")
                             or "Could not hear words in this clip.")
        words = [{"start": float(w["start"]), "end": float(w["end"]),
                  "text": str(w["word"])}
                 for w in result.get("words", [])]
        state["words"] = words
        state["transcript"] = " ".join(w["text"] for w in words)
        return {"transcript": state["transcript"],
                "words": len(words)}
    return _start_job(work)


@app.get("/api/editor/saved-videos")
def editor_saved_videos():
    VIDEOS_DIR.mkdir(parents=True, exist_ok=True)
    names = sorted(p.name for p in VIDEOS_DIR.iterdir()
                   if p.is_file())
    return {"videos": names}


def _activity_cleared_at():
    """Watermark for Clear activity (Haroon 2026-12-15): entries at
    or before this time are hidden. Nothing is ever deleted -
    saved projects, exports and videos stay exactly as they are."""
    try:
        data = json.loads((STORAGE_DIR / "activity_cleared.json")
                          .read_text(encoding="utf-8"))
        return float(data.get("cleared_at") or 0)
    except (OSError, ValueError, AttributeError):
        return 0.0


@app.post("/api/activity/clear")
def clear_activity():
    """Hide current activity entries. Only the list is cleared;
    projects/videos/files are never touched. New activity after
    this moment shows again."""
    STORAGE_DIR.mkdir(parents=True, exist_ok=True)
    (STORAGE_DIR / "activity_cleared.json").write_text(
        json.dumps({"cleared_at": time.time()}), encoding="utf-8")
    return {"message": "Activity cleared. Saved projects and "
                       "videos are safe."}


@app.get("/api/activity")
def activity():
    """Dashboard activity (Haroon 2026-12-14): what is running now
    and what happened recently, from real local data only.
    Entries older than the clear watermark are hidden."""
    running = []
    with _JOBS_LOCK:
        for job in JOBS.values():
            if not job.get("done"):
                running.append({
                    "stage": job.get("stage") or "Working...",
                    "progress": job.get("progress") or 0,
                })
    cleared_at = _activity_cleared_at()
    recent = []
    for project in _projects_list()[:5]:
        try:
            from datetime import datetime as _dt
            stamp = _dt.fromisoformat(
                str(project.get("saved_at"))).timestamp()
        except (ValueError, TypeError):
            stamp = 0
        if stamp <= cleared_at:
            continue
        recent.append({"kind": "project",
                       "label": "Saved project: " + project["name"],
                       "when": project.get("saved_at") or ""})
    try:
        outputs = sorted(
            (STORAGE_DIR / "outputs").glob("*.mp4"),
            key=lambda f: f.stat().st_mtime, reverse=True)[:5]
    except OSError:
        outputs = []
    for f in outputs:
        try:
            if f.stat().st_mtime <= cleared_at:
                continue
        except OSError:
            continue
        recent.append({"kind": "export",
                       "label": "Exported video: " + f.name, "when": ""})
    try:
        videos = sorted(app_module.VIDEOS_DIR.glob("*.mp4"),
                        key=lambda f: f.stat().st_mtime,
                        reverse=True)[:5]
    except OSError:
        videos = []
    for f in videos:
        try:
            if f.stat().st_mtime <= cleared_at:
                continue
        except OSError:
            continue
        recent.append({"kind": "video",
                       "label": "Saved video: " + f.name, "when": ""})
    return {"running": running, "recent": recent[:10]}


# ---------------------------------------------------------------------------
# Daily tasks on the Dashboard (Haroon 2026-12-15): add a task for a
# day, it shows on that day. Local JSON in storage only, no cloud.
# ---------------------------------------------------------------------------
def _task_store():
    return tasks_module.TaskStore(STORAGE_DIR / "daily_tasks.json")


def _tasks_payload():
    from datetime import date as _date
    today = _date.today().isoformat()
    grouped = tasks_module.group_tasks(_task_store().load(), today)
    grouped["today_date"] = today
    return grouped


@app.get("/api/tasks")
def list_tasks():
    return _tasks_payload()


@app.post("/api/tasks")
async def add_task(request: Request):
    body = await request.json()
    try:
        task = _task_store().add(
            body.get("text"), body.get("date"),
            body.get("time") or "", body.get("note") or "")
    except ValueError as exc:
        return JSONResponse(status_code=400,
                            content={"error": str(exc)})
    return {"task": task, **_tasks_payload()}


@app.patch("/api/tasks/{task_id}")
async def update_task(task_id: str, request: Request):
    body = await request.json()
    fields = {k: body[k] for k in
              ("done", "text", "date", "time", "note") if k in body}
    try:
        task = _task_store().update(task_id, **fields)
    except ValueError as exc:
        return JSONResponse(status_code=400,
                            content={"error": str(exc)})
    if task is None:
        return JSONResponse(status_code=404,
                            content={"error": "Task not found."})
    return {"task": task, **_tasks_payload()}


@app.delete("/api/tasks/{task_id}")
def delete_task(task_id: str):
    if not _task_store().delete(task_id):
        return JSONResponse(status_code=404,
                            content={"error": "Task not found."})
    return _tasks_payload()


@app.get("/api/projects")
def list_projects():
    return {"projects": _projects_list()}


@app.post("/api/projects/{name}/load")
def load_project(name: str):
    """Load an auto-saved project. Returns a fresh token: the loaded
    state is a new server-side session, the old token (if any) is
    untouched."""
    bad = _check_project_name(name)
    if bad:
        return JSONResponse(status_code=400, content={"error": bad})
    (state, status, _rows, transcript, _preview,
     _note) = app_module.handle_load_project(name)
    if not state.get("video"):
        return JSONResponse(status_code=200, content={"error": status})
    token = _new_token()
    STATES[token] = state
    return {
        "token": token,
        "status": status,
        "clips": _clips_from_state(state),
        "transcript": transcript,
        "video_name": Path(str(state["video"])).name,
    }


@app.delete("/api/projects/{name}")
def delete_project(name: str):
    """Delete a saved project (JSON + saved video copy; exported
    clips in storage/outputs/ are kept). Returns the fresh list."""
    bad = _check_project_name(name)
    if bad:
        return JSONResponse(status_code=400, content={"error": bad})
    _update, note = app_module.handle_delete_project(name)
    return {"message": note, "projects": _projects_list()}


# ---------------------------------------------------------------------------
# Crop page (separate page: /crop). Upload or pick a video, crop any
# rectangle, preview 5 seconds, export the full cropped video.
# Original files are never changed; the crop is a new file in
# storage/outputs/. Audio is kept as it is.
# ---------------------------------------------------------------------------
VIDEOS_DIR = app_module.VIDEOS_DIR


def _crop_video_path(video_id):
    """A video_id is a plain filename inside storage/videos/ only.
    Anything with a slash or .. is rejected (no path traversal)."""
    name = (video_id or "").strip()
    if not name or "\\" in name or ".." in name:
        return None
    parts = [p for p in name.split("/") if p]
    # Plain filename, or bulk profile folder/file (one level).
    if len(parts) not in (1, 2):
        return None
    path = VIDEOS_DIR.joinpath(*parts).resolve()
    if VIDEOS_DIR.resolve() not in path.parents:
        return None
    return path if path.is_file() else None


def _crop_video_info(path):
    info = crop_module.probe_video(str(path))
    return {
        "id": path.name,
        "name": path.name,
        "width": info["width"],
        "height": info["height"],
        "duration": info["duration"],
        "url": _media_url(str(path)),
    }


@app.post("/api/crop/upload")
def crop_upload(file: UploadFile = File(...)):
    """Save an uploaded video into storage/videos/ and probe it."""
    VIDEOS_DIR.mkdir(parents=True, exist_ok=True)
    try:
        saved = _save_upload(file, VIDEOS_DIR)
    except OSError:
        return JSONResponse(status_code=500,
                            content={"error": "Could not save the upload. "
                                     "Try again."})
    path = Path(saved)
    try:
        return _crop_video_info(path)
    except (RuntimeError, ValueError) as exc:
        return JSONResponse(status_code=400,
                            content={"error": str(exc)})


@app.get("/api/crop/videos")
def crop_videos():
    """Videos already saved in storage/videos/, with dimensions."""
    VIDEOS_DIR.mkdir(parents=True, exist_ok=True)
    found = []
    for path in sorted(VIDEOS_DIR.iterdir()):
        if not path.is_file():
            continue
        if path.suffix.lower() not in crop_module.VIDEO_EXTS:
            continue
        try:
            found.append(_crop_video_info(path))
        except (RuntimeError, ValueError):
            continue
    return found


def _clean_frame(body, info):
    """Resolve a crop request to (x, y, w, h, logo_corners, logo_size).

    "off": the rectangle as sent. "blur": same rectangle, plus the
    chosen logo corners cleaned before the crop. "edges": the
    rectangle is computed from the edge percents with the aspect
    fitted centred inside what remains, so the object is not cut
    in half. Raises ValueError with a plain message on bad input.
    """
    mode = (body.clean_mode or "off").strip().lower()
    if mode == "off":
        return body.x, body.y, body.w, body.h, None, body.logo_size
    if mode == "blur":
        corners = list(body.logo_corners or [])
        if not corners:
            raise ValueError("Tick at least one logo corner, or "
                             "choose Clean frame: Off.")
        # Validate now so preview/export fail with the plain message,
        # not an FFmpeg error halfway through.
        crop_module.logo_filter(info["width"], info["height"],
                                corners, body.logo_size)
        return body.x, body.y, body.w, body.h, corners, body.logo_size
    if mode == "edges":
        x, y, w, h = crop_module.edge_trim_rect(
            info["width"], info["height"],
            left=body.edge_left, right=body.edge_right,
            top=body.edge_top, bottom=body.edge_bottom,
            aspect=body.clean_aspect)
        return x, y, w, h, None, body.logo_size
    raise ValueError("Unknown clean frame mode: " + str(body.clean_mode))


@app.post("/api/crop/preview")
def crop_preview(body: CropRequest):
    """A 5-second preview clip of the crop. Without a trim it starts
    a quarter into the video; with a trim it starts at the trim
    start (clamped inside the trimmed range, and never longer than
    the trim itself). Returns its /media/ URL."""
    path = _crop_video_path(body.video_id)
    if path is None:
        return JSONResponse(status_code=404,
                            content={"error": "Video not found."})
    try:
        info = crop_module.probe_video(str(path))
        trim_given = body.start is not None or body.end is not None
        trim_start, trim_end = crop_module.validate_trim(
            info["duration"], body.start, body.end)
        # No trim: start=None keeps the old 25%-into-video preview.
        # With a trim, the preview starts at the trim start and is
        # never longer than the trim itself.
        preview_seconds = crop_module.PREVIEW_SECONDS
        preview_start = None
        if trim_given:
            preview_start = trim_start
            if trim_end is not None:
                preview_seconds = min(preview_seconds,
                                      trim_end - trim_start)
        # Unique preview file per call: the old fixed
        # crop_preview.mp4 meant two previews overwrote each other.
        dest = app_module.CACHE_DIR / ("crop_preview_%s.mp4"
                                       % uuid.uuid4().hex[:8])
        x, y, w, h, corners, size = _clean_frame(body, info)
        out = crop_module.crop_preview(str(path), str(dest),
                                       x, y, w, h,
                                       preview_seconds=preview_seconds,
                                       start=preview_start,
                                       logo_corners=corners,
                                       logo_size=size)
    except (RuntimeError, ValueError) as exc:
        return JSONResponse(status_code=400,
                            content={"error": str(exc)})
    return {"preview_url": _media_url(out),
            "preview_start": preview_start,
            "width": w, "height": h}


@app.post("/api/crop/export")
def crop_export(body: CropRequest):
    """Crop the video (and trim it when start/end are given) and
    save it as a new file in storage/outputs/. Returns its /media/
    download URL plus the trimmed duration in seconds."""
    path = _crop_video_path(body.video_id)
    if path is None:
        return JSONResponse(status_code=404,
                            content={"error": "Video not found."})
    try:
        info = crop_module.probe_video(str(path))
        trim_start, trim_end = crop_module.validate_trim(
            info["duration"], body.start, body.end)
        trim_duration = (None if trim_end is None
                         else trim_end - trim_start)
        x, y, w, h, corners, size = _clean_frame(body, info)
        dest = (STORAGE_DIR / "outputs" /
                ("crop_%s_%dx%d_%s.mp4"
                 % (path.stem, w, h, uuid.uuid4().hex[:6])))
        out = crop_module.crop_video(str(path), str(dest),
                                     x, y, w, h,
                                     start=trim_start,
                                     duration=trim_duration,
                                     logo_corners=corners,
                                     logo_size=size)
        info = crop_module.probe_video(out)
    except (RuntimeError, ValueError) as exc:
        return JSONResponse(status_code=400,
                            content={"error": str(exc)})
    return {
        "download_url": _media_url(out),
        "filename": Path(out).name,
        "width": info["width"],
        "height": info["height"],
        "duration": info["duration"],
        "trim_start": trim_start,
        "trim_end": trim_end,
    }


# ---------------------------------------------------------------------------
# Static frontend. Mounted LAST so every /api/* route above wins.
# web/ may not exist yet (the frontend is built in parallel): then GET /
# returns a plain "Frontend not built yet." instead of crashing the server.
# ---------------------------------------------------------------------------
def _run_split(job_id, path, part_minutes):
    """Background thread for POST /api/crop/split. Parts land in
    storage/videos/ so Download, the Crop saved list and the
    Main-page saved_video handoff all work unchanged."""
    def _set(progress, stage):
        if _is_cancelled(job_id):
            raise _JobCancelled()
        with _JOBS_LOCK:
            job = JOBS.get(job_id)
            if job is not None:
                job["progress"] = progress
                job["stage"] = stage

    def _fail(message):
        with _JOBS_LOCK:
            job = JOBS.get(job_id)
            if job is not None:
                job["done"] = True
                job["progress"] = 1.0
                job["error"] = message

    try:
        # Parts together are about the size of the original again.
        # Say so plainly before starting instead of failing halfway.
        try:
            free = shutil.disk_usage(str(VIDEOS_DIR)).free
            if free < path.stat().st_size * 1.1:
                _fail("Not enough free disk space for the parts. "
                      "Free some space and try again.")
                return
        except OSError:
            pass
        stem = "".join(c if c.isalnum() or c in ("-", "_") else "_"
                       for c in path.stem) or "video"
        parts = crop_module.split_video(
            str(path), VIDEOS_DIR, part_minutes * 60, stem,
            progress_cb=lambda i, total, stage: _set(
                (i - 1) / max(1, total), stage))
        result_parts = []
        for part in parts:
            part_path = Path(part["path"])
            result_parts.append({
                "index": part["index"],
                "video_id": part_path.name,
                "filename": part_path.name,
                "start": part["start"],
                "end": part["end"],
                "duration": part["duration"],
                "size_bytes": part_path.stat().st_size,
                "url": _media_url(str(part_path)),
                "download_url": _media_url(str(part_path)),
            })
        result = {"parts": result_parts, "source": path.name,
                  "part_minutes": part_minutes}
    except (RuntimeError, ValueError) as exc:
        _fail(str(exc))
        return
    except Exception:  # noqa: BLE001 - job must end, not hang
        _fail("Could not split this video. Try again.")
        return
    with _JOBS_LOCK:
        job = JOBS.get(job_id)
        if job is not None:
            job["done"] = True
            job["progress"] = 1.0
            job["stage"] = "Parts ready."
            job["result"] = result


@app.post("/api/crop/split", status_code=202)
def crop_split(body: SplitRequest):
    """Split the Step 1 video into equal parts (default 30
    minutes) as a background job with progress, like Download.
    Haroon 2026-12-14: long video ke parts banao, phir part ko
    Main page par le ja kar hooks nikaalo."""
    if body.part_minutes not in (10, 15, 30, 60):
        return JSONResponse(
            status_code=400,
            content={"error": "Part length must be 10, 15, 30 or "
                              "60 minutes."})
    path = _crop_video_path(body.video_id)
    if path is None:
        return JSONResponse(status_code=404,
                            content={"error": "Video not found. "
                                              "Pick a video in "
                                              "Step 1 first."})
    job_id = uuid.uuid4().hex
    with _JOBS_LOCK:
        JOBS[job_id] = {"progress": 0.02, "stage": "Starting...",
                        "done": False, "result": None, "error": None,
                        "started_at": time.time()}
    threading.Thread(target=_run_split,
                     args=(job_id, path, body.part_minutes),
                     daemon=True).start()
    return {"job_id": job_id}


@app.get("/")
def index():
    """Dashboard: hero, real stat cards, All tools, Activity.
    The Find Hooks workflow lives on its own /main page
    (Haroon 2026-12-14: dashboard separate, main page separate)."""
    index_file = WEB_DIR / "index.html"
    if index_file.is_file():
        return FileResponse(str(index_file), media_type="text/html")
    return PlainTextResponse("Frontend not built yet.", status_code=200)


@app.get("/main")
def main_page():
    """Main page: Find Hooks workflow only (upload, preview,
    extras, export). Dashboard clutter stays on /."""
    main_file = WEB_DIR / "main.html"
    if main_file.is_file():
        return FileResponse(str(main_file), media_type="text/html")
    return PlainTextResponse("Main page not built yet.",
                             status_code=200)


@app.get("/settings")
def settings_page():
    """Settings page: all API keys in one place (Haroon
    2026-12-14). Keys live in the laptop browser only."""
    settings_file = WEB_DIR / "settings.html"
    if settings_file.is_file():
        return FileResponse(str(settings_file),
                            media_type="text/html")
    return PlainTextResponse("Settings page not built yet.",
                             status_code=200)


# --- Doodle page (Haroon 2026-12-14): song clip in, kinetic
# typography doodle video out. Reuses Whisper word timestamps,
# the job/SSE/cancel infra and FFmpeg; core/doodle.py renders.
DOODLES = {}


def _doodle_job(job_id, work):
    def _set(progress, stage):
        if _is_cancelled(job_id):
            raise _JobCancelled()
        with _JOBS_LOCK:
            if job_id in JOBS and not JOBS[job_id].get("done"):
                JOBS[job_id]["progress"] = progress
                JOBS[job_id]["stage"] = stage
    try:
        result = work(_set)
    except _JobCancelled:
        return
    except Exception as exc:  # noqa: BLE001
        with _JOBS_LOCK:
            if job_id in JOBS and not JOBS[job_id].get("done"):
                JOBS[job_id].update(done=True, error=str(exc)[:300])
        return
    with _JOBS_LOCK:
        if job_id in JOBS and not JOBS[job_id].get("done"):
            JOBS[job_id].update(done=True, progress=1.0,
                                stage="Done.", result=result)


def _start_job(work):
    job_id = _new_token()
    with _JOBS_LOCK:
        JOBS[job_id] = {"progress": 0.0, "stage": "Starting...",
                        "done": False, "result": None, "error": None,
                        "started_at": time.time()}
    threading.Thread(target=_doodle_job, args=(job_id, work),
                     daemon=True).start()
    return {"job_id": job_id}


@app.post("/api/doodle/lyrics", status_code=202)
def doodle_lyrics(file: UploadFile = File(...),
                  language: str = Form("auto")):
    """Upload a song clip (audio or video); Whisper word timing
    splits it into editable lyric lines with auto poses."""
    if not file.filename:
        return JSONResponse(status_code=400, content={
            "error": "Choose a song clip first."})
    saved = _save_upload(file, UPLOADS_DIR)
    token = _new_token()

    def work(_set):
        _set(0.1, "Listening to your song clip...")
        duration = _probe_duration(saved)
        model = app_module.resolve_model_size(None, duration)
        result = app_module.core_transcribe.transcribe_video(
            saved, language=language or "auto", model_size=model)
        if not result.get("ok") or not result.get("words"):
            raise ValueError(
                "Could not hear lyrics in this clip. Try a clearer "
                "song clip, or check the language choice.")
        _set(0.85, "Splitting lyrics into lines...")
        lines = doodle_module.split_lines(result["words"])
        DOODLES[token] = {"path": saved, "duration": duration}
        return {"token": token, "lines": lines,
                "duration": duration,
                "templates": list(doodle_module.TEMPLATES),
                "poses": list(doodle_module.POSES)}
    return _start_job(work)


class DoodleExportRequest(BaseModel):
    token: str = ""
    template: str = "doodle_paper"
    size: str = ""
    lines: list = []


@app.post("/api/doodle/export", status_code=202)
def doodle_export(body: DoodleExportRequest):
    """Render the edited lines as a doodle video, original audio."""
    entry = DOODLES.get(body.token)
    if entry is None:
        return JSONResponse(status_code=400, content={
            "error": "Upload the song clip again first."})
    if body.template not in doodle_module.TEMPLATES:
        return JSONResponse(status_code=400, content={
            "error": "Unknown style."})
    if body.size and body.size not in doodle_module.SIZES:
        return JSONResponse(status_code=400, content={
            "error": "Unknown size."})
    lines = [line for line in (body.lines or [])
             if isinstance(line, dict)
             and str(line.get("text", "")).strip()][:200]
    if not lines:
        return JSONResponse(status_code=400, content={
            "error": "No lyric lines to export."})
    out_dir = STORAGE_DIR / "outputs"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / ("doodle_%s.mp4" % _new_token()[:8])

    def work(_set):
        doodle_module.export_doodle(
            entry["path"], lines, body.template,
            body.size or None, out_path,
            duration=entry.get("duration", 0),
            progress=lambda p, stage: _set(p, stage),
            cancelled=lambda: False)
        return {"video_url": _media_url(str(out_path)),
                "status": "Doodle video ready. Download it below."}
    return _start_job(work)


# --- Islamic page second style: Quran Translation (Haroon
# 2026-12-15, @pakgmail.com0 videos "aisi chahiye"). Hadees style
# stays separate; this is its own flow on the same page. Reuses
# Whisper word timing, Islamic voice + WordBoundary timings, stock
# material, job/SSE/cancel infra. core/quran.py renders.
QURAN_JOBS = {}


@app.post("/api/islamic/quran/lines", status_code=202)
def quran_lines(file: UploadFile | None = File(None),
                text: str = Form(""),
                voice: str = Form("ur-PK-AsadNeural")):
    """Step 1: upload tilawat/translation audio (Whisper Urdu word
    timing) OR paste translation lines (Islamic voiceover with
    real word timing). Returns editable lines; Quran wording must
    be checked/edited by the user before export."""
    text = (text or "").strip()
    has_file = bool(file is not None and file.filename)
    if not has_file and not text:
        return JSONResponse(status_code=400, content={
            "error": "Upload an audio clip, or write the "
                     "translation lines first."})
    if voice not in voiceover_module.voice_names():
        return JSONResponse(status_code=400, content={
            "error": "Unknown voice: " + str(voice)})
    saved = _save_upload(file, UPLOADS_DIR) if has_file else None
    token = _new_token()

    def work(_set):
        if saved:
            _set(0.1, "Listening to your audio (Urdu)...")
            duration = _probe_duration(saved)
            model = app_module.resolve_model_size(None, duration)
            result = app_module.core_transcribe.transcribe_video(
                saved, language="ur", model_size=model)
            if not result.get("ok") or not result.get("words"):
                raise ValueError(
                    "Could not hear clear words in this audio. "
                    "Try a clearer clip, or paste the lines and "
                    "use voiceover instead.")
            _set(0.85, "Splitting into lines...")
            lines = quran_module.split_audio_lines(result["words"])
            audio_path = saved
        else:
            _set(0.15, "Generating Islamic voiceover...")
            audio_path = voiceover_module.new_voiceover_path()
            timings = []
            import asyncio as _asyncio
            _asyncio.run(voiceover_module.generate_role_voiceover(
                text, voice, audio_path, style="islamic",
                word_timings=timings))
            duration = _probe_duration(audio_path)
            _set(0.85, "Splitting into lines...")
            lines = quran_module.lines_from_text(
                text, timings, duration)
        if not lines:
            raise ValueError("No lines found. Add the translation "
                             "lines first.")
        QURAN_JOBS[token] = {"path": audio_path,
                             "duration": duration}
        return {"token": token, "lines": lines,
                "duration": duration,
                "note": "Check every line carefully and fix the "
                        "wording exactly before export. Quran "
                        "text must be exact."}
    return _start_job(work)


@app.post("/api/islamic/quran/export", status_code=202)
def quran_export(token: str = Form(""),
                 lines: str = Form("[]"),
                 header_mode: str = Form("bismillah"),
                 surah_name: str = Form(""),
                 aayat: str = Form(""),
                 colour: str = Form("yellow"),
                 reveal: str = Form("word"),
                 size: str = Form("vertical"),
                 bg_topic: str = Form("nature mountains lake"),
                 pixabay_key: str = Form(""),
                 coverr_key: str = Form(""),
                 pexels_key: str = Form(""),
                 bg_files: list[UploadFile] | None = File(None)):
    """Step 2: render edited lines over nature background, header
    on top, original audio. Background: own image/clip first, then
    nature stock with Settings keys, then peaceful generated
    gradient (note says so, stock success never faked)."""
    entry = QURAN_JOBS.get(token)
    if entry is None:
        return JSONResponse(status_code=400, content={
            "error": "Upload the audio or make the voiceover "
                     "again first (Step 1)."})
    if header_mode not in quran_module.HEADER_MODES:
        return JSONResponse(status_code=400, content={
            "error": "Unknown header choice."})
    if reveal not in quran_module.REVEAL_MODES:
        return JSONResponse(status_code=400, content={
            "error": "Unknown text style."})
    if colour not in quran_module.COLOURS:
        return JSONResponse(status_code=400, content={
            "error": "Unknown text colour."})
    if size not in quran_module.SIZES:
        return JSONResponse(status_code=400, content={
            "error": "Unknown size."})
    try:
        parsed = json.loads(lines or "[]")
    except ValueError:
        parsed = []
    clean = quran_module.retime_lines(
        [ln for ln in parsed if isinstance(ln, dict)][:200])
    if not clean:
        return JSONResponse(status_code=400, content={
            "error": "No lines to export. Check the lines in "
                     "Step 1."})
    own_bg = []
    for upload in bg_files or []:
        if upload is not None and upload.filename:
            own_bg.append(_save_upload(upload, UPLOADS_DIR))
    out_dir = STORAGE_DIR / "outputs"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / ("quran_%s.mp4" % _new_token()[:8])

    def work(_set):
        _set(0.05, "Finding nature background...")
        bg_paths, bg_note = [], ""
        if own_bg:
            bg_paths = own_bg
            bg_note = "Your own background used."
        elif (pixabay_key.strip() or coverr_key.strip()
              or pexels_key.strip()):
            bg_paths, bg_note = topic_module.choose_material(
                bg_topic or "nature mountains lake",
                stock_source="auto", pexels_key=pexels_key,
                pixabay_key=pixabay_key, coverr_key=coverr_key,
                count=max(3, min(8, len(clean))))
            if not bg_paths:
                bg_note = (bg_note + " Peaceful gradient "
                           "background used instead.").strip()
        _out, note = quran_module.make_quran_video(
            entry["path"], clean, out_path,
            header_mode=header_mode, surah_name=surah_name,
            aayat=aayat, colour=colour, reveal=reveal,
            size_name=size, bg_paths=bg_paths,
            progress=lambda p, stage: _set(p, stage),
            cancelled=lambda: False)
        status = "Quran Translation video ready. Download it below."
        extra = " ".join(x for x in (bg_note, note) if x)
        if extra:
            status += " " + extra
        return {"video_url": _media_url(str(out_path)),
                "status": status}
    return _start_job(work)



@app.get("/editor")
def editor_page():
    page = WEB_DIR / "editor.html"
    if page.is_file():
        return FileResponse(str(page), media_type="text/html")
    return PlainTextResponse("Editor page not built yet.", status_code=200)

@app.get("/auto-editor")
def auto_editor_page():
    page = WEB_DIR / "auto-editor.html"
    if page.is_file():
        return FileResponse(str(page), media_type="text/html")
    return PlainTextResponse("Auto Editor page not built yet.", status_code=200)


# --- Motion page (Haroon 2026-12-16, reel-inspired): numbered
# cards / kinetic headline scenes + saved reference style presets.
MOTION_STYLES_PATH = STORAGE_DIR / "motion_styles.json"


@app.get("/api/motion/styles")
def motion_styles():
    return {"styles": motion_module.load_styles(MOTION_STYLES_PATH),
            "templates": list(motion_module.TEMPLATES)}


@app.post("/api/motion/reference")
def motion_reference(file: UploadFile = File(...),
                     name: str = Form("My style"),
                     caption_style: str = Form("pill"),
                     sec_per_word: float = Form(0.42)):
    """Reference image/clip -> palette -> saved named style preset."""
    if not file.filename:
        return JSONResponse(status_code=400, content={
            "error": "Reference image ya clip choose karo."})
    saved = _save_upload(file, UPLOADS_DIR)
    img_path = saved
    if Path(saved).suffix.lower() not in (".png", ".jpg", ".jpeg",
                                          ".webp", ".bmp"):
        frame = str(UPLOADS_DIR / ("ref_%s.png" % _new_token()[:8]))
        proc = subprocess.run(
            ["ffmpeg", "-y", "-ss", "1", "-i", saved, "-frames:v", "1",
             frame], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
        if proc.returncode != 0 or not Path(frame).is_file():
            return JSONResponse(status_code=400, content={
                "error": "Is file se style nahi nikla. Image ya "
                         "video clip do."})
        img_path = frame
    try:
        palette = motion_module.extract_palette(img_path)
    except Exception:  # noqa: BLE001
        return JSONResponse(status_code=400, content={
            "error": "Is file se style nahi nikla. Image ya video "
                     "clip do."})
    style = motion_module.style_from_palette(
        name, palette, caption_style, sec_per_word)
    motion_module.save_style(MOTION_STYLES_PATH, style)
    return {"style": style, "palette": palette,
            "status": "Style save ho gaya: " + style["name"]}


class MotionExportRequest(BaseModel):
    title: str = ""
    script: str = ""
    template: str = "numbered_cards"
    style_id: str = "default"
    voice: bool = False
    voice_name: str = "en-US-AriaNeural"


@app.post("/api/motion/export", status_code=202)
def motion_export(body: MotionExportRequest):
    scenes = motion_module.split_scenes(body.script)
    if not scenes:
        return JSONResponse(status_code=400, content={
            "error": "Script likho pehle, har line ek scene."})
    styles = {s["id"]: s for s in
              motion_module.load_styles(MOTION_STYLES_PATH)}
    style = styles.get(body.style_id, motion_module.DEFAULT_STYLE)
    out_dir = STORAGE_DIR / "outputs"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / ("motion_%s.mp4" % _new_token()[:8])

    def work(_set):
        audio = None
        if body.voice:
            import asyncio
            _set(0.05, "Generating voiceover (free Edge TTS)...")
            audio = str(out_dir / ("motion_voice_%s.mp3"
                                   % _new_token()[:8]))
            asyncio.run(voiceover_module.generate_voiceover(
                " ".join(scenes), body.voice_name, audio))
        motion_module.export_motion(
            body.title, body.script, body.template, style, out_path,
            audio_path=audio,
            progress=lambda p, stage: _set(p, stage))
        return {"video_url": _media_url(str(out_path)),
                "status": "Motion video ready. Download it below."}
    return _start_job(work)


@app.get("/motion")
def motion_page():
    page = WEB_DIR / "motion.html"
    if page.is_file():
        return FileResponse(str(page), media_type="text/html")
    return PlainTextResponse("Motion page not built yet.",
                             status_code=200)


@app.get("/doodle")
def doodle_page():
    """Doodle page: song clip to kinetic-typography doodle video."""
    doodle_file = WEB_DIR / "doodle.html"
    if doodle_file.is_file():
        return FileResponse(str(doodle_file), media_type="text/html")
    return PlainTextResponse("Doodle page not built yet.",
                             status_code=200)


@app.get("/batch")
def batch_page():
    """Batch page: batch generation, background music, settings.
    Defined before the StaticFiles mount below, so /batch is a page
    route and not a static-file lookup."""
    batch_file = WEB_DIR / "batch.html"
    if batch_file.is_file():
        return FileResponse(str(batch_file), media_type="text/html")
    return PlainTextResponse("Batch page not built yet.", status_code=200)


@app.get("/create")
def create_page():
    """Create page: topic video, AI images, voiceover."""
    create_file = WEB_DIR / "create.html"
    if create_file.is_file():
        return FileResponse(str(create_file),
                            media_type="text/html")
    return PlainTextResponse("Create page not built yet.",
                             status_code=200)


@app.get("/islamic")
def islamic_page():
    """Islamic Hadees page: one-click hadees shorts (separate
    page, Haroon 2026-12-14), reusing the topic-video engine."""
    islamic_file = WEB_DIR / "islamic.html"
    if islamic_file.is_file():
        return FileResponse(str(islamic_file),
                            media_type="text/html")
    return PlainTextResponse("Islamic page not built yet.",
                             status_code=200)


@app.get("/history")
def history_page():
    """History page: saved projects."""
    history_file = WEB_DIR / "history.html"
    if history_file.is_file():
        return FileResponse(str(history_file),
                            media_type="text/html")
    return PlainTextResponse("History page not built yet.",
                             status_code=200)


@app.get("/crop")
def crop_page():
    """Separate crop page: free-form video crop. Defined before the
    StaticFiles mount below, so /crop is a page route and not a
    static-file lookup."""
    crop_file = WEB_DIR / "crop.html"
    if crop_file.is_file():
        return FileResponse(str(crop_file), media_type="text/html")
    return PlainTextResponse("Crop page not built yet.", status_code=200)


@app.get("/download")
def download_page():
    """Separate download page: paste a public video link and
    download it. Defined before the StaticFiles mount below, so
    /download is a page route and not a static-file lookup."""
    download_file = WEB_DIR / "download.html"
    if download_file.is_file():
        return FileResponse(str(download_file),
                            media_type="text/html")
    return PlainTextResponse("Download page not built yet.",
                             status_code=200)


if WEB_DIR.is_dir():
    app.mount("/", StaticFiles(directory=str(WEB_DIR), html=True,
                               check_dir=False), name="frontend")


if __name__ == "__main__":
    import uvicorn

    # Local only: 127.0.0.1, never 0.0.0.0, no share / public URL.
    uvicorn.run(app, host="127.0.0.1", port=8000)
