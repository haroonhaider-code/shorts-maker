"""Topic-to-video for the SECOND PAGE ONLY (Batch & History).

What this is for: turn a TOPIC into a 9:16 vertical video with a
free voiceover and burned-in captions. The script comes from a
free LLM (Groq or Gemini, user's own free key) or from a
rule-based template when there is no key. The pictures come from
free Pexels stock video (user's own free key) or free Pixabay
stock video (user's own free key) or from the user's own
uploaded clips. The voice is free Edge TTS.
What this is NOT for: the main page or Gradio app.py (original
voice only), paid LLMs, paid TTS, or AI video generation
(MiniMax / Seedance / Wan / Kling - none of those are used here).
No keys are ever stored or logged: a key is used only inside the
one request that supplied it, then dropped.

Topic length (short / medium / long) tunes the script word count
so the spoken voiceover lands near 15 / 30 / 60 seconds; the
video length always follows the voiceover, the material is looped
/ trimmed to it. Review + approve lives in server.py: the
pipeline renders a DRAFT first, and the final export file is
only produced when the user approves it.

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
import os
import shutil
import ssl
import subprocess
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

from core import captions as captions_module
from core import voiceover as voiceover_module

TARGET_W = 1080
TARGET_H = 1920

# Topic video lengths. Edge TTS speaks about 150 words a minute,
# so the script word count is tuned to land near the target:
# short ~15s is ~35-55 words, medium ~30s ~70-90 words,
# long ~60s ~130-180 words. The video length always follows the
# voiceover: the material is looped / trimmed to it.
TOPIC_LENGTHS = {"short": 15, "medium": 30, "long": 60}
TOPIC_LENGTH_LABELS = {
    "short": "Short - about 15 seconds",
    "medium": "Medium - about 30 seconds",
    "long": "Long - about 60 seconds",
}
_LLM_WORD_TARGETS = {
    "short": (35, 55),
    "medium": (70, 90),
    "long": (130, 180),
}
_LLM_MAX_TOKENS = {"short": 150, "medium": 250, "long": 400}

# Stock sources for the topic video (server.py exposes them in
# /api/config). "auto" tries Pexels first, then Pixabay, then the
# user's own clips. A named source tries only that stock, then
# falls back to the user's own clips.
STOCK_SOURCES = ("auto", "pexels", "pixabay")

_DEFAULT_MATERIAL = Path(__file__).resolve().parents[1] / "storage" / "material"

# A normal browser-like User-Agent: urllib's default
# "Python-urllib/x.y" is blocked by some CDNs and firewalls, which
# made stock fetches fail silently on user machines.
_USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
               "ShortsMaker/1.0")

_SSL_CONTEXT = None


def _ssl_context():
    """HTTPS context backed by certifi's CA bundle when available.

    In the frozen PyInstaller app there may be no system CA store
    for raw urllib to verify against, so every HTTPS call failed
    certificate verification and stock fetch silently returned
    nothing. certifi ships cacert.pem inside the bundle (see
    shorts-maker.spec). Falls back to the default context when
    certifi is not installed (source runs on a normal machine).
    """
    global _SSL_CONTEXT
    if _SSL_CONTEXT is None:
        try:
            import certifi
            _SSL_CONTEXT = ssl.create_default_context(
                cafile=certifi.where())
        except Exception:
            _SSL_CONTEXT = ssl.create_default_context()
    return _SSL_CONTEXT


def _request(url, headers=None, data=None, method="GET"):
    """urllib Request with our User-Agent always set."""
    merged = {"User-Agent": _USER_AGENT}
    merged.update(headers or {})
    return urllib.request.Request(url, data=data, headers=merged,
                                  method=method)


def _open(request, timeout=30):
    """urlopen with the certifi-backed SSL context (see above)."""
    return urllib.request.urlopen(request, timeout=timeout,
                                  context=_ssl_context())


def material_storage_dir():
    """Return the Pexels download folder as a Path (created on demand)."""
    override = os.environ.get("SHORTS_MAKER_MATERIAL_STORAGE")
    folder = Path(override) if override else _DEFAULT_MATERIAL
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _run(cmd, timeout=600):
    """Run FFmpeg/ffprobe, raise a readable error on failure.

    Generic message only: FFmpeg stderr contains local paths.
    """
    result = subprocess.run(cmd, capture_output=True, text=True,
                            timeout=timeout)
    if result.returncode != 0:
        raise RuntimeError("FFmpeg failed. Try again.")
    return result


def get_duration(path):
    """Return media duration in seconds (float). Works for MP3 too."""
    result = _run([
        "ffprobe", "-v", "quiet", "-show_entries", "format=duration",
        "-of", "json", str(path),
    ])
    try:
        return float(json.loads(result.stdout)["format"]["duration"])
    except (KeyError, TypeError, ValueError):
        raise RuntimeError("Could not read the duration of this file.")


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

# Short-form templates: one short point (~20 words) + a short call
# to action, so the whole script lands near 15 spoken seconds.
_POINT_TEMPLATES_SHORT = [
    ("First, what {topic} really means. It is not about doing more, "
     "it is about doing the right thing at the right time."),
    ("Second, the mistake most people make with {topic}. They focus "
     "on the wrong part and skip the simple step that matters most."),
    ("Third, how to start with {topic} today. Pick one small step, "
     "do it every day, and keep it simple."),
]

_CTA_SHORT = ("So save this video and follow for more on {topic}.")


def build_template_script(topic, length="long"):
    """Rule-based script built from the topic + hook/title templates.

    length "short" / "medium" / "long" tunes the word count so the
    spoken voiceover lands near 15 / 30 / 60 seconds: short is a
    hook + one short point + a short call to action (~35-55 words),
    medium is a hook + one full point + the full call to action
    (~70-90 words), long is a hook + 3 points + the call to action
    (~130-180 words, the original default). Plain sentences only,
    so Edge TTS reads it naturally. The topic is named in the hook
    and in every point.
    """
    topic = " ".join(str(topic or "").split()).strip()
    if not topic:
        raise ValueError("Write a topic first.")
    length = (length or "long").strip().lower()
    if length not in TOPIC_LENGTHS:
        length = "long"
    title_topic = topic[0].upper() + topic[1:] if topic else topic
    hook = _HOOKS[hash(topic) % len(_HOOKS)].format(topic=title_topic)
    if length == "short":
        point = _POINT_TEMPLATES_SHORT[
            hash(topic) % len(_POINT_TEMPLATES_SHORT)].format(topic=topic)
        return " ".join([hook, point, _CTA_SHORT.format(topic=topic)])
    if length == "medium":
        point = _POINT_TEMPLATES[
            hash(topic) % len(_POINT_TEMPLATES)].format(topic=topic)
        return " ".join([hook, point, _CTA.format(topic=topic)])
    points = [t.format(topic=topic) for t in _POINT_TEMPLATES]
    return " ".join([hook] + points + [_CTA.format(topic=topic)])


def _groq_script(topic, api_key, length="long", timeout=30):
    """Ask Groq's free model for a short spoken script. Plain
    urllib, OpenAI-compatible JSON. Raises on any failure; the
    caller falls back to the template script."""
    low, high = _LLM_WORD_TARGETS.get(length, _LLM_WORD_TARGETS["long"])
    body = json.dumps({
        "model": "llama-3.1-8b-instant",
        "messages": [
            {"role": "system",
             "content": ("Write a short spoken video script, %d to %d "
                         "words, plain sentences for a voiceover. Hook "
                         "line first, then short points, then a call "
                         "to action. No headings, no bullet points, no "
                         "stage directions." % (low, high))},
            {"role": "user",
             "content": "Topic: " + str(topic)},
        ],
        "temperature": 0.7,
        "max_tokens": _LLM_MAX_TOKENS.get(
            length, _LLM_MAX_TOKENS["long"]),
    }).encode("utf-8")
    request = _request(
        "https://api.groq.com/openai/v1/chat/completions",
        data=body,
        headers={"Content-Type": "application/json",
                 "Authorization": "Bearer " + api_key},
        method="POST")
    with _open(request, timeout=timeout) as response:
        data = json.loads(response.read().decode("utf-8"))
    text = (data["choices"][0]["message"]["content"] or "").strip()
    if len(text.split()) < max(20, low - 10):
        raise ValueError("Groq returned a script that is too short.")
    return text


def _gemini_script(topic, api_key, length="long", timeout=30):
    """Ask Gemini's free model for a short spoken script. Plain
    urllib. Raises on any failure; the caller falls back to the
    template script."""
    low, high = _LLM_WORD_TARGETS.get(length, _LLM_WORD_TARGETS["long"])
    prompt = ("Write a short spoken video script, %d to %d words, "
              "plain sentences for a voiceover. Hook line first, then "
              "short points, then a call to action. No headings, no "
              "bullet points, no stage directions. Topic: %s"
              % (low, high, str(topic)))
    body = json.dumps({
        "contents": [{"parts": [{"text": prompt}]}],
    }).encode("utf-8")
    # Key in a header, never in the URL: URLs end up in error
    # messages and logs, headers do not.
    url = ("https://generativelanguage.googleapis.com/v1beta/models/"
           "gemini-2.0-flash:generateContent")
    request = _request(
        url, data=body,
        headers={"Content-Type": "application/json",
                 "x-goog-api-key": api_key},
        method="POST")
    with _open(request, timeout=timeout) as response:
        data = json.loads(response.read().decode("utf-8"))
    parts = (data["candidates"][0]["content"]["parts"])
    text = " ".join(p.get("text", "") for p in parts).strip()
    if len(text.split()) < max(20, low - 10):
        raise ValueError("Gemini returned a script that is too short.")
    return text


def generate_script(topic, llm_provider="", api_key="", length="long"):
    """Build a script for a topic. Returns (script, note).

    provider "groq" or "gemini" with a key: try the free LLM first.
    On ANY failure, or with no key, fall back to the rule-based
    template script and say so in the note. The key is used only
    inside this one call, never stored or logged. length "short" /
    "medium" / "long" tunes the script to about 15 / 30 / 60
    spoken seconds (see build_template_script).
    """
    topic = " ".join(str(topic or "").split()).strip()
    if not topic:
        raise ValueError("Write a topic first.")
    length = (length or "long").strip().lower()
    if length not in TOPIC_LENGTHS:
        length = "long"
    provider = (llm_provider or "").strip().lower()
    key = (api_key or "").strip()
    if provider in ("groq", "gemini") and key:
        try:
            if provider == "groq":
                script = _groq_script(topic, key, length=length)
            else:
                script = _gemini_script(topic, key, length=length)
            return script, "Script written by %s (free model)." % provider
        except Exception:  # noqa: BLE001 - fall back, never fail
            # Generic note only: str(exc) can contain the request
            # URL, and with it a key on some providers.
            return (build_template_script(topic, length=length),
                    "Free LLM call failed, so the built-in template "
                    "script was used instead.")
    return (build_template_script(topic, length=length),
            "Template script (no free LLM key given).")


# ---------------------------------------------------------------------------
# Stock material: free Pexels video, or the user's own uploads.
# ---------------------------------------------------------------------------

def _stock_failure_reason(service, exc):
    """Plain-English reason a stock API call failed.

    HTTP 400/401/403 from these APIs means the key was rejected;
    anything network-shaped means the app could not reach the
    service at all. The key itself is never included.
    """
    if isinstance(exc, urllib.error.HTTPError):
        if exc.code in (400, 401, 403):
            if service == "Pixabay":
                return ("Pixabay key looks wrong. Copy the full key "
                        "from pixabay.com/api/docs and paste it "
                        "again.")
            return ("Pexels key looks wrong. Copy the full key "
                    "from pexels.com/api and paste it again.")
        return ("%s is busy right now (error %d). Wait a minute "
                "and try again." % (service, exc.code))
    if isinstance(exc, (urllib.error.URLError, OSError)):
        return ("Could not reach %s. Check your internet "
                "connection and try again." % service)
    return ("%s returned something unexpected. Try again." % service)


_STOCK_MAX_BYTES = 200 * 1024 * 1024


def _safe_stock_id(value):
    """API id for a filename: alphanumerics, - and _ only."""
    safe = "".join(c for c in str(value or "clip")
                   if c.isalnum() or c in ("-", "_"))
    return safe[:40] or "clip"


def _download_stock_file(link, dest):
    """Download one stock file to dest. HTTPS only, streamed with
    a size cap; a partial/oversized file is removed. Returns
    True on success."""
    if not str(link or "").lower().startswith("https://"):
        return False
    request = _request(link)
    written = 0
    try:
        with _open(request, timeout=120) as response, \
                open(dest, "wb") as out:
            while True:
                chunk = response.read(1024 * 256)
                if not chunk:
                    break
                written += len(chunk)
                if written > _STOCK_MAX_BYTES:
                    out.close()
                    Path(dest).unlink(missing_ok=True)
                    return False
                out.write(chunk)
    except Exception:
        Path(dest).unlink(missing_ok=True)
        return False
    return written > 0


def fetch_stock(topic, pexels_key="", count=3):
    """Download up to `count` free Pexels stock videos for a topic.

    Returns (paths, reason): paths is a list of local files in
    storage/material/; reason is None on success, otherwise a
    short plain-English message saying WHY nothing came back
    (wrong key / no videos for the topic / no internet), so the
    UI can tell the user what to fix instead of a bare "returned
    no videos". No key or no topic returns ([], None): that is
    not an error, the caller messages it. The key is used only
    inside this one call, never stored or logged, and never
    appears in the reason.
    """
    key = (pexels_key or "").strip()
    if not key:
        return [], None
    topic = " ".join(str(topic or "").split()).strip()
    if not topic:
        return [], None
    try:
        url = ("https://api.pexels.com/videos/search?query="
               + urllib.parse.quote(topic)
               + "&per_page=" + str(max(1, min(10, int(count)))))
        request = _request(url, headers={"Authorization": key})
        with _open(request, timeout=30) as response:
            data = json.loads(response.read().decode("utf-8"))
    except Exception as exc:
        return [], _stock_failure_reason("Pexels", exc)
    videos = []
    if isinstance(data, dict):
        videos = (data.get("videos") or [])[:count]
    if not videos:
        return [], ("Pexels has no videos for this topic. Try a "
                    "shorter English topic, like nature.")
    paths = []
    folder = material_storage_dir()
    for video in videos:
        try:
            files = video.get("video_files") or []
            if not files:
                continue
            link = files[0].get("link")
            if not link:
                continue
            dest = folder / ("%s_%s.mp4"
                             % (uuid.uuid4().hex[:8],
                                _safe_stock_id(video.get("id"))))
            if _download_stock_file(link, dest):
                paths.append(str(dest))
        except Exception:
            continue
    if not paths:
        return [], ("Pexels videos could not be downloaded. Check "
                    "your internet connection and try again.")
    return paths, None


def fetch_pixabay(topic, pixabay_key="", count=3):
    """Download up to `count` free Pixabay stock videos for a topic.

    Same contract as fetch_stock: returns (paths, reason), the
    user's own FREE Pixabay key is used only inside this one
    call, never stored or logged, and never appears in the
    reason. Pixabay's video sizes are tried largest first
    (large, medium, small, tiny).
    """
    key = (pixabay_key or "").strip()
    if not key:
        return [], None
    topic = " ".join(str(topic or "").split()).strip()
    if not topic:
        return [], None
    try:
        url = ("https://pixabay.com/api/videos/?key="
               + urllib.parse.quote(key)
               + "&q=" + urllib.parse.quote(topic[:100])
               + "&per_page=" + str(max(1, min(10, int(count))))
               + "&safesearch=true")
        request = _request(url)
        with _open(request, timeout=30) as response:
            data = json.loads(response.read().decode("utf-8"))
    except Exception as exc:
        return [], _stock_failure_reason("Pixabay", exc)
    hits = []
    if isinstance(data, dict):
        hits = (data.get("hits") or [])[:count]
    if not hits:
        return [], ("Pixabay has no videos for this topic. Try a "
                    "shorter English topic, like nature.")
    paths = []
    folder = material_storage_dir()
    for hit in hits:
        try:
            videos = hit.get("videos") or {}
            link = None
            for size in ("large", "medium", "small", "tiny"):
                entry = videos.get(size) or {}
                if entry.get("url"):
                    link = entry["url"]
                    break
            if not link:
                continue
            dest = folder / ("%s_pixabay_%s.mp4"
                             % (uuid.uuid4().hex[:8],
                                _safe_stock_id(hit.get("id"))))
            if _download_stock_file(link, dest):
                paths.append(str(dest))
        except Exception:
            continue
    if not paths:
        return [], ("Pixabay videos could not be downloaded. Check "
                    "your internet connection and try again.")
    return paths, None


def choose_material(topic, stock_source="auto", pexels_key="",
                    pixabay_key="", own_paths=None, count=3):
    """Pick the material for a topic video. Returns (paths, note).

    Order: "auto" tries Pexels first (when a key is given), then
    Pixabay (when a key is given), then the user's own clips.
    "pexels" / "pixabay" try only that stock source, then the
    user's own clips. paths is [] only when there is no stock AND
    no own clips. The note says plainly what was used, so the UI
    can show it. Keys are used only inside this one call, never
    stored or logged.
    """
    own = [str(p) for p in (own_paths or [])
           if Path(str(p)).is_file()]
    source = (stock_source or "auto").strip().lower()
    if source not in STOCK_SOURCES:
        source = "auto"
    reasons = []
    if source in ("auto", "pexels") and (pexels_key or "").strip():
        paths, reason = fetch_stock(topic, pexels_key, count=count)
        if paths:
            return paths, ("Stock video from Pexels (%d clip%s)."
                           % (len(paths), "s" if len(paths) != 1 else ""))
        if reason:
            reasons.append(reason)
    if source in ("auto", "pixabay") and (pixabay_key or "").strip():
        paths, reason = fetch_pixabay(topic, pixabay_key, count=count)
        if paths:
            return paths, ("Stock video from Pixabay (%d clip%s)."
                           % (len(paths), "s" if len(paths) != 1 else ""))
        if reason:
            reasons.append(reason)
    if own:
        if reasons:
            return own, (" ".join(reasons)
                         + " Using your own clips instead.")
        if source == "auto":
            return own, "No stock key given, using your own clips."
        return own, ("No %s key given, using your own clips."
                     % ("Pexels" if source == "pexels" else "Pixabay"))
    if reasons:
        return [], (" ".join(reasons)
                    + " Upload your own clips, or fix this and "
                      "try again.")
    return [], ("No material video. Upload your own clips, or add a "
                "free Pexels or Pixabay key so stock video can be "
                "fetched.")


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
            "free Pexels or Pixabay key so stock video can be fetched.")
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


def _preset_for_caption_style(label):
    """UI caption label ("Word by word", "yellow highlight", ...)
    -> core/captions.py preset key. Unknown labels, and a captions
    module without that preset, fall back to "yellow_highlight".
    Checked at runtime, so a captions.py without the word-by-word
    preset simply burns the default style instead of crashing."""
    wanted = " ".join(str(label or "").split()).strip().lower()
    try:
        labels = getattr(captions_module, "PRESET_LABELS", {}) or {}
        presets = getattr(captions_module, "STYLE_PRESETS", {}) or {}
        for key, value in labels.items():
            if str(value).strip().lower() == wanted and key in presets:
                return key
    except Exception:
        pass
    return "yellow_highlight"


def make_topic_video(topic, script, voice, material_paths, out_path,
                     captions_on=True, voiceover_path=None,
                     caption_style="yellow highlight"):
    """Build a 9:16 topic video with voiceover + captions.

    topic: the topic string. script: the spoken script (validated).
    voice: an edge-tts ShortName. material_paths: local video files
    (user uploads or Pexels downloads); must not be empty.
    out_path: the final MP4. captions_on: burn captions + write SRT.
    voiceover_path: optional pre-made voiceover MP3 (tests use a
    generated tone file as a stand-in, so the pipeline can be
    tested without live Edge TTS synthesis). caption_style: the UI
    caption label ("Word by word" burns the word_by_word karaoke
    preset, anything unknown falls back to yellow highlight).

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
            "free Pexels or Pixabay key so stock video can be fetched.")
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
                    words, preset=_preset_for_caption_style(
                        caption_style)),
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
