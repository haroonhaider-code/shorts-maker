"""
Team 6 - Title and SEO Hashtag Generator for Shorts Maker.

Rule-based only. No LLM, no paid API, no network, no voiceover.
For each clip, using its transcript words / opening text and hook score,
generate:
  * 3 title options per clip, in the clip's own language
  * 1 short description (1-2 lines)
  * Facebook hashtags: 5-8, SEO friendly, from transcript keywords
  * TikTok hashtags: 5-8, TikTok style, from transcript keywords

Languages: Urdu (Arabic script), Roman Urdu, Hindi (Devanagari),
English. Titles keep the clip's original script.

Input clip dict (as produced by core.clipper.generate_candidates):
  {"start": float, "end": float, "score": float,
   "audio_score": float, "text_score": float,
   "reason": str, "opening_text": str}
Words are dicts: {"word": str, "start": float, "end": float}
(or {"text": ...} - both accepted, same as core.hooks).

All floats are converted to plain Python floats before returning,
so json.dumps() always works (NumPy float32 fix from the prototype).
"""

import json
import re

# ---------------------------------------------------------------------------
# JSON safety (same fix as core.hooks / core.clipper)
# ---------------------------------------------------------------------------

def to_python_float(value):
    """Convert a NumPy float32 (or any number) to a plain Python float."""
    try:
        import numpy as _np
        if isinstance(value, _np.floating):
            return float(value)
        if isinstance(value, _np.integer):
            return int(value)
    except Exception:
        pass
    return float(value) if isinstance(value, float) else value


def to_json_safe(obj):
    """Recursively convert NumPy numbers in dicts/lists to plain types."""
    try:
        import numpy as _np
        if isinstance(obj, _np.floating):
            return float(obj)
        if isinstance(obj, _np.integer):
            return int(obj)
        if isinstance(obj, _np.ndarray):
            return [to_json_safe(v) for v in obj.tolist()]
    except Exception:
        pass
    if isinstance(obj, dict):
        return {k: to_json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [to_json_safe(v) for v in obj]
    return obj


# ---------------------------------------------------------------------------
# Language detection
# ---------------------------------------------------------------------------

_ARABIC_SCRIPT = re.compile(r"[\u0600-\u06FF\u0750-\u077F\uFB50-\uFDFF\uFE70-\uFEFF]")
_DEVANAGARI = re.compile(r"[\u0900-\u097F]")

ROMAN_URDU_MARKERS = {
    "mera", "meri", "mere", "tera", "teri", "aap", "tum", "yeh", "ye",
    "hai", "hain", "tha", "thi", "kya", "kyun", "kaise", "nahi", "nahin",
    "karo", "karna", "karen", "bata", "dekho", "sunno", "acha", "bohat",
    "bahut", "zaroor", "kabhi", "hamesha", "aaj", "kal", "phir", "aur",
    "lekin", "magar", "agar", "jab", "toh", "bhi", "hi", "se", "ka",
    "ki", "ko", "mein", "main", "hum", "aapko", "mujhe", "usko", "iska",
    "uski", "ghalti", "raaz", "sach", "chhupa", "zindagi", "dost",
}

HINDI_MARKERS = {
    "mera", "meri", "aap", "tum", "kya", "hai", "nahi", "karo",
}


def detect_language(text):
    """Detect the clip language from its text. Returns one of
    'ur' (Urdu script), 'hi' (Devanagari), 'roman_urdu', 'en'."""
    if not text:
        return "en"
    arabic = len(_ARABIC_SCRIPT.findall(text))
    devanagari = len(_DEVANAGARI.findall(text))
    latin_words = re.findall(r"[A-Za-z]+", text.lower())
    total_chars = max(len(text), 1)
    if devanagari and devanagari / total_chars > 0.05:
        return "hi"
    if arabic and arabic / total_chars > 0.05:
        return "ur"
    if latin_words:
        roman_hits = sum(1 for w in latin_words if w in ROMAN_URDU_MARKERS)
        if roman_hits >= 2 or (roman_hits >= 1 and len(latin_words) <= 12):
            return "roman_urdu"
    return "en"


# ---------------------------------------------------------------------------
# Keyword extraction
# ---------------------------------------------------------------------------

STOPWORDS = {
    "en": {
        "the", "a", "an", "and", "or", "but", "is", "are", "was", "were",
        "be", "been", "it", "this", "that", "these", "those", "i", "you",
        "he", "she", "we", "they", "my", "your", "his", "her", "our",
        "their", "of", "to", "in", "on", "for", "with", "at", "by", "from",
        "as", "if", "so", "do", "does", "did", "can", "will", "just",
        "not", "no", "yes", "very", "really", "about", "into", "up",
        "down", "out", "over", "under", "again", "then", "than", "when",
        "where", "what", "why", "how", "who", "which", "all", "any",
    },
    "roman_urdu": {
        "hai", "hain", "tha", "thi", "ho", "aur", "lekin", "magar", "agar",
        "jab", "toh", "bhi", "hi", "se", "ka", "ki", "ko", "mein", "main",
        "yeh", "ye", "woh", "wo", "is", "us", "ka", "ke", "kya", "nahi",
        "nahin", "aap", "tum", "hum", "mujhe", "aapko", "usko", "iska",
        "uski", "aur", "phir", "aaj", "kal", "kabhi", "bohat", "bahut",
        "sab", "bara", "bari", "hota", "hoti", "hote", "kuch",
    },
    "ur": {
        "ہے", "ہیں", "تھا", "تھی", "اور", "لیکن", "مگر", "اگر", "جب",
        "تو", "بھی", "ہی", "سے", "کا", "کی", "کو", "میں", "یہ", "وہ",
        "اس", "کیا", "نہیں", "آپ", "تم", "ہم", "مجھے", "اسکا", "اسکی",
    },
    "hi": {
        "है", "हैं", "था", "थी", "और", "लेकिन", "मगर", "अगर", "जब",
        "तो", "भी", "ही", "से", "का", "की", "को", "में", "यह", "वह",
        "क्या", "नहीं", "आप", "तुम", "हम",
    },
}

# Words that are too generic to be useful hashtags, per language.
GENERIC_WORDS = {
    "video", "clip", "short", "shorts", "watch", "listen", "people",
    "thing", "things", "today", "really", "know", "think", "said",
    "says", "going", "come", "came", "get", "got", "make", "made",
}


def _word_text(word):
    if isinstance(word, dict):
        return str(word.get("word") or word.get("text") or "")
    return str(word)


def _clip_text(clip, words=None):
    """Full text of a clip: opening text, then words if given."""
    parts = []
    if clip and clip.get("opening_text"):
        parts.append(str(clip["opening_text"]))
    if words:
        parts.append(" ".join(_word_text(w) for w in words if _word_text(w)))
    # NOTE: clip["reason"] is English scoring metadata, NOT clip speech.
    # It must never leak into titles, keywords or hashtags.
    return " ".join(parts)


def _tokenize(text):
    """Words in any script, keeping Urdu / Devanagari words intact."""
    return re.findall(r"[\w\u0600-\u06FF\u0900-\u097F]+", text, flags=re.UNICODE)


def extract_keywords(text, language, max_keywords=6):
    """Most frequent content words in the clip, in original form."""
    stop = set()
    stop |= STOPWORDS.get("en", set())
    stop |= STOPWORDS.get(language, set())
    counts = {}
    order = {}
    for i, tok in enumerate(_tokenize(text)):
        low = tok.lower()
        if low in stop or low in GENERIC_WORDS:
            continue
        if len(tok) < 3:
            continue
        if tok.isdigit():
            continue
        if low not in counts:
            counts[low] = 0
            order[low] = (tok, i)
        counts[low] += 1
    ranked = sorted(counts, key=lambda w: (-counts[w], order[w][1]))
    keywords = []
    for low in ranked[:max_keywords]:
        keywords.append(order[low][0])
    return keywords


def _first_sentence(text):
    """First sentence of a text, without trailing punctuation."""
    text = re.sub(r"\s+", " ", text or "").strip()
    if not text:
        return ""
    m = re.split(r"[.!?۔؟]\s+", text, maxsplit=1)
    return m[0].strip(" .!?\u06d4\u061f")


# ---------------------------------------------------------------------------
# Titles - 3 options per clip, in the clip's own language
# ---------------------------------------------------------------------------

# Templates are filled with the clip's main keyword. {kw} = keyword,
# {q} = opening question (if any), {open} = opening sentence (trimmed).
TEMPLATES = {
    "en": {
        "question": ["{q}", "The Answer Will Surprise You", "{kw}: What No One Tells You"],
        "number": ["{open}", "{kw}: The Numbers That Matter", "The Truth About {kw}"],
        "keyword": ["The Secret Behind {kw}", "Stop Making This {kw} Mistake", "{kw} - Watch Till the End"],
        "default": ["{open}", "You Need to Hear This", "Watch This Before You Miss It"],
    },
    "roman_urdu": {
        "question": ["{q}", "Jawab Sun Kar Hairan Ho Jao Ge", "{kw}: Jo Koi Nahi Batata"],
        "number": ["{open}", "{kw} Ke Bare Mein Sach", "{kw} Ki Asal Kahani"],
        "keyword": ["{kw} Ka Raaz", "{kw} Mein Ye Ghalti Mat Karo", "{kw} - End Tak Dekho"],
        "default": ["{open}", "Ye Zaroor Suno", "End Tak Dekhna Mat Bhoolna"],
    },
    "ur": {
        "question": ["{q}", "جواب سن کر حیران ہو جائیں گے", "{kw} کے بارے میں جو کوئی نہیں بتاتا"],
        "number": ["{open}", "{kw} کی اصل کہانی", "{kw} کے بارے میں سچ"],
        "keyword": ["{kw} کا راز", "{kw} میں یہ غلطی مت کریں", "{kw} - آخر تک دیکھیں"],
        "default": ["{open}", "یہ ضرور سنیں", "آخر تک دیکھنا مت بھولیں"],
    },
    "hi": {
        "question": ["{q}", "जवाब सुनकर हैरान हो जाएंगे", "{kw} के बारे में जो कोई नहीं बताता"],
        "number": ["{open}", "{kw} की असली कहानी", "{kw} के बारे में सच"],
        "keyword": ["{kw} का राज़", "{kw} में यह गलती मत करें", "{kw} - अंत तक देखें"],
        "default": ["{open}", "यह ज़रूर सुनें", "अंत तक देखना मत भूलें"],
    },
}

_CTA = {
    "en": "Full video clip, cut for Shorts.",
    "roman_urdu": "Poori video ka clip, Shorts ke liye.",
    "ur": "مکمل ویڈیو کا کلپ، شارٹس کے لیے۔",
    "hi": "पूरी वीडियो का क्लिप, शॉर्ट्स के लिए।",
}


def _trim_title(title, max_len=70):
    title = re.sub(r"\s+", " ", (title or "")).strip()
    title = title.strip(" .!?\u06d4\u061f")
    if len(title) > max_len:
        cut = title[:max_len].rsplit(" ", 1)[0]
        title = cut if cut else title[:max_len]
    return title


def _capitalise_en(title, language):
    # Latin-script titles (English + Roman Urdu) get a capital first
    # letter; Urdu / Hindi scripts are untouched.
    if language not in ("en", "roman_urdu"):
        return title
    if not title:
        return title
    return title[0].upper() + title[1:]


def generate_titles(text, keywords, language, reason=""):
    """Exactly 3 distinct, short, punchy title options.

    Title 1 is always the clip's real opening line (the hook itself),
    so a title is never built from a bare keyword that may be a verb.
    Titles 2-3 are template variants around the main keyword.
    """
    opening = _first_sentence(text)
    question = ""
    if "?" in text or "\u061f" in text:  # ? or Urdu ?
        q = _first_sentence(text.split("?")[0].split("\u061f")[0] + "?")
        question = q + ("?" if language in ("en", "roman_urdu") else "")
    kw = keywords[0] if keywords else ""
    # Keyword as it appears inside a title: capitalised for Latin scripts.
    kw_display = kw
    if kw and language in ("en", "roman_urdu"):
        kw_display = kw[0].upper() + kw[1:]
    has_number = bool(re.search(r"\d+", text))

    if question:
        kind = "question"
    elif has_number and kw:
        kind = "number"
    elif kw:
        kind = "keyword"
    else:
        kind = "default"

    titles = []
    seen = set()

    def _add(raw):
        t = _trim_title(_capitalise_en(raw, language))
        if t and t.lower() not in seen:
            seen.add(t.lower())
            titles.append(t)

    # Title 1: the opening line itself (question kept as a question).
    _add(question or opening or kw_display)
    # Titles 2-3: template variants, skipping the opening-line template.
    for tpl in TEMPLATES.get(language, TEMPLATES["en"])[kind]:
        if len(titles) >= 3:
            break
        if "{open}" in tpl or "{q}" in tpl:
            continue
        _add(tpl.format(kw=kw_display, q=question or opening,
                        open=opening or kw_display))
    # Fill up from the default set if a template repeated itself.
    for tpl in TEMPLATES.get(language, TEMPLATES["en"])["default"]:
        if len(titles) >= 3:
            break
        if "{open}" in tpl or "{q}" in tpl:
            continue
        _add(tpl.format(kw=kw_display, q=question or opening,
                        open=opening or kw_display))
    while len(titles) < 3:
        titles.append(_trim_title(opening or kw_display or "Watch This"))
    return titles[:3]


_STOP = {"ur": "\u06d4", "hi": "\u0964"}  # Urdu full stop, Hindi danda


def generate_description(text, language):
    """1-2 line description: opening sentence + short CTA line."""
    opening = _first_sentence(text)
    cta = _CTA.get(language, _CTA["en"])
    if opening:
        return "{}{} {}".format(opening, _STOP.get(language, "."), cta)
    return cta


# ---------------------------------------------------------------------------
# Hashtags
# ---------------------------------------------------------------------------

def make_hashtag(word):
    """One word -> one hashtag, keeping its original script."""
    tag = re.sub(r"[^\w\u0600-\u06FF\u0900-\u097F]", "", str(word))
    if not tag:
        return ""
    return "#" + tag


BROAD_TAGS = {
    "facebook": ["#shorts", "#reels"],
    "tiktok": ["#shorts", "#fyp"],
}

LANGUAGE_TAGS = {
    "ur": ["#urdu"],
    "roman_urdu": ["#romanurdu", "#urdu"],
    "hi": ["#hindi"],
    "en": ["#english"],
}


def _hashtag_list(keywords, language, platform, max_tags=8):
    tags = []
    seen = set()

    def add(tag):
        tag = tag.strip()
        if tag and tag.lower() not in seen and len(tags) < max_tags:
            seen.add(tag.lower())
            tags.append(tag)

    # Order matters: keyword tags first, then ONE language tag, then
    # broad platform tags, then any remaining keywords. Broad tags must
    # never be squeezed out by keywords, or both platforms look identical.
    for kw in keywords[:4]:
        add(make_hashtag(kw))
    for tag in LANGUAGE_TAGS.get(language, [])[:1]:
        add(tag)
    for tag in BROAD_TAGS.get(platform, []):
        add(tag)
    for kw in keywords[4:]:
        add(make_hashtag(kw))
    # TikTok gets one extra discovery tag only when the clip is a
    # strong hook (keywords exist); it is a real tag, not a fake trend.
    if platform == "tiktok" and keywords:
        add("#viralvideo")
    return tags


def generate_hashtags(keywords, language):
    """Return (facebook_hashtags, tiktok_hashtags), 5-8 tags each."""
    fb = _hashtag_list(keywords, language, "facebook")
    tt = _hashtag_list(keywords, language, "tiktok")
    # Keep the two platforms distinct where possible: TikTok drops the
    # #reels tag (it is already Facebook-flavoured) and Facebook drops #fyp.
    fb = [t for t in fb if t.lower() != "#fyp"]
    tt = [t for t in tt if t.lower() != "#reels"]
    return fb, tt


# ---------------------------------------------------------------------------
# Main entry points
# ---------------------------------------------------------------------------

def generate_for_clip(clip, words=None):
    """Generate titles, description and hashtags for one clip.

    clip: clip dict from core.clipper (start, end, score, reason,
    opening_text). words: transcript word dicts inside the clip,
    optional - if omitted, opening_text + reason are used.
    Returns a plain dict, JSON-safe.
    """
    clip = clip or {}
    text = _clip_text(clip, words)
    language = detect_language(text)
    keywords = extract_keywords(text, language, max_keywords=6)
    titles = generate_titles(text, keywords, language,
                             reason=str(clip.get("reason", "")))
    description = generate_description(text, language)
    fb_tags, tt_tags = generate_hashtags(keywords, language)

    result = {
        "clip_start": to_python_float(clip.get("start", 0.0)),
        "clip_end": to_python_float(clip.get("end", 0.0)),
        "score": to_python_float(clip.get("score", 0.0)),
        "language": language,
        "keywords": keywords,
        "titles": titles,
        "description": description,
        "facebook_hashtags": fb_tags,
        "tiktok_hashtags": tt_tags,
    }
    return to_json_safe(result)


def generate_for_clips(clips, words=None):
    """Generate titles/hashtags for every clip. words is the full
    transcript word list; only words inside each clip are used."""
    results = []
    for clip in (clips or []):
        clip_words = None
        if words:
            start = clip.get("start", 0.0)
            end = clip.get("end", 0.0)
            clip_words = [w for w in words
                          if start <= float(w.get("start", 0)) < end]
        results.append(generate_for_clip(clip, clip_words))
    return to_json_safe(results)


# Backwards-friendly alias.
generate = generate_for_clip


if __name__ == "__main__":
    demo_words = [
        {"word": "Aap", "start": 27.6, "end": 27.9},
        {"word": "ne", "start": 27.9, "end": 28.1},
        {"word": "kabhi", "start": 28.1, "end": 28.4},
        {"word": "socha", "start": 28.4, "end": 28.8},
        {"word": "hai", "start": 28.8, "end": 29.0},
        {"word": "ke", "start": 29.0, "end": 29.2},
        {"word": "sab", "start": 29.2, "end": 29.5},
        {"word": "se", "start": 29.5, "end": 29.7},
        {"word": "bari", "start": 29.7, "end": 30.0},
        {"word": "ghalti", "start": 30.0, "end": 30.5},
        {"word": "kya", "start": 30.5, "end": 30.8},
        {"word": "hoti", "start": 30.8, "end": 31.1},
        {"word": "hai?", "start": 31.1, "end": 31.5},
    ]
    demo_clip = {
        "start": 27.6, "end": 61.2, "score": 76.4,
        "audio_score": 92.8, "text_score": 60.0,
        "reason": "Opens with a question; strong keyword 'ghalti'",
        "opening_text": "Aap ne kabhi socha hai ke sab se bari ghalti kya hoti hai?",
    }
    print(json.dumps(generate_for_clip(demo_clip, demo_words),
                     ensure_ascii=False, indent=2))
