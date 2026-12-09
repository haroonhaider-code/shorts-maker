"""Hook scoring for Shorts Maker (Team 2).

Rule-based only. No LLM, no paid API, no network calls.

Scoring (LLM off, per spec):
    total = 0.50 * audio_score + 0.50 * text_score
    (each score is 0-100, total is 0-100)

Audio signal
    RMS loudness from the audio track, with extra weight on the first
    3 seconds of the clip (a hook lives or dies in its opening).
    RMS is computed from a WAV file. librosa is used when it is
    installed; otherwise a pure-stdlib WAV reader is used, so this
    module never fails to import because librosa is missing.
    NOTE: librosa cannot read MP4 directly. Callers must extract the
    audio to WAV with FFmpeg first (Team 1 does this).

Text signal
    Question in the opening line, numbers, strong keywords
    (English, Urdu script and Roman Urdu), and short punchy
    sentences. The keyword lists are configurable.

Transcript word format (from Team 1 / faster-whisper):
    {"word": "hello", "start": 1.20, "end": 1.55}
    "text" is also accepted as an alias for "word".

All scores returned here are plain Python floats. NumPy float32
values are converted before they leave this module, because they
are not JSON serialisable.
"""

from __future__ import annotations

import json
import math
import re
import wave
from pathlib import Path

# ---------------------------------------------------------------------------
# Configurable keyword lists
# ---------------------------------------------------------------------------

KEYWORDS_EN = [
    "secret", "mistake", "never", "always", "stop", "warning",
    "free", "truth", "lie", "hidden", "nobody", "everyone",
    "shocking", "amazing", "insane", "crazy", "wrong", "fail",
    "hack", "trick", "best", "worst", "first", "last",
]

KEYWORDS_ROMAN_URDU = [
    "raaz", "ghalti", "galti", "kabhi", "hamesha", "sach", "jhoot",
    "chhupa", "chupa", "muft", "free", "khatra", "ghalat", "sahi",
    "pehla", "akhri", "sab", "koi", "har", "zaroor", "bilkul",
    "hairan", "acha", "bura", "asaaan", "asan", "mushkil",
]

KEYWORDS_URDU = [
    "راز", "غلطی", "کبھی", "ہمیشہ", "سچ", "جھوٹ", "چھپا",
    "مفت", "خطرہ", "غلط", "صحیح", "پہلا", "آخری", "سب",
    "ضرور", "حیران", "اچھا", "برا", "آسان", "مشکل",
]

QUESTION_WORDS_EN = {
    "what", "why", "how", "when", "where", "who", "which", "did",
    "do", "does", "is", "are", "can", "should", "would",
}

QUESTION_WORDS_ROMAN_URDU = {
    "kya", "kyun", "kaise", "kab", "kahan", "kis", "kaun",
    "kyon", "kesay", "kidhar",
}

NUMBER_WORDS_EN = {
    "one", "two", "three", "four", "five", "six", "seven", "eight",
    "nine", "ten", "hundred", "thousand", "million", "first",
    "second", "third",
}

DEFAULT_KEYWORDS = KEYWORDS_EN + KEYWORDS_ROMAN_URDU + KEYWORDS_URDU

SENTENCE_END_RE = re.compile(r"[.?!۔]+$")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def to_python_float(value):
    """Convert a NumPy float32/float64 (or any number) to a plain float.

    This is the prototype fix: NumPy floats are not JSON serialisable,
    so every score leaving this module goes through here.
    """
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def to_json_safe(obj):
    """Recursively convert NumPy scalars/arrays to plain Python types."""
    try:
        import numpy as np
    except ImportError:
        np = None
    if np is not None:
        if isinstance(obj, np.floating):
            return float(obj)
        if isinstance(obj, np.integer):
            return int(obj)
        if isinstance(obj, np.ndarray):
            return [to_json_safe(v) for v in obj.tolist()]
    if isinstance(obj, dict):
        return {k: to_json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [to_json_safe(v) for v in obj]
    if isinstance(obj, float):
        return float(obj)
    return obj


def load_keywords(path=None):
    """Load a custom keyword list from a JSON file.

    File format: {"en": [...], "roman_urdu": [...], "urdu": [...]}
    or a plain list of strings. Returns the default list when no
    file is given or the file cannot be read.
    """
    if not path:
        return list(DEFAULT_KEYWORDS)
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return list(DEFAULT_KEYWORDS)
    if isinstance(data, list):
        return [str(w) for w in data]
    keywords = []
    for key in ("en", "english", "roman_urdu", "urdu"):
        keywords.extend(str(w) for w in data.get(key, []))
    return keywords or list(DEFAULT_KEYWORDS)


def _word_text(word):
    return str(word.get("word") or word.get("text") or "").strip()


def _word_start(word):
    return to_python_float(word.get("start", 0.0))


def _word_end(word):
    return to_python_float(word.get("end", _word_start(word)))


def words_in_window(words, start, end):
    """Words whose start time falls inside [start, end)."""
    return [w for w in words if start <= _word_start(w) < end]


def words_to_sentences(words):
    """Group transcript words into sentences.

    A sentence ends when a word ends with . ? ! or the Urdu
    full stop. The final words form a sentence even without
    punctuation. Each sentence is {"text", "start", "end", "words"}.
    """
    sentences = []
    current = []
    for word in words:
        current.append(word)
        text = _word_text(word)
        if SENTENCE_END_RE.search(text):
            sentences.append(_sentence_from_words(current))
            current = []
    if current:
        sentences.append(_sentence_from_words(current))
    return sentences


def _sentence_from_words(words):
    text = " ".join(_word_text(w) for w in words).strip()
    return {
        "text": text,
        "start": to_python_float(_word_start(words[0])),
        "end": to_python_float(_word_end(words[-1])),
        "words": list(words),
    }


# ---------------------------------------------------------------------------
# Audio scoring
# ---------------------------------------------------------------------------

def compute_audio_energy(wav_path, frame_seconds=0.5):
    """RMS loudness per frame for a WAV file.

    Returns (rms_values, times) as plain Python float lists, where
    times[i] is the start time in seconds of frame i.
    Tries librosa first; falls back to a pure-stdlib WAV reader so
    this works even when librosa is not installed.
    """
    try:
        import librosa
        import numpy as np

        y, sr = librosa.load(str(wav_path), sr=None, mono=True)
        hop = max(1, int(sr * frame_seconds))
        frames = [
            float(np.sqrt(np.mean(y[i:i + hop] ** 2))) if len(y[i:i + hop]) else 0.0
            for i in range(0, len(y), hop)
        ]
        times = [float(i * frame_seconds) for i in range(len(frames))]
        return frames, times
    except ImportError:
        return _rms_from_wav_stdlib(wav_path, frame_seconds)
    except Exception as exc:  # unreadable file, bad format, etc.
        raise ValueError(f"Could not read audio from {wav_path}: {exc}") from exc


def _rms_from_wav_stdlib(wav_path, frame_seconds=0.5):
    import array

    with wave.open(str(wav_path), "rb") as wav:
        channels = wav.getnchannels()
        width = wav.getsampwidth()
        rate = wav.getframerate()
        frames_total = wav.getnframes()
        raw = wav.readframes(frames_total)
    if width != 2:
        raise ValueError(f"Unsupported WAV sample width {width}, expected 16-bit PCM")
    samples = array.array("h")
    samples.frombytes(raw)
    if channels > 1:
        samples = samples[::channels]
    frame_len = max(1, int(rate * frame_seconds))
    rms_values, times = [], []
    for i in range(0, len(samples), frame_len):
        chunk = samples[i:i + frame_len]
        if not chunk:
            break
        mean_sq = sum(float(s) * float(s) for s in chunk) / len(chunk)
        rms_values.append(math.sqrt(mean_sq) / 32768.0)
        times.append(float(len(rms_values) - 1) * frame_seconds)
    return rms_values, times


def audio_score_for_window(rms, times, start, end):
    """Audio score 0-100 for one window.

    Mean RMS inside the window, normalised by the loudest part of
    the whole video (95th percentile, so one spike cannot dominate).
    The first 3 seconds of the window count 1.5x, the rest 1x.
    Returns None when there is no RMS data for the window.
    """
    if not rms or not times:
        return None
    pairs = [(t, float(r)) for t, r in zip(times, rms) if start <= t < end]
    if not pairs:
        return None
    all_rms = sorted(float(r) for r in rms if r > 0)
    if not all_rms:
        return 0.0
    ref = all_rms[min(len(all_rms) - 1, int(len(all_rms) * 0.95))]
    if ref <= 0:
        return 0.0
    weighted_sum, weight_total = 0.0, 0.0
    for t, r in pairs:
        weight = 1.5 if t - start < 3.0 else 1.0
        weighted_sum += weight * r
        weight_total += weight
    mean_rms = weighted_sum / weight_total if weight_total else 0.0
    return to_python_float(max(0.0, min(100.0, 100.0 * mean_rms / ref)))


# ---------------------------------------------------------------------------
# Text scoring
# ---------------------------------------------------------------------------

def text_score_for_window(words, start, end, keywords=None):
    """Text score 0-100 for one window, plus the reasons behind it.

    Signals (opening sentence = first sentence in the window):
      question in opening line            +30
      number in opening line              +15
      strong keyword hit                  +20 first, +5 each extra (max +30)
      opening sentence <= 10 words        +10
      short punchy sentences on average   +10
      exclamation in window               +5
    """
    keywords = keywords if keywords is not None else DEFAULT_KEYWORDS
    keyword_set = {k.lower() for k in keywords}
    window_words = words_in_window(words, start, end)
    if not window_words:
        return 0.0, ["No speech in this window"]
    sentences = words_to_sentences(window_words)
    opening = sentences[0]["text"] if sentences else ""
    opening_lower = opening.lower()
    opening_words = re.findall(r"[A-Za-z0-9\u0600-\u06FF]+", opening_lower)

    score = 0.0
    reasons = []

    is_question = "?" in opening or (opening_words and opening_words[0] in QUESTION_WORDS_EN | QUESTION_WORDS_ROMAN_URDU)
    if is_question:
        score += 30
        reasons.append("Opens with a question")

    has_number = bool(re.search(r"\d", opening)) or any(
        w in NUMBER_WORDS_EN for w in opening_words
    )
    if has_number:
        score += 15
        reasons.append("Contains a number")

    window_text = " ".join(_word_text(w) for w in window_words).lower()
    hits = sorted({k for k in keyword_set if k and k.lower() in window_text})
    if hits:
        score += 20 + 5 * min(len(hits) - 1, 2)
        reasons.append("Strong keyword: '" + hits[0] + "'")

    if 0 < len(opening_words) <= 10:
        score += 10
        reasons.append("Short opening line")

    avg_len = sum(len(s["text"].split()) for s in sentences) / max(len(sentences), 1)
    if avg_len <= 8:
        score += 10
        reasons.append("Short punchy sentences")

    if "!" in window_text:
        score += 5
        reasons.append("Emphatic delivery")

    if not reasons:
        reasons.append("Plain statement opening")
    return to_python_float(min(100.0, score)), reasons


# ---------------------------------------------------------------------------
# Combined scoring
# ---------------------------------------------------------------------------

def score_window(words, rms, times, start, end, audio_weight=0.5,
                 text_weight=0.5, keywords=None):
    """Score one candidate window. Returns a dict of plain floats.

    When there is no audio data, the total falls back to the text
    score alone (audio_score is None) instead of failing.
    """
    audio_score = audio_score_for_window(rms, times, start, end) if rms else None
    text_score, reasons = text_score_for_window(words, start, end, keywords)
    if audio_score is None:
        total = text_score
    else:
        total = audio_weight * audio_score + text_weight * text_score
    return to_json_safe({
        "start": to_python_float(start),
        "end": to_python_float(end),
        "audio_score": audio_score,
        "text_score": text_score,
        "score": to_python_float(total),
        "reasons": reasons,
    })
