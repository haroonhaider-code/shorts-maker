"""
Shorts Maker - FastAPI backend for the custom frontend (plain HTML/CSS/JS).

Free, local only. No paid API. The main page is original voice
only; the SECOND page (Batch & History) adds free voiceover
(Edge TTS, no key) and free topic-to-video (Groq / Gemini free
key or template script, Pexels free key or own clips).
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
import shutil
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
from core import music as music_module  # noqa: E402
from core import topic_video as topic_module  # noqa: E402
from core import voiceover as voiceover_module  # noqa: E402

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

# STATES[token] = app.py state dict (video, words, candidates, transcript).
# JOBS[job_id] = {"progress", "stage", "done", "result", "error"}.
# PHOTOS[photo_id] = saved photo path (server-side only).
# MUSIC[music_id] = saved music path (server-side only). The music_id
# is the stored file name in storage/music/, so the batch page can
# pass a name from GET /api/music straight to POST /api/export.
# Tokens and job ids are the same uuid4 hex string.
STATES = {}
JOBS = {}
PHOTOS = {}
MUSIC = {}
_JOBS_LOCK = threading.Lock()


def _new_token():
    return uuid.uuid4().hex


def _safe_filename(name):
    """Same sanitising as app_module.handle_upload_meme: alphanumerics plus
    -, _, . only; strip leading dots (no path traversal, no hidden
    files). Returns "" when nothing safe is left."""
    return "".join(
        c for c in Path(str(name)).name if c.isalnum() or c in ("-", "_", ".")
    ).strip(".")


def _save_upload(upload, dest_dir):
    """Save an UploadFile to dest_dir/<uuid>_<safe name>. Returns the
    path as a string. Never trusts the client-supplied filename."""
    safe = _safe_filename(upload.filename or "file") or "file"
    dest = dest_dir / ("%s_%s" % (uuid.uuid4().hex[:8], safe))
    with open(dest, "wb") as out:
        shutil.copyfileobj(upload.file, out)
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
        with _JOBS_LOCK:
            job = JOBS.get(self.job_id)
            if job is not None:
                job["progress"] = progress
                job["stage"] = str(desc or "")


def _run_find_hooks(job_id, token, video_path, youtube_url, language,
                    captions_on, clip_duration, custom_duration, platform,
                    transcribe_model, skip_transcription):
    """Background thread for POST /api/find-hooks. Calls the Gradio
    handler, stores the state, and writes the final result (or error)
    into the job record. Never raises out of the thread."""
    recorder = _ProgressRecorder(job_id)
    try:
        (state, status, _rows, transcript_text, _video_path,
         _note) = app_module.handle_find_hooks(
            video_path, youtube_url, language, captions_on,
            clip_duration, custom_duration or None, platform,
            transcribe_model, skip_transcription, progress=recorder)
    except Exception as exc:  # noqa: BLE001 - job must end, not hang
        with _JOBS_LOCK:
            job = JOBS.get(job_id)
            if job is not None:
                job["done"] = True
                job["error"] = str(exc)
        return
    with _JOBS_LOCK:
        job = JOBS.get(job_id)
        if job is None:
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
        with _JOBS_LOCK:
            job = JOBS.get(job_id)
            if job is not None:
                job["progress"] = max(0.0, min(1.0, overall))
                job["stage"] = ("Video %d of %d: %s"
                                % (index + 1, total, desc or ""))

    try:
        results = batch_module.run_batch(video_paths, options,
                                         progress_cb=_progress)
    except Exception as exc:  # noqa: BLE001 - job must end, not hang
        with _JOBS_LOCK:
            job = JOBS.get(job_id)
            if job is not None:
                job["done"] = True
                job["error"] = str(exc)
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
        videos.append(entry)
    with _JOBS_LOCK:
        job = JOBS.get(job_id)
        if job is None:
            return
        job["done"] = True
        job["progress"] = 1.0
        job["stage"] = "Complete."
        job["result"] = {"videos": videos}


def _run_topic_video(job_id, topic, script, voice, llm_provider,
                     llm_key, pexels_key, material_paths, captions_on):
    """Background thread for POST /api/topic-video. Same job record
    shape as the batch job, so the existing SSE endpoint streams it
    unchanged. Keys (llm_key, pexels_key) live only in this call's
    arguments: they are never stored in JOBS, never logged, and
    never written to any file. Never raises out of the thread."""
    def _set(progress, stage):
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
                topic, llm_provider, llm_key)
        _set(0.15, "Finding material...")
        paths = list(material_paths or [])
        if not paths and pexels_key:
            _set(0.20, "Fetching free stock video from Pexels...")
            paths = topic_module.fetch_stock(topic, pexels_key)
        if not paths:
            _fail("No material video. Upload your own clips, or add "
                  "a free Pexels key so stock video can be fetched.")
            return
        _set(0.30, "Generating voiceover (free Edge TTS)...")
        out_name = "%s_topic.mp4" % uuid.uuid4().hex[:12]
        out_path = str(STORAGE_DIR / "outputs" / out_name)
        video_path, srt_path = topic_module.make_topic_video(
            topic, used_script, voice, paths, out_path,
            captions_on=captions_on)
        _set(1.0, "Complete.")
        with _JOBS_LOCK:
            job = JOBS.get(job_id)
            if job is None:
                return
            job["done"] = True
            job["progress"] = 1.0
            job["stage"] = "Complete."
            job["result"] = {
                "video_url": _media_url(video_path),
                "srt_url": _media_url(srt_path),
                "script": used_script,
                "script_note": script_note,
                "status": "Topic video ready.",
            }
    except Exception as exc:  # noqa: BLE001 - job must end, not hang
        _fail(str(exc))


# ---------------------------------------------------------------------------
# Request bodies (JSON endpoints).
# ---------------------------------------------------------------------------
class VoiceoverRequest(BaseModel):
    script: str = ""
    voice: str = "en-US-AriaNeural"
class PreviewRequest(BaseModel):
    token: str
    clip_index: int
    start_adj: str | None = ""
    end_adj: str | None = ""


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
    video_size: str = "9:16 Reel - 1080x1920"
    music_id: str | None = None
    music_tick: bool = False


# ---------------------------------------------------------------------------
# App.
# ---------------------------------------------------------------------------
app = FastAPI(title="Shorts Maker API")


@app.exception_handler(Exception)
async def _unexpected_error(request: Request, exc: Exception):
    """Unexpected exceptions are JSON {"error": ...} with status 500,
    never an HTML stack trace."""
    return JSONResponse(status_code=500, content={"error": str(exc)})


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
    }


@app.get("/media/{path:path}")
def media(path: str):
    """Files from STORAGE_DIR only: outputs/*.mp4, cache/preview_clip.mp4,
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


@app.post("/api/find-hooks", status_code=202)
def find_hooks(
    file: UploadFile | None = File(None),
    youtube_url: str = Form(""),
    language: str = Form("auto"),
    captions_on: bool = Form(False),
    clip_duration: str = Form("30 seconds"),
    custom_duration: str = Form(""),
    platform: str = Form("YouTube Shorts"),
    transcribe_model: str = Form(
        "Accurate - small (best for Urdu, slowest)"),
    skip_transcription: bool = Form(False),
):
    """Start Find Hooks in a background thread. Returns 202 with the
    job id (which is also the state token). Progress and the final
    result come from GET /api/jobs/{job_id}/events. No file and no
    YouTube URL is NOT pre-validated here: handle_find_hooks produces
    that error itself, so the message stays identical to the Gradio UI."""
    token = _new_token()
    saved_path = None
    if file is not None and file.filename:
        saved_path = _save_upload(file, UPLOADS_DIR)
    with _JOBS_LOCK:
        JOBS[token] = {"progress": 0.0, "stage": "Starting...",
                       "done": False, "result": None, "error": None}
    thread = threading.Thread(
        target=_run_find_hooks,
        args=(token, token, saved_path, youtube_url, language,
              captions_on, clip_duration, custom_duration, platform,
              transcribe_model, skip_transcription),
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
        "Accurate - small (best for Urdu, slowest)"),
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
                        "done": False, "result": None, "error": None}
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
# Second page only: free voiceover + free topic-to-video.
# The main page and Gradio app.py stay original-voice-only.
# ---------------------------------------------------------------------------
@app.get("/api/voices")
def list_voices():
    """The curated free Edge TTS voice list (hardcoded, no network)."""
    return {"voices": voiceover_module.list_voices()}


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
    out_path = voiceover_module.new_voiceover_path()
    try:
        asyncio.run(voiceover_module.generate_voiceover(
            body.script, body.voice, out_path))
    except Exception as exc:  # noqa: BLE001 - clear message, not a crash
        return {"error": str(exc)}
    try:
        duration = topic_module.get_duration(out_path)
    except Exception:
        duration = 0.0
    return {"audio_url": _media_url(out_path), "duration": duration}


@app.post("/api/topic-video", status_code=202)
def topic_video(
    files: list[UploadFile] | None = File(None),
    topic: str = Form(""),
    script: str = Form(""),
    voice: str = Form("en-US-AriaNeural"),
    llm_provider: str = Form(""),
    llm_key: str = Form(""),
    pexels_key: str = Form(""),
    captions_on: bool = Form(True),
):
    """Start a topic video in a background thread. Same job record
    shape as /api/batch, so the existing SSE endpoint
    GET /api/jobs/{job_id}/events streams it unchanged. The final
    result is {"video_url", "srt_url", "script", "script_note",
    "status"}. Keys (llm_key, pexels_key) are used ONLY inside this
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
    if script:
        error = voiceover_module.validate_script(script)
        if error is not None:
            return JSONResponse(status_code=400,
                                content={"error": error})
    saved_paths = []
    for upload in files or []:
        if upload is not None and upload.filename:
            saved_paths.append(_save_upload(upload, UPLOADS_DIR))
    job_id = _new_token()
    with _JOBS_LOCK:
        JOBS[job_id] = {"progress": 0.0, "stage": "Starting...",
                        "done": False, "result": None, "error": None}
    thread = threading.Thread(
        target=_run_topic_video,
        args=(job_id, topic, script or "", voice, llm_provider,
              llm_key, pexels_key, saved_paths, captions_on),
        daemon=True)
    thread.start()
    return {"job_id": job_id}


@app.get("/api/music")
def list_music():
    """Names of the user's own saved music files."""
    return {"music": music_module.list_music()}


@app.post("/api/music")
def upload_music(file: UploadFile = File(...)):
    """Save the user's own music file into storage/music/. Only the
    user's file is ever used: no music is downloaded or generated.
    A bad file (wrong type, no audio track) is a 400, not a crash."""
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


@app.get("/api/jobs/{job_id}/events")
async def job_events(job_id: str):
    """Server-Sent Events for one Find Hooks job. Yields
    {"progress", "stage"} whenever they change, then one final
    {"done": true, "result": {...}} or {"done": true, "error": "..."}
    and ends the stream. Unknown job ids end immediately with an
    error event. Polling gives up after 30 minutes."""
    headers = {"Cache-Control": "no-cache",
               "X-Accel-Buffering": "no",
               "Connection": "keep-alive"}

    async def _generate():
        import asyncio

        deadline = time.time() + 30 * 60
        last_sent = (None, None)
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
            if current != last_sent:
                last_sent = current
                yield ('data: %s\n\n'
                       % json.dumps({"progress": current[0],
                                     "stage": current[1]}))
            await asyncio.sleep(0.25)
        yield ('data: %s\n\n'
               % json.dumps({"done": True,
                             "error": "Job timed out after 30 minutes."}))

    return StreamingResponse(_generate(), media_type="text/event-stream",
                             headers=headers)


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
    shown, note = app_module.handle_preview_clip(
        state, [label], body.start_adj, body.end_adj)
    if shown is None:
        return JSONResponse(status_code=200,
                            content={"error": note or "Preview failed."})
    path = _unwrap(shown)
    url = _media_url(path)
    if url is None:
        return JSONResponse(status_code=200,
                            content={"error": "Preview failed."})
    return {"preview_url": url, "note": note}


@app.post("/api/transcript")
def save_transcript(body: TranscriptRequest):
    """Save the edited transcript text (SRT uses the edited text).
    Word timestamps stay as transcribed."""
    state = STATES.get(body.token)
    if state is None:
        return JSONResponse(
            status_code=404,
            content={"error": "Project not found. Run Find Hooks first."})
    _state, note = app_module.handle_save_transcript(state, body.transcript)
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
    update (first return value) is ignored here."""
    temp_path = _save_upload(file, UPLOADS_DIR)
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
    if body.music_id:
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
    (video, srt, status, titles, cover) = app_module.handle_export(
        state, selected, body.start_adj, body.end_adj,
        body.captions_on, body.caption_style, body.platform,
        photo_path, body.photo_side, body.meme_tick, body.meme_choice,
        body.cover_tick, body.video_size,
        music_tick=body.music_tick, music_path=music_path)
    if isinstance(status, str) and status.startswith("Error:"):
        return {"error": status}
    return {
        "video_url": _media_url(_unwrap(video)),
        "srt_url": _media_url(_unwrap(srt)),
        "cover_url": _media_url(_unwrap(cover)),
        "status": status,
        "titles": _unwrap(titles) or "",
    }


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
# Static frontend. Mounted LAST so every /api/* route above wins.
# web/ may not exist yet (the frontend is built in parallel): then GET /
# returns a plain "Frontend not built yet." instead of crashing the server.
# ---------------------------------------------------------------------------
@app.get("/")
def index():
    index_file = WEB_DIR / "index.html"
    if index_file.is_file():
        return FileResponse(str(index_file), media_type="text/html")
    return PlainTextResponse("Frontend not built yet.", status_code=200)


@app.get("/batch")
def batch_page():
    """Second page: batch generation, task history, background music.
    Defined before the StaticFiles mount below, so /batch is a page
    route and not a static-file lookup."""
    batch_file = WEB_DIR / "batch.html"
    if batch_file.is_file():
        return FileResponse(str(batch_file), media_type="text/html")
    return PlainTextResponse("Batch page not built yet.", status_code=200)


if WEB_DIR.is_dir():
    app.mount("/", StaticFiles(directory=str(WEB_DIR), html=True,
                               check_dir=False), name="frontend")


if __name__ == "__main__":
    import uvicorn

    # Local only: 127.0.0.1, never 0.0.0.0, no share / public URL.
    uvicorn.run(app, host="127.0.0.1", port=8000)
