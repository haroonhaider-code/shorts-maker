"""German voiceover voices (Haroon 2026-12-20).

Voice IDs verified live 2026-12-20 via edge-tts list_voices()
(309 voices): free Edge German = de-DE Christoph/Tanja,
de-AT Jonas/Ingrid, de-CH Jan/Leni. Conrad/Katja are paid
Azure voices, absent from the free list, never used.
"""
from pathlib import Path

from core import voiceover

CODE = Path(__file__).resolve().parents[1]

GERMAN = [
    "de-DE-ChristophNeural", "de-DE-TanjaNeural",
    "de-AT-JonasNeural", "de-AT-IngridNeural",
    "de-CH-JanNeural", "de-CH-LeniNeural",
]


def test_german_voices_in_curated_list():
    names = voiceover.voice_names()
    for name in GERMAN:
        assert name in names
    labels = {v["name"]: v["label"]
              for v in voiceover.list_voices()}
    assert "German (Germany, male)" in labels[GERMAN[0]]
    assert "German (Germany, female)" in labels[GERMAN[1]]
    # Paid Azure names must never sneak in.
    assert not any("Conrad" in n or "Katja" in n for n in names)


def test_german_role_defaults():
    de = voiceover.role_voice_defaults("de")
    assert de["man"]["voice"] == "de-DE-ChristophNeural"
    assert de["woman"]["voice"] == "de-DE-TanjaNeural"
    assert de["child"]["voice"] == "de-DE-TanjaNeural"
    assert de["child"]["pitch"] == "+18Hz"
    assert de["old_man"]["voice"] == "de-DE-ChristophNeural"
    assert de["old_man"]["pitch"] == "-12Hz"
    assert de["old_man"]["rate"] == "-10%"
    for role in voiceover.ROLES:
        spec = voiceover.resolve_role_voice(role, "de")
        assert spec["voice"].startswith("de-")


def test_german_script_autodetect_and_manual_wins():
    script = ("Die Geschichte dieser Firma begann vor vielen "
              "Jahren in einer kleinen Stadt und wurde zu "
              "einem grossen Unternehmen.")
    assert voiceover.looks_german(script)
    assert voiceover.script_language(script, "") == "de"
    assert voiceover.script_language(
        script, "en-US-AriaNeural") == "de"
    # Manual German narrator wins even for short text.
    assert voiceover.script_language(
        "Hallo Welt.", "de-DE-ChristophNeural") == "de"
    # English stays English, Urdu stays Urdu.
    assert voiceover.script_language(
        "This is the story of a small shop.", "") == "en"
    assert voiceover.script_language(
        "یہ ایک کہانی ہے", "") == "ur"


def test_german_role_tags():
    script = ("[Erzähler] Es war einmal eine kleine Firma. "
              "[Mann] Wir schaffen das. "
              "[Frau] Das Essen ist fertig. "
              "[Kind] Papa, schau mal! "
              "[Alter Mann] Geduld gewinnt immer.")
    roles = [r for r, _t in voiceover.parse_role_script(script)]
    assert roles == ["narrator", "man", "woman", "child",
                     "old_man"]


def test_german_fallbacks_stay_german():
    for name in GERMAN:
        for alt in voiceover.VOICE_FALLBACKS.get(name, []):
            assert alt.startswith("de-")
            assert alt in voiceover.voice_names()


def test_german_selectors_present():
    motion = (CODE / "web/motion.html").read_text("utf-8")
    settings = (CODE / "web/settings.html").read_text("utf-8")
    islamic = (CODE / "web/islamic.html").read_text("utf-8")
    islamic_js = (CODE / "web/islamic.js").read_text("utf-8")
    batch_js = (CODE / "web/batch.js").read_text("utf-8")
    for name in GERMAN:
        assert name in motion
        assert name in settings
        assert name in islamic
    # Islamic default unchanged; German pick stays German.
    assert 'value="ur-PK-AsadNeural" selected' in islamic
    assert 'hadeesVoice.indexOf("de-") === 0' in islamic_js
    # Create page fills from /api/voices (curated list) and
    # Listen samples speak German for German picks.
    assert "ROLE_SAMPLES_DE" in batch_js
    assert "Alter Mann" in batch_js
