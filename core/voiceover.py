"""Free voiceover for the SECOND PAGE ONLY (Batch & History).

What this is for: turn a short script into spoken audio with
Microsoft Edge TTS (free, no key, no account) so a topic video can
have a voiceover. Used ONLY by the second page (web/batch.html)
and core/topic_video.py.
What this is NOT for: the main page (web/index.html) or Gradio
app.py, which stay original-voice-only. No paid TTS (no
ElevenLabs, no Azure), no voice cloning, no voiceover anywhere
else.

Voices: a small hardcoded curated list (verified 2026-12-09).
list_voices() is NOT called on every request: it is slow and
needs internet, so the curated names are used instead. The live
Edge TTS voice list is only fetched by fetch_live_voices(), used
by tests to prove the connection works.

Sandbox SSL fix (verified 2026-12-09): edge-tts builds its SSL
context from certifi's bundle (edge_tts/network.py), which does
NOT trust this sandbox's egress CA, so list_voices() fails with
CERTIFICATE_VERIFY_FAILED. The fix is to build
ssl.create_default_context() (system CA store, verification stays
ON, nothing insecure) and assign it to edge_tts.network.SSL_CTX
AND edge_tts.communicate.SSL_CTX AND edge_tts.voices.SSL_CTX
(all three modules bind their own reference) BEFORE any
edge-tts call. With that patch, list_voices() works and returns
ur-PK voices.

Sandbox WebSocket limit (verified 2026-12-09): synthesis
(Communicate.save) FAILS in this VM even with the patch, because
the egress proxy breaks the WebSocket upgrade (aiohttp
WSServerHandshakeError 101 'Invalid connection header'). That is
a SANDBOX limitation, not a code bug: on a laptop with direct
internet (no MITM proxy) it should work. Synthesis errors are
surfaced with a clear message, never swallowed.

Storage: code/storage/voiceovers/ (same storage folder as the
rest of the app).
"""

import asyncio
import os
import ssl
import uuid
from pathlib import Path

# Curated voices, verified live 2026-12-09 via list_voices().
# {name: edge-tts ShortName, label: shown in the dropdown,
#  lang: language code}.
CURATED_VOICES = [
    {"name": "en-US-AriaNeural", "label": "Aria - English (US, female)",
     "lang": "en-US"},
    {"name": "en-US-GuyNeural", "label": "Guy - English (US, male)",
     "lang": "en-US"},
    {"name": "en-US-JennyNeural", "label": "Jenny - English (US, female)",
     "lang": "en-US"},
    {"name": "en-GB-SoniaNeural", "label": "Sonia - English (UK, female)",
     "lang": "en-GB"},
    {"name": "ur-PK-UzmaNeural", "label": "Uzma - Urdu (female)",
     "lang": "ur-PK"},
    {"name": "ur-PK-AsadNeural", "label": "Asad - Urdu (male)",
     "lang": "ur-PK"},
]

MAX_SCRIPT_CHARS = 2000

_DEFAULT_STORAGE = Path(__file__).resolve().parents[1] / "storage" / "voiceovers"


def voiceover_storage_dir():
    """Return the voiceover storage folder as a Path (created on demand)."""
    override = os.environ.get("SHORTS_MAKER_VOICEOVER_STORAGE")
    folder = Path(override) if override else _DEFAULT_STORAGE
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def list_voices():
    """The curated voice list (hardcoded, no network call).

    Returns a list of {"name", "label", "lang"} dicts.
    """
    return [dict(v) for v in CURATED_VOICES]


def voice_names():
    """Just the edge-tts ShortNames of the curated voices."""
    return [v["name"] for v in CURATED_VOICES]


def validate_script(text):
    """Return an error string when the script cannot be used as a
    voiceover, or None when it is fine. Non-empty, max 2000 chars."""
    if not text or not str(text).strip():
        return "Write a script first."
    if len(str(text)) > MAX_SCRIPT_CHARS:
        return ("Script is too long (%d characters, max %d). "
                "Shorten it and try again."
                % (len(str(text)), MAX_SCRIPT_CHARS))
    return None


def _apply_ssl_patch():
    """Point edge-tts at the system CA store (verification stays ON).

    edge-tts builds its SSL context from certifi's bundle, which
    does not trust the sandbox egress CA. The system default
    context does. All three edge-tts modules bind their own
    SSL_CTX reference, so all three must be patched.
    """
    import edge_tts

    context = ssl.create_default_context()
    for module_name in ("network", "communicate", "voices"):
        module = getattr(edge_tts, module_name, None)
        if module is not None and hasattr(module, "SSL_CTX"):
            module.SSL_CTX = context


async def fetch_live_voices():
    """Fetch the live Edge TTS voice list (needs internet).

    Applies the SSL patch first. Returns the list of ShortNames.
    Raises RuntimeError with a clear message on failure. Used by
    tests to prove the connection works; never called per request.
    """
    _apply_ssl_patch()
    try:
        import edge_tts
    except ImportError:
        raise RuntimeError(
            "Edge TTS is not installed. Run: pip install edge-tts")
    try:
        voices = await edge_tts.list_voices()
    except Exception:  # noqa: BLE001 - report, do not crash
        # Never surface the raw exception: it can contain local
        # paths and proxy details.
        raise RuntimeError(
            "Could not list Edge TTS voices - check your internet "
            "connection. Edge TTS needs internet.")
    return [str(v.get("ShortName", "")) for v in voices if v.get("ShortName")]


async def generate_voiceover(text, voice, out_path, timeout=120):
    """Synthesise text to an MP3 file with free Edge TTS.

    text: the script (validated first, see validate_script).
    voice: an edge-tts ShortName, e.g. "en-US-AriaNeural".
    out_path: where to save the MP3.
    timeout: seconds for the whole synthesis (default 120).

    Returns str(out_path). Raises RuntimeError with a clear message
    on failure (no internet, proxy blocking the WebSocket, bad
    voice). The caller surfaces that message in the UI.
    """
    error = validate_script(text)
    if error is not None:
        raise ValueError(error)
    if voice not in voice_names():
        raise ValueError("Unknown voice: " + str(voice))
    _apply_ssl_patch()
    try:
        import edge_tts
    except ImportError:
        raise RuntimeError(
            "Edge TTS is not installed. Run: pip install edge-tts")
    out_path = str(out_path)
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    proxy = (os.environ.get("https_proxy")
             or os.environ.get("HTTPS_PROXY") or None)
    communicate = edge_tts.Communicate(str(text), voice, proxy=proxy)
    try:
        await asyncio.wait_for(communicate.save(out_path), timeout=timeout)
    except asyncio.TimeoutError:
        raise RuntimeError(
            "Voiceover timed out after %d seconds - check your "
            "internet connection. Edge TTS needs internet." % timeout)
    except Exception:  # noqa: BLE001 - surface as a clear message
        raise RuntimeError(
            "Voiceover failed - check your internet connection. "
            "Edge TTS needs internet.")
    if not Path(out_path).is_file() or Path(out_path).stat().st_size == 0:
        raise RuntimeError(
            "Voiceover failed - no audio was produced. Check your "
            "internet connection. Edge TTS needs internet.")
    return out_path


def new_voiceover_path():
    """A fresh MP3 path in storage/voiceovers/ for one synthesis."""
    return str(voiceover_storage_dir() / ("%s.mp3" % uuid.uuid4().hex[:12]))
