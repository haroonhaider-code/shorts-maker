"""Topic-to-video for the SECOND PAGE ONLY (Batch & History).

What this is for: turn a TOPIC into a 9:16 vertical video with a
free voiceover and burned-in captions. The script comes from a
free LLM (Groq or Gemini, user's own free key) or from a
rule-based template when there is no key. The pictures come from
free Pexels stock video (user's own free key) or from the user's
own uploaded clips. The voice is free Edge TTS.
What this is NOT for: the main page or Gradio app.py (original
voice only), paid LLMs, paid TTS, or AI video generation
(MiniMax / Seedance / Wan / Kling - none of those are used here).
No keys are ever stored or logged: a key is used only inside the
one request that supplied it, then dropped.

Pipeline (make_topic_video):
  1. Voiceover: core/voiceover.generate_voiceover (Edge TTS).
  2. Material: assemble_material reframes each clip to 1080x1920
     and loops / trims it to the voiceover duration.
  3. Mux: the voiceover replaces the material audio.
  4. Captions: synthetic word timings (script words spread evenly
     across the duration) -> core/captions.generate_ass + the same
     FFmpeg ass burn-in app.py's export_clip uses, plus a separate
     SRT file for CapCut.

Storage: video + SRT in storage/outputs/, voiceover MP3 in
storage/voiceovers/, Pexels downloads in storage/material/.
"""

import json
import shutil
import subprocess
import tempfile
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

from core import captions as captions_module
from core import voiceover as voiceover_module

TARGET_W = 1080
TARGET_H = 1920

_DEFAULT_MATERIAL = Path(__file__).resolve().parents[1] / "storage" / "material"


def material_storage_dir():
    """Return the Pexels download folder as a Path (created on demand)."""
    override = os.environ.get("SHORTS_MAKER_MATERIAL_STORAGE")
    folder = Path(override) if override else _DEFAULT_MATERIAL
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _run(cmd, timeout=600):
    """Run FFmpeg/ffprobe, raise a readable error on failure."""
    result = subprocess.run(cmd, capture_output=True, text=True,
                            timeout=timeout)
    if result.returncode != 0:
        tail = (result.stderr or "").strip().splitlines()[-5:]
        raise RuntimeError("FFmpeg failed: " + " | ".join(tail))
    return result


def get_duration(path):
    """Return media duration in seconds (float). Works for MP3 too."""
    result = _run([
        "ffprobe", "-v", "quiet", "-show_entries", "format=duration",
        "-of", "json", str(path),
    ])
    return float(json.loads(result.stdout)["format"]["duration"])


# ---------------------------------------------------------------------------
# Script: rule-based template, then optional free LLM.
# ---------------------------------------------------------------------------

_HOOKS = [
    "Stop scrolling. {topic} is simpler than you think.",
    "Here is the truth about {topic} that most people miss.",
    "If you want to understand {topic}, watch this till the end.",
]

_POINT_TEMPLATES = [
    ("First, what {topic} really means. It is not about doing more, "
     "it is about doing the right thing at the right time. Once you "
     "see it clearly, the rest starts to make sense."),
    ("Second, the mistake most people make with {topic}. They focus "
     "on the wrong part and ignore the simple step that matters most. "
     "Avoid that mistake and you are already ahead."),
    ("Third, how to start with {topic} today. Pick one small step, "
     "do it every day, and keep it simple. Small steps done daily "
     "beat big plans that never start."),
]

_CTA = ("So save this video, follow for more, and tell me in the "
        "comments what you want to learn about {topic} next. That is "
        "all for today, and I will see you in the next video.")


def build_template_script(topic):
    """Rule-based short script (~60-90 seconds spoken, ~130-180
    words) built from the topic + hook/title templates.

    Hook line first, then 3 short points, then a call to action.
    Plain sentences only, so Edge TTS reads it naturally. The topic
    is named in the hook and in every point.
    """
    topic = " ".join(str(topic or "").split()).strip()
    if not topic:
        raise ValueError("Write a topic first.")
    title_topic = topic[0].upper() + topic[1:] if topic else topic
    hook = _HOOKS[hash(topic) % len(_HOOKS)].format(topic=title_topic)
    points = [t.format(topic=topic) for t in _POINT_TEMPLATES]
    script = " ".join([hook] + points + [_CTA.format(topic=topic)])
    return script


def _groq_script(topic, api_key, timeout=30):
    """Ask Groq's free model for a short spoken script. Plain
    urllib, OpenAI-compatible JSON. Raises on any failure; the
    caller falls back to the template script."""
    body = json.dumps({
        "model": "llama-3.1-8b-instant",
        "messages": [
            {"role": "system",
             "content": ("Write a short spoken video script, 130 to 180 "
                         "words, plain sentences for a voiceover. Hook "
                         "line first, then 3 short points, then a call "
                         "to action. No headings, no bullet points, no "
                         "stage directions.")},
            {"role": "user",
             "content": "Topic: " + str(topic)},
        ],
        "temperature": 0.7,
        "max_tokens": 400,
    }).encode("utf-8")
    request = urllib.request.Request(
        "https://api.groq.com/openai/v1/chat/completions",
        data=body,
        headers={"Content-Type": "application/json",
                 "Authorization": "Bearer " + api_key},
        method="POST")
    with urllib.request.urlopen(request, timeout=timeout) as response:
        data = json.loads(response.read().decode("utf-8"))
    text = (data["choices"][0]["message"]["content"] or "").strip()
    if len(text.split()) < 40:
        raise ValueError("Groq returned a script that is too short.")
    return text


def _gemini_script(topic, api_key, timeout=30):
    """Ask Gemini's free model for a short spoken script. Plain
    urllib. Raises on any failure; the caller falls back to the
    template script."""
    body = json.dumps({
        "contents": [{"parts": [{"text": (
            "Write a short spoken video script, 130 to 180 words, "
            "plain sentences for a voiceover. Hook line first, then "
            "3 short points, then a call to action. No headings, no "
            "bullet points, no stage directions. Topic: " + str(topic))}]}],
    }).encode("utf-8")
    url = ("https://generativelanguage.googleapis.com/v1beta/models/"
           "gemini-2.0-flash:generateContent?key="
           + urllib.parse.quote(api_key))
    request = urllib.request.Request(
        url, data=body, headers={"Content-Type": "application/json"},
        method="POST")
    with urllib.request.urlopen(request, timeout=timeout) as response:
        data = json.loads(response.read().decode("utf-8"))
    parts = (data["candidates"][0]["content"]["parts"])
    text = " ".join(p.get("text", "") for p in parts).strip()
    if len(text.split()) < 40:
        raise ValueError("Gemini returned a script that is too short.")
    return text


def generate_script(topic, llm_provider="", api_key=""):
    """Build a script for a topic. Returns (script, note).

    provider "groq" or "gemini" with a key: try the free LLM first.
    On ANY failure, or with no key, fall back to the rule-based
    template script and say so in the note. The key is used only
    inside this one call, never stored or logged.
    """
    topic = " ".join(str(topic or "").split()).strip()
    if not topic:
        raise ValueError("Write a topic first.")
    provider = (llm_provider or "").strip().lower()
    key = (api_key or "").strip()
    if provider in ("groq", "gemini") and key:
        try:
            if provider == "groq":
                script = _groq_script(topic, key)
            else:
                script = _gemini_script(topic, key)
            return script, "Script written by %s (free model)." % provider
        except Exception as exc:  # noqa: BLE001 - fall back, never fail
            return (build_template_script(topic),
                    "Free LLM call failed (%s), so the built-in template "
                    "script was used instead." % str(exc)[:120])
    return (build_template_script(topic),
            "Template script (no free LLM key given).")


# ---------------------------------------------------------------------------
# Stock material: free Pexels video, or the user's own uploads.
# ---------------------------------------------------------------------------

def fetch_stock(topic, pexels_key="", count=3):
    """Download up to `count` free Pexels stock videos for a topic.

    Returns a list of local file paths in storage/material/. On ANY
    failure, or with no key, returns [] and the caller uses the
    user's own uploaded videos instead. The key is used only inside
    this one call, never stored or logged.
    """
    key = (pexels_key or "").strip()
    if not key:
        return []
    topic = " ".join(str(topic or "").split()).strip()
    if not topic:
        return []
    try:
        url = ("https://api.pexels.com/videos/search?query="
               + urllib.parse.quote(topic)
               + "&per_page=" + str(max(1, min(10, int(count)))))
        request = urllib.request.Request(
            url, headers={"Authorization": key}, method="GET")
        with urllib.request.urlopen(request, timeout=30) as response:
            data = json.loads(response.read().decode("utf-8"))
    except Exception:
        return []
    paths = []
    folder = material_storage_dir()
    for video in (data.get("videos") or [])[:count]:
        try:
            files = video.get("video_files") or []
            if not files:
                continue
            link = files[0].get("link")
            if not link:
                continue
            dest = folder / ("%s_%s.mp4"
                             % (uuid.uuid4().hex[:8],
                                str(video.get("id") or "clip")))
            request = urllib.request.Request(link, method="GET")
            with urllib.request.urlopen(request, timeout=120) as response:
                dest.write_bytes(response.read())
            if dest.stat().st_size > 0:
                paths.append(str(dest))
        except Exception:
            continue
    return paths


# ---------------------------------------------------------------------------
# Material assembly + full pipeline.
# ---------------------------------------------------------------------------

def assemble_material(material_paths, duration, out_path):
    """Reframe each material clip to 1080x1920, concat them, and
    trim / loop to `duration` seconds. Returns str(out_path).

    Video only (no audio): the voiceover replaces the material
    audio in make_topic_video. Raises RuntimeError when there is
    no material or FFmpeg fails.
    """
    paths = [str(p) for p in (material_paths or []) if Path(str(p)).is_file()]
    if not paths:
        raise RuntimeError(
            "No material video. Upload your own clips, or add a "
            "free Pexels key so stock video can be fetched.")
    duration = float(duration)
    if duration <= 0:
        raise RuntimeError("Voiceover duration is 0, cannot build video.")
    if shutil.which("ffmpeg") is None:
        raise RuntimeError("FFmpeg is not installed or not on PATH.")
    from core.reframe import reframe_video  # local import, avoids cycles

    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        reframed = []
        for i, src in enumerate(paths):
            dest = tmp / ("clip%d.mp4" % i)
            # Crop mode: full-bleed 9:16, nothing blurred. Vertical
            # sources are scaled only (reframe_video forces that).
            reframe_video(src, dest, mode="crop")
            reframed.append(dest)
        concat_list = tmp / "concat.txt"
        concat_list.write_text(
            "".join("file '%s'\n" % p for p in reframed),
            encoding="utf-8")
        combined = tmp / "combined.mp4"
        _run([
            "ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0",
            "-i", str(concat_list), "-c:v", "libx264", "-pix_fmt",
            "yuv420p", "-preset", "veryfast", "-an", str(combined),
        ])
        # Loop the combined material so a short clip covers a long
        # voiceover, and trim it to exactly the voiceover length.
        _run([
            "ffmpeg", "-y", "-v", "error", "-stream_loop", "-1",
            "-i", str(combined), "-t", str(duration),
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset",
            "veryfast", "-an", str(out_path),
        ])
    return str(out_path)


def _words_from_script(script, duration):
    """Split the script into words and spread them evenly across
    the duration, in the same {"text", "start", "end"} shape
    core.transcribe returns. Used for captions + SRT."""
    words = str(script or "").split()
    if not words:
        return []
    per_word = float(duration) / len(words)
    return [{"text": w,
             "start": round(i * per_word, 3),
             "end": round((i + 1) * per_word, 3)}
            for i, w in enumerate(words)]


def make_topic_video(topic, script, voice, material_paths, out_path,
                     captions_on=True, voiceover_path=None):
    """Build a 9:16 topic video with voiceover + captions.

    topic: the topic string. script: the spoken script (validated).
    voice: an edge-tts ShortName. material_paths: local video files
    (user uploads or Pexels downloads); must not be empty.
    out_path: the final MP4. captions_on: burn captions + write SRT.
    voiceover_path: optional pre-made voiceover MP3 (tests use a
    generated tone file as a stand-in, so the pipeline can be
    tested without live Edge TTS synthesis).

    Returns (video_path, srt_path or None). Raises RuntimeError
    with a clear message on failure.
    """
    import asyncio

    topic = " ".join(str(topic or "").split()).strip()
    if not topic:
        raise ValueError("Write a topic first.")
    error = voiceover_module.validate_script(script)
    if error is not None:
        raise ValueError(error)
    if not material_paths:
        raise RuntimeError(
            "No material video. Upload your own clips, or add a "
            "free Pexels key so stock video can be fetched.")
    out_path = str(out_path)
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    srt_path = str(Path(out_path).with_suffix(".srt"))

    # 1. Voiceover: synthesise, or use the supplied stand-in file.
    if voiceover_path:
        if not Path(str(voiceover_path)).is_file():
            raise RuntimeError("Voiceover file not found: "
                               + str(voiceover_path))
        vo_path = str(voiceover_path)
    else:
        vo_path = voiceover_module.new_voiceover_path()
        try:
            asyncio.run(voiceover_module.generate_voiceover(
                str(script), voice, vo_path))
        except (ValueError, RuntimeError):
            raise
        except Exception as exc:  # noqa: BLE001 - clear message, not a crash
            raise RuntimeError(
                "Voiceover failed - check your internet connection. "
                "Edge TTS needs internet. (%s)" % exc)
    duration = get_duration(vo_path)
    if duration <= 0:
        raise RuntimeError("Voiceover has no duration, cannot build video.")

    # 2. Words for captions + SRT, spread evenly across the duration.
    words = _words_from_script(script, duration)

    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        # 3. Material cut to the voiceover length.
        assembled = tmp / "material.mp4"
        assemble_material(material_paths, duration, assembled)
        # 4. Mux: voiceover replaces the material audio.
        muxed = tmp / "muxed.mp4"
        _run([
            "ffmpeg", "-y", "-v", "error",
            "-i", str(assembled), "-i", str(vo_path),
            "-map", "0:v", "-map", "1:a",
            "-c:v", "copy", "-c:a", "aac", "-shortest", str(muxed),
        ])
        current = muxed
        # 5. Captions: same mechanism as app.py's export_clip -
        # core/captions.generate_ass + the FFmpeg ass filter
        # (burn_captions escapes the path the same way).
        if captions_on and words:
            ass_path = tmp / "captions.ass"
            ass_path.write_text(
                captions_module.generate_ass(
                    words, preset="yellow_highlight"),
                encoding="utf-8")
            captioned = tmp / "captioned.mp4"
            captions_module.burn_captions(current, ass_path, captioned)
            current = captioned
        shutil.copy(str(current), out_path)

    # 6. Separate SRT for CapCut (same words as the burned captions).
    srt_written = None
    if captions_on and words:
        srt_written = captions_module.write_srt(words, srt_path)
    return str(out_path), srt_written
