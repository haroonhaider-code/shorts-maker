"""Settings import / export for the SECOND PAGE (Batch & History).

What this is for: save the second-page settings to a JSON file
and load them back later, so a fresh install (or a second laptop)
gets the same platform, clip duration, caption style, clip speed,
music choice + volume, voice, topic length, stock source and
fade in/out.
What this is NOT for: the main page or Gradio app.py, and NEVER
for API keys. Any field whose name looks like a key, token,
secret or password is stripped from the backup, even an unknown
one: keys (Pixabay / Coverr / Pexels / Groq / Gemini) are used only inside
the one request that supplied them and are never stored, logged,
or backed up. A backup file therefore never contains a secret.

Two functions, both pure (no files, no network):
  export_settings(settings) -> dict: the cleaned backup dict,
      only known fields with valid values, plus "app" and
      "settings_version" metadata.
  import_settings(data) -> dict: the settings to apply, only known
      fields with valid values; unknown keys and any key-like
      field are ignored. Accepts either the flat export dict or
      a {"settings": {...}} wrapper.

Validation: values outside their allowed lists are dropped
(except music_volume, which is clamped to 0.05-0.30, and an
invalid music_volume becomes the default 0.15). A dropped value
simply does not appear in the result, so the caller keeps its
current value for that field.
"""

# Allowed lists mirror app.py (PLATFORMS, CLIP_DURATIONS,
# CAPTION_STYLES) and core/topic_video.py (TOPIC_LENGTHS,
# STOCK_SOURCES). They are copied here so this module stays
# importable without app.py (which imports Gradio). If app.py
# adds a value, add it here too.
PLATFORMS = ["YouTube Shorts", "Instagram Reels", "TikTok",
             "Facebook Reels"]
CLIP_DURATIONS = ["15 seconds", "30 seconds", "60 seconds",
                  "90 seconds", "120 seconds (2 minutes)",
                  "180 seconds (3 minutes)", "Custom"]
CAPTION_STYLES = ["yellow highlight", "white", "green",
                  "pink highlight", "orange highlight",
                  "blue highlight", "cyan highlight",
                  "red highlight", "yellow all", "Word by word"]
# Clip speeds come from the sibling speed feature (core/export.py
# export_clip speed kwarg): 0.5x, 1x, 1.5x, 2x.
CLIP_SPEEDS = [0.5, 1.0, 1.5, 2.0]
TOPIC_LENGTHS = ["short", "medium", "long"]
STOCK_SOURCES = ["auto", "pixabay", "coverr", "pexels"]

MUSIC_VOLUME_MIN = 0.05
MUSIC_VOLUME_MAX = 0.30
MUSIC_VOLUME_DEFAULT = 0.15

SETTINGS_VERSION = 1

DEFAULT_SETTINGS = {
    "platform": "YouTube Shorts",
    "clip_duration": "30 seconds",
    "caption_style": "yellow highlight",
    "clip_speed": 1.0,
    "music_choice": "",
    "music_volume": MUSIC_VOLUME_DEFAULT,
    "voice": "en-US-AriaNeural",
    "topic_length": "long",
    "stock_source": "auto",
    "fade_in_out": True,
}

# Field names that must never appear in a backup. Any name
# containing one of these parts is treated as a secret.
_KEY_LIKE_PARTS = ("key", "token", "secret", "password")


def _is_key_like(name):
    """True when the field name looks like it holds a secret."""
    lowered = str(name or "").lower()
    return any(part in lowered for part in _KEY_LIKE_PARTS)


def _voice_names():
    """Curated Edge TTS voice names, when core.voiceover imports
    cleanly. Empty list when it does not: then any non-empty voice
    string is accepted (the server validates it again anyway)."""
    try:
        from core import voiceover as voiceover_module
        return list(voiceover_module.voice_names())
    except Exception:
        return []


def _clean_value(field, value):
    """Validate one field. Returns the cleaned value, or None when
    the value is not usable (the caller drops the field)."""
    if field == "platform":
        return value if value in PLATFORMS else None
    if field == "clip_duration":
        return value if value in CLIP_DURATIONS else None
    if field == "caption_style":
        return value if value in CAPTION_STYLES else None
    if field == "clip_speed":
        try:
            speed = float(value)
        except (TypeError, ValueError):
            return None
        return speed if speed in CLIP_SPEEDS else None
    if field == "music_choice":
        if not isinstance(value, str):
            return None
        return value.strip()
    if field == "music_volume":
        try:
            volume = float(value)
        except (TypeError, ValueError):
            return MUSIC_VOLUME_DEFAULT
        return max(MUSIC_VOLUME_MIN, min(MUSIC_VOLUME_MAX, volume))
    if field == "voice":
        if not isinstance(value, str) or not value.strip():
            return None
        names = _voice_names()
        if names and value.strip() not in names:
            return None
        return value.strip()
    if field == "topic_length":
        return value if value in TOPIC_LENGTHS else None
    if field == "stock_source":
        return value if value in STOCK_SOURCES else None
    if field == "fade_in_out":
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            lowered = value.strip().lower()
            if lowered in ("true", "1", "yes", "on"):
                return True
            if lowered in ("false", "0", "no", "off"):
                return False
            return None
        if isinstance(value, (int, float)):
            return bool(value)
        return None
    return None


def _clean_settings(raw):
    """The shared validation: only known fields, valid values,
    no key-like field ever. Returns the cleaned flat dict."""
    cleaned = {}
    if not isinstance(raw, dict):
        return cleaned
    for field, value in raw.items():
        if field not in DEFAULT_SETTINGS:
            continue
        if _is_key_like(field):
            continue
        cleaned_value = _clean_value(field, value)
        if cleaned_value is not None:
            cleaned[field] = cleaned_value
    return cleaned


def export_settings(settings):
    """Build the backup dict from a settings dict.

    Unknown fields and any key/token/secret/password field are
    dropped, so the returned dict never contains a secret, even
    when the caller passes one in by mistake. The result carries
    "app" and "settings_version" metadata alongside the settings.
    """
    raw = settings or {}
    if isinstance(raw, dict) and isinstance(raw.get("settings"), dict):
        raw = raw["settings"]
    cleaned = _clean_settings(raw)
    result = {"app": "shorts-maker",
              "settings_version": SETTINGS_VERSION}
    result.update(cleaned)
    return result


def import_settings(data):
    """Validate an imported backup dict. Returns the settings to
    apply: only known fields with valid values. Unknown keys,
    metadata keys ("app", "settings_version") and any key-like
    field are ignored. A key can therefore never sneak back in
    through an edited backup file.
    """
    raw = data or {}
    if isinstance(raw, dict) and isinstance(raw.get("settings"), dict):
        raw = raw["settings"]
    return _clean_settings(raw)
