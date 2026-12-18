"""Optional meme video, taken from meme-storage only when ticked.

What this is for: insert a short meme clip into a reel, as a
cutaway, at a time the user chooses.
What this is NOT for: automatic meme placement. The tool does not
decide where a meme goes. Haroon uploads the meme and picks the
place. If the user does not tick "Add Meme", nothing is inserted.

Storage: ~/workspace/your_files/shorts-maker/meme-storage/
(overridable with the SHORTS_MAKER_MEME_STORAGE env var).
Only files in that folder are used. No meme is ever fetched from
the internet.
"""

import os
import subprocess
import tempfile
from pathlib import Path

VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm"}

# code/ is ~/workspace/your_files/shorts-maker/code, so parents[2]
# is the shorts-maker folder that holds meme-storage/.
_DEFAULT_STORAGE = Path(__file__).resolve().parents[2] / "meme-storage"


def meme_storage_dir():
    """Return the meme storage folder as a Path."""
    override = os.environ.get("SHORTS_MAKER_MEME_STORAGE")
    return Path(override) if override else _DEFAULT_STORAGE


def list_memes():
    """List meme video files in meme-storage. Empty list if none."""
    folder = meme_storage_dir()
    if not folder.exists():
        return []
    return sorted(
        [str(p) for p in folder.iterdir()
         if p.is_file() and p.suffix.lower() in VIDEO_EXTS]
    )


def _run(cmd):
    """Run FFmpeg. Generic error only: stderr holds local paths."""
    result = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600)
    if result.returncode != 0:
        from core.export_errors import plain_export_error
        raise RuntimeError(plain_export_error(getattr(result,"stderr",""), "meme insert"))
    return result


def _segment(input_path, start, end, output_path):
    """Cut one segment (start to end seconds) to output_path."""
    _run([
        "ffmpeg", "-y", "-ss", str(start), "-to", str(end),
        "-i", str(input_path),
        "-c:v", "libx264", "-pix_fmt", "yuv420p",
        "-c:a", "aac", str(output_path),
    ])


def _scale_meme(meme_path, output_path, width=1080, height=1920):
    """Scale a meme clip to the 9:16 frame, centre cropped."""
    _run([
        "ffmpeg", "-y", "-i", str(meme_path),
        "-vf", f"scale={width}:{height}:force_original_aspect_ratio=increase,"
               f"crop={width}:{height}",
        "-c:v", "libx264", "-pix_fmt", "yuv420p",
        "-c:a", "aac", str(output_path),
    ])


def insert_meme(main_path, meme_path, output_path, insert_at=3.0,
                ticked=False, width=1080, height=1920):
    """Insert meme as a cutaway at insert_at seconds.

    If ticked is False, or meme_path is None / missing, return the
    main video path unchanged and do nothing. This is the locked
    tick-gated behaviour.
    The meme is scaled to width x height, so it must match the
    main video's frame size (9:16 exports use the 1080x1920
    default; 1:1 and 16:9 exports pass their own size, otherwise
    the concat step fails on mismatched frames).
    Returns (output_path, applied_bool).
    """
    if not ticked or not meme_path or not Path(meme_path).exists():
        return str(main_path), False

    # Duration of the main video, from ffprobe.
    probe = subprocess.run(
        ["ffprobe", "-v", "quiet", "-show_entries", "format=duration",
         "-of", "csv=p=0", str(main_path)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
    )
    try:
        duration = float(probe.stdout.strip())
    except ValueError:
        raise RuntimeError("Could not read the duration of the video.")
    insert_at = max(0.0, min(float(insert_at), max(0.0, duration - 0.5)))

    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        part_a = tmp / "a.mp4"
        part_b = tmp / "b.mp4"
        meme_scaled = tmp / "meme.mp4"
        _segment(main_path, 0, insert_at, part_a)
        _segment(main_path, insert_at, duration, part_b)
        _scale_meme(meme_path, meme_scaled, width=width, height=height)
        concat = tmp / "list.txt"
        concat.write_text(
            f"file '{part_a}'\nfile '{meme_scaled}'\nfile '{part_b}'\n",
            encoding="utf-8",
        )
        _run([
            "ffmpeg", "-y", "-f", "concat", "-safe", "0",
            "-i", str(concat), "-c", "copy", str(output_path),
        ])
    return str(output_path), True
