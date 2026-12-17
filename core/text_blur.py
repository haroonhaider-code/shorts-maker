"""Blur text already burned into a video (Haroon 2026-12-16).

Auto Editor: "video mn jo bi text show hu rha hu wo blur kr
dyna hai" — purane captions / title / watermark blur karo taake
naye captions saaf lag saken.

Free/local only, koi naya package nahi: OpenCV/EAST model bundle
mein nahi hai aur download bhi heavy hai, is liye detection
Pillow + numpy se hoti hai (dono pehle se bundled hain) aur blur
ffmpeg se. Text wali horizontal patti (band) pehchani jati hai:
caption/title ke haroof tez kinare (edges) banate hain jo ek hi
row-band mein ghane hote hain, jabke aam manzar ke edges phailay
hote hain. Sirf wahi patti pixelate+blur hoti hai, poori video
kharab nahi hoti.

Modes:
  off        kuch nahi
  auto       frames dekh kar text wali patti khud dhoondo
             (na mile to neeche caption wali patti, sab se aam)
  bottom     neeche caption wali patti
  top        upar title wali patti
  top_bottom dono pattiyan
"""

import os
import subprocess
import tempfile
import uuid
from pathlib import Path

MODES = ("off", "auto", "bottom", "top", "top_bottom", "corners")

# Band positions as fractions of frame height. Bottom captions
# aam tor par 75-92% par hote hain; band thoda bara rakha hai
# taake do-line caption bhi aa jaye, magar chehra (aam tor par
# upar/middle) mehfooz rahe.
BOTTOM_BAND = (0.74, 0.95)
TOP_BAND = (0.03, 0.20)

# Auto detection ki hadd: kul blur frame ki height ke 50% se
# zyada kabhi nahi, warna video hi kharab ho jayegi.
MAX_BLUR_FRACTION = 0.50


def normalise_mode(mode):
    key = str(mode or "off").strip().lower().replace("-", "_")
    key = key.replace(" ", "_")
    if key in ("", "none", "no"):
        return "off"
    if key not in MODES:
        raise ValueError(
            "Blur text must be Off, Auto detect, Bottom text, "
            "Top text, Top and bottom or Corners (logo).")
    return key


def fixed_bands(mode):
    """Mode ke tay-shuda bands (auto/off ke liye khaali)."""
    mode = normalise_mode(mode)
    if mode == "bottom":
        return [BOTTOM_BAND]
    if mode == "top":
        return [TOP_BAND]
    if mode == "top_bottom":
        return [TOP_BAND, BOTTOM_BAND]
    return []


# Brand logo / watermark aam tor par konon mein hota hai
# (TikTok watermark neeche/upar kona, channel logo upar kona).
# Rects: (x0, y0, x1, y1) fractions.
CORNER_RECTS = [
    (0.00, 0.00, 0.34, 0.14),   # top-left
    (0.66, 0.00, 1.00, 0.14),   # top-right
    (0.00, 0.86, 0.34, 1.00),   # bottom-left
    (0.66, 0.86, 1.00, 1.00),   # bottom-right
]


def corner_rects():
    return list(CORNER_RECTS)


def detect_corner_rects(frames):
    """Konon mein logo/watermark jaisi tez kinaron wali jagah.

    Har konay ki edge density baaki frame se wazeh zyada ho to
    wahi kona blur list mein aata hai. Khaali kona blur nahi
    hota, taake manzar kharab na ho.
    """
    import numpy as np

    densities = []
    for frame in frames or []:
        if frame is None or getattr(frame, "ndim", 0) != 2:
            continue
        g = frame.astype("float32")
        edge = np.zeros_like(g)
        edge[:, :-1] += np.abs(np.diff(g, axis=1))
        edge[:-1, :] += np.abs(np.diff(g, axis=0))
        densities.append((edge > 42).astype("float32"))
    if not densities:
        return []
    h = min(d.shape[0] for d in densities)
    w = min(d.shape[1] for d in densities)
    avg = np.mean([d[:h, :w] for d in densities], axis=0)
    overall = float(avg.mean())
    out = []
    for x0, y0, x1, y1 in CORNER_RECTS:
        region = avg[int(y0 * h):max(int(y1 * h), 1),
                     int(x0 * w):max(int(x1 * w), 1)]
        density = float(region.mean()) if region.size else 0.0
        if density > 0.045 and density > overall * 1.7:
            out.append((x0, y0, x1, y1))
    return out


def _row_edge_density(gray):
    """Har row mein tez kinaron ka tanasub (0..1).

    gray: 2D numpy array. Text ke haroof chhote, tez contrast
    wale hote hain — un ki rows mein edge pixels ghane milte
    hain. Halki gradient wali background mein nahi.
    """
    import numpy as np

    g = gray.astype("float32")
    dx = np.abs(np.diff(g, axis=1))
    dy = np.abs(np.diff(g, axis=0))
    edge = np.zeros_like(g)
    edge[:, :-1] += dx
    edge[:-1, :] += dy
    strong = (edge > 42).astype("float32")
    return strong.mean(axis=1)


def detect_bands_from_frames(frames):
    """Frames (gray numpy arrays) se text bands [(y0,y1), ...].

    Fractions of height. Koi patti na mile to khaali list —
    caller faisla karta hai fallback ka.
    """
    import numpy as np

    densities = []
    for frame in frames or []:
        if frame is None or getattr(frame, "ndim", 0) != 2:
            continue
        if frame.shape[0] < 40 or frame.shape[1] < 40:
            continue
        densities.append(_row_edge_density(frame))
    if not densities:
        return []
    # Sab frames ka average: caption patti har frame mein wahi
    # jagah rehti hai, hiltay manzar ke edges average mein ghul
    # jate hain.
    height = min(len(d) for d in densities)
    avg = np.mean([d[:height] for d in densities], axis=0)
    # Rows ko smooth karo (text line ki height ke aas paas).
    win = max(3, height // 60)
    kernel = np.ones(win, dtype="float32") / win
    smooth = np.convolve(avg, kernel, mode="same")

    # Threshold: text rows aam rows se wazeh zyada ghani hoti
    # hain. Absolute hadd bhi hai taake khaali manzar par koi
    # patti na bane.
    threshold = max(0.055, float(np.percentile(smooth, 82)) * 1.6)
    hot = smooth > threshold
    if not hot.any():
        return []

    bands = []
    start = None
    for i, is_hot in enumerate(hot):
        if is_hot and start is None:
            start = i
        if not is_hot and start is not None:
            bands.append((start / height, i / height))
            start = None
    if start is not None:
        bands.append((start / height, 1.0))

    # Qareeb wali pattiyan jodo, bohat patli hatao, kinare
    # phailao taake haroof ke upar/neeche wale hisse bhi blur hon.
    merged = []
    for y0, y1 in bands:
        if merged and y0 - merged[-1][1] < 0.03:
            merged[-1] = (merged[-1][0], y1)
        else:
            merged.append((y0, y1))
    out = []
    for y0, y1 in merged:
        if y1 - y0 < 0.022:
            continue
        out.append((max(0.0, y0 - 0.018), min(1.0, y1 + 0.018)))
    # Sab se ghani pattiyan pehle, kul hadd ke andar.
    def _score(band):
        a, b = int(band[0] * height), max(int(band[1] * height), 1)
        return float(smooth[a:b].mean()) if b > a else 0.0

    out.sort(key=_score, reverse=True)
    kept, total = [], 0.0
    for band in out:
        size = band[1] - band[0]
        if total + size > MAX_BLUR_FRACTION:
            continue
        kept.append(band)
        total += size
    return sorted(kept)


def _sample_frames(path, ffmpeg="ffmpeg", max_frames=10):
    """Video se chhote gray frames nikalo detection ke liye."""
    import numpy as np
    from PIL import Image

    frames = []
    with tempfile.TemporaryDirectory() as tmp:
        pattern = os.path.join(tmp, "f%03d.png")
        cmd = [ffmpeg, "-y", "-v", "error", "-i", str(path),
               "-vf", "fps=1,scale=360:-2",
               "-frames:v", str(max_frames), pattern]
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=300)
        if proc.returncode != 0:
            return frames
        for name in sorted(os.listdir(tmp)):
            try:
                with Image.open(os.path.join(tmp, name)) as img:
                    frames.append(
                        np.asarray(img.convert("L")).copy())
            except Exception:
                continue
    return frames


def blur_filter_rects(rects, width, height):
    """filter_complex: har rect pixelate+blur karke wapas lagao.

    Rects (x0,y0,x1,y1) fractions. Pixelate text/logo ko parhne
    ke qabil nahi rehne deta, boxblur kinare naram karta hai.
    """
    boxes = []
    for x0f, y0f, x1f, y1f in rects or []:
        x0 = int(width * float(x0f)); x1 = int(width * float(x1f))
        y0 = int(height * float(y0f)); y1 = int(height * float(y1f))
        x0 -= x0 % 2; y0 -= y0 % 2
        x1 -= x1 % 2; y1 -= y1 % 2
        x0 = max(0, min(x0, width - 4)); y0 = max(0, min(y0, height - 4))
        x1 = max(x0 + 4, min(x1, width)); y1 = max(y0 + 4, min(y1, height))
        boxes.append((x0, y0, x1 - x0, y1 - y0))
    if not boxes:
        return ""
    n = len(boxes)
    parts = ["[0:v]split=%d[base]%s" % (
        n + 1, "".join("[s%d]" % i for i in range(n)))]
    for i, (x, y, w, h) in enumerate(boxes):
        small_w = max(12, w // 14)
        small_h = max(6, h // 8)
        parts.append(
            "[s%d]crop=%d:%d:%d:%d,scale=%d:%d,scale=%d:%d:flags=neighbor,"
            "boxblur=8:2[blur%d]"
            % (i, w, h, x, y, small_w, small_h, w, h, i))
    current = "base"
    for i, (x, y, w, h) in enumerate(boxes):
        label = "outv" if i == n - 1 else "mix%d" % i
        parts.append("[%s][blur%d]overlay=%d:%d[%s]"
                     % (current, i, x, y, label))
        current = label
    return ";".join(parts)


def blur_filter(bands, width, height):
    """Horizontal bands (y0,y1 fractions) ke liye wrapper."""
    return blur_filter_rects(
        [(0.0, y0, 1.0, y1) for y0, y1 in bands or []], width, height)


def _probe_size(path):
    import json

    proc = subprocess.run(
        ["ffprobe", "-v", "quiet", "-print_format", "json",
         "-show_streams", str(path)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    data = json.loads(proc.stdout or "{}")
    video = next((s for s in data.get("streams") or []
                  if s.get("codec_type") == "video"), {})
    return int(video.get("width") or 0), int(video.get("height") or 0)


def apply_text_blur(path, mode="auto", ffmpeg="ffmpeg"):
    """Video ke andar mojood text blur karo, in place.

    Returns dict {mode, bands, detected}: bands fractions mein.
    Off mode par kuch nahi hota. Auto mein patti na mile to
    neeche caption wali patti blur hoti hai (detected=False)
    taake tick lagane par hamesha kuch na kuch ho.
    """
    mode = normalise_mode(mode)
    if mode == "off":
        return {"mode": mode, "bands": [], "detected": False}
    src = Path(str(path))
    width, height = _probe_size(src)
    if width <= 0 or height <= 0:
        raise RuntimeError("Could not read the exported clip.")
    detected = True
    rects = []
    if mode == "auto":
        frames = _sample_frames(src, ffmpeg)
        bands = detect_bands_from_frames(frames)
        if not bands:
            bands = [BOTTOM_BAND]
            detected = False
        rects = [(0.0, y0, 1.0, y1) for y0, y1 in bands]
        # Brand logo/watermark konon mein: jo kona text jaisa
        # lage wo bhi blur, jab tak band usay pehle hi na dhak le.
        for rect in detect_corner_rects(frames):
            covered = any(rect[1] >= y0 - 0.02 and rect[3] <= y1 + 0.02
                          for y0, y1 in bands)
            if not covered:
                rects.append(rect)
    elif mode == "corners":
        bands = []
        rects = corner_rects()
    else:
        bands = fixed_bands(mode)
        rects = [(0.0, y0, 1.0, y1) for y0, y1 in bands]
    graph = blur_filter_rects(rects, width, height)
    if not graph:
        return {"mode": mode, "bands": [], "detected": False}
    tmp = src.with_name("%s_textblur_%s%s" % (
        src.stem, uuid.uuid4().hex[:8], src.suffix))
    cmd = [ffmpeg, "-y", "-v", "error", "-i", str(src),
           "-filter_complex", graph, "-map", "[outv]",
           "-map", "0:a?", "-c:v", "libx264", "-pix_fmt", "yuv420p",
           "-crf", "24", "-preset", "veryfast", "-c:a", "copy",
           "-movflags", "+faststart", str(tmp)]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=900)
        if proc.returncode != 0 or not tmp.is_file():
            raise RuntimeError(
                "Text blur failed. Try Bottom text mode.")
        os.replace(str(tmp), str(src))
    finally:
        tmp.unlink(missing_ok=True)
    return {"mode": mode,
            "bands": [(round(a, 3), round(b, 3)) for a, b in bands],
            "rects": [tuple(round(v, 3) for v in r) for r in rects],
            "detected": detected}
