"""Topic-to-video for the SECOND PAGE ONLY (Batch & History).

What this is for: turn a TOPIC into a 9:16 vertical video with a
free voiceover and burned-in captions. The script comes from a
free LLM (Groq or Gemini, user's own free key) or from a
rule-based template when there is no key. The pictures come from
free Pixabay, Coverr or Pexels stock video (user's own free
key) or from the user's own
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
storage/voiceovers/, stock downloads in storage/material/.
"""

import base64
import json
import os
import re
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
# /api/config). Auto order: Pixabay first, then Coverr, then
# Pexels, then the user's own clips. Pixabay and Coverr come
# first because Pexels has paused new API keys, so a new user
# can still get a free Pixabay or Coverr key; an existing
# Pexels key still works as the last stock try. A named source
# tries only that stock, then falls back to the user's own clips.
STOCK_SOURCES = ("auto", "pixabay", "coverr", "pexels")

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
    result = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                            timeout=timeout)
    if result.returncode != 0:
        from core.export_errors import plain_export_error
        raise RuntimeError(plain_export_error("", "FFmpeg encoding"))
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
                return ("Pixabay key looks wrong. Copy the full "
                        "key from pixabay.com/api/docs and paste "
                        "it again in the Pixabay box above.")
            if service == "Coverr":
                return ("Coverr key looks wrong. Copy the full "
                        "key from coverr.co/developers and paste "
                        "it again in the Coverr box above.")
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


def _coverr_hits(data):
    """Video hits from a Coverr response, defensively.

    The list may sit under "hits", "videos", "data" or "results"
    (or the response may be the list itself, or one of those keys
    may hold a dict wrapping the list). Anything unexpected
    returns [] instead of crashing.
    """
    if isinstance(data, list):
        return data
    if not isinstance(data, dict):
        return []
    for key in ("hits", "videos", "data", "results"):
        value = data.get(key)
        if isinstance(value, list):
            return value
        if isinstance(value, dict):
            nested = _coverr_hits(value)
            if nested:
                return nested
    return []


def _coverr_mp4_url(value):
    """One https mp4 URL from a Coverr field value, or None.

    The value may be a plain URL string, a dict holding the URL
    under url/src/link/mp4-style keys, or a list of those.
    Thumbnail / poster / image URLs are never picked.
    """
    if isinstance(value, str):
        link = value.strip()
        lowered = link.lower()
        if not lowered.startswith("https://"):
            return None
        if any(ext in lowered for ext in
               (".jpg", ".jpeg", ".png", ".webp", ".gif")):
            return None
        return link
    if isinstance(value, dict):
        for key in ("mp4", "mp4_url", "mp4_download", "url",
                    "download_url", "video_url", "src", "link"):
            link = _coverr_mp4_url(value.get(key))
            if link:
                return link
        for key, item in value.items():
            if "mp4" in str(key).lower():
                link = _coverr_mp4_url(item)
                if link:
                    return link
        return None
    if isinstance(value, (list, tuple)):
        for item in value:
            link = _coverr_mp4_url(item)
            if link:
                return link
    return None


def _coverr_hit_url(hit):
    """The mp4 URL for one Coverr hit, or None. Field names vary
    (mp4, mp4_url, urls.mp4, video_url, download_url, src), so
    each plausible shape is checked; hits without an https mp4
    URL are skipped by the caller."""
    if not isinstance(hit, dict):
        return None
    for key in ("mp4", "mp4_url", "urls", "video_url",
                "download_url", "src", "video", "file"):
        link = _coverr_mp4_url(hit.get(key))
        if link:
            return link
    return None


def fetch_coverr(topic, coverr_key="", count=3):
    """Download up to `count` free Coverr stock videos for a topic.

    Same contract as fetch_stock / fetch_pixabay: returns
    (paths, reason), the user's own FREE Coverr key is used only
    inside this one call, never stored or logged, and never
    appears in the reason. The key travels in the x-api-key
    header, never in the URL, so it cannot leak through a URL in
    an error message or log.
    """
    key = (coverr_key or "").strip()
    if not key:
        return [], None
    topic = " ".join(str(topic or "").split()).strip()
    if not topic:
        return [], None
    try:
        url = ("https://api.coverr.co/videos?query="
               + urllib.parse.quote(topic[:100])
               + "&urls=true&sort=popular")
        request = _request(url, headers={"x-api-key": key})
        with _open(request, timeout=30) as response:
            data = json.loads(response.read().decode("utf-8"))
    except Exception as exc:
        return [], _stock_failure_reason("Coverr", exc)
    hits = [hit for hit in _coverr_hits(data)
            if _coverr_hit_url(hit)][:count]
    if not hits:
        return [], ("Coverr has no videos for this topic. Try a "
                    "shorter English topic, like nature.")
    paths = []
    folder = material_storage_dir()
    for hit in hits:
        try:
            link = _coverr_hit_url(hit)
            if not link:
                continue
            hit_id = (hit.get("id") or hit.get("_id")
                      or hit.get("slug") or "clip")
            dest = folder / ("%s_coverr_%s.mp4"
                             % (uuid.uuid4().hex[:8],
                                _safe_stock_id(hit_id)))
            if _download_stock_file(link, dest):
                paths.append(str(dest))
        except Exception:
            continue
    if not paths:
        return [], ("Coverr videos could not be downloaded. Check "
                    "your internet connection and try again.")
    return paths, None



# Urdu / Roman-Urdu topic -> English stock keywords (Haroon
# 2026-12-16: "Pixabay has no videos for this topic" dead-end).
_STOCK_WORD_MAP = {
    "قدرت": "nature", "qudrat": "nature", "nature": "nature",
    "اسلام": "islamic mosque", "islam": "islamic mosque",
    "مسجد": "mosque", "masjid": "mosque", "قرآن": "quran",
    "quran": "quran", "نماز": "prayer mosque", "namaz": "prayer",
    "محبت": "love couple", "mohabbat": "love", "love": "love",
    "خاندان": "family", "khandan": "family", "family": "family",
    "ماں": "mother family", "maa": "mother", "mother": "mother",
    "بچہ": "child", "bacha": "child", "child": "child",
    "بارش": "rain", "barish": "rain", "rain": "rain",
    "سمندر": "ocean", "samandar": "ocean", "ocean": "ocean",
    "پہاڑ": "mountains", "pahar": "mountains",
    "شہر": "city", "shehar": "city", "city": "city",
    "کھانا": "food", "khana": "food", "food": "food",
    "صحت": "health", "sehat": "health", "health": "health",
    "پیسہ": "money business", "paisa": "money",
    "کاروبار": "business", "karobar": "business",
    "سفر": "travel", "safar": "travel", "travel": "travel",
    "رات": "night sky", "raat": "night", "صبح": "sunrise",
    "subah": "sunrise", "sunrise": "sunrise", "sunset": "sunset",
    "درخت": "forest trees", "jangal": "forest", "forest": "forest",
    "پانی": "water river", "pani": "water", "river": "river",
    "گھر": "home",
    "آسمان": "sky",
    "چاند": "moon",
    "سورج": "sun",
    "پھول": "flowers",
    "گاؤں": "village",
    "محنت": "work",
    "صبر": "patience calm",
    "دعا": "prayer hands",
    "رمضان": "ramadan",
    "عید": "eid",
    "کعبہ": "kaaba mecca",
    "مدینہ": "medina",
    "صحرا": "desert",
    "دریا": "river",
    "بادل": "clouds",
    "ستارے": "stars",
    "شام": "sunset",
    "پرندے": "birds",
    "زندگی": "life",
    "موت": "grave",
    "جنت": "paradise",
    "دل": "heart",
    "آنسو": "tears",
    "مسکراہٹ": "smile",
    "دوست": "friends",
    "شادی": "wedding",
    "کار": "car",
    "بازار": "market",
    "اسکول": "school",
    "کتاب": "book",
    "روشنی": "light",
    "ghar": "home",
    "aasman": "sky",
    "chand": "moon",
    "suraj": "sun",
    "phool": "flowers",
    "gaon": "village",
    "mehnat": "work",
    "sabr": "patience calm",
    "dua": "prayer hands",
    "ramadan": "ramadan",
    "eid": "eid",
    "kaaba": "kaaba mecca",
    "madina": "medina",
    "sehra": "desert",
    "darya": "river",
    "badal": "clouds",
    "sitare": "stars",
    "shaam": "sunset",
    "parinde": "birds",
    "zindagi": "life",
    "maut": "grave",
    "jannat": "paradise",
    "dil": "heart",
    "aansu": "tears",
    "muskurahat": "smile",
    "dost": "friends",
    "shadi": "wedding",
    "bazaar": "market",
    "school": "school",
    "kitab": "book",
    "roshni": "light",
    "pahar": "mountain",
    "jangal": "forest",
}
_STOCK_STOP = {"the","a","an","of","and","or","to","in","on","for",
               "ka","ki","ke","hai","hain","aur","mein","par","se",
               "ko","yeh","woh","ek","bhi","kya","kyun","kaise"}


def stock_query_variants(topic):
    """Topic -> search queries, best first, never empty.
    Urdu/Roman alfaaz English mein, phir chhoti query, aakhir
    mein nature/islamic fallback taake video rukay nahi."""
    raw = " ".join(str(topic or "").split()).strip()
    words = [w.strip(".,!?;:()[]{}\"'") for w in raw.split()]
    mapped = []
    for w in words:
        lw = w.lower()
        if lw in _STOCK_WORD_MAP:
            mapped.extend(_STOCK_WORD_MAP[lw].split())
        elif lw.isascii() and lw not in _STOCK_STOP and len(lw) > 2:
            mapped.append(lw)
    mapped = list(dict.fromkeys(mapped))
    variants = []
    def add(q):
        q = " ".join(str(q or "").split()).strip()
        if q and q.lower() not in [v.lower() for v in variants]:
            variants.append(q)
    if raw.isascii():
        add(raw[:100])
    if mapped:
        add(" ".join(mapped[:4]))
        add(" ".join(mapped[:2]))
        add(mapped[0])
    joined = " ".join(mapped)
    if any(k in joined for k in ("mosque", "quran", "islamic", "prayer")):
        add("islamic mosque"); add("mosque sunset")
    add("nature"); add("beautiful nature landscape")
    return variants


def choose_material(topic, stock_source="auto", pexels_key="",
                    pixabay_key="", coverr_key="", own_paths=None,
                    count=3):
    """Pick the material for a topic video. Returns (paths, note).

    Auto order: Pixabay first, then Coverr, then Pexels (each
    only when the user gave that key), then the user's own
    clips. Pixabay and Coverr come first because Pexels has
    paused new API keys; an existing Pexels key still works as
    the last stock try. If one source fails in Auto, the next
    source the user gave a key for is tried before giving up,
    and the final note names every source tried with its plain
    reason. "pixabay" / "coverr" / "pexels" try only that stock
    source, then the user's own clips. paths is [] only when
    there is no stock AND no own clips. Keys are used only
    inside this one call, never stored or logged.
    """
    own = [str(p) for p in (own_paths or [])
           if Path(str(p)).is_file()]
    source = (stock_source or "auto").strip().lower()
    if source not in STOCK_SOURCES:
        source = "auto"
    # (source name, display name, key, fetch function), in Auto
    # order: Pixabay, Coverr, Pexels (see docstring).
    stock_plan = (
        ("pixabay", "Pixabay", pixabay_key, fetch_pixabay),
        ("coverr", "Coverr", coverr_key, fetch_coverr),
        ("pexels", "Pexels", pexels_key, fetch_stock),
    )
    reasons = []
    queries = stock_query_variants(topic)
    for name, label, key, fetch in stock_plan:
        if source not in ("auto", name):
            continue
        if not (key or "").strip():
            continue
        for query in queries:
            paths, reason = fetch(query, key, count=count)
            if paths:
                note = ("Stock video from %s (%d clip%s), "
                        "searched: %s."
                        % (label, len(paths),
                           "s" if len(paths) != 1 else "", query))
                return paths, note
            if reason and "key looks wrong" in reason:
                reasons.append(reason)
                break
            if reason and "has no videos" not in reason:
                reasons.append(reason)
                break
    if own:
        if reasons:
            return own, (" ".join(reasons)
                         + " Using your own clips instead.")
        if source == "auto":
            return own, "No stock key given, using your own clips."
        label = dict((name, label)
                     for name, label, _key, _fetch in stock_plan)
        return own, ("No %s key given, using your own clips."
                     % label[source])
    if reasons:
        return [], (" ".join(reasons)
                    + " Upload your own clips, or fix this and "
                      "try again.")
    return [], ("No material video. No stock key yet, so no "
                "stock video can be "
                "fetched. Get a free key: Pixabay - log in at "
                "pixabay.com/api/docs, the key is shown on that "
                "page; or Coverr - coverr.co/developers. Paste "
                "the key in the Pixabay or Coverr box on this "
                "page, then press Generate again. Or upload "
                "your own clips instead.")



# ---------------------------------------------------------------------------
# AI images: per-scene prompts, uploaded images, free Cloudflare images.
# Second page only. The user copies a prompt to any AI platform,
# uploads the images back, and the app makes voiceover + video by
# itself; or Cloudflare Workers AI (free tier) makes the images.
# ---------------------------------------------------------------------------

IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".webp")
IMAGE_MAX_BYTES = 20 * 1024 * 1024
IMAGE_PROMPT_SUFFIX = ("Vertical 9:16 portrait composition, natural "
                       "and realistic, soft natural light, cinematic "
                       "but not over-stylised, clear main subject, "
                       "no text, no watermark, no logo.")
MATERIAL_MODES = ("stock", "own", "ai_images", "ai_generate")


def split_script_scenes(script, max_scenes=6):
    """Split a script into scenes (one image prompt per scene).

    Sentences are the scenes; a long script merges neighbouring
    sentences down to max_scenes so the user never has to make
    too many images. Returns a list of scene texts.
    """
    text = " ".join(str(script or "").split()).strip()
    if not text:
        return []
    sentences = [part.strip() for part in
                 re.split(r"(?<=[.!?])\s+", text) if part.strip()]
    if not sentences:
        sentences = [text]
    max_scenes = max(1, int(max_scenes))
    while len(sentences) > max_scenes:
        # Merge the shortest neighbouring pair.
        index = min(range(len(sentences) - 1),
                    key=lambda i: len(sentences[i]) + len(sentences[i + 1]))
        sentences[index:index + 2] = [
            sentences[index] + " " + sentences[index + 1]]
    return sentences


def scene_weights(scenes):
    """Scene durations follow scene word counts."""
    return [max(1, len(str(scene).split())) for scene in scenes]


def _template_image_prompts(topic, scenes):
    prompts = []
    for scene in scenes:
        clean = scene.rstrip(".!?").strip()
        prompts.append(
            "A clear visual scene for a short video about %s, "
            "showing: %s. %s"
            % (topic or "this topic", clean, IMAGE_PROMPT_SUFFIX))
    return prompts


def _llm_image_prompts(topic, scenes, provider, api_key, timeout=30):
    """Ask the user's free Groq/Gemini key for better prompts.
    Raises on any failure; the caller falls back to templates.
    The key is used only inside this one call."""
    numbered = "\n".join("%d. %s" % (i + 1, scene)
                          for i, scene in enumerate(scenes))
    instruction = (
        "Write one image prompt per numbered scene below, for a "
        "vertical short video about %s. Reply with exactly %d "
        "numbered lines, one prompt per line, nothing else. Each "
        "prompt describes only what is seen. End every prompt "
        "with: %s\nScenes:\n%s"
        % (topic, len(scenes), IMAGE_PROMPT_SUFFIX, numbered))
    if provider == "groq":
        body = json.dumps({
            "model": "llama-3.1-8b-instant",
            "messages": [{"role": "user", "content": instruction}],
            "temperature": 0.7,
            "max_tokens": 120 * len(scenes) + 100,
        }).encode("utf-8")
        request = _request(
            "https://api.groq.com/openai/v1/chat/completions",
            data=body,
            headers={"Content-Type": "application/json",
                     "Authorization": "Bearer " + api_key},
            method="POST")
        with _open(request, timeout=timeout) as response:
            data = json.loads(response.read().decode("utf-8"))
        text = data["choices"][0]["message"]["content"] or ""
    else:
        body = json.dumps({
            "contents": [{"parts": [{"text": instruction}]}],
        }).encode("utf-8")
        request = _request(
            "https://generativelanguage.googleapis.com/v1beta/"
            "models/gemini-2.0-flash:generateContent",
            data=body,
            headers={"Content-Type": "application/json",
                     "x-goog-api-key": api_key},
            method="POST")
        with _open(request, timeout=timeout) as response:
            data = json.loads(response.read().decode("utf-8"))
        parts = data["candidates"][0]["content"]["parts"]
        text = " ".join(part.get("text", "") for part in parts)
    lines = []
    for line in str(text).splitlines():
        cleaned = re.sub(r"^\s*\d+[.)]\s*", "", line).strip()
        if cleaned:
            lines.append(cleaned)
    if len(lines) != len(scenes):
        raise ValueError("LLM returned the wrong number of prompts.")
    prompts = []
    for line in lines:
        if "no text" not in line.lower():
            line = line.rstrip(".") + ". " + IMAGE_PROMPT_SUFFIX
        prompts.append(line)
    return prompts


# ClipCut-inspired visual style presets (2026-12-16): niche-tagged
# prompt styles for AI images. Free: only prompt text changes.
IMAGE_STYLE_PRESETS = {
    "": ("Auto (no style)", ""),
    "cinematic": ("Cinematic film", "cinematic film still, dramatic lighting, shallow depth of field, film grain"),
    "photorealistic": ("Photorealistic", "photorealistic, ultra detailed, natural light, 85mm photo"),
    "dark_moody": ("Dark and moody (Islamic/horror)", "dark moody atmosphere, deep shadows, soft rim light, peaceful and cinematic"),
    "islamic_nature": ("Islamic nature", "serene Islamic nature scene, mosque silhouette at dawn, golden light, peaceful, no people faces"),
    "storybook": ("Storybook (kids/stories)", "warm storybook illustration, soft colours, gentle painterly style"),
    "anime": ("Anime", "anime style illustration, vibrant colours, clean line art"),
    "cartoon_3d": ("3D cartoon", "3D animated movie style, Pixar-like render, soft studio lighting"),
    "editorial": ("Editorial collage (finance/news)", "editorial magazine collage, bold shapes, halftone texture, modern layout"),
    "pixel_art": ("Pixel art (gaming)", "detailed pixel art, retro game style, vibrant palette"),
    "oil_painting": ("Oil painting (history/art)", "classical oil painting, visible brushstrokes, rich colours"),
    "watercolour": ("Watercolour", "soft watercolour painting, gentle washes, paper texture"),
    "neon_cyberpunk": ("Neon cyberpunk (tech)", "neon cyberpunk city, glowing signs, futuristic, high contrast"),
    "minimal_flat": ("Minimal flat (education)", "minimal flat vector illustration, clean shapes, lots of empty space"),
    "vintage_film": ("Vintage film (history)", "vintage 1970s film photo, warm faded colours, grain"),
    "luxury_gold": ("Luxury gold (business)", "luxury black and gold, premium product photography, dramatic spotlight"),
    "fitness_bold": ("Fitness bold", "bold fitness photography, high contrast, energetic, gym atmosphere"),
    "food_closeup": ("Food close-up", "appetising food photography close-up, steam, warm light, shallow depth"),
    "travel_drone": ("Travel drone", "aerial drone travel photography, stunning landscape, golden hour"),
    "horror_dark": ("Horror dark", "dark horror atmosphere, fog, eerie light, suspenseful"),
    "comic_pop": ("Comic pop art", "comic book pop art, bold outlines, halftone dots, bright colours"),
}


def apply_image_style(prompts, style):
    """Append the chosen visual style to every image prompt."""
    entry = IMAGE_STYLE_PRESETS.get(str(style or "").strip().lower())
    if not entry or not entry[1]:
        return list(prompts or [])
    return ["%s Style: %s." % (str(p).rstrip(), entry[1])
            for p in (prompts or [])]


def build_image_prompts(topic, script, llm_provider="", api_key="", style=""):
    """One copyable English image prompt per scene.

    Returns (scenes, prompts, note). Template-based and free by
    default; when the user already gave a free Groq/Gemini key
    it may improve the prompts, with template fallback on any
    failure. The key is never stored or logged.
    """
    topic = " ".join(str(topic or "").split()).strip()
    scenes = split_script_scenes(
        voiceover_module.strip_role_tags(script))
    if not scenes:
        return [], [], "Write a topic or script first."
    provider = (llm_provider or "").strip().lower()
    key = (api_key or "").strip()
    if provider in ("groq", "gemini") and key:
        try:
            prompts = _llm_image_prompts(topic, scenes, provider, key)
            return scenes, apply_image_style(prompts, style), ("Image prompts written by %s "
                                     "(free model)." % provider)
        except Exception:
            pass  # generic fallback; str(exc) can contain a URL/key
    return (scenes, apply_image_style(_template_image_prompts(topic, scenes), style),
            "Image prompts ready. Copy one prompt per image.")


def validate_image_file(path):
    """Plain-English error for a bad uploaded image, else None.

    Type by extension AND magic bytes, size capped. The
    original file is only read, never modified.
    """
    candidate = Path(str(path))
    if not candidate.is_file():
        return "One image file was not found. Upload the images again."
    if candidate.suffix.lower() not in IMAGE_EXTENSIONS:
        return ("Only JPG, PNG or WebP images are allowed. "
                "Upload the generated images, not a video.")
    try:
        size = candidate.stat().st_size
        with open(candidate, "rb") as handle:
            head = handle.read(16)
    except OSError:
        return "One image could not be read. Upload the images again."
    if size <= 0:
        return "One image is empty. Upload the images again."
    if size > IMAGE_MAX_BYTES:
        return "One image is too big (max 20 MB each)."
    suffix = candidate.suffix.lower()
    if suffix in (".jpg", ".jpeg") and not head.startswith(b"\xff\xd8"):
        return "One file is not a real JPG image."
    if suffix == ".png" and not head.startswith(b"\x89PNG"):
        return "One file is not a real PNG image."
    if suffix == ".webp" and not (
            head.startswith(b"RIFF") and head[8:12] == b"WEBP"):
        return "One file is not a real WebP image."
    return None


def plan_image_segments(image_paths, weights, total_duration):
    """Map images to scenes in order. Returns [(path, seconds)].

    Same count: each image fills its scene. Fewer images than
    scenes: images repeat in order. More images than scenes:
    every image is used, sharing the total time equally.
    """
    images = [str(path) for path in (image_paths or [])]
    total = float(total_duration)
    if not images or total <= 0:
        return []
    weights = [max(1.0, float(w)) for w in (weights or [])]
    if len(images) > len(weights):
        each = total / len(images)
        return [(image, each) for image in images]
    if not weights:
        weights = [1.0] * len(images)
    scale = total / sum(weights)
    return [(images[i % len(images)], weight * scale)
            for i, weight in enumerate(weights)]


def _image_segment_cmd(src, dest, seconds, index):
    """FFmpeg command: one still image, slow Ken Burns zoom/pan,
    1080x1920, 30 fps. Direction alternates so scenes differ."""
    frames = max(1, int(round(float(seconds) * 30)))
    # Subtle zoom pulse at every scene change (retention): a
    # small extra zoom that settles within about half a second.
    pulse = "+0.04*exp(-on/7)"
    if index % 3 == 0:      # slow zoom in
        zoom = "1+0.16*on/%d%s" % (frames, pulse)
        x = "iw/2-(iw/zoom/2)"
        y = "ih/2-(ih/zoom/2)"
    elif index % 3 == 1:    # slow zoom out
        zoom = "1.16-0.16*on/%d%s" % (frames, pulse)
        x = "iw/2-(iw/zoom/2)"
        y = "ih/2-(ih/zoom/2)"
    else:                   # slow pan with a gentle zoom
        zoom = "1.06+0.08*on/%d%s" % (frames, pulse)
        x = "(iw-iw/zoom)*on/%d" % frames
        y = "ih/2-(ih/zoom/2)"
    # Smooth fade transition into and out of every scene, so
    # scenes melt into each other instead of hard-cutting.
    fade_seconds = min(0.25, float(seconds) / 3.0)
    fade_out_start = max(0.0, float(seconds) - fade_seconds)
    filter_chain = (
        "scale=1620:2880:force_original_aspect_ratio=increase,"
        "crop=1620:2880,"
        "zoompan=z='%s':x='%s':y='%s':d=%d:s=1080x1920:fps=30,"
        "fade=t=in:st=0:d=%.3f,fade=t=out:st=%.3f:d=%.3f,"
        "format=yuv420p"
        % (zoom, x, y, frames, fade_seconds, fade_out_start,
           fade_seconds))
    return ["ffmpeg", "-y", "-v", "error", "-loop", "1",
            "-i", str(src), "-vf", filter_chain,
            "-frames:v", str(frames), "-c:v", "libx264",
            "-preset", "veryfast", "-an", str(dest)]


def assemble_image_material(image_paths, duration, out_path,
                            weights=None):
    """Render uploaded/generated images into 1080x1920 material
    with a slow zoom/pan per scene, exactly `duration` long.
    Originals are never modified."""
    paths = [str(p) for p in (image_paths or []) if Path(str(p)).is_file()]
    if not paths:
        raise RuntimeError("Upload at least one image first.")
    for path in paths:
        error = validate_image_file(path)
        if error:
            raise RuntimeError(error)
    if shutil.which("ffmpeg") is None:
        raise RuntimeError("FFmpeg is not installed or not on PATH.")
    segments = plan_image_segments(paths, weights, duration)
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        rendered = []
        for i, (src, seconds) in enumerate(segments):
            dest = tmp / ("image%d.mp4" % i)
            _run(_image_segment_cmd(src, dest, seconds, i))
            rendered.append(dest)
        concat_list = tmp / "concat.txt"
        concat_list.write_text(
            "".join("file '%s'\n" % p for p in rendered),
            encoding="utf-8")
        _run([
            "ffmpeg", "-y", "-v", "error", "-f", "concat",
            "-safe", "0", "-i", str(concat_list),
            "-t", str(float(duration)),
            "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-preset", "veryfast", "-an", str(out_path),
        ])
    return str(out_path)


def _cloudflare_failure_reason(exc):
    """Plain-English Cloudflare failure. Token never included."""
    if isinstance(exc, urllib.error.HTTPError):
        if exc.code in (400, 401, 403, 404):
            return ("Cloudflare account ID or API token looks "
                    "wrong. Copy both again from your free "
                    "Cloudflare account and paste them again.")
        if exc.code == 429:
            return ("Today's free Cloudflare image limit is "
                    "finished. Try again tomorrow, or use the "
                    "AI images option with your own uploaded "
                    "images.")
        return ("Cloudflare is busy right now (error %d). Wait "
                "a minute and try again." % exc.code)
    if isinstance(exc, (urllib.error.URLError, OSError)):
        return ("Could not reach Cloudflare. Check your internet "
                "connection and try again.")
    return "Cloudflare returned something unexpected. Try again."


def _image_extension(data):
    if data.startswith(b"\xff\xd8"):
        return ".jpg"
    if data.startswith(b"\x89PNG"):
        return ".png"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return ".webp"
    return None


def generate_cloudflare_images(prompts, account_id, api_token):
    """Generate one free image per prompt with Cloudflare
    Workers AI (FLUX.1 schnell, free daily allowance).

    Returns (paths, reason) like the stock fetchers. The token
    travels in the Authorization header only, never in a URL,
    error, or log, and is used only inside this one call. The
    account ID is validated before it enters the URL path.
    """
    account = (account_id or "").strip()
    token = (api_token or "").strip()
    if not account or not token:
        return [], ("Add your free Cloudflare account ID and API "
                    "token, or use the AI images option with "
                    "your own uploaded images.")
    if not re.fullmatch(r"[A-Za-z0-9]{16,64}", account):
        return [], ("Cloudflare account ID looks wrong. Copy the "
                    "full account ID from your free Cloudflare "
                    "account and paste it again.")
    prompts = [str(p) for p in (prompts or []) if str(p).strip()]
    if not prompts:
        return [], "Write a topic first."
    url = ("https://api.cloudflare.com/client/v4/accounts/"
           + account
           + "/ai/run/@cf/black-forest-labs/flux-1-schnell")
    folder = material_storage_dir()
    paths = []
    for prompt in prompts:
        body = json.dumps({"prompt": prompt}).encode("utf-8")
        request = _request(
            url, data=body,
            headers={"Content-Type": "application/json",
                     "Authorization": "Bearer " + token},
            method="POST")
        try:
            with _open(request, timeout=120) as response:
                raw = response.read(IMAGE_MAX_BYTES + 1)
        except Exception as exc:
            return [], _cloudflare_failure_reason(exc)
        if len(raw) > IMAGE_MAX_BYTES:
            return [], "Cloudflare image was too big. Try again."
        data = raw
        if _image_extension(data) is None:
            # JSON shape: {"result": {"image": "<base64>"}}.
            try:
                payload = json.loads(raw.decode("utf-8"))
                encoded = payload["result"]["image"]
                data = base64.b64decode(encoded, validate=True)
            except Exception:
                return [], ("Cloudflare returned something "
                            "unexpected. Try again.")
        extension = _image_extension(data)
        if extension is None or not data:
            return [], ("Cloudflare returned something "
                        "unexpected. Try again.")
        dest = folder / ("%s_cloudflare%s"
                         % (uuid.uuid4().hex[:8], extension))
        dest.write_bytes(data)
        paths.append(str(dest))
    return paths, None




# Retention defaults for the AI-images path: applied by the
# server with no extra steps for the user, all changeable in
# the existing controls (captions style, fade, music, end card).
AI_IMAGE_DEFAULTS = {
    "ken_burns": True,
    "scene_transitions": "fade",
    "zoom_pulse": True,
    "captions_on": True,
    "caption_style": "Word by word",
    "music_volume": 0.12,
    "hook_seconds": 2.5,
    "end_card_if_set": True,
}

IMAGE_PROVIDERS = ("cloudflare", "openai", "gemini")


def build_hook_ass(text, seconds=2.5):
    """ASS for the hook line shown big at the top for the first
    seconds. Plain text only; ASS braces are stripped."""
    clean = " ".join(str(text or "").split()).strip()
    clean = clean.replace("{", "").replace("}", "")[:90]
    end = float(seconds)
    stamp = "0:00:%05.2f" % end
    return (
        "[Script Info]\nScriptType: v4.00+\nPlayResX: 1080\n"
        "PlayResY: 1920\nScaledBorderAndShadow: yes\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, "
        "SecondaryColour, OutlineColour, BackColour, Bold, "
        "Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, "
        "Angle, BorderStyle, Outline, Shadow, Alignment, "
        "MarginL, MarginR, MarginV, Encoding\n"
        "Style: Hook,Arial,68,&H00FFFFFF,&H00FFFFFF,&H00000000,"
        "&H64000000,-1,0,0,0,100,100,0,0,1,4,2,8,60,60,140,1\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, "
        "MarginR, MarginV, Effect, Text\n"
        "Dialogue: 0,0:00:00.00,%s,Hook,,0,0,0,,%s\n"
        % (stamp, clean))


def apply_hook_overlay(video_path, text, seconds=2.5):
    """Burn the hook line over the first seconds, in place.
    Returns True on success, False when there is no hook text.
    Reuses the existing captions burn-in (core/captions)."""
    clean = " ".join(str(text or "").split()).strip()
    if not clean:
        return False
    path = Path(str(video_path))
    with tempfile.TemporaryDirectory() as tmp:
        ass_path = Path(tmp) / "hook.ass"
        ass_path.write_text(build_hook_ass(clean, seconds),
                            encoding="utf-8")
        out = Path(tmp) / "hooked.mp4"
        captions_module.burn_captions(str(path), str(ass_path),
                                      str(out))
        shutil.copy(str(out), str(path))
    return True


def _save_generated_image(data, prefix):
    """Save one generated image; returns path or None."""
    if not data or len(data) > IMAGE_MAX_BYTES:
        return None
    extension = _image_extension(data)
    if extension is None:
        return None
    dest = material_storage_dir() / (
        "%s_%s%s" % (uuid.uuid4().hex[:8], prefix, extension))
    dest.write_bytes(data)
    return str(dest)


def _paid_image_failure_reason(service, exc):
    """Plain-English paid-provider failure. Key never included."""
    if isinstance(exc, urllib.error.HTTPError):
        if exc.code in (400, 401, 403):
            return ("%s key looks wrong. Copy the full key from "
                    "your %s account and paste it again."
                    % (service, service))
        if exc.code == 429:
            return ("%s says the quota or balance is finished. "
                    "Check your %s account balance, or use the "
                    "free Cloudflare option." % (service, service))
        return ("%s is busy right now (error %d). Wait a minute "
                "and try again." % (service, exc.code))
    if isinstance(exc, (urllib.error.URLError, OSError)):
        return ("Could not reach %s. Check your internet "
                "connection and try again." % service)
    return "%s returned something unexpected. Try again." % service


def generate_openai_images(prompts, api_key):
    """Paid option: one ChatGPT/OpenAI image per prompt with
    the user's OWN key (paid per image from their account).
    Returns (paths, reason). Key in the Authorization header
    only, used inside this one call, never stored or logged."""
    key = (api_key or "").strip()
    if not key:
        return [], ("Add your own OpenAI API key, or use the "
                    "free Cloudflare option.")
    prompts = [str(p) for p in (prompts or []) if str(p).strip()]
    if not prompts:
        return [], "Write a topic first."
    paths = []
    for prompt in prompts:
        body = json.dumps({
            "model": "gpt-image-1",
            "prompt": prompt,
            "size": "1024x1536",
        }).encode("utf-8")
        request = _request(
            "https://api.openai.com/v1/images/generations",
            data=body,
            headers={"Content-Type": "application/json",
                     "Authorization": "Bearer " + key},
            method="POST")
        try:
            with _open(request, timeout=180) as response:
                payload = json.loads(
                    response.read().decode("utf-8"))
            encoded = payload["data"][0]["b64_json"]
            data = base64.b64decode(encoded, validate=True)
        except Exception as exc:
            if isinstance(exc, (urllib.error.HTTPError,
                                urllib.error.URLError, OSError)):
                return [], _paid_image_failure_reason(
                    "OpenAI", exc)
            return [], ("OpenAI returned something unexpected. "
                        "Try again.")
        saved = _save_generated_image(data, "openai")
        if not saved:
            return [], ("OpenAI returned something unexpected. "
                        "Try again.")
        paths.append(saved)
    return paths, None


def _gemini_image_bytes(payload):
    """Base64 image bytes from a Gemini response, defensively
    (inlineData or inline_data, any part). None when absent."""
    try:
        parts = payload["candidates"][0]["content"]["parts"]
    except Exception:
        return None
    for part in parts or []:
        if not isinstance(part, dict):
            continue
        inline = part.get("inlineData") or part.get("inline_data")
        if isinstance(inline, dict) and inline.get("data"):
            try:
                return base64.b64decode(inline["data"],
                                        validate=True)
            except Exception:
                return None
    return None


def generate_gemini_images(prompts, api_key):
    """Paid option: one Gemini image per prompt with the
    user's OWN key (paid per image from their account; the
    same key as Gemini script writing). Returns (paths,
    reason). Key in the x-goog-api-key header only, never in
    a URL, used inside this one call, never stored or logged."""
    key = (api_key or "").strip()
    if not key:
        return [], ("Add your own Gemini API key, or use the "
                    "free Cloudflare option.")
    prompts = [str(p) for p in (prompts or []) if str(p).strip()]
    if not prompts:
        return [], "Write a topic first."
    url = ("https://generativelanguage.googleapis.com/v1beta/"
           "models/gemini-2.5-flash-image:generateContent")
    paths = []
    for prompt in prompts:
        body = json.dumps({
            "contents": [{"parts": [{"text": prompt}]}],
        }).encode("utf-8")
        request = _request(
            url, data=body,
            headers={"Content-Type": "application/json",
                     "x-goog-api-key": key},
            method="POST")
        try:
            with _open(request, timeout=180) as response:
                payload = json.loads(
                    response.read().decode("utf-8"))
        except Exception as exc:
            return [], _paid_image_failure_reason("Gemini", exc)
        data = _gemini_image_bytes(payload)
        saved = _save_generated_image(data, "gemini") if data else None
        if not saved:
            return [], ("Gemini returned no image. It may have "
                        "refused this prompt; try a simpler topic.")
        paths.append(saved)
    return paths, None


def generate_ai_images(provider, prompts, cloudflare_account_id="",
                       cloudflare_token="", openai_key="",
                       gemini_key=""):
    """One image per prompt from the chosen provider.
    Cloudflare is the free default; OpenAI/Gemini are paid
    options that work only with the user's own key. Returns
    (paths, reason, label)."""
    provider = (provider or "cloudflare").strip().lower()
    if provider == "openai":
        paths, reason = generate_openai_images(prompts, openai_key)
        return paths, reason, "ChatGPT (OpenAI)"
    if provider == "gemini":
        paths, reason = generate_gemini_images(prompts, gemini_key)
        return paths, reason, "Gemini"
    paths, reason = generate_cloudflare_images(
        prompts, cloudflare_account_id, cloudflare_token)
    return paths, reason, "Cloudflare (free)"


# ---------------------------------------------------------------------------
# API key test (Haroon 2026-12-15: "jo API add kro us ko test kr ka
# bi byta da k yha sai hai yha nhi"). One lightweight validation
# call per provider: a models/search list, never a generation, so
# testing costs nothing. The key travels in a header only, except
# Pixabay whose API accepts the key only as a query parameter (the
# same way fetch_pixabay already calls it); either way the key is
# never put in a message, error, or log, and is used only inside
# this one call.
# ---------------------------------------------------------------------------

KEY_TEST_LABELS = {
    "pixabay": "Pixabay",
    "coverr": "Coverr",
    "pexels": "Pexels",
    "cloudflare": "Cloudflare",
    "openai": "ChatGPT (OpenAI)",
    "gemini": "Gemini",
    "groq": "Groq",
    "llm": "Script AI",
}


def _key_test_request(provider, key, account_id=""):
    """(request, label) for one provider's validation call, or
    (None, plain_reason) when the input cannot be tested."""
    if provider == "pixabay":
        # Pixabay accepts the key only as a query parameter.
        url = ("https://pixabay.com/api/videos/?key="
               + urllib.parse.quote(key)
               + "&q=nature&per_page=3&safesearch=true")
        return _request(url), "Pixabay"
    if provider == "coverr":
        return _request(
            "https://api.coverr.co/videos?query=nature&urls=true",
            headers={"x-api-key": key}), "Coverr"
    if provider == "pexels":
        return _request(
            "https://api.pexels.com/videos/search"
            "?query=nature&per_page=1",
            headers={"Authorization": key}), "Pexels"
    if provider == "cloudflare":
        account = (account_id or "").strip()
        if re.fullmatch(r"[0-9a-fA-F]{32}", key or ""):
            return None, ("API Token wale box mein Account ID "
                          "lag raha hai. Token cfut_ se shuru "
                          "hota hai aur neeche wale box mein "
                          "jata hai; 32 characters wala Account "
                          "ID upar wale box mein dalo.")
        if not account:
            return None, ("Cloudflare Account ID bhi paste karo, "
                          "phir Test dabao. Dono saath test hote "
                          "hain.")
        if account.startswith("cfut_") or "_" in account:
            return None, ("Ye Token lag raha hai, Account ID "
                          "alag hota hai. Account ID 32 "
                          "characters ka hota hai (sirf 0-9 aur "
                          "a-f), dash.cloudflare.com par milta "
                          "hai. Token neeche wale API Token box "
                          "mein dalo, Account ID upar wale box "
                          "mein.")
        if not re.fullmatch(r"[0-9a-fA-F]{32}", account):
            return None, ("Cloudflare Account ID looks wrong. "
                          "Account ID 32 characters ka hota "
                          "hai (sirf 0-9 aur a-f). Poora "
                          "Account ID dash.cloudflare.com se "
                          "copy karke paste karo. Token "
                          "(cfut_ se shuru) neeche wale API "
                          "Token box mein jata hai.")
        return _request(
            "https://api.cloudflare.com/client/v4/accounts/"
            + account + "/ai/models?per_page=1",
            headers={"Authorization": "Bearer " + key}), "Cloudflare"
    if provider == "openai":
        return _request(
            "https://api.openai.com/v1/models",
            headers={"Authorization": "Bearer " + key}), \
            "ChatGPT (OpenAI)"
    if provider == "gemini":
        return _request(
            "https://generativelanguage.googleapis.com/v1beta/models",
            headers={"x-goog-api-key": key}), "Gemini"
    if provider == "groq":
        return _request(
            "https://api.groq.com/openai/v1/models",
            headers={"Authorization": "Bearer " + key}), "Groq"
    return None, "Unknown provider."


def test_api_key(provider, key="", account_id="", timeout=15):
    """Test one API key with a lightweight real call.

    Returns {"ok", "status", "provider", "message"} where status
    is working / wrong / limit / network / down / empty /
    unknown. The message is plain words for Haroon and never
    contains the key. A 429 means the provider accepted the key
    but the limit/quota is finished, so it is reported as its
    own status, not as a wrong key.
    """
    provider = (provider or "").strip().lower()
    key = (key or "").strip()
    label = KEY_TEST_LABELS.get(provider, "API")
    if provider == "llm":
        # Script AI key: Groq keys start with gsk_, Gemini keys
        # with AIza. Detect instead of sending the key to both.
        if key.startswith("gsk_"):
            provider = "groq"
        elif key.startswith("AIza"):
            provider = "gemini"
        elif key:
            return {"ok": False, "status": "unknown",
                    "provider": "llm",
                    "message": ("Ye key pehchani nahi gayi. Groq "
                                "key gsk_ se aur Gemini key AIza "
                                "se shuru hoti hai. Poori key copy "
                                "karke dobara paste karo.")}
    if provider not in KEY_TEST_LABELS or provider == "llm":
        return {"ok": False, "status": "unknown",
                "provider": provider,
                "message": "Unknown provider."}
    label = KEY_TEST_LABELS[provider]
    if not key:
        return {"ok": False, "status": "empty",
                "provider": provider,
                "message": ("Pehle %s key paste karo, phir Test "
                            "dabao." % label)}
    request, info = _key_test_request(provider, key, account_id)
    if request is None:
        return {"ok": False, "status": "wrong",
                "provider": provider, "message": info}
    try:
        with _open(request, timeout=timeout) as response:
            response.read(65536)
    except urllib.error.HTTPError as exc:
        if exc.code in (400, 401, 403):
            if provider == "cloudflare":
                message = ("Cloudflare Account ID ya API token "
                           "ghalat lag raha hai. Dono dobara copy "
                           "karke paste karo.")
            else:
                message = ("%s key ghalat lag rahi hai (sai nahi "
                           "hai). Poori key dobara copy karke "
                           "paste karo." % label)
            return {"ok": False, "status": "wrong",
                    "provider": provider, "message": message}
        if exc.code == 404 and provider == "cloudflare":
            return {"ok": False, "status": "wrong",
                    "provider": provider,
                    "message": ("Cloudflare Account ID ghalat lag "
                                "raha hai. Poora Account ID dobara "
                                "copy karke paste karo.")}
        if exc.code == 429:
            return {"ok": False, "status": "limit",
                    "provider": provider,
                    "message": ("%s key sai hai, lekin abhi limit "
                                "ya quota khatam hai. Thori dair "
                                "baad dobara try karo." % label)}
        return {"ok": False, "status": "down",
                "provider": provider,
                "message": ("%s abhi jawab nahi de raha (error "
                            "%d). Key ka masla nahi lagta, thori "
                            "dair baad dobara Test karo."
                            % (label, exc.code))}
    except (urllib.error.URLError, OSError):
        return {"ok": False, "status": "network",
                "provider": provider,
                "message": ("Internet se %s tak nahi pohncha. "
                            "Internet check karke dobara Test "
                            "karo." % label)}
    except Exception:
        return {"ok": False, "status": "down",
                "provider": provider,
                "message": ("%s se ajeeb jawab aaya. Thori dair "
                            "baad dobara Test karo." % label)}
    return {"ok": True, "status": "working", "provider": provider,
            "message": "%s key sai hai, kaam kar rahi hai." % label}


# ---------------------------------------------------------------------------
# Material assembly + full pipeline.
# ---------------------------------------------------------------------------

def assemble_material(material_paths, duration, out_path,
                      scene_weights=None):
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
            "free Pixabay, Coverr or Pexels key so stock video "
            "can be fetched.")
    duration = float(duration)
    if duration <= 0:
        raise RuntimeError("Voiceover duration is 0, cannot build video.")
    if shutil.which("ffmpeg") is None:
        raise RuntimeError("FFmpeg is not installed or not on PATH.")
    if all(Path(p).suffix.lower() in IMAGE_EXTENSIONS for p in paths):
        return assemble_image_material(paths, duration, out_path,
                                       weights=scene_weights)
    from core.reframe import reframe_video  # local import, avoids cycles

    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        reframed = []
        for i, src in enumerate(paths):
            dest = tmp / ("clip%d.mp4" % i)
            # Crop mode: full-bleed 9:16, nothing blurred. Vertical
            # sources are scaled only (reframe_video forces that).
            share = duration / max(1, len(paths)) + 2.0
            reframe_video(src, dest, mode="crop",
                          max_seconds=share)
            reframed.append(dest)
        concat_list = tmp / "concat.txt"
        concat_list.write_text(
            "".join("file '%s'\n" % p for p in reframed),
            encoding="utf-8")
        combined = tmp / "combined.mp4"
        _run([
            "ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0",
            "-i", str(concat_list), "-c:v", "copy",
            "-an", str(combined),
        ])
        # Loop the combined material so a short clip covers a long
        # voiceover, and trim it to exactly the voiceover length.
        # Fast path: enough material already -> stream copy trim,
        # no third full re-encode (speed 2026-12-16).
        try:
            combined_dur = get_duration(str(combined))
        except Exception:
            combined_dur = 0
        if combined_dur >= duration:
            _run([
                "ffmpeg", "-y", "-v", "error", "-i", str(combined),
                "-t", str(duration), "-c:v", "copy",
                "-an", str(out_path),
            ])
        else:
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
    weights = [len(w) + 2 for w in words]
    total = float(sum(weights))
    out, cursor = [], 0.0
    for w, weight in zip(words, weights):
        span = float(duration) * weight / total
        out.append({"text": w, "start": round(cursor, 3),
                    "end": round(cursor + span, 3)})
        cursor += span
    return out


def _preset_for_caption_style(label):
    if "punchy" in str(label or "").lower():
        return "punchy"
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
                     caption_style="yellow highlight",
                     scene_weights=None, role_voices=None,
                     voice_style="normal", caption_words_per_line=8,
                     caption_position="bottom", caption_font_size=48,
                     reference=None, soft_filter=False, progress=None):
    """Build a 9:16 topic video with voiceover + captions.

    topic: the topic string. script: the spoken script (validated).
    voice: an edge-tts ShortName. material_paths: local video files
    (user uploads or stock downloads); must not be empty.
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
            "free Pixabay, Coverr or Pexels key so stock video "
            "can be fetched.")
    out_path = str(out_path)
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    srt_path = str(Path(out_path).with_suffix(".srt"))

    def _stage(frac, label):
        if progress:
            progress(frac, label)
    # 1. Voiceover: synthesise, or use the supplied stand-in file.
    _stage(0.30, "Generating voiceover (Edge, offline fallback ready)...")
    if voiceover_path:
        if not Path(str(voiceover_path)).is_file():
            raise RuntimeError("Voiceover file not found: "
                               + str(voiceover_path))
        vo_path = str(voiceover_path)
    real_timings = []
    if not voiceover_path:
        vo_path = voiceover_module.new_voiceover_path()
        try:
            # Multi-role scripts ([Child] / [Man] / [Old Man] /
            # [Woman]) are spoken segment by segment and joined;
            # a plain script keeps the old single-voice path.
            asyncio.run(voiceover_module.generate_role_voiceover(
                str(script), voice, vo_path,
                role_voices=role_voices, style=voice_style,
                word_timings=real_timings))
        except (ValueError, RuntimeError):
            raise
        except Exception as exc:  # noqa: BLE001 - clear message, not a crash
            raise RuntimeError(
                "Voiceover failed [%s: %s]. Diagnostic log: "
                "storage/voiceover-diagnostic.log"
                % (type(exc).__name__, str(exc)[:220]))
    duration = get_duration(vo_path)
    if duration <= 0:
        raise RuntimeError("Voiceover has no duration, cannot build video.")

    # 2. Words for captions + SRT: REAL WordBoundary timing when
    # synthesis provided it (captions must match the voice);
    # proportional-by-character fallback only otherwise.
    script_words = voiceover_module.strip_role_tags(
        script).split()
    if real_timings and len(real_timings) >= max(
            1, int(len(script_words) * 0.6)):
        words = real_timings
    else:
        words = _words_from_script(
            voiceover_module.strip_role_tags(script), duration)

    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        _stage(0.55, "Preparing background video...")
        # 3. Material cut to the voiceover length.
        assembled = tmp / "material.mp4"
        assemble_material(material_paths, duration, assembled,
                          scene_weights=scene_weights)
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
            _stage(0.75, "Adding captions (Urdu text rendering)...")
            captioned = tmp / "captioned.mp4"
            if captions_module.contains_urdu_script(
                    " ".join(str(w.get("text", "")) for w in words)):
                # NO generate_ass here: Urdu uses the PIL image
                # overlay below, and the ASS Urdu layout search
                # took minutes for a normal hadees script
                # (Haroon 2026-12-16: very slow, then failed).
                # PIL image overlay: identical on Windows/VM.
                # libass+fontsdir is ignored by DirectWrite on
                # Windows, which made laptop captions giant.
                captions_module.burn_urdu_captions_image(
                    current, words, captioned,
                    reference=reference, position=caption_position,
                    soft_filter=soft_filter)
            else:
                ass_path = tmp / "captions.ass"
                ass_path.write_text(
                    captions_module.generate_ass(
                        words, preset=_preset_for_caption_style(
                            caption_style),
                        words_per_line=caption_words_per_line,
                        position=caption_position,
                        font_size=caption_font_size,
                        reference=reference, duration=duration),
                    encoding="utf-8")
                captions_module.burn_captions(current, ass_path, captioned)
            current = captioned
        shutil.copy(str(current), out_path)

    # 6. Separate SRT for CapCut (same words as the burned captions).
    srt_written = None
    if captions_on and words:
        srt_written = captions_module.write_srt(words, srt_path)
    return str(out_path), srt_written


def apply_soft_filter(video_path):
    """Subtle colour filter so stock footage looks different
    (Islamic Hadees page, like the CapCut filter step in the
    tutorial Haroon shared). Best-effort: returns True when the
    filtered file replaced the original, False otherwise; the
    video is never lost."""
    import shutil as _shutil
    import subprocess as _subprocess
    ffmpeg = _shutil.which("ffmpeg")
    if ffmpeg is None or not Path(str(video_path)).is_file():
        return False
    out_path = str(Path(str(video_path)).with_name(
        "%s_filter_%s.mp4" % (Path(str(video_path)).stem,
                              uuid.uuid4().hex[:8])))
    try:
        _subprocess.run(
            [ffmpeg, "-y", "-v", "error", "-i", str(video_path),
             "-vf", "eq=saturation=1.15:contrast=1.05:brightness=0.02",
             "-c:v", "libx264", "-preset", "veryfast",
             "-c:a", "copy", out_path],
            check=True, timeout=600)
        _shutil.move(out_path, str(video_path))
        return True
    except Exception:
        Path(out_path).unlink(missing_ok=True)
        return False
