"""Transcription for Shorts Maker (Team 1 - Transcription).

Local, free, offline after the first model download. No paid API.

Model: faster-whisper, default size "small".
    The model is downloaded once on first run (about 466 MB for small)
    and then cached by Hugging Face Hub. No internet is needed afterwards.

IMPORTANT - av incompatibility, and how this module avoids it (verified 2026-12-09):
    faster-whisper 1.2.1 calls av.open(..., metadata_errors="ignore")
    when it is given a file path, but av 19.x removed that argument, so
    transcription crashes with:
        TypeError: open() got an unexpected keyword argument 'metadata_errors'
    Older av versions have no wheel for this environment (they fail to
    build from source), so pinning av down is NOT a working fix here.
    This module therefore NEVER passes a file path to faster-whisper.
    It decodes the extracted WAV with the Python stdlib (wave + numpy)
    and passes a float32 NumPy array to model.transcribe() instead.
    faster-whisper skips its av-based decode_audio() for array input,
    so transcription works with av 19.x installed. No other code in
    this project should call model.transcribe() with a file path.
    The Whisper "small" model itself downloads and loads fine.

Model sizes (approx. RAM, CPU int8) and guidance:
    tiny   ~1 GB, fastest, worst accuracy
    base   ~1 GB, fast, ok for English
    small  ~2 GB, RECOMMENDED default, best balance for Urdu / English
    medium ~5 GB, slower, better accuracy
    large  ~10 GB, slowest, best accuracy, needs a strong machine

Language codes (Whisper language, spoken language - script does not matter):
    "auto"  -> detect automatically (None)
    "ur" / "urdu" / "roman urdu" -> "ur" (spoken Urdu, incl. Roman Urdu)
    "hi" / "hindi"              -> "hi"
    "en" / "english"            -> "en"

Transcription flow (locked rule):
    Transcription runs ONCE, BEFORE hook detection, and the result is
    cached per video (JSON). Text scoring, sentence-end clip boundaries
    and the SRT file all reuse this cached transcript - they never
    re-run Whisper. The captions ON/OFF toggle only controls whether
    captions are burned into the exported video, NOT whether the
    transcript exists.

Failure behaviour (so other teams can keep working):
    If faster-whisper is not installed, or the model cannot be
    downloaded / loaded, transcribe_video() does NOT raise and does
    NOT crash. It returns {"ok": False, "error": <readable message>,
    "words": [], "segments": [], "transcript_available": False}.
    Callers must check "ok" and fall back to audio-only hook scoring.

MANDATORY FIX (from the prototype):
    NumPy float32 values are not JSON serialisable. Every timestamp
    and probability is converted with float() before it is stored
    or saved. All data returned here is plain Python types only.

Public API
----------
transcribe_video(video_path, language="auto", model_size="small",
                 cache_dir=None, force=False) -> dict
load_cached_transcript(video_path, language="auto", model_size="small",
                       cache_dir=None) -> dict | None
edit_transcript(transcript, edits, save_to=None) -> dict
transcript_text(transcript) -> str
transcript_to_srt(transcript) -> str
"""

from __future__ import annotations

import hashlib
import json
import os

try:
    from core.audio_extract import extract_audio
    from core.probe import probe_video, require_audio
except ImportError:  # allow running as a plain script from core/
    from audio_extract import extract_audio  # type: ignore
    from probe import probe_video, require_audio  # type: ignore

DEFAULT_MODEL_SIZE = "small"

# Speed settings (Haroon 2026-12-14: Find Hooks bohat slow).
# faster-whisper defaults are beam_size=5 plus a temperature
# fallback ladder (0, 0.2, ... 1.0): on music/noise/low-confidence
# segments it re-decodes the same audio up to 6 times, which is
# the main reason a long video took as long as the video itself.
# Greedy decoding (beam 1) + single temperature pass is the
# standard fast setting; Urdu word quality stays usable because
# the model size choice (small) is unchanged. Shared with the
# app.py fallback path so both transcribe the same way.
FAST_DECODE_KWARGS = {"beam_size": 1, "temperature": 0}

# Long-video chunking (Haroon 2026-12-14: 1-1.5 hour video hang).
# Audio is transcribed in 10-minute chunks read straight from the
# WAV file, so a 2-hour video never loads ~460 MB of float32 audio
# (plus the raw bytes) into RAM at once, progress moves chunk by
# chunk, and one bad chunk cannot lose the whole run. Each chunk
# decodes 5 extra seconds of overlap; words starting inside the
# overlap belong to the next chunk, so nothing is duplicated or
# cut in half at a boundary.
CHUNK_SECONDS = 600
CHUNK_OVERLAP_SECONDS = 5

LANGUAGE_MAP = {
    "auto": None,
    "automatic": None,
    "detect": None,
    "ur": "ur",
    "urdu": "ur",
    "roman urdu": "ur",
    "roman-urdu": "ur",
    "hi": "hi",
    "hindi": "hi",
    "en": "en",
    "english": "en",
}

_MODEL = None  # lazy singleton: one WhisperModel per process
_MODEL_SIZE = None  # size of the loaded model; switching size reloads


def vad_available():
    """True when onnxruntime is installed, which faster-whisper's
    vad_filter needs. Missing on an older install: transcription
    still works, just without the VAD speed-up (see transcribe_video).
    onnxruntime is in requirements.txt for fresh installs."""
    try:
        import onnxruntime  # noqa: F401
        return True
    except ImportError:
        return False


def _resolve_language(language):
    """Map a UI language choice to a Whisper language code (or None=auto)."""
    if language is None:
        return None
    key = str(language).strip().lower()
    if key in LANGUAGE_MAP:
        return LANGUAGE_MAP[key]
    # Unknown label: let Whisper detect rather than failing.
    return None


def _cache_key(video_path, language, model_size):
    """Stable cache key for one video + language + model size."""
    try:
        stat = os.stat(video_path)
        fingerprint = f"{os.path.abspath(video_path)}|{stat.st_size}|{stat.st_mtime_ns}"
    except OSError:
        fingerprint = os.path.abspath(video_path)
    raw = f"{fingerprint}|{language}|{model_size}"
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def _default_cache_dir():
    code_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    cache_dir = os.path.join(code_dir, "storage", "cache")
    os.makedirs(cache_dir, exist_ok=True)
    return cache_dir


def _cache_path(video_path, language, model_size, cache_dir=None):
    cache_dir = cache_dir or _default_cache_dir()
    os.makedirs(cache_dir, exist_ok=True)
    key = _cache_key(video_path, language, model_size)
    stem = os.path.splitext(os.path.basename(video_path))[0]
    stem = "".join(c if c.isalnum() or c in ("-", "_") else "_" for c in stem) or "video"
    return os.path.join(cache_dir, f"{stem}_{key}.transcript.json")


def _to_float(value, default=0.0):
    """Convert any numeric value (incl. NumPy float32) to a plain float."""
    try:
        return float(value)
    except (TypeError, ValueError):
        return float(default)


def _clean_word(word):
    return {
        "word": str(getattr(word, "word", "")),
        "start": _to_float(getattr(word, "start", 0.0)),
        "end": _to_float(getattr(word, "end", 0.0)),
        "probability": _to_float(getattr(word, "probability", 0.0)),
    }


def _load_model(model_size):
    """Load (once) and return the faster-whisper model. Raises on failure."""
    global _MODEL, _MODEL_SIZE
    # Keyed by size: the UI lets the user switch tiny/base/small in
    # one session, and an unkeyed singleton would keep returning
    # the first-loaded size after a switch.
    if _MODEL is not None and _MODEL_SIZE == model_size:
        return _MODEL
    try:
        from faster_whisper import WhisperModel
    except ImportError as exc:
        raise RuntimeError(
            "faster-whisper is not installed. "
            "Install it with: pip install faster-whisper"
        ) from exc
    # cpu_threads: use every core the laptop has. CTranslate2's
    # default leaves cores idle on many machines, which directly
    # stretches transcription time on long videos.
    _MODEL = WhisperModel(model_size, device="cpu", compute_type="int8",
                          cpu_threads=max(1, os.cpu_count() or 1))
    _MODEL_SIZE = model_size
    return _MODEL


def _load_wav_array(wav_path):
    """Decode a 16 kHz mono PCM WAV to a float32 NumPy array in [-1, 1].

    Uses only the Python stdlib (wave) + numpy. This is what lets us
    pass an array to faster-whisper instead of a file path, which
    avoids its broken av-based audio decoding (see module docstring).
    """
    import wave

    import numpy as np

    with wave.open(str(wav_path), "rb") as wf:
        channels = wf.getnchannels()
        sample_width = wf.getsampwidth()
        rate = wf.getframerate()
        frames = wf.readframes(wf.getnframes())
    if sample_width != 2:
        raise RuntimeError(f"Expected 16-bit WAV, got {sample_width * 8}-bit.")
    audio = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
    if channels > 1:
        audio = audio.reshape(-1, channels).mean(axis=1)
    if rate != 16000:
        # extract_audio() always produces 16 kHz; anything else is a bug.
        raise RuntimeError(f"Expected 16 kHz WAV, got {rate} Hz.")
    return audio.astype(np.float32)


def _wav_chunks(wav_path, chunk_seconds=CHUNK_SECONDS,
                overlap_seconds=CHUNK_OVERLAP_SECONDS):
    """Yield (chunk_start_sec, keep_until_sec, float32 audio) pieces
    of a 16 kHz mono 16-bit WAV, reading only one chunk at a time.

    keep_until_sec is where this chunk's words stop counting: the
    audio runs overlap_seconds past it so a word crossing the
    boundary is decoded whole by the next chunk instead.
    """
    import wave

    import numpy as np

    with wave.open(str(wav_path), "rb") as wf:
        channels = wf.getnchannels()
        sample_width = wf.getsampwidth()
        rate = wf.getframerate()
        total_frames = wf.getnframes()
        if sample_width != 2:
            raise RuntimeError(
                f"Expected 16-bit WAV, got {sample_width * 8}-bit.")
        if rate != 16000:
            raise RuntimeError(f"Expected 16 kHz WAV, got {rate} Hz.")
        total_sec = total_frames / float(rate)
        start = 0.0
        while start < total_sec:
            keep_until = min(total_sec, start + chunk_seconds)
            read_until = min(total_sec, keep_until + overlap_seconds)
            wf.setpos(int(start * rate))
            frames = wf.readframes(int((read_until - start) * rate))
            audio = (np.frombuffer(frames, dtype=np.int16)
                     .astype(np.float32) / 32768.0)
            if channels > 1:
                audio = audio.reshape(-1, channels).mean(axis=1)
            yield start, keep_until, total_sec, audio.astype(np.float32)
            start = keep_until


def load_cached_transcript(video_path, language="auto", model_size=DEFAULT_MODEL_SIZE,
                           cache_dir=None):
    """Return the cached transcript dict for a video, or None if not cached."""
    path = _cache_path(video_path, language, model_size, cache_dir)
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def _save_cache(transcript, cache_path):
    """Save a transcript dict as JSON. All values are plain Python types."""
    with open(cache_path, "w", encoding="utf-8") as f:
        json.dump(transcript, f, ensure_ascii=False, indent=2)


def transcribe_video(video_path, language="auto", model_size=DEFAULT_MODEL_SIZE,
                     cache_dir=None, force=False, progress=None,
                     wav_path=None):
    """Transcribe a video once and cache the result.

    Returns a dict with:
        ok (bool), error (str or None), language (detected code),
        language_probability (float), segments [{start, end, text}],
        words [{word, start, end, probability}],
        transcript_available (bool), cached (bool), cache_path (str).

    On any failure (no audio, missing faster-whisper, model download
    failure, transcription error) returns ok=False with an empty
    word/segment list instead of raising, so hook scoring can fall
    back to audio-only and the app does not crash.
    """
    lang_code = _resolve_language(language)
    cache_path = _cache_path(video_path, lang_code or "auto", model_size, cache_dir)

    if not force:
        # Load with the RESOLVED language code, not the raw UI label:
        # the save path above is keyed by lang_code ("ur"), so loading
        # with the raw label ("Urdu") would never hit the cache and
        # every non-auto run re-transcribed from scratch.
        cached = load_cached_transcript(video_path, lang_code or "auto",
                                        model_size, cache_dir)
        if cached is not None:
            cached = dict(cached)
            cached["cached"] = True
            cached["cache_path"] = cache_path
            return cached

    # Probe first: reject no-audio videos with a clear message.
    try:
        info = probe_video(video_path)
        require_audio(info)
    except ValueError as exc:
        return {
            "ok": False, "error": str(exc), "language": lang_code,
            "language_probability": 0.0, "segments": [], "words": [],
            "transcript_available": False, "cached": False,
            "cache_path": cache_path,
        }
    except Exception as exc:  # probe failure (missing/corrupt file)
        return {
            "ok": False, "error": str(exc), "language": lang_code,
            "language_probability": 0.0, "segments": [], "words": [],
            "transcript_available": False, "cached": False,
            "cache_path": cache_path,
        }

    # Extract audio to WAV first. faster-whisper/librosa must never
    # be handed the MP4 directly (prototype fix). The caller may
    # pass an already-extracted 16 kHz mono WAV (Find Hooks makes
    # one for loudness scoring); re-extracting the same audio from
    # a 2-hour video is minutes of wasted work.
    if not (wav_path and os.path.isfile(wav_path)):
        try:
            wav_path = extract_audio(video_path)
        except Exception as exc:
            return {
                "ok": False, "error": str(exc), "language": lang_code,
                "language_probability": 0.0, "segments": [], "words": [],
                "transcript_available": False, "cached": False,
                "cache_path": cache_path,
            }

    try:
        model = _load_model(model_size)
        # Pass NumPy arrays, NOT a file path: faster-whisper's file
        # decoding uses av, which is broken with av 19.x (see docstring).
        # Speed (audit 2026-12-10, 60s video, small/int8): vad_filter
        # cuts transcription 13.6s -> 8.3s (-39%), same 46 words.
        # Silero VAD skips silent stretches instead of decoding them.
        # Guarded: without onnxruntime it would raise, so older
        # installs without it just transcribe without VAD.
        # condition_on_previous_text=False (Haroon 2026-12-13,
        # speed): conditioning on earlier text can make Whisper
        # loop/repeat on music or noise and decode far slower
        # than realtime; off is the standard fast setting and
        # does not change the model or Urdu quality choice.
        # FAST_DECODE_KWARGS (2026-12-14): beam 1 + temperature 0,
        # no fallback re-decodes. Chunked (2026-12-14): 10-minute
        # pieces so 1-2 hour videos keep memory flat and progress
        # moving instead of hanging.
        segments = []
        words = []
        last_progress = [None]

        def _emit(frac):
            if progress is None or frac == last_progress[0]:
                return
            last_progress[0] = frac
            try:
                progress(frac)
            except Exception:
                pass
        detected_language = ""
        language_probability = 0.0
        for chunk_start, keep_until, total_sec, audio in _wav_chunks(
                wav_path, chunk_seconds=CHUNK_SECONDS,
                overlap_seconds=CHUNK_OVERLAP_SECONDS):
            segments_iter, info = model.transcribe(
                audio, language=lang_code, word_timestamps=True,
                vad_filter=vad_available(),
                condition_on_previous_text=False,
                **FAST_DECODE_KWARGS
            )
            if not detected_language:
                detected_language = str(
                    getattr(info, "language", "") or "")
                language_probability = _to_float(
                    getattr(info, "language_probability", 0.0))
            for seg in segments_iter:
                seg_start = chunk_start + _to_float(seg.start)
                seg_end = chunk_start + _to_float(seg.end)
                if total_sec > 0:
                    _emit(min(1.0, seg_end / total_sec))
                seg_words = []
                for w in (seg.words or []):
                    word = _clean_word(w)
                    word["start"] += chunk_start
                    word["end"] += chunk_start
                    # Overlap guard: a word starting at/after this
                    # chunk's keep-until belongs to the next chunk.
                    if word["start"] < keep_until or \
                            keep_until >= total_sec:
                        seg_words.append(word)
                if seg_start >= keep_until and keep_until < total_sec:
                    continue
                segments.append({
                    "start": seg_start,
                    "end": min(seg_end, keep_until)
                    if keep_until < total_sec else seg_end,
                    "text": " ".join(
                        w["word"].strip() for w in seg_words).strip()
                    or str(seg.text).strip(),
                })
                words.extend(seg_words)
            if total_sec > 0:
                _emit(min(1.0, keep_until / total_sec))
        result = {
            "ok": True,
            "error": None,
            "language": detected_language or lang_code or "",
            "language_probability": language_probability,
            "segments": segments,
            "words": words,
            "transcript_available": True,
            "cached": False,
            "cache_path": cache_path,
        }
    except Exception as exc:
        # Exact plain cause, no raw paths. Model download is the
        # common first-run failure and must not look like a video
        # problem (Haroon 2026-12-17 generic Find Hooks error).
        detail = (type(exc).__name__ + " " + str(exc)).lower()
        if isinstance(exc, MemoryError) or "out of memory" in detail or "cannot allocate" in detail:
            reason = ("Transcription model could not load: not enough RAM. "
                      "Close other apps, choose Fast - tiny, then try again. "
                      "Hook scoring used audio only, so captions may be empty.")
        elif "no space" in detail or "disk full" in detail or getattr(exc, "errno", None) == 28:
            reason = ("Transcription model could not download: disk is full. "
                      "Free some space, then try again. Hook scoring used "
                      "audio only, so captions may be empty.")
        elif any(k in detail for k in ("connection", "timed out", "timeout", "dns", "name resolution", "ssl", "certificate", "huggingface", "download", "network", "proxy")):
            reason = ("Transcription model could not download (first run needs "
                      "internet once). Check internet, then run Find Hooks "
                      "again. Hook scoring used audio only, so captions may be empty.")
        elif "faster-whisper is not installed" in detail or "no module" in detail:
            reason = ("Transcription software is missing in this install. "
                      "Install the latest Shorts Maker over the old version. "
                      "Hook scoring used audio only, so captions may be empty.")
        else:
            reason = ("Transcription stopped (%s). Choose Fast - tiny and try "
                      "again; if it repeats, send a screenshot of this message. "
                      "Hook scoring used audio only, so captions may be empty."
                      % type(exc).__name__)
        return {
            "ok": False,
            "error": reason,
            "language": lang_code,
            "language_probability": 0.0,
            "segments": [], "words": [],
            "transcript_available": False, "cached": False,
            "cache_path": cache_path,
        }

    try:
        _save_cache(result, cache_path)
    except OSError:
        pass  # cache is an optimisation; a failed save must not fail the run
    return result


def transcript_text(transcript):
    """Return the full transcript as one plain string."""
    if not transcript:
        return ""
    words = transcript.get("words") or []
    if words:
        return " ".join(str(w.get("word", "")).strip() for w in words).strip()
    return " ".join(
        str(s.get("text", "")).strip() for s in (transcript.get("segments") or [])
    ).strip()


def edit_transcript(transcript, edits, save_to=None):
    """Apply manual corrections to a transcript (Urdu / Roman Urdu fix-up).

    edits: list of dicts, each one of:
        {"word_index": i, "new_text": "..."}     - replace one word
        {"segment_index": i, "new_text": "..."}  - replace one segment's text
    Word edits also update the matching segment text by re-joining its
    words, so segments, words and SRT stay consistent.

    Returns a NEW transcript dict (the input is not mutated).
    If save_to is given, the corrected transcript is written there as JSON.
    """
    import copy

    corrected = copy.deepcopy(transcript or {})
    words = corrected.get("words") or []
    segments = corrected.get("segments") or []

    for edit in (edits or []):
        new_text = str(edit.get("new_text", ""))
        if "word_index" in edit:
            idx = int(edit["word_index"])
            if 0 <= idx < len(words):
                words[idx]["word"] = new_text
        elif "segment_index" in edit:
            idx = int(edit["segment_index"])
            if 0 <= idx < len(segments):
                segments[idx]["text"] = new_text

    # Rebuild segment text from edited words so the two stay in sync.
    if words and segments:
        word_i = 0
        for seg in segments:
            seg_words = []
            seg_end = _to_float(seg.get("end", 0.0))
            while word_i < len(words) and _to_float(words[word_i].get("end", 0.0)) <= seg_end + 0.001:
                seg_words.append(str(words[word_i].get("word", "")).strip())
                word_i += 1
            if seg_words:
                seg["text"] = " ".join(seg_words).strip()

    corrected["words"] = words
    corrected["segments"] = segments
    corrected["cached"] = False
    if save_to:
        try:
            _save_cache(corrected, save_to)
            corrected["cache_path"] = save_to
        except OSError:
            pass
    return corrected


def _format_srt_time(seconds):
    total_ms = int(round(_to_float(seconds) * 1000))
    hours, rem = divmod(total_ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, ms = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{ms:03d}"


def transcript_to_srt(transcript):
    """Build an SRT subtitle string from a transcript's segments.

    Used for the separate SRT file shipped with each export for CapCut.
    Returns "" when there are no segments.
    """
    segments = (transcript or {}).get("segments") or []
    lines = []
    for i, seg in enumerate(segments, start=1):
        text = str(seg.get("text", "")).strip()
        if not text:
            continue
        lines.append(str(i))
        lines.append(
            f"{_format_srt_time(seg.get('start', 0.0))} --> "
            f"{_format_srt_time(seg.get('end', 0.0))}"
        )
        lines.append(text)
        lines.append("")
    return "\n".join(lines)


def transcribe(video_path, language="auto", model_size=DEFAULT_MODEL_SIZE,
               cache_dir=None, progress=None, wav_path=None):
    """Adapter for app.py (integration fix, Team 5, 2026-12-09).

    app.py looks for core.transcribe.transcribe() returning a plain list
    of word dicts {"start", "end", "text"}. Team 1's entry point is
    transcribe_video(), which returns a result dict, so app.py's
    hasattr() check was always False and the module was never used.
    This adapter calls transcribe_video() and converts the result.
    Raises on failure so app.py can fall back to its own Whisper call.
    """
    result = transcribe_video(video_path, language=language,
                              model_size=model_size, cache_dir=cache_dir,
                              progress=progress, wav_path=wav_path)
    if not result.get("ok"):
        raise RuntimeError(result.get("error") or "transcription failed")
    return [{"start": float(w["start"]), "end": float(w["end"]),
             "text": str(w["word"])} for w in result.get("words", [])]


if __name__ == "__main__":
    import sys

    target = sys.argv[1] if len(sys.argv) > 1 else ""
    lang = sys.argv[2] if len(sys.argv) > 2 else "auto"
    result = transcribe_video(target, language=lang)
    if result.get("ok"):
        print(f"OK language={result['language']} "
              f"words={len(result['words'])} "
              f"segments={len(result['segments'])} "
              f"cached={result.get('cached')}")
        print(transcript_text(result)[:500])
    else:
        print(f"ERROR: {result.get('error')}")
        sys.exit(1)
