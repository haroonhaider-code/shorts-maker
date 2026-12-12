"""Voice pitch + jump cuts for the main page (Haroon, 2026-12-12).

What this is for: (1) original voice ko thoda patla ya mota karna
(pitch shift, duration aur lip-sync waisay ke waisay), aur (2) clip
mein visible jump cuts daalna taake video plain lifted na lage,
magar poori duration export ho, kuch remove na ho.
What this is NOT for: TTS / voiceover (main page par original voice
hi rehti hai, sirf pitch badalti hai) ya pause removal (duration
kabhi chhoti nahi hoti, is liye captions/SRT timing nahi bigadti).
"""

import json
import math
import os
import subprocess
import uuid
from pathlib import Path

# Voice presets: naam -> semitones. Positive = patli (thin) voice,
# negative = moti (deep) voice. Original = koi filter nahi.
VOICE_PRESETS = {
    "original": 0,
    "slightly_thin": 2,
    "thin": 4,
    "slightly_deep": -2,
    "deep": -4,
}

# Jump cuts (Haroon revised 2026-12-12): mode -> har kitne seconds
# par ek cut. Normal = 30 second ke clip mein 5 cuts, Fast = 10.
# Pehle 20 cuts wala plan Haroon ne khud badal diya tha, is liye
# default/recommended pace halki hai, flashy nahi.
JUMP_CUT_MODES = {
    "off": None,
    "normal": 6.0,
    "fast": 3.0,
}
MIN_SEGMENT_SECONDS = 0.8
EDGE_MARGIN_SECONDS = 0.5
# Hook protection: pehle 3 second mein koi cut nahi, koi zoom
# change nahi. Hook khatam honay ke baad hi cuts aate hain.
HOOK_SECONDS = 3.0
PUNCH_ZOOM = 1.05  # alternate segments par halka sa punch-in

_rubberband_cache = {}


def _run(cmd):
    """Run FFmpeg/ffprobe, generic error only (no local paths)."""
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    if result.returncode != 0:
        raise RuntimeError("FFmpeg failed. Try again with a different video.")
    return result


def _probe(path):
    """Return {width, height, duration, has_audio, sample_rate}."""
    result = _run([
        "ffprobe", "-v", "quiet", "-print_format", "json",
        "-show_format", "-show_streams", str(path),
    ])
    data = json.loads(result.stdout)
    streams = data.get("streams") or []
    video = next((s for s in streams if s.get("codec_type") == "video"), {})
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    return {
        "width": int(video.get("width") or 0),
        "height": int(video.get("height") or 0),
        "duration": float((data.get("format") or {}).get("duration") or 0),
        "has_audio": audio is not None,
        "sample_rate": int((audio or {}).get("sample_rate") or 48000),
    }


# ---------------------------------------------------------------------------
# Voice pitch
# ---------------------------------------------------------------------------

def voice_semitones(preset):
    """Preset naam ko semitones mein badlo. Unknown = plain error."""
    key = str(preset or "original").strip().lower().replace(" ", "_")
    key = key.replace("-", "_")
    if key not in VOICE_PRESETS:
        raise ValueError(
            "Voice must be Original, Slightly thin, Thin, "
            "Slightly deep or Deep.")
    return VOICE_PRESETS[key]


def pitch_factor(semitones):
    """Semitones -> pitch multiplication factor (2^(n/12))."""
    return 2.0 ** (float(semitones) / 12.0)


def pitch_filter(semitones, use_rubberband=True, sample_rate=48000):
    """Audio filter string for a pitch shift, duration unchanged.

    rubberband pehla choice hai (quality behtar, duration bilkul
    waisi). Agar FFmpeg build mein rubberband na ho to asetrate +
    aresample + atempo wali chain wahi kaam karti hai: asetrate
    pitch ke saath speed bhi badal deta hai, atempo speed wapas
    laata hai, pitch badli rehti hai. 0 semitones = khaali string,
    matlab koi filter nahi, purana behaviour bilkul waisa.
    """
    semitones = float(semitones)
    if semitones == 0:
        return ""
    factor = pitch_factor(semitones)
    if use_rubberband:
        return "rubberband=pitch=%.6f" % factor
    sr = int(sample_rate) or 48000
    return ("asetrate=%d,aresample=%d,atempo=%.6f"
            % (round(sr * factor), sr, 1.0 / factor))


def rubberband_available(ffmpeg="ffmpeg"):
    """True when this FFmpeg build has the rubberband filter.

    Result cached per binary: har export par -filters nahi chalana.
    Check fail ho to False, matlab fallback chain use hogi.
    """
    if ffmpeg not in _rubberband_cache:
        try:
            result = subprocess.run(
                [ffmpeg, "-hide_banner", "-filters"],
                capture_output=True, text=True, timeout=30)
            _rubberband_cache[ffmpeg] = " rubberband " in (
                " " + result.stdout + " ")
        except Exception:
            _rubberband_cache[ffmpeg] = False
    return _rubberband_cache[ffmpeg]


def apply_voice_pitch(path, preset="original", ffmpeg="ffmpeg"):
    """Pitch-shift the audio of a video file in place.

    Video stream copy hota hai, sirf audio dobara encode hota hai.
    Original preset ya bina audio wali video par kuch nahi hota
    (False return), taake silent clip export fail na ho. Music par
    pitch NAHI lagti: yeh step music mix se pehle chalta hai, is
    liye sirf original voice badalti hai, background music waisa
    ka waisa rehta hai. Returns True when applied.
    """
    semitones = voice_semitones(preset)
    if semitones == 0:
        return False
    info = _probe(path)
    if not info["has_audio"]:
        return False
    af = pitch_filter(semitones,
                      use_rubberband=rubberband_available(ffmpeg),
                      sample_rate=info["sample_rate"])
    path = Path(path)
    tmp = path.with_name("%s_pitch_%s%s" % (
        path.stem, uuid.uuid4().hex[:8], path.suffix))
    try:
        _run([ffmpeg, "-y", "-v", "error", "-i", str(path),
              "-map", "0:v", "-map", "0:a", "-c:v", "copy",
              "-af", af, "-c:a", "aac", "-movflags", "+faststart",
              str(tmp)])
        os.replace(str(tmp), str(path))
    finally:
        tmp.unlink(missing_ok=True)
    return True


# ---------------------------------------------------------------------------
# Jump cuts
# ---------------------------------------------------------------------------

def jump_cut_interval(mode):
    """Mode naam ko cut interval (seconds) mein badlo, off = None."""
    key = str(mode or "off").strip().lower()
    if key not in JUMP_CUT_MODES:
        raise ValueError("Jump cuts must be Off, Normal or Fast.")
    return JUMP_CUT_MODES[key]


def plan_jump_cuts(duration, mode="normal", boundaries=None,
                   hook_seconds=HOOK_SECONDS):
    """Cut times (seconds, clip ke andar) ki list banao.

    Normal = har ~6s par ek cut (30s clip mein 5 cuts), Fast =
    har ~3s par (30s mein 10). HOOK PROTECTION: pehle
    hook_seconds (default 3s) mein koi cut nahi padta, taake hook
    bina rukawat chale; saare cuts us ke baad barabar faslay par
    aate hain aur transcript word boundaries par snap hote hain
    taake cut lafz ke beech mein na pade. Har segment kam se kam
    0.8s ka hai, aakhri cut end se 0.5s pehle tak. Chhota clip ho
    to cuts kam ho jate hain, crash kabhi nahi. Off = khaali list.
    """
    interval = jump_cut_interval(mode)
    if interval is None:
        return []
    try:
        duration = float(duration)
        hook = max(0.0, float(hook_seconds))
    except (TypeError, ValueError):
        raise ValueError("Could not read the clip duration.")
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError("Could not read the clip duration.")
    first_allowed = max(EDGE_MARGIN_SECONDS, hook)
    last_allowed = duration - EDGE_MARGIN_SECONDS
    if last_allowed - first_allowed < MIN_SEGMENT_SECONDS:
        return []
    target = int(round(duration / interval))
    max_cuts = int((last_allowed - first_allowed)
                   / MIN_SEGMENT_SECONDS)
    target = max(0, min(target, max_cuts))
    if target == 0:
        return []
    clean = []
    for b in boundaries or []:
        try:
            b = float(b)
        except (TypeError, ValueError):
            continue
        if first_allowed <= b <= last_allowed:
            clean.append(b)
    clean = sorted(set(clean))
    cuts = []
    span = duration - hook
    for i in range(1, target + 1):
        ideal = hook + span * i / (target + 1)
        snapped = None
        for b in clean:
            if abs(b - ideal) <= interval * 0.45 and (
                    snapped is None or abs(b - ideal) < abs(snapped - ideal)):
                snapped = b
        candidate = snapped if snapped is not None else ideal
        candidate = max(first_allowed, min(last_allowed, candidate))
        if cuts and candidate - cuts[-1] < MIN_SEGMENT_SECONDS:
            candidate = cuts[-1] + MIN_SEGMENT_SECONDS
            if candidate > last_allowed:
                break
        cuts.append(round(candidate, 3))
    return cuts


def word_boundaries(words, clip_start, clip_end):
    """Transcript words se clip-relative cut points (word ends).

    Word ke end par cut padne se lafz beech mein nahi kat-ta, aur
    pause wale points bhi yahin se milte hain (pause se pehle wala
    word end). Words na hon to khaali list, planner barabar faslay
    par cuts daal deta hai.
    """
    points = []
    for w in words or []:
        try:
            end = float(w["end"]) - float(clip_start)
        except (KeyError, TypeError, ValueError):
            continue
        if 0 < end < float(clip_end) - float(clip_start):
            points.append(end)
    return points


def jump_cut_filter(duration, cuts, width, height):
    """filter_complex string: segments, alternate punch-in, concat.

    Har dusra segment halka sa zoom (107%) centre se crop hota hai,
    is liye har join par framing visibly badalti hai aur video
    plain lifted nahi lagti. Zoom centre par hai aur halka hai,
    object frame ke andar poora rehta hai. Audio is filter mein
    nahi hai: woh timeline par bilkul waisa hi rehta hai, is liye
    duration, lip-sync aur captions timing nahi bigadti.
    """
    bounds = [0.0] + [float(c) for c in cuts] + [float(duration)]
    n = len(bounds) - 1
    if n < 2:
        return ""
    zoom_w = int(width * PUNCH_ZOOM)
    zoom_h = int(height * PUNCH_ZOOM)
    zoom_w -= zoom_w % 2
    zoom_h -= zoom_h % 2
    parts = ["[0:v]split=%d%s" % (
        n, "".join("[v%d]" % i for i in range(n)))]
    for i in range(n):
        # setsar=1 har segment par: zoom wale segment ka SAR scale
        # ke baad 1:1 ho jata hai, baaki source ka SAR rehta hai,
        # aur concat SAR mismatch par fail ho jata hai (test video
        # ka SAR ajeeb tha, asal videos mein bhi ho sakta hai).
        chain = "[v%d]trim=start=%.3f:end=%.3f,setpts=PTS-STARTPTS" % (
            i, bounds[i], bounds[i + 1])
        if i % 2 == 1:
            chain += ",scale=%d:%d,crop=%d:%d" % (
                zoom_w, zoom_h, width, height)
        # setsar scale ke BAAD: scale khud SAR badal deta hai.
        chain += ",setsar=1[s%d]" % i
        parts.append(chain)
    parts.append("%sconcat=n=%d:v=1:a=0[outv]" % (
        "".join("[s%d]" % i for i in range(n)), n))
    return ";".join(parts)


def apply_jump_cuts(path, mode="off", boundaries=None, ffmpeg="ffmpeg",
                    hook_seconds=HOOK_SECONDS):
    """Apply visible jump cuts to a video file in place.

    Segments order mein judte hain, kuch remove nahi hota, poori
    duration export hoti hai. Off mode ya bohat chhote clip par
    kuch nahi hota (False return). Returns True when applied.
    """
    if jump_cut_interval(mode) is None:
        return False
    info = _probe(path)
    if info["width"] <= 0 or info["height"] <= 0 or info["duration"] <= 0:
        raise RuntimeError("Could not read the exported clip.")
    cuts = plan_jump_cuts(info["duration"], mode, boundaries,
                          hook_seconds=hook_seconds)
    if not cuts:
        return False
    fc = jump_cut_filter(info["duration"], cuts,
                         info["width"], info["height"])
    path = Path(path)
    tmp = path.with_name("%s_jump_%s%s" % (
        path.stem, uuid.uuid4().hex[:8], path.suffix))
    cmd = [ffmpeg, "-y", "-v", "error", "-i", str(path),
           "-filter_complex", fc, "-map", "[outv]"]
    if info["has_audio"]:
        cmd += ["-map", "0:a", "-c:a", "copy"]
    cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "24",
            "-preset", "veryfast", "-movflags", "+faststart", str(tmp)]
    try:
        _run(cmd)
        os.replace(str(tmp), str(path))
    finally:
        tmp.unlink(missing_ok=True)
    return True
