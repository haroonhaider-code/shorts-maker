"""Optional end card appended after the exported clip.

What this is for: Haroon ka optional end card (2026-12-12). Tick
on ho to clip ke aakhir mein 1.5-3 second ka card jud jata hai:
upar us ka apna uploaded logo (transparent PNG chalega), neeche
us ka likha hua text, background clip ke last frame ka blurred
dark version. Char generic animation presets hain (Pop, Fade
slide, Zoom, Slide) - kisi platform ka logo ya naam kahin nahi.
What this is NOT for: captions card par nahi aate, cover
thumbnail clip se hi banta hai, aur tick off ho to export bilkul
waisa hi rehta hai jaisa pehle tha.

Logo storage: storage/logo/ mein ek hi logo rehta hai, kabhi bhi
change ya remove ho sakta hai. Logo na ho aur tick on ho to
text-only card banta hai.
"""

import math
import os
import shutil
import subprocess

try:
    from core import rtl_text as _rtl
except Exception:
    import rtl_text as _rtl
import uuid
from pathlib import Path

PRESETS = ("pop", "fade_slide", "zoom", "slide")
PRESET_LABELS = {
    "pop": "Pop",
    "fade_slide": "Fade slide",
    "zoom": "Zoom",
    "slide": "Slide",
}
DURATIONS = (1.5, 2.0, 3.0)
MAX_TEXT_CHARS = 60
MAX_LOGO_BYTES = 5 * 1024 * 1024
LOGO_EXTS = {".png", ".jpg", ".jpeg"}
FPS = 30

_DEFAULT_STORAGE = Path(__file__).resolve().parents[1] / "storage" / "logo"


def logo_storage_dir():
    """Folder jahan user ka end-card logo rehta hai."""
    override = os.environ.get("SHORTS_MAKER_LOGO_STORAGE")
    folder = Path(override) if override else _DEFAULT_STORAGE
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def validate_preset(value):
    """Preset naam check karo, ghalat ho to plain error."""
    key = str(value or "pop").strip().lower().replace(" ", "_")
    key = key.replace("-", "_")
    if key not in PRESETS:
        raise ValueError(
            "End card style must be Pop, Fade slide, Zoom or Slide.")
    return key


def validate_duration(value):
    """Duration 1.5 / 2 / 3 second mein se ek ho."""
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        raise ValueError("End card time must be 1.5, 2 or 3 seconds.")
    for allowed in DURATIONS:
        if abs(seconds - allowed) < 0.01:
            return allowed
    raise ValueError("End card time must be 1.5, 2 or 3 seconds.")


def validate_text(value):
    """Card text saaf karo, had se lamba ho to plain error."""
    text = " ".join(str(value or "").split())
    if len(text) > MAX_TEXT_CHARS:
        raise ValueError(
            "End card text is too long. Keep it under %d characters."
            % MAX_TEXT_CHARS)
    return text


def validate_logo(path):
    """Return an error string when the logo cannot be used."""
    if not path:
        return "No logo file."
    path = Path(str(path))
    if not path.is_file():
        return "Logo file not found."
    if path.suffix.lower() not in LOGO_EXTS:
        return "Logo must be a PNG or JPG image."
    if path.stat().st_size > MAX_LOGO_BYTES:
        return "Logo image is too big. Keep it under 5 MB."
    try:
        from PIL import Image
        with Image.open(str(path)) as img:
            img.verify()
    except Exception:
        return "That file is not a readable image."
    return None


def current_logo():
    """Saved logo ka path, na ho to None."""
    folder = logo_storage_dir()
    for ext in (".png", ".jpg", ".jpeg"):
        candidate = folder / ("logo" + ext)
        if candidate.is_file():
            return str(candidate)
    return None


def save_logo(src_path):
    """Logo storage mein rakho, purana logo badal jata hai.

    Ek hi logo rehta hai taake "change any time" simple rahe:
    naya upload purane ko hata deta hai. Returns saved path.
    """
    error = validate_logo(src_path)
    if error is not None:
        raise ValueError(error)
    src = Path(str(src_path))
    folder = logo_storage_dir()
    dest = folder / ("logo" + src.suffix.lower())
    tmp = dest.with_name(dest.name + ".tmp-%s" % uuid.uuid4().hex[:8])
    shutil.copy(str(src), str(tmp))
    os.replace(str(tmp), str(dest))
    for ext in LOGO_EXTS:
        other = folder / ("logo" + ext)
        if other != dest and other.exists():
            other.unlink(missing_ok=True)
    return str(dest)


def remove_logo():
    """Saved logo hata do. Returns True when one was removed."""
    removed = False
    folder = logo_storage_dir()
    for ext in LOGO_EXTS:
        candidate = folder / ("logo" + ext)
        if candidate.exists():
            candidate.unlink(missing_ok=True)
            removed = True
    return removed


def _clamp01(value):
    return max(0.0, min(1.0, float(value)))


def _ease_out_cubic(t):
    return 1.0 - (1.0 - t) ** 3


def _ease_out_back(t):
    # Halka sa overshoot, phir settle: pop wala bounce.
    c1 = 1.70158
    c3 = c1 + 1.0
    return 1.0 + c3 * (t - 1.0) ** 3 + c1 * (t - 1.0) ** 2


def preset_transform(preset, t):
    """Animation state at time t (0..1 of the card).

    Returns dict: scale (logo size multiplier), alpha (0..1),
    x_frac / y_frac (offset as a fraction of frame width/height).
    Har preset visibly alag hai: Pop bounce ke saath bada hota
    hai, Fade slide naram fade + upar slide, Zoom dheere dheere
    qareeb aata hai, Slide side se andar aata hai.
    """
    preset = validate_preset(preset)
    t = _clamp01(t)
    if preset == "pop":
        scale = 0.2 + 0.8 * _ease_out_back(_clamp01(t / 0.45))
        return {"scale": max(0.05, scale), "alpha": 1.0,
                "x_frac": 0.0, "y_frac": 0.0}
    if preset == "fade_slide":
        eased = _ease_out_cubic(_clamp01(t / 0.6))
        return {"scale": 1.0, "alpha": _clamp01(t / 0.5),
                "x_frac": 0.0, "y_frac": 0.07 * (1.0 - eased)}
    if preset == "zoom":
        return {"scale": 0.85 + 0.30 * t,
                "alpha": _clamp01(t / 0.3),
                "x_frac": 0.0, "y_frac": 0.0}
    # slide
    eased = _ease_out_cubic(_clamp01(t / 0.5))
    return {"scale": 1.0, "alpha": 1.0,
            "x_frac": -0.65 * (1.0 - eased), "y_frac": 0.0}


def _probe(path):
    result = subprocess.run(
        ["ffprobe", "-v", "quiet", "-print_format", "json",
         "-show_format", "-show_streams", str(path)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    import json
    data = json.loads(result.stdout)
    streams = data.get("streams") or []
    video = next((s for s in streams if s.get("codec_type") == "video"), {})
    return {
        "width": int(video.get("width") or 0),
        "height": int(video.get("height") or 0),
        "duration": float((data.get("format") or {}).get("duration") or 0),
        "has_audio": any(s.get("codec_type") == "audio" for s in streams),
    }


def _background(video_path, width, height, duration):
    """Last frame blurred + dark, ya saaf dark gradient fallback."""
    from PIL import Image, ImageEnhance, ImageFilter
    frame = None
    tmp = Path(str(video_path)).with_name(
        "endcard_bg_%s.png" % uuid.uuid4().hex[:8])
    try:
        seek = max(0.0, duration - 0.15)
        result = subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-ss", str(seek),
             "-i", str(video_path), "-frames:v", "1", str(tmp)],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
        if result.returncode == 0 and tmp.is_file():
            frame = Image.open(str(tmp)).convert("RGB")
    except Exception:
        frame = None
    finally:
        tmp.unlink(missing_ok=True)
    if frame is None:
        # Saaf vertical gradient, koi platform rang nahi.
        frame = Image.new("RGB", (width, height), (18, 22, 38))
        top = (30, 38, 64)
        bottom = (10, 12, 24)
        for y in range(height):
            ratio = y / max(1, height - 1)
            colour = tuple(int(top[i] + (bottom[i] - top[i]) * ratio)
                           for i in range(3))
            for x in range(0, width, 64):
                frame.paste(colour, (x, y, min(width, x + 64), y + 1))
        return frame
    # Cover-fill crop, phir blur + dark taake logo/text saaf parha jaye.
    scale = max(width / frame.width, height / frame.height)
    resized = frame.resize(
        (max(width, int(frame.width * scale)),
         max(height, int(frame.height * scale))), Image.LANCZOS)
    left = (resized.width - width) // 2
    top = (resized.height - height) // 2
    frame = resized.crop((left, top, left + width, top + height))
    frame = frame.filter(ImageFilter.GaussianBlur(radius=28))
    frame = ImageEnhance.Brightness(frame).enhance(0.55)
    return frame


def _font(size, urdu=False):
    """Card text ka font: Urdu ho to bundled Nastaliq, warna Arial."""
    from PIL import ImageFont
    candidates = []
    if urdu:
        bundled = (Path(__file__).resolve().parents[1] / "assets"
                   / "fonts" / ("NotoNastaliqUrdu.ttf"
                                if _rtl.has_raqm()
                                else "NotoNaskhArabic.ttf"))
        candidates.append(str(bundled))
    candidates += [
        r"C:\Windows\Fonts\arialbd.ttf",
        r"C:\Windows\Fonts\arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/noto/NotoNastaliqUrdu-Bold.ttf",
    ]
    for candidate in candidates:
        try:
            return ImageFont.truetype(candidate, size)
        except Exception:
            continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _render_card(video_path, out_path, width, height, clip_duration,
                 text, preset, card_seconds, logo_path, has_audio):
    """Card segment MP4 banao (Pillow frames pipe to FFmpeg)."""
    from PIL import Image, ImageDraw
    background = _background(video_path, width, height, clip_duration)
    logo = None
    if logo_path:
        error = validate_logo(logo_path)
        if error is not None:
            raise ValueError(error)
        logo = Image.open(str(logo_path)).convert("RGBA")
        max_w = int(width * 0.52)
        max_h = int(height * 0.34)
        ratio = min(max_w / logo.width, max_h / logo.height, 1.0)
        if ratio < 1.0:
            logo = logo.resize(
                (max(1, int(logo.width * ratio)),
                 max(1, int(logo.height * ratio))), Image.LANCZOS)
    urdu = any("\u0600" <= ch <= "\u06ff" for ch in text)
    font_size = max(28, int(width * 0.062))
    font = _font(font_size, urdu=urdu)
    frames = max(1, int(round(card_seconds * FPS)))
    cmd = ["ffmpeg", "-y", "-v", "error",
           "-f", "rawvideo", "-pix_fmt", "rgb24",
           "-s", "%dx%d" % (width, height), "-r", str(FPS),
           "-i", "-"]
    if has_audio:
        cmd += ["-f", "lavfi", "-i",
                "anullsrc=channel_layout=stereo:sample_rate=44100"]
    cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "24",
            "-preset", "veryfast"]
    if has_audio:
        cmd += ["-c:a", "aac"]
    cmd += ["-t", str(card_seconds), str(out_path)]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE,
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
    try:
        for index in range(frames):
            t = index / max(1, frames - 1)
            state = preset_transform(preset, t)
            frame = background.copy()
            alpha = state["alpha"]
            x_off = int(state["x_frac"] * width)
            y_off = int(state["y_frac"] * height)
            centre_x = width // 2 + x_off
            logo_centre_y = int(height * 0.40) + y_off
            if logo is not None:
                scale = state["scale"]
                size = (max(1, int(logo.width * scale)),
                        max(1, int(logo.height * scale)))
                layer = logo.resize(size, Image.LANCZOS)
                if alpha < 1.0:
                    faded = layer.getchannel("A").point(
                        lambda a: int(a * alpha))
                    layer.putalpha(faded)
                frame.paste(
                    layer,
                    (centre_x - size[0] // 2,
                     logo_centre_y - size[1] // 2),
                    layer)
                text_y = logo_centre_y + int(height * 0.22)
            else:
                text_y = int(height * 0.46) + y_off
            if text:
                overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
                draw = ImageDraw.Draw(overlay)
                fill = (255, 255, 255, int(255 * alpha))
                _rtl.draw_text(draw, (centre_x, text_y), text, font,
                               fill, anchor="mm",
                               stroke_width=max(1, font_size // 18),
                               stroke_fill=(0, 0, 0,
                                            int(200 * alpha)))
                frame = Image.alpha_composite(
                    frame.convert("RGBA"), overlay).convert("RGB")
            proc.stdin.write(frame.tobytes())
        proc.stdin.close()
        proc.wait(timeout=300)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass
        from core.export_errors import plain_export_error
        raise RuntimeError(plain_export_error("", "end card"))
    if proc.returncode != 0 or not Path(str(out_path)).is_file():
        from core.export_errors import plain_export_error
        raise RuntimeError(plain_export_error("", "end card"))


def append_end_card(path, text="", preset="pop", duration=2.0,
                    logo_path=None):
    """Clip ke aakhir mein end card jodo, file in place badal jati hai.

    Export duration = clip + card. Voice clip ke saath khatam ho
    jati hai, card par khamoshi hoti hai (music mix is ke BAAD
    chalta hai, is liye music card par fade out hoti hai).
    Captions card par nahi aate kyunke woh clip par pehle hi burn
    ho chuke hote hain. Returns True.
    """
    preset = validate_preset(preset)
    card_seconds = validate_duration(duration)
    text = validate_text(text)
    if not text and not logo_path:
        raise ValueError(
            "End card needs a logo or some text. Add one, or "
            "untick End card.")
    info = _probe(path)
    if info["width"] <= 0 or info["height"] <= 0 or info["duration"] <= 0:
        raise RuntimeError("Could not read the exported clip.")
    path = Path(str(path))
    card_path = path.with_name(
        "%s_card_%s.mp4" % (path.stem, uuid.uuid4().hex[:8]))
    joined_path = path.with_name(
        "%s_endcard_%s%s" % (path.stem, uuid.uuid4().hex[:8],
                             path.suffix))
    try:
        _render_card(str(path), str(card_path), info["width"],
                     info["height"], info["duration"], text, preset,
                     card_seconds, logo_path, info["has_audio"])
        if info["has_audio"]:
            fc = ("[0:v]fps=30,format=yuv420p,setsar=1[v0];[1:v]fps=30,format=yuv420p,setsar=1[v1];"
                  "[0:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo[a0];"
                  "[1:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo[a1];"
                  "[v0][a0][v1][a1]concat=n=2:v=1:a=1[outv][outa]")
            maps = ["-map", "[outv]", "-map", "[outa]",
                    "-c:a", "aac"]
        else:
            fc = ("[0:v]fps=30,format=yuv420p,setsar=1[v0];"
                  "[1:v]fps=30,format=yuv420p,setsar=1[v1];"
                  "[v0][v1]concat=n=2:v=1:a=0[outv]")
            maps = ["-map", "[outv]"]
        cmd = ["ffmpeg", "-y", "-v", "error", "-i", str(path),
               "-i", str(card_path), "-filter_complex", fc] + maps + [
               "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "24",
               "-preset", "veryfast", "-movflags", "+faststart",
               str(joined_path)]
        result = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                                timeout=600)
        if result.returncode != 0 or not joined_path.is_file():
            from core.export_errors import plain_export_error
            raise RuntimeError(plain_export_error(
                getattr(result, "stderr", ""), "end card"))
        os.replace(str(joined_path), str(path))
    finally:
        card_path.unlink(missing_ok=True)
        joined_path.unlink(missing_ok=True)
    return True
