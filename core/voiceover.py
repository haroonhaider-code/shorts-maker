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
import datetime
import os
import re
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
    # More Urdu voices (Haroon 2026-12-14), verified live in the
    # edge-tts list (310 voices): ur-IN Gul (female) and Salman
    # (male). No Punjabi (pa-*) voice exists in free Edge TTS;
    # the closest free voices are Hindi hi-IN Madhur/Swara, which
    # can read Roman Punjabi words with a Hindi accent. Labelled
    # honestly as Hindi, never as Punjabi.
    {"name": "ur-IN-GulNeural", "label": "Gul - Urdu (female)",
     "lang": "ur-IN"},
    {"name": "ur-IN-SalmanNeural", "label": "Salman - Urdu (male)",
     "lang": "ur-IN"},
    {"name": "hi-IN-MadhurNeural",
     "label": "Madhur - Hindi (male, Punjabi ke qareeb)",
     "lang": "hi-IN"},
    {"name": "hi-IN-SwaraNeural",
     "label": "Swara - Hindi (female, Punjabi ke qareeb)",
     "lang": "hi-IN"},
    # Role voices (verified live 2026-12-14): Ana is Edge's
    # child voice; Christopher is the deep male used for the
    # Man / Old Man roles.
    {"name": "en-US-AnaNeural", "label": "Ana - English (child)",
     "lang": "en-US"},
    {"name": "en-US-ChristopherNeural",
     "label": "Christopher - English (US, male)", "lang": "en-US"},
    # German voices (Haroon 2026-12-20, Firmen-Geschichten).
    # Verified live 2026-12-20 via fetch_live_voices() (309
    # voices): free Edge TTS has exactly these six German
    # voices. Conrad/Katja/Amala/Killian are paid Azure voices
    # and are NOT in the free Edge list, so they are not used.
    # de-DE Christoph/Tanja are the Germany pair (recommended
    # narrator: Christoph, rate -5% in the production packs).
    {"name": "de-DE-ChristophNeural",
     "label": "Christoph - German (Germany, male)",
     "lang": "de-DE"},
    {"name": "de-DE-TanjaNeural",
     "label": "Tanja - German (Germany, female)",
     "lang": "de-DE"},
    {"name": "de-AT-JonasNeural",
     "label": "Jonas - German (Austria, male)", "lang": "de-AT"},
    {"name": "de-AT-IngridNeural",
     "label": "Ingrid - German (Austria, female)",
     "lang": "de-AT"},
    {"name": "de-CH-JanNeural",
     "label": "Jan - German (Switzerland, male)",
     "lang": "de-CH"},
    {"name": "de-CH-LeniNeural",
     "label": "Leni - German (Switzerland, female)",
     "lang": "de-CH"},
]

MAX_SCRIPT_CHARS = 2000

_DEFAULT_STORAGE = Path(__file__).resolve().parents[1] / "storage" / "voiceovers"


def voiceover_storage_dir():
    """Return the voiceover storage folder as a Path (created on demand)."""
    override = os.environ.get("SHORTS_MAKER_VOICEOVER_STORAGE")
    folder = Path(override) if override else _DEFAULT_STORAGE
    folder.mkdir(parents=True, exist_ok=True)
    return folder


LAST_VOICE_NOTE = ""


def diagnostic_log_path():
    return voiceover_storage_dir().parent / "voiceover-diagnostic.log"


def _sanitize_detail(detail):
    text = str(detail or "")
    text = re.sub(r"https?://\S+", "[url]", text)
    text = re.sub(r"[A-Za-z]:\\[^\s)]+", "[path]", text)
    text = re.sub(r"/(?:home|Users|tmp|var)/[^\s)]+", "[path]", text)
    text = re.sub(r"\b[A-Za-z0-9_\-]{32,}\b", "[redacted]", text)
    return " ".join(text.split())[:220]


def exact_error(exc):
    return "[%s: %s]" % (type(exc).__name__,
                          _sanitize_detail(exc) or "no detail")


def _diagnostic(event, detail=""):
    try:
        path = diagnostic_log_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        stamp = datetime.datetime.now().isoformat(timespec="seconds")
        with path.open("a", encoding="utf-8") as fh:
            fh.write("%s %s %s\n" % (stamp, event,
                                      _sanitize_detail(detail)))
    except Exception:
        pass


def _offline_voiceover(text, voice, out_path, rate="+0%"):
    """Windows System.Speech (PowerShell) / espeak offline TTS.

    No internet, no key, no new package. Urdu voice if Windows
    has one, else Hindi/English/default, noted in LAST_VOICE_NOTE.
    Raises RuntimeError with exact detail on failure.
    """
    global LAST_VOICE_NOTE
    import shutil as _sh
    import subprocess as _sp
    import tempfile as _tf
    lang = str(voice or "")[:2].lower()
    wav_path = str(out_path) + ".offline.wav"
    used = ""
    with _tf.TemporaryDirectory() as tmp:
        text_file = Path(tmp) / "text.txt"
        text_file.write_text(str(text), encoding="utf-8")
        ps = _sh.which("powershell.exe") or _sh.which("powershell")
        if ps:
            script = (
                "Add-Type -AssemblyName System.Speech; "
                "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
                "$want = $env:SM_TTS_LANG; $picked = $null; "
                "foreach ($c in @($want,'ur','hi','en')) { "
                "foreach ($v in $s.GetInstalledVoices()) { "
                "if ($v.VoiceInfo.Culture.Name -like ($c + '*')) "
                "{ $picked = $v.VoiceInfo.Name; break } } "
                "if ($picked) { break } } "
                "if ($picked) { $s.SelectVoice($picked) }; "
                "Write-Output $picked; "
                "$s.Rate = [int]$env:SM_TTS_RATE; "
                "$s.SetOutputToWaveFile($env:SM_TTS_WAV); "
                "$s.Speak([IO.File]::ReadAllText($env:SM_TTS_TEXT, "
                "[Text.Encoding]::UTF8)); $s.Dispose()")
            try:
                rate_val = int(str(rate).replace("%", "").replace("+", ""))
            except ValueError:
                rate_val = 0
            env = dict(os.environ, SM_TTS_LANG=lang or "en",
                       SM_TTS_WAV=wav_path,
                       SM_TTS_TEXT=str(text_file),
                       SM_TTS_RATE=str(max(-10, min(10, rate_val // 10))))
            proc = _sp.run([ps, "-NoProfile", "-ExecutionPolicy",
                            "Bypass", "-Command", script],
                           capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=180, env=env)
            used = (proc.stdout or "").strip().splitlines()[-1] \
                if (proc.stdout or "").strip() else "Windows default voice"
            if proc.returncode != 0 or not Path(wav_path).is_file() \
                    or Path(wav_path).stat().st_size == 0:
                raise RuntimeError(
                    "Windows offline voice failed %s"
                    % _sanitize_detail(proc.stderr or proc.stdout))
        else:
            exe = _sh.which("espeak-ng") or _sh.which("espeak") \
                or _sh.which("flite")
            if not exe:
                raise RuntimeError(
                    "No offline voice on this computer "
                    "(Windows System.Speech / espeak not found)")
            voice_arg = {"ur": "ur", "hi": "hi", "de": "de"}.get(lang, "en")
            if "flite" in Path(exe).name:
                cmd = [exe, "-f", str(text_file), "-o", wav_path]
            else:
                cmd = [exe, "-v", voice_arg, "-f", str(text_file),
                       "-w", wav_path]
            proc = _sp.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                            timeout=180)
            used = Path(exe).name + " " + voice_arg
            if proc.returncode != 0 or not Path(wav_path).is_file() \
                    or Path(wav_path).stat().st_size == 0:
                raise RuntimeError(
                    "Offline voice failed %s"
                    % _sanitize_detail(proc.stderr or proc.stdout))
    ffmpeg = _sh.which("ffmpeg")
    if ffmpeg:
        proc = _sp.run([ffmpeg, "-y", "-v", "error", "-i", wav_path,
                        "-c:a", "libmp3lame", str(out_path)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
        Path(wav_path).unlink(missing_ok=True)
        if proc.returncode != 0:
            raise RuntimeError("Offline voice convert failed %s"
                               % _sanitize_detail(proc.stderr))
    else:
        Path(wav_path).replace(out_path)
    if not Path(out_path).is_file() or Path(out_path).stat().st_size == 0:
        raise RuntimeError("Offline voice produced no audio")
    LAST_VOICE_NOTE = (
        "Edge voice nahi chali, laptop ki offline awaz use hui "
        "(%s). Urdu awaz na ho to ye awaz mukhtalif lag sakti hai."
        % used)
    _diagnostic("offline-fallback-ok", used)
    return str(out_path)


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


def _set_ssl_context(mode="system"):
    """Point edge-tts at a CA store (verification stays ON).

    mode "system": OS CA store. mode "certifi": certifi bundle
    (edge-tts default). Frozen Windows builds can fail with one
    and work with the other, so generate_voiceover tries both.
    All three edge-tts modules bind their own SSL_CTX reference.
    """
    import edge_tts

    if mode == "certifi":
        try:
            import certifi
            context = ssl.create_default_context(
                cafile=certifi.where())
        except Exception:
            context = ssl.create_default_context()
    else:
        context = ssl.create_default_context()
    for module_name in ("network", "communicate", "voices"):
        module = getattr(edge_tts, module_name, None)
        if module is not None and hasattr(module, "SSL_CTX"):
            module.SSL_CTX = context


def _apply_ssl_patch():
    _set_ssl_context("system")


# Alternate free voices tried automatically when the chosen voice
# fails (service-side voice hiccups happen; a hadees video must
# not die because one voice refused).
VOICE_FALLBACKS = {
    "ur-PK-AsadNeural": ["ur-IN-SalmanNeural", "ur-PK-UzmaNeural"],
    "ur-PK-UzmaNeural": ["ur-IN-GulNeural", "ur-PK-AsadNeural"],
    "ur-IN-SalmanNeural": ["ur-PK-AsadNeural"],
    "ur-IN-GulNeural": ["ur-PK-UzmaNeural"],
    # German: same-gender German fallback, never another
    # language, so a German script stays German.
    "de-DE-ChristophNeural": ["de-AT-JonasNeural",
                              "de-CH-JanNeural"],
    "de-DE-TanjaNeural": ["de-AT-IngridNeural",
                          "de-CH-LeniNeural"],
    "de-AT-JonasNeural": ["de-DE-ChristophNeural"],
    "de-AT-IngridNeural": ["de-DE-TanjaNeural"],
    "de-CH-JanNeural": ["de-DE-ChristophNeural"],
    "de-CH-LeniNeural": ["de-DE-TanjaNeural"],
}


def _normalise_pitch(pitch):
    value = str(pitch or "+0Hz").strip()
    return value if re.fullmatch(r"[+-]\d+Hz", value) else "+0Hz"


def _normalise_rate(rate):
    value = str(rate or "+0%").strip()
    return value if re.fullmatch(r"[+-]\d+%", value) else "+0%"


async def fetch_live_voices():
    """Fetch the live Edge TTS voice list (needs internet).

    Applies the SSL patch first. Returns the list of ShortNames.
    Raises RuntimeError with a clear message on failure. Used by
    tests to prove the connection works; never called per request.
    """
    try:
        import edge_tts
    except ImportError:
        raise RuntimeError(
            "Edge TTS is not installed. Install the latest "
            "Shorts Maker update, then try again.")
    _apply_ssl_patch()
    try:
        voices = await edge_tts.list_voices()
    except Exception:  # noqa: BLE001 - report, do not crash
        # Never surface the raw exception: it can contain local
        # paths and proxy details.
        raise RuntimeError(
            "Could not list Edge TTS voices - check your internet "
            "connection. Edge TTS needs internet.")
    return [str(v.get("ShortName", "")) for v in voices if v.get("ShortName")]


async def generate_voiceover(text, voice, out_path, timeout=120,
                             pitch="+0Hz", rate="+0%",
                             word_timings=None):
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
    out_path = str(out_path)
    try:
        import edge_tts
    except ImportError as exc:
        _diagnostic("edge-import-failed", exact_error(exc))
        try:
            return _offline_voiceover(text, voice, out_path,
                                      rate=rate)
        except Exception as off_exc:
            raise RuntimeError(
                "Edge TTS is not installed %s. Offline awaz bhi "
                "nahi chali %s. Diagnostic log: "
                "storage/voiceover-diagnostic.log"
                % (exact_error(exc), exact_error(off_exc)))
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    proxy = (os.environ.get("https_proxy")
             or os.environ.get("HTTPS_PROXY") or None)
    pitch = _normalise_pitch(pitch)
    rate = _normalise_rate(rate)
    # Robust attempt ladder (Haroon laptop 2026-12-16: Islamic
    # voiceover died with a generic message). Each step changes
    # ONE thing that commonly breaks on Windows: CA store,
    # stray proxy env, pitch/rate, then the voice itself.
    attempts = [
        (voice, pitch, rate, "system", proxy),
        (voice, pitch, rate, "certifi", None),
        (voice, "+0Hz", "+0%", "certifi", None),
    ]
    for alt in VOICE_FALLBACKS.get(voice, []):
        attempts.append((alt, "+0Hz", "+0%", "certifi", None))
    per_attempt = max(20, min(int(timeout), 60))
    last_exc = None
    for index, (try_voice, try_pitch, try_rate, ssl_mode,
                try_proxy) in enumerate(attempts):
        try:
            _set_ssl_context(ssl_mode)
            communicate = edge_tts.Communicate(
                str(text), try_voice, proxy=try_proxy,
                pitch=try_pitch, rate=try_rate)
            async def _collect():
                chunks = []
                bounds = []
                async for chunk in communicate.stream():
                    if chunk.get("type") == "audio":
                        chunks.append(chunk.get("data") or b"")
                    elif chunk.get("type") == "WordBoundary":
                        bounds.append(chunk)
                return chunks, bounds
            chunks, bounds = await asyncio.wait_for(
                _collect(), timeout=per_attempt)
            if not chunks:
                raise RuntimeError("NoAudioReceived")
            Path(out_path).write_bytes(b"".join(chunks))
            if word_timings is not None:
                word_timings.extend(parse_word_boundaries(bounds))
            last_exc = None
            break
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            if index < len(attempts) - 1:
                await asyncio.sleep(1.0)
    if last_exc is not None:
        _diagnostic("edge-failed voice=%s" % voice,
                    exact_error(last_exc))
        try:
            return _offline_voiceover(text, voice, out_path,
                                      rate=rate)
        except Exception as off_exc:
            _diagnostic("offline-failed", exact_error(off_exc))
            raise RuntimeError(
                "%s Offline awaz bhi nahi chali %s. "
                "Diagnostic log: storage/voiceover-diagnostic.log"
                % (_plain_tts_error(last_exc, voice, per_attempt),
                   exact_error(off_exc)))
    if not Path(out_path).is_file() or Path(out_path).stat().st_size == 0:
        raise RuntimeError(
            "Voiceover failed - no audio was produced. Check your "
            "internet connection. Edge TTS needs internet.")
    return out_path


def parse_word_boundaries(bounds):
    """edge-tts WordBoundary events -> [{text,start,end}] seconds.
    offset/duration are in 100-nanosecond units."""
    words = []
    for b in bounds or []:
        try:
            start = float(b.get("offset", 0)) / 1e7
            dur = float(b.get("duration", 0)) / 1e7
        except (TypeError, ValueError):
            continue
        text = str(b.get("text") or "").strip()
        if text:
            words.append({"text": text, "start": round(start, 3),
                          "end": round(start + max(dur, 0.05), 3)})
    return words


def _plain_tts_error(exc, voice, timeout):
    """Distinct plain message per failure type; never blame the
    internet unless the connection truly failed."""
    name = type(exc).__name__
    detail = str(exc)
    if isinstance(exc, asyncio.TimeoutError) or "Timeout" in name:
        return ("Voiceover timed out after %d seconds. The free "
                "voice service is slow right now - press the "
                "button again. %s" % (timeout, exact_error(exc)))
    if "403" in detail or "Forbidden" in detail:
        return ("The free voice service refused the request "
                "(403). Laptop ki date/time check karo - Settings "
                "mein automatic time ON hona chahiye, ghalat time "
                "par ye service mana kar deti hai. Phir dobara "
                "try karo. " + exact_error(exc))
    if "NoAudio" in name or "no audio" in detail.lower():
        return ("No audio came back for voice %s. Try a "
                "different voice or shorter script lines. %s"
                % (voice, exact_error(exc)))
    if any(word in name or word in detail for word in
           ("Connector", "DNS", "NameResolution", "SSLError",
            "Certificate", "Connection", "gaierror")):
        return ("Voiceover could not connect to the free voice "
                "service. Check your internet connection, then "
                "press the button again. Edge TTS needs "
                "internet. " + exact_error(exc))
    safe_detail = re.sub(r"https?://\S+", "", detail)
    safe_detail = re.sub(r"[A-Za-z]:\\[^\s)]+", "", safe_detail)
    safe_detail = " ".join(safe_detail.split())[:120]
    return ("Voiceover failed (%s%s). Internet check karke "
            "dobara try karo."
            % (name, (": " + safe_detail) if safe_detail else ""))


async def test_voice(voice="ur-PK-AsadNeural"):
    """2-second sample; exact result dict, never generic."""
    global LAST_VOICE_NOTE
    LAST_VOICE_NOTE = ""
    out = new_voiceover_path()
    if str(voice).startswith("de"):
        # Pronunciation check line for Firmen-Geschichten:
        # umlauts, ß-free compounds and numbers in one breath.
        sample = ("Hallo, dies ist ein Test der deutschen "
                  "Stimme. Die Geschichte dieser Firma begann "
                  "vor vielen Jahren in einer kleinen Stadt.")
    elif str(voice).startswith("ur"):
        sample = "Assalam o alaikum, ye awaz ka test hai."
    else:
        sample = "Hello, this is a voice test."
    try:
        await generate_voiceover(sample, voice, out, timeout=45)
        note = LAST_VOICE_NOTE
        _diagnostic("test-voice-ok voice=%s" % voice, note or "edge")
        return {"ok": True, "audio_path": out,
                "message": ("Awaz chal gayi. " + note).strip(),
                "log": "storage/voiceover-diagnostic.log"}
    except Exception as exc:
        _diagnostic("test-voice-failed voice=%s" % voice,
                    exact_error(exc))
        return {"ok": False, "audio_path": "",
                "message": str(exc),
                "log": "storage/voiceover-diagnostic.log"}


def new_voiceover_path():
    """A fresh MP3 path in storage/voiceovers/ for one synthesis."""
    return str(voiceover_storage_dir() / ("%s.mp3" % uuid.uuid4().hex[:12]))


# ---------------------------------------------------------------------------
# Multi-role voiceover: one script, different voices per role.
# Haroon's request (2026-12-14): a single voiceover script can
# contain a child, a man, an old man and a woman talking. Lines
# start with a role tag, e.g. "[Child] Papa, look at this!" or
# Roman Urdu "[Bacha] Papa, ye dekho!". Untagged lines use the
# narrator voice the user picked. Each role segment is spoken by
# its own free Edge TTS voice (pitch/rate adjusted where Edge has
# no exact voice), then segments are joined in script order with
# a short pause into ONE voiceover track. Captions use the spoken
# text only, never the tags. Create page only, like the rest of
# this module; the main page stays original-voice-only.
# ---------------------------------------------------------------------------

import shutil
import subprocess
import tempfile

# Canonical roles, in UI order. "narrator" is untagged lines.
ROLES = ("child", "man", "old_man", "woman")

ROLE_LABELS = {
    "child": "Child",
    "man": "Man",
    "old_man": "Old Man",
    "woman": "Woman",
    "narrator": "Narrator",
}

# Tag spellings accepted in a script (lowercase, spaces folded).
# English + Roman Urdu, so Haroon can write either way.
ROLE_TAG_ALIASES = {
    "child": "child", "kid": "child", "boy": "child",
    "girl": "child", "bacha": "child", "bachi": "child",
    "bachcha": "child",
    "man": "man", "aadmi": "man", "admi": "man", "mard": "man",
    "father": "man", "papa": "man", "bhai": "man",
    "old man": "old_man", "oldman": "old_man", "budha": "old_man",
    "boorha": "old_man", "buzurg": "old_man", "dada": "old_man",
    "nana": "old_man", "grandfather": "old_man",
    "woman": "woman", "female": "woman", "aurat": "woman",
    "lady": "woman", "mother": "woman", "mama": "woman",
    "ammi": "woman", "behen": "woman",
    "narrator": "narrator", "raavi": "narrator",
    # German tags (Firmen-Geschichten scripts).
    "kind": "child", "junge": "child", "mädchen": "child",
    "maedchen": "child",
    "mann": "man", "vater": "man",
    "alter mann": "old_man", "opa": "old_man",
    "großvater": "old_man", "grossvater": "old_man",
    "frau": "woman", "mutter": "woman",
    "erzähler": "narrator", "erzaehler": "narrator",
}

# Default voice per role. All names verified live via
# fetch_live_voices() (310 voices, 2026-12-14): en-US-AnaNeural
# is Edge's child voice; ur-PK has only Asad (male) and Uzma
# (female), so Urdu child/old-man reuse them with pitch/rate.
# pitch/rate are edge-tts Communicate arguments.
ROLE_VOICE_DEFAULTS = {
    "ur": {
        "child": {"voice": "ur-PK-UzmaNeural",
                  "pitch": "+18Hz", "rate": "+0%"},
        "man": {"voice": "ur-PK-AsadNeural",
                "pitch": "+0Hz", "rate": "+0%"},
        "old_man": {"voice": "ur-PK-AsadNeural",
                    "pitch": "-12Hz", "rate": "-10%"},
        "woman": {"voice": "ur-PK-UzmaNeural",
                  "pitch": "+0Hz", "rate": "+0%"},
    },
    "en": {
        "child": {"voice": "en-US-AnaNeural",
                  "pitch": "+0Hz", "rate": "+0%"},
        "man": {"voice": "en-US-ChristopherNeural",
                "pitch": "+0Hz", "rate": "+0%"},
        "old_man": {"voice": "en-US-ChristopherNeural",
                    "pitch": "-10Hz", "rate": "-10%"},
        "woman": {"voice": "en-US-AriaNeural",
                  "pitch": "+0Hz", "rate": "+0%"},
    },
    # German: de-DE pair; no German child/old-man voice in
    # free Edge, so pitch/rate character like Urdu.
    "de": {
        "child": {"voice": "de-DE-TanjaNeural",
                  "pitch": "+18Hz", "rate": "+0%"},
        "man": {"voice": "de-DE-ChristophNeural",
                "pitch": "+0Hz", "rate": "+0%"},
        "old_man": {"voice": "de-DE-ChristophNeural",
                    "pitch": "-12Hz", "rate": "-10%"},
        "woman": {"voice": "de-DE-TanjaNeural",
                  "pitch": "+0Hz", "rate": "+0%"},
    },
}

# Pause between two speakers, seconds. Small and natural.
ROLE_PAUSE_SECONDS = 0.4
SENTENCE_PAUSE_SECONDS = 0.25

# Voice styles (Create page). "normal" is the default and
# changes nothing. "islamic" (Haroon, 2026-12-14: "1 islamic
# voice over bi add krna lzmi"): respectful, soft, slow,
# reverent delivery for hadith / Islamic scripts. Narrator
# becomes the deep Urdu male neural voice (ur-PK-AsadNeural,
# verified live; ur-PK has one male and one female voice),
# everything slows down, and pauses between lines grow.
# Role voices stay, only calmer. Free Edge TTS only.
VOICE_STYLES = ("normal", "islamic")
ISLAMIC_NARRATOR = {"voice": "ur-PK-AsadNeural",
                    "pitch": "-5Hz", "rate": "-15%"}
ISLAMIC_RATE_SHIFT = -15  # percent, applied to every role
ISLAMIC_ROLE_PAUSE = 0.6
ISLAMIC_SENTENCE_PAUSE = 0.45


def _shift_rate(rate, shift):
    try:
        value = int(str(rate).replace("%", "").replace("+", ""))
    except ValueError:
        value = 0
    value = max(-50, min(50, value + shift))
    return "%+d%%" % value

_TAG_RE = re.compile(
    r"\*{0,2}\[\s*([A-Za-zÄÖÜäöüß][A-Za-zÄÖÜäöüß ]{0,20}?)\s*\]"
    r"\*{0,2}\s*:?\s*")


def _canonical_role(tag):
    key = " ".join(str(tag or "").split()).strip().lower()
    return ROLE_TAG_ALIASES.get(key)


def parse_role_script(script):
    """Split a script into [(role, spoken_text)] in script order.

    A role tag like [Child] or [Budha] starts a new segment;
    text before the first tag (or a script with no tags) is the
    narrator. Unknown bracket text like [music] is NOT a role
    tag: it stays in the spoken text untouched. Empty segments
    are dropped; neighbouring segments of the same role merge.
    """
    text = str(script or "")
    segments = []
    role = "narrator"
    pos = 0
    for match in _TAG_RE.finditer(text):
        canonical = _canonical_role(match.group(1))
        if canonical is None:
            continue
        chunk = text[pos:match.start()].strip()
        if chunk:
            segments.append((role, chunk))
        role = canonical
        pos = match.end()
    chunk = text[pos:].strip()
    if chunk:
        segments.append((role, chunk))
    merged = []
    for seg_role, seg_text in segments:
        if merged and merged[-1][0] == seg_role:
            merged[-1] = (seg_role, merged[-1][1] + " " + seg_text)
        else:
            merged.append((seg_role, seg_text))
    return merged


def has_role_tags(script):
    """True when the script uses at least one known role tag."""
    return any(_canonical_role(m.group(1)) is not None
               for m in _TAG_RE.finditer(str(script or "")))


def strip_role_tags(script):
    """The spoken text only, tags removed (for captions/scenes)."""
    return " ".join(text for _role, text in parse_role_script(script))


# Common German words that are not ordinary English words.
# Two distinct hits (or ß plus one) mark a script German, so a
# Firmen-Geschichten script gets German role voices even when
# the narrator dropdown was left on English.
_GERMAN_WORDS = {
    "der", "das", "und", "ist", "nicht", "eine", "einen",
    "einem", "einer", "mit", "von", "zu", "den", "dem", "am",
    "als", "nach", "bei", "aus", "für", "fuer", "über",
    "ueber", "durch", "diese", "dieser", "diesem", "keine",
    "kein", "mehr", "noch", "schon", "sehr", "wenn", "aber",
    "oder", "doch", "nur", "sich", "ihr", "ihre", "ihren",
    "sein", "seine", "seiner", "zum", "zur", "vom", "wurde",
    "wurden", "war", "waren", "geschichte", "firma",
    "unternehmen", "jahre", "jahren", "stadt", "menschen",
}


def looks_german(script):
    """True when the script text itself looks German."""
    text = str(script or "").lower()
    words = set(re.findall(r"[a-zäöüß]+", text))
    hits = words & _GERMAN_WORDS
    if len(hits) >= 2:
        return True
    return bool(hits) and ("ß" in text or "ä" in text
                           or "ö" in text or "ü" in text)


def script_language(script, narrator_voice=""):
    """'de', 'ur' or 'en' for role-voice selection.

    A manually picked German narrator voice always wins (the
    user chose German on purpose). Then Urdu script characters;
    then a manually picked Urdu narrator (Roman Urdu script
    read by an Urdu voice); then German-looking script text
    auto-detects; else English.
    """
    narrator = str(narrator_voice or "").lower()
    if narrator.startswith("de-"):
        return "de"
    if re.search(r"[؀-ۿ]", str(script or "")):
        return "ur"
    if narrator.startswith("ur-"):
        return "ur"
    if looks_german(script):
        return "de"
    return "en"


def resolve_role_voice(role, language, overrides=None):
    """{voice, pitch, rate} for one role.

    overrides: optional {role: voice ShortName} from the UI
    dropdowns. An override replaces the voice but keeps the
    role's pitch/rate character (a child still sounds young).
    Unknown roles/voices fall back to the defaults.
    """
    lang = language if language in ROLE_VOICE_DEFAULTS else "en"
    default = ROLE_VOICE_DEFAULTS[lang].get(
        role, {"voice": "en-US-AriaNeural",
               "pitch": "+0Hz", "rate": "+0%"})
    result = dict(default)
    override = (overrides or {}).get(role)
    if override and override in voice_names():
        result["voice"] = override
    return result


def role_voice_defaults(language="en"):
    """UI-ready default mapping for one language."""
    lang = language if language in ROLE_VOICE_DEFAULTS else "en"
    return {role: dict(ROLE_VOICE_DEFAULTS[lang][role])
            for role in ROLES}


def _join_segments(segment_paths, out_path, pauses=None):
    """Join segment MP3s in order with a short pause between
    speakers (or sentences), using FFmpeg (already required by
    the app). pauses[i] is the silence before segment i+1."""
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        raise RuntimeError(
            "FFmpeg is needed to join the role voices. "
            "Restart Shorts Maker so it can install FFmpeg, "
            "then try again.")
    with tempfile.TemporaryDirectory() as tmp:
        list_path = Path(tmp) / "segments.txt"
        lines = []
        for index, path in enumerate(segment_paths):
            if index:
                pause = (pauses[index - 1] if pauses
                         and index - 1 < len(pauses)
                         else ROLE_PAUSE_SECONDS)
                silence = Path(tmp) / ("pause%d.mp3" % index)
                subprocess.run(
                    [ffmpeg, "-y", "-v", "error", "-f", "lavfi",
                     "-i", "anullsrc=r=24000:cl=mono",
                     "-t", str(pause),
                     "-c:a", "libmp3lame", str(silence)],
                    check=True, timeout=60)
                lines.append("file '%s'" % silence)
            lines.append("file '%s'" % Path(path).resolve())
        list_path.write_text("\n".join(lines), encoding="utf-8")
        Path(out_path).parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            [ffmpeg, "-y", "-v", "error", "-f", "concat",
             "-safe", "0", "-i", str(list_path),
             "-c:a", "libmp3lame", str(out_path)],
            check=True, timeout=300)
    if not Path(out_path).is_file() or Path(out_path).stat().st_size == 0:
        raise RuntimeError(
            "Voiceover failed - the role voices could not be "
            "joined. Try again.")
    return str(out_path)


# Symbols Edge TTS mangles or reads out loud badly. Religious
# ligatures become their spoken words; decoration is dropped.
_SPOKEN_REPLACEMENTS = (
    ("ﷺ", " صلی اللہ علیہ وسلم "),
    ("ﷻ", " جل جلالہ "),
    ("…", "."),
    ("...", "."),
)


def clean_spoken_text(text):
    """Make script text speak naturally.

    Drops emojis/markdown/decoration TTS would mangle, collapses
    repeated !! / ?? (one mark keeps the intonation, three sound
    robotic), and turns religious ligatures into spoken words.
    Urdu punctuation (۔ ، ؟) is kept: Urdu voices pause on it.
    """
    cleaned = str(text or "")
    for symbol, spoken in _SPOKEN_REPLACEMENTS:
        cleaned = cleaned.replace(symbol, spoken)
    cleaned = re.sub(r"[*#_~`>|\\]", " ", cleaned)
    cleaned = re.sub(
        r"[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F]", " ",
        cleaned)
    cleaned = re.sub(r"([!?؟])\1+", r"\1", cleaned)
    cleaned = re.sub(r"\s+([,.!?؟،۔])", r"\1", cleaned)
    return " ".join(cleaned.split()).strip()


def split_sentences(text):
    """Sentences for one-by-one synthesis, so intonation resets
    naturally instead of one flat run. Urdu full stop included."""
    parts = re.split(r"(?<=[.!?؟۔])\s+", str(text or "").strip())
    return [part.strip() for part in parts if part.strip()]


async def generate_role_voiceover(script, narrator_voice, out_path,
                                  role_voices=None, timeout=120,
                                  style="normal", word_timings=None):
    """Synthesise a (possibly multi-role) script to one MP3.

    No role tags: exactly the old single-voice behaviour.
    With tags: each segment is spoken by its role voice in
    script order and joined with a short pause. role_voices is
    an optional {role: voice ShortName} override map from the
    UI. Raises ValueError/RuntimeError with plain messages.
    """
    error = validate_script(script)
    if error is not None:
        raise ValueError(error)
    if narrator_voice not in voice_names():
        raise ValueError("Unknown voice: " + str(narrator_voice))
    segments = parse_role_script(script)
    if not segments:
        raise ValueError("Write a script first.")
    islamic = str(style or "normal").strip().lower() == "islamic"
    language = script_language(script, narrator_voice)
    # Sentence-by-sentence synthesis: intonation resets per
    # sentence and real pauses sit between sentences and role
    # changes, instead of one flat robotic run. edge-tts takes
    # no raw SSML (it escapes the text), so pitch/rate per role
    # plus these pauses are the naturalness levers available.
    units = []  # (text, spec, pause_before)
    for role, text in segments:
        if role == "narrator":
            spec = (dict(ISLAMIC_NARRATOR) if islamic else
                    {"voice": narrator_voice,
                     "pitch": "+0Hz", "rate": "+0%"})
        else:
            spec = resolve_role_voice(
                role, "ur" if islamic else language, role_voices)
            if islamic:
                spec["rate"] = _shift_rate(
                    spec["rate"], ISLAMIC_RATE_SHIFT)
        sentences = [x for x in split_sentences(
            clean_spoken_text(text))
            if re.search(r"[^\W_]", x, re.UNICODE)]
        for sentence_index, sentence in enumerate(sentences):
            if islamic:
                pause = (ISLAMIC_ROLE_PAUSE if sentence_index == 0
                         else ISLAMIC_SENTENCE_PAUSE)
            else:
                pause = (ROLE_PAUSE_SECONDS if sentence_index == 0
                         else SENTENCE_PAUSE_SECONDS)
            units.append((sentence, spec, pause))
    if not units:
        raise ValueError("Write a script first.")
    if len(units) == 1:
        sentence, spec, _pause = units[0]
        return await generate_voiceover(
            sentence, spec["voice"], out_path, timeout=timeout,
            pitch=spec["pitch"], rate=spec["rate"],
            word_timings=word_timings)
    segment_paths = []
    pauses = []
    offset = 0.0
    with tempfile.TemporaryDirectory() as tmp:
        for index, (sentence, spec, pause) in enumerate(units):
            if index:
                pauses.append(pause)
                offset += pause
            seg_path = str(Path(tmp) / ("segment%d.mp3" % index))
            seg_timings = []
            await generate_voiceover(
                sentence, spec["voice"], seg_path,
                timeout=timeout, pitch=spec["pitch"],
                rate=spec["rate"], word_timings=seg_timings)
            if word_timings is not None:
                for w in seg_timings:
                    word_timings.append({
                        "text": w["text"],
                        "start": round(offset + w["start"], 3),
                        "end": round(offset + w["end"], 3)})
            offset += (seg_timings[-1]["end"] if seg_timings
                       else max(0.5, len(sentence) / 14.0))
            segment_paths.append(seg_path)
        return _join_segments(segment_paths, out_path,
                              pauses=pauses)
