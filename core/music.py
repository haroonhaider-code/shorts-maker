"""Background music, mixed UNDER the original voice.

What this is for: (1) the built-in library in assets/music/ (10
CC0 tracks, see MUSIC_LICENSES.md - licence verified per track
page, redistribution inside this repo/installer and use in
monetised videos both permitted by CC0), and (2) the user's OWN
uploaded music file. Either way the music is a quiet bed under
the original voice (default volume 0.15), looped to the clip
length with a short fade in/out.
What this is NOT for: voiceover, TTS, or replacing the original
voice. The original voice always stays at full volume. No music
is downloaded at runtime and no paid API is used. Tracks whose
licence forbids standalone redistribution (Pixabay, YouTube
Audio Library and the like) are deliberately NOT bundled, however
"copyright free" they claim to be for video use.

Uploaded storage: code/storage/music/. Built-in tracks:
code/assets/music/ (bundled by PyInstaller as data).
"""

import os
import shutil
import subprocess
import uuid
from pathlib import Path

MUSIC_EXTS = {".mp3", ".wav", ".ogg", ".m4a", ".flac"}
MUSIC_VOLUME = 0.15

# code/ is ~/workspace/your_files/shorts-maker/code, so parents[1]
# is code/, and music lives in code/storage/music/ next to the
# cache, outputs, projects and videos folders.
_DEFAULT_STORAGE = Path(__file__).resolve().parents[1] / "storage" / "music"
_BUILTIN_DIR = Path(__file__).resolve().parents[1] / "assets" / "music"

# Built-in library (Haroon 2026-12-12): 8 Eastern / South Asian
# feel tracks + 2 Western piano tracks, all CC0. Har track ka
# author, source page aur licence MUSIC_LICENSES.md mein hai;
# test har bundled file ke liye wahan entry check karta hai.
# Files 60 second ke loudness-matched loops hain taake installer
# halka rahe; mix ke waqt loop ho kar poora clip cover karte hain.
BUILTIN_TRACKS = [
    {"id": "tabla-beat", "title": "Tabla Beat",
     "author": "obscure music", "file": "tabla-beat.mp3",
     "source": "https://opengameart.org/content/electronic-indian-tabla-tune",
     "licence": "CC0"},
    {"id": "sitar-mystery", "title": "Sitar Mystery",
     "author": "CleytonKauffman", "file": "sitar-mystery.mp3",
     "source": "https://opengameart.org/content/mystical-enigmatic-background-music",
     "licence": "CC0"},
    {"id": "temple-sitar", "title": "Temple Sitar",
     "author": "Centurion_of_war", "file": "temple-sitar.mp3",
     "source": "https://opengameart.org/node/158434",
     "licence": "CC0"},
    {"id": "desert-calm", "title": "Desert Calm",
     "author": "Dizzy Crow", "file": "desert-calm.mp3",
     "source": "https://opengameart.org/content/desert-calmness-and-fighting-orchestral-141",
     "licence": "CC0"},
    {"id": "egyptian-meditation", "title": "Egyptian Meditation",
     "author": "brandon75689", "file": "egyptian-meditation.mp3",
     "source": "https://opengameart.org/content/egyptian-meditation-music",
     "licence": "CC0"},
    {"id": "desert-plains", "title": "Desert Plains",
     "author": "Tozan", "file": "desert-plains.mp3",
     "source": "https://opengameart.org/node/64177",
     "licence": "CC0"},
    {"id": "pan-flute", "title": "Pan Flute",
     "author": "Tozan", "file": "pan-flute.mp3",
     "source": "https://opengameart.org/content/pan-flute-with-short-flute-melody",
     "licence": "CC0"},
    {"id": "asian-koto", "title": "Asian Koto",
     "author": "Tozan", "file": "asian-koto.mp3",
     "source": "https://opengameart.org/content/jaoan",
     "licence": "CC0"},
    {"id": "soft-piano-bells", "title": "Soft Piano Bells",
     "author": "Tozan", "file": "soft-piano-bells.mp3",
     "source": "http://opengameart.org/content/background-music-1",
     "licence": "CC0"},
    {"id": "emotional-piano", "title": "Emotional Piano",
     "author": "extenz", "file": "emotional-piano.mp3",
     "source": "https://opengameart.org/content/emotional-piano-loop",
     "licence": "CC0"},
]


def builtin_dir():
    """Folder with the bundled CC0 tracks."""
    return _BUILTIN_DIR


def list_builtin():
    """Built-in tracks that are actually present, for the UI.

    Har entry mein attribution line bhi hai jo user video
    description mein copy kar sakta hai (CC0 mein lazmi nahi,
    magar achi aadat hai aur claim ki surat mein saboot hai).
    """
    out = []
    for track in BUILTIN_TRACKS:
        if (_BUILTIN_DIR / track["file"]).is_file():
            entry = dict(track)
            entry["attribution"] = (
                'Music: "%s" by %s (CC0) %s'
                % (track["title"], track["author"], track["source"]))
            out.append(entry)
    return out


def resolve_builtin(track_id):
    """Built-in track id ko file path banao.

    Unknown id par plain ValueError. Sirf BUILTIN_TRACKS wali ids
    chalti hain, is liye koi path bahar se nahi ghus sakta.
    """
    wanted = str(track_id or "").strip().lower()
    for track in BUILTIN_TRACKS:
        if track["id"] == wanted:
            path = _BUILTIN_DIR / track["file"]
            if not path.is_file():
                raise ValueError("That music track is missing. "
                                 "Pick another track.")
            return str(path)
    raise ValueError("Unknown music track. Pick one from the list.")


def is_builtin_path(path):
    """True when path is one of the bundled library files."""
    try:
        return Path(str(path)).resolve().parent == _BUILTIN_DIR.resolve()
    except (OSError, ValueError):
        return False


def music_storage_dir():
    """Return the music storage folder as a Path (created on demand)."""
    override = os.environ.get("SHORTS_MAKER_MUSIC_STORAGE")
    folder = Path(override) if override else _DEFAULT_STORAGE
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _safe_name(name):
    """Same sanitising as the meme upload: alphanumerics plus -, _, .
    only; strip leading dots (no path traversal, no hidden files)."""
    return "".join(
        c for c in Path(str(name)).name if c.isalnum() or c in ("-", "_", ".")
    ).strip(".")


def list_music():
    """Names of music files in storage/music/. Empty list if none."""
    folder = music_storage_dir()
    if not folder.exists():
        return []
    return sorted(
        p.name for p in folder.iterdir()
        if p.is_file() and p.suffix.lower() in MUSIC_EXTS
    )


def save_music(src_path):
    """Copy an uploaded music file into storage/music/ and return the
    stored path as a string. Same name + same size already there
    means it is already saved: return the existing path, no copy.
    Raises ValueError on a bad file."""
    error = validate_music(src_path)
    if error is not None:
        raise ValueError(error)
    src = Path(str(src_path))
    dest = music_storage_dir() / _safe_name(src.name)
    if dest.exists() and dest.stat().st_size == src.stat().st_size:
        return str(dest)
    # Atomic copy (temp + replace): a concurrent save of the same
    # name must not leave a half-written music file behind.
    tmp_dest = dest.with_name(dest.name + ".tmp-%s" % uuid.uuid4().hex[:8])
    shutil.copy(str(src), str(tmp_dest))
    os.replace(tmp_dest, dest)
    return str(dest)


def validate_music(path):
    """Return an error string when the file cannot be used as music,
    or None when it is fine. Checks existence, extension, and that
    ffprobe sees an audio stream."""
    if not path:
        return "No music file."
    path = Path(str(path))
    if not path.is_file():
        return "Music file not found."
    if path.suffix.lower() not in MUSIC_EXTS:
        return ("Music must be one of: "
                + ", ".join(sorted(MUSIC_EXTS)) + ".")
    probe = shutil.which("ffprobe")
    if probe is None:
        return "FFmpeg is not installed or not on PATH."
    try:
        result = subprocess.run(
            [probe, "-v", "error", "-show_entries",
             "stream=codec_type", "-of", "csv=p=0", str(path)],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return "Could not read the music file."
    if result.returncode != 0 or "audio" not in (result.stdout or ""):
        return "That file has no audio track."
    return None


def _video_duration(path):
    """Clip duration seconds mein, na mile to None."""
    probe = shutil.which("ffprobe")
    if probe is None:
        return None
    try:
        result = subprocess.run(
            [probe, "-v", "error", "-show_entries", "format=duration",
             "-of", "csv=p=0", str(path)],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
        return float(result.stdout.strip())
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def mix_music(video_path, music_path, output_path, music_volume=0.15,
              timeout=600):
    """Mix music UNDER the original voice of an exported clip.

    The music input is looped (-stream_loop -1) so a short track
    covers a long clip, and amix duration=first cuts it at the
    clip end. Video is copied untouched (-c:v copy); only the audio
    is re-encoded to AAC. Original voice stays at volume 1.0.
    Returns str(output_path). Raises RuntimeError on FFmpeg failure.
    """
    error = validate_music(music_path)
    if error is not None:
        raise RuntimeError("Background music: " + error)
    if not Path(str(video_path)).is_file():
        raise RuntimeError("Video file not found.")
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        raise RuntimeError("FFmpeg is not installed or not on PATH.")
    try:
        volume = float(music_volume)
    except (TypeError, ValueError):
        volume = MUSIC_VOLUME
    volume = max(0.0, min(0.5, volume))
    # Music halki si fade in/out ke saath aaye/jaye, achanak cut
    # na ho. End card ho to music card par bhi chalti hai aur
    # aakhir mein fade hoti hai, kyunke mix sab se aakhri step hai.
    fade = "afade=t=in:st=0:d=0.5"
    duration = _video_duration(video_path)
    if duration and duration > 2.0:
        fade += ",afade=t=out:st=%.3f:d=1" % (duration - 1.0)
    cmd = [
        ffmpeg, "-y", "-v", "error",
        "-stream_loop", "-1", "-i", str(music_path),
        "-i", str(video_path),
        "-filter_complex",
        ("[1:a]volume=1.0[a0];[0:a]volume=%s,%s[a1];"
         "[a0][a1]amix=inputs=2:duration=first:normalize=0:"
         "dropout_transition=0[a]" % (volume, fade)),
        "-map", "1:v", "-map", "[a]",
        "-c:v", "copy", "-c:a", "aac", "-shortest",
        str(output_path),
    ]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                                timeout=timeout)
    except subprocess.TimeoutExpired:
        raise RuntimeError("Background music mix timed out.")
    if result.returncode != 0 or not Path(str(output_path)).is_file():
        from core.export_errors import plain_export_error
        raise RuntimeError(plain_export_error(getattr(result,"stderr",""), "background music"))
    return str(output_path)
