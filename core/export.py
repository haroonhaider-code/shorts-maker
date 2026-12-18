"""Cut clips and export CapCut-ready MP4 + separate SRT.

What this is for: take a source video and a clip time range, cut it,
convert it to 1080x1920, optionally add a photo or a meme, optionally
burn captions, and encode the final MP4. Also write the separate SRT
file for CapCut.
What this is NOT for: finding hooks or transcribing. Those live in
hooks.py and transcribe.py (other teams).

Encoding (locked): H.264 video, AAC audio, yuv420p, CRF 24 default.
NOT CRF 20: the prototype used CRF 20 and made a 43 MB file for
26 seconds from a low-resolution source, which is excessive.
"""

import json
import subprocess
import tempfile
from pathlib import Path

DEFAULT_CRF = 24
TARGET_W = 1080
TARGET_H = 1920

PRESETS = {
    "youtube_shorts": {
        "label": "YouTube Shorts",
        "max_duration_sec": 180,
        "max_size_mb": 256,
        "crf": 24,
    },
    "instagram_reels": {
        "label": "Instagram Reels",
        "max_duration_sec": 90,
        "max_size_mb": 250,
        "crf": 24,
    },
    "tiktok": {
        "label": "TikTok",
        "max_duration_sec": 600,
        "max_size_mb": 500,
        "crf": 24,
    },
}

# Clip speeds export_clip() accepts. atempo keeps the pitch natural
# (no chipmunk effect). 2.0x chains two atempo filters at sqrt(2)
# each instead of one atempo=2.0 at the edge of its range.
VALID_SPEEDS = (0.5, 1.0, 1.5, 2.0)


def _atempo_chain(speed):
    """atempo filter chain for a speed: one filter, except 2.0x which
    chains two sqrt(2) filters (product 2.0)."""
    if speed == 2.0:
        return "atempo=1.41421356,atempo=1.41421356"
    return "atempo=%s" % (speed,)


def _run(cmd):
    """Run FFmpeg, raise a readable error on failure.

    The message is deliberately generic: FFmpeg stderr contains
    local file paths and raw tool output, which must never reach
    the user-facing status text.
    """
    result = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600)
    if result.returncode != 0:
        from core.export_errors import plain_export_error
        raise RuntimeError(plain_export_error(getattr(result,"stderr","") if "result" in dir() else "", "FFmpeg encoding"))
    return result


def get_duration(path):
    """Return video duration in seconds (float)."""
    result = _run([
        "ffprobe", "-v", "quiet", "-show_entries", "format=duration",
        "-of", "json", str(path),
    ])
    try:
        return float(json.loads(result.stdout)["format"]["duration"])
    except (KeyError, TypeError, ValueError):
        raise RuntimeError("Could not read the duration of this file.")


def get_dimensions(path):
    """Return (width, height) of the first video stream."""
    result = _run([
        "ffprobe", "-v", "quiet", "-print_format", "json",
        "-show_streams", "-select_streams", "v:0", str(path),
    ])
    streams = json.loads(result.stdout).get("streams") or []
    if not streams:
        raise RuntimeError("No video stream found in this file.")
    s = streams[0]
    return int(s["width"]), int(s["height"])


def cut_clip(input_path, output_path, start, end, crf=DEFAULT_CRF):
    """Cut start to end seconds, re-encode H.264 + AAC.

    Re-encoding (not stream copy) is used so the cut is frame
    accurate and the output always matches the export spec.
    Returns the output path.
    """
    start, end = float(start), float(end)
    if end <= start:
        raise ValueError("Clip end must be after start.")
    _run([
        "ffmpeg", "-y", "-ss", str(start), "-to", str(end),
        "-i", str(input_path),
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", str(int(crf)),
        "-preset", "veryfast",
        "-c:a", "aac", "-movflags", "+faststart",
        str(output_path),
    ])
    return str(output_path)


def export_clip(input_path, output_path, start, end, preset="youtube_shorts",
                reframe_mode="blur", ass_path=None, photo_path=None,
                photo_side="right", meme_path=None, meme_at=None,
                meme_ticked=False, srt_path=None, words=None,
                speed=1.0, fade_seconds=0.0):
    """Full export pipeline for one clip. Returns a result dict.

    Steps, in order: cut -> reframe to 9:16 -> photo (optional, skipped
    if no photo) -> meme (optional, only if ticked) -> burn captions
    (optional, only if ass_path given) -> final encode.
    Each step writes a temp file, so a failure points at one step.
    If srt_path and words are given, the separate SRT for CapCut is
    also written.
    speed: clip speed, one of 0.5 / 1.0 / 1.5 / 2.0. The output
    duration is (end - start) / speed. Default 1.0 keeps today's
    behaviour. Applied in the final pass only, so the cut / reframe /
    photo / meme / caption steps all work in the original time base
    and stay in sync (captions are burned before this pass, so they
    speed up with the video). Audio pitch stays natural (atempo).
    fade_seconds: fade in at the clip start and fade out at the clip
    end, video + audio, in seconds. 0.0 (default) means no fade.
    A fade longer than half the clip is clamped to half the clip.
    Note: the separate SRT is written from words as given; with
    speed != 1.0 its times no longer match the sped-up video.
    """
    from core.captions import write_srt  # local import, avoids cycles
    from core.meme import insert_meme
    from core.photo import place_photo
    from core.reframe import reframe_video

    speed = float(speed)
    if speed not in VALID_SPEEDS:
        raise ValueError(
            "speed must be one of 0.5, 1.0, 1.5, 2.0, got %r." % (speed,))
    fade_seconds = float(fade_seconds)
    if fade_seconds < 0:
        raise ValueError(
            "fade_seconds must be >= 0, got %r." % (fade_seconds,))

    preset_info = PRESETS.get(preset, PRESETS["youtube_shorts"])
    crf = int(preset_info["crf"])
    duration = float(end) - float(start)
    out_duration = duration / speed
    if out_duration > float(preset_info["max_duration_sec"]):
        raise ValueError(
            f"Clip is {out_duration:.1f}s, over the "
            f"{preset_info['label']} limit of {preset_info['max_duration_sec']}s."
        )

    srt_written = None
    if srt_path and words:
        srt_written = write_srt(words, srt_path)

    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        cut = tmp / "cut.mp4"
        cut_clip(input_path, cut, start, end, crf=crf)

        framed = tmp / "framed.mp4"
        reframe_video(cut, framed, mode=reframe_mode)

        current, photo_applied = place_photo(
            framed, photo_path, tmp / "photo.mp4", side=photo_side
        )
        if photo_applied:
            current = tmp / "photo.mp4"

        current, meme_applied = insert_meme(
            current, meme_path, tmp / "meme.mp4",
            insert_at=meme_at if meme_at is not None else 3.0,
            ticked=meme_ticked,
        )
        if meme_applied:
            current = tmp / "meme.mp4"

        if ass_path:
            from core.captions import burn_captions
            burn_captions(current, ass_path, tmp / "captioned.mp4")
            current = tmp / "captioned.mp4"

        # Final pass: re-attach the original audio from the cut clip.
        # Integration fix (Team 5, 2026-12-09): reframe_video() uses -an,
        # so every intermediate file after the cut is video-only. The old
        # final pass re-encoded that file with -c:a aac but there was no
        # audio stream to encode, so exports came out silent. Map the
        # audio back in from the cut clip (same start/end, so it stays
        # in sync). No -shortest: if a meme insert made the video
        # longer, the audio simply ends earlier instead of truncating
        # the video.
        #
        # Speed + fade are applied here only. setpts/atempo change the
        # time base, so the fade-out start is computed from the sped
        # durations: the video may be longer than the audio when a
        # meme insert extended it, so each stream gets its own.
        # With speed=1.0 and fade_seconds=0.0 both lists stay empty
        # and the FFmpeg command is exactly the old one.
        video_filters = []
        audio_filters = []
        if speed != 1.0:
            video_filters.append("setpts=PTS/%s" % (speed,))
            audio_filters.append(_atempo_chain(speed))
        if fade_seconds > 0:
            try:
                video_src_duration = get_duration(current)
            except Exception:
                video_src_duration = duration
            video_out = video_src_duration / speed
            audio_out = duration / speed
            v_fade = min(fade_seconds, video_out / 2.0)
            a_fade = min(fade_seconds, audio_out / 2.0)
            if v_fade > 0:
                video_filters.append("fade=t=in:st=0:d=%s" % (v_fade,))
                video_filters.append(
                    "fade=t=out:st=%s:d=%s" % (video_out - v_fade, v_fade))
            if a_fade > 0:
                audio_filters.append("afade=t=in:st=0:d=%s" % (a_fade,))
                audio_filters.append(
                    "afade=t=out:st=%s:d=%s" % (audio_out - a_fade, a_fade))
        cut_has_audio = False
        try:
            probe_result = _run([
                "ffprobe", "-v", "quiet", "-show_entries", "stream=codec_type",
                "-of", "json", str(cut),
            ])
            import json as _json
            streams = _json.loads(probe_result.stdout).get("streams", [])
            cut_has_audio = any(s.get("codec_type") == "audio" for s in streams)
        except Exception:
            cut_has_audio = False
        if cut_has_audio:
            cmd = [
                "ffmpeg", "-y",
                "-i", str(current),
                "-i", str(cut),
                "-map", "0:v", "-map", "1:a",
            ]
            if video_filters:
                cmd += ["-vf", ",".join(video_filters)]
            if audio_filters:
                cmd += ["-af", ",".join(audio_filters)]
            cmd += [
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", str(crf),
                "-preset", "veryfast",
                "-c:a", "aac", "-movflags", "+faststart",
                str(output_path),
            ]
            _run(cmd)
        else:
            cmd = ["ffmpeg", "-y", "-i", str(current)]
            if video_filters:
                cmd += ["-vf", ",".join(video_filters)]
            cmd += [
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", str(crf),
                "-preset", "veryfast",
                "-c:a", "aac", "-movflags", "+faststart",
                str(output_path),
            ]
            _run(cmd)

    w, h = get_dimensions(output_path)
    size_mb = Path(output_path).stat().st_size / (1024 * 1024)
    return {
        "output": str(output_path),
        "width": w,
        "height": h,
        "duration_sec": round(out_duration, 2),
        "size_mb": round(size_mb, 2),
        "preset": preset_info["label"],
        "crf": crf,
        "speed": speed,
        "fade_seconds": fade_seconds,
        "photo_applied": bool(photo_path) and photo_applied,
        "meme_applied": bool(meme_applied),
        "captions_burned": bool(ass_path),
        "srt": srt_written,
    }
