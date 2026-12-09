"""Team 5 test helpers for Shorts Maker.

Self-contained pipeline helpers used by the unit tests and the end-to-end
check. They use only FFmpeg, the standard library and NumPy, so they run
even before the other teams' core/ modules land. They implement the two
prototype fixes explicitly:
  1. Audio is extracted to WAV with FFmpeg before any audio analysis
     (librosa cannot read MP4 directly).
  2. NumPy float32 values are converted to Python float before JSON.
"""
import json
import math
import os
import subprocess
import wave

import numpy as np

FFMPEG = "ffmpeg"
FFPROBE = "ffprobe"

# Hook keywords, English + Roman Urdu, configurable list (spec section 3).
HOOK_KEYWORDS = [
    "secret", "mistake", "never", "stop", "warning", "free", "best",
    "raaz", "ghalti", "kabhi", "mat", "muft", "behtareen",
]


def run(cmd, check=True):
    """Run a command, return (returncode, stdout, stderr)."""
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if check and proc.returncode != 0:
        raise RuntimeError(
            "Command failed (%s): %s\n%s" % (proc.returncode, " ".join(cmd), proc.stderr[-2000:])
        )
    return proc.returncode, proc.stdout, proc.stderr


def ffmpeg_available():
    rc, out, _ = run([FFMPEG, "-version"], check=False)
    return rc == 0


def probe(path):
    """Return ffprobe JSON for a video file."""
    _, out, _ = run([
        FFPROBE, "-v", "quiet", "-print_format", "json",
        "-show_format", "-show_streams", path,
    ])
    return json.loads(out)


def has_audio(path):
    info = probe(path)
    return any(s.get("codec_type") == "audio" for s in info.get("streams", []))


def video_size(path):
    info = probe(path)
    for s in info.get("streams", []):
        if s.get("codec_type") == "video":
            return int(s["width"]), int(s["height"])
    raise ValueError("no video stream in %s" % path)


def duration(path):
    info = probe(path)
    return float(info["format"]["duration"])


def extract_wav(video_path, wav_path):
    """Fix 1: extract audio to WAV with FFmpeg before audio analysis."""
    run([
        FFMPEG, "-y", "-v", "error", "-i", video_path,
        "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", wav_path,
    ])
    return wav_path


def read_wav_mono(wav_path):
    """Read a 16-bit mono WAV with the stdlib; returns (samples float32, rate)."""
    with wave.open(wav_path, "rb") as w:
        rate = w.getframerate()
        frames = w.readframes(w.getnframes())
    samples = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
    return samples, rate


def rms_per_second(samples, rate):
    """RMS loudness per 1-second window, as plain Python floats (fix 2)."""
    out = []
    for i in range(0, len(samples), rate):
        chunk = samples[i:i + rate]
        if len(chunk) == 0:
            continue
        rms = float(np.sqrt(np.mean(chunk.astype(np.float64) ** 2)))
        out.append(rms)
    return out


def to_jsonable(obj):
    """Fix 2: convert NumPy scalars/arrays to plain Python types for JSON."""
    if isinstance(obj, np.floating):
        return float(obj)
    if isinstance(obj, np.integer):
        return int(obj)
    if isinstance(obj, np.ndarray):
        return obj.tolist()
    if isinstance(obj, dict):
        return {k: to_jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [to_jsonable(v) for v in obj]
    return obj


def text_score(text):
    """Rule-based text score 0-100 for one opening line."""
    if not text:
        return 0.0
    low = text.lower()
    score = 20.0
    if "?" in text:
        score += 25.0
    if any(ch.isdigit() for ch in text):
        score += 10.0
    for kw in HOOK_KEYWORDS:
        if kw in low:
            score += 15.0
            break
    words = text.split()
    if 3 <= len(words) <= 12:
        score += 10.0
    return float(min(100.0, score))


def score_clips(rms_list, words, clip_len=20, min_len=15, max_len=45):
    """Rank non-overlapping candidate clips from per-second RMS + words.

    words: list of dicts with 'start', 'end', 'word'. Returns list of
    dicts with start, end, score (plain floats) and reason.
    """
    total = len(rms_list)
    if total < min_len:
        return []
    # Candidate starts every 5 seconds, clip length fixed at clip_len.
    candidates = []
    for start in range(0, max(1, total - min_len + 1), 5):
        end = min(start + clip_len, total)
        if end - start < min_len:
            continue
        window = rms_list[start:end]
        audio = float(np.mean(window)) if window else 0.0
        first3 = float(np.mean(window[:3])) if window else 0.0
        # Normalise audio against the loudest second in the video.
        peak = max(rms_list) if rms_list else 1.0
        audio_score = 100.0 * (0.7 * (audio / peak) + 0.3 * (first3 / peak)) if peak > 0 else 0.0
        opening = " ".join(w["word"] for w in words if start <= w["start"] < start + 5)
        txt = text_score(opening)
        score = float(0.5 * audio_score + 0.5 * txt)
        reason = "loud opening" if first3 >= audio else "strong words"
        if any(k in opening.lower() for k in HOOK_KEYWORDS):
            reason = "hook keyword in opening"
        candidates.append({"start": float(start), "end": float(end),
                           "score": float(round(score, 2)), "reason": reason})
    candidates.sort(key=lambda c: c["score"], reverse=True)
    picked = []
    for c in candidates:
        if all(c["end"] <= p["start"] or c["start"] >= p["end"] for p in picked):
            picked.append(c)
        if len(picked) >= 10:
            break
    return picked


def cut_and_reframe(src, start, end, out_path, width=1080, height=1920):
    """Cut a clip and convert to vertical 9:16 with blurred background.

    Source is scaled to fit inside 1080x1920; the blurred full frame fills
    the background. Output: H.264 + AAC, yuv420p, CRF 24 (spec section 4).
    """
    vf = (
        "[0:v]scale=%d:%d:force_original_aspect_ratio=increase,"
        "crop=%d:%d,gblur=sigma=40[bg];"
        "[0:v]scale=%d:%d:force_original_aspect_ratio=decrease[fg];"
        "[bg][fg]overlay=(W-w)/2:(H-h)/2,"
        "scale=%d:%d,format=yuv420p[v]" % (width, height, width, height,
                                            width, height, width, height)
    )
    run([
        FFMPEG, "-y", "-v", "error", "-ss", str(start), "-to", str(end),
        "-i", src, "-filter_complex", vf, "-map", "[v]", "-map", "0:a",
        "-c:v", "libx264", "-crf", "24", "-preset", "veryfast",
        "-c:a", "aac", "-shortest", out_path,
    ])
    return out_path


def fmt_srt_time(seconds):
    ms = int(round(seconds * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return "%02d:%02d:%02d,%03d" % (h, m, s, ms)


def write_srt(words, out_path):
    """Write one SRT entry per word (CapCut can import the file)."""
    with open(out_path, "w", encoding="utf-8") as f:
        for i, w in enumerate(words, 1):
            f.write("%d\n%s --> %s\n%s\n\n" % (
                i, fmt_srt_time(w["start"]), fmt_srt_time(w["end"]), w["word"]))
    return out_path
