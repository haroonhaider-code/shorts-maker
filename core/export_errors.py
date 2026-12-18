"""Plain exact export failure reasons (Haroon 2026-12-18).

FFmpeg stderr contains local paths, so it is classified here and
never shown raw. Every message: step + cause + next step.
"""
import re


def _clean(text):
    text = re.sub(r"[A-Za-z]:\\[^\s'\"]+", "<file>", str(text or ""))
    text = re.sub(r"/(?:home|Users|tmp|var)/[^\s'\"]+", "<file>", text)
    return " ".join(text.split())


def plain_export_error(detail, stage="exporting the clip"):
    low = str(detail or "").lower()
    stage = stage or "exporting the clip"
    if any(k in low for k in ("no space left", "not enough space",
                              "disk full", "errno 28", "enospc")):
        return ("Export stopped at %s: disk is full. Free space "
                "(Disk safai list Main page par hai), phir export "
                "dobara karo." % stage)
    if any(k in low for k in ("ffmpeg is not installed",
                              "no such file or directory: 'ffmpeg'",
                              "winerror 2", "cannot find the file")):
        return ("Export stopped at %s: FFmpeg nahi mila. Shorts "
                "Maker band karke dobara install karo (FFmpeg khud "
                "install hota hai), phir try karo." % stage)
    if "unknown encoder" in low or "encoder not found" in low or \
            "unknown codec" in low:
        return ("Export stopped at %s: FFmpeg ka video encoder "
                "(libx264) missing hai. Shorts Maker dobara install "
                "karo taake sahi FFmpeg aaye." % stage)
    if any(k in low for k in ("moov atom not found", "invalid data",
                              "corrupt", "truncated", "end of file",
                              "could not find codec parameters")):
        return ("Export stopped at %s: video file adhoori ya kharab "
                "lagti hai. Video dobara download/copy karke phir "
                "try karo." % stage)
    if any(k in low for k in ("permission denied", "access is denied",
                              "being used by another process",
                              "errno 13", "errno 32")):
        return ("Export stopped at %s: Windows ne file likhne nahi "
                "di. Video player/editor band karo, phir export "
                "dobara karo." % stage)
    if "timed out" in low or "timeout" in low:
        return ("Export stopped at %s: bohat dair lag gayi aur step "
                "ruk gaya. Choti clip ya kam size (720p) par try "
                "karo." % stage)
    if any(k in low for k in ("out of memory", "cannot allocate",
                              "memoryerror")):
        return ("Export stopped at %s: RAM kam par gayi. Doosri "
                "apps band karo, choti clip try karo." % stage)
    if any(k in low for k in ("ass", "subtitle", "fontconfig",
                              "libass")) and "caption" in stage.lower():
        return ("Export stopped at %s: caption burn nahi hua. "
                "Captions OFF karke export karo (SRT alag mil "
                "jayegi), ya caption style badal kar try karo."
                % stage)
    if "no such filter" in low or "filter not found" in low:
        return ("Export stopped at %s: FFmpeg purana hai, ek filter "
                "missing hai. Shorts Maker dobara install karo."
                % stage)
    if "stream map" in low or "matches no streams" in low:
        return ("Export stopped at %s: video mein awaz wali stream "
                "nahi mili. Music/captions OFF karke try karo."
                % stage)
    tail = _clean(detail)
    # Last meaningful line only, capped, paths stripped.
    lines = [l for l in str(detail or "").splitlines() if l.strip()]
    if lines:
        tail = _clean(lines[-1])[:160]
    if tail and "try again with a different video" not in tail.lower() \
            and "export failed" not in tail.lower() \
            and "export stopped" not in tail.lower():
        return ("Export stopped at %s: %s. Is exact message ka "
                "screenshot bhej do agar dobara aaye." % (stage, tail))
    return ("Export stopped at %s. Captions/music/blur/end card "
            "OFF karke ek baar try karo; jis step par rukay, us "
            "exact message ka screenshot bhej do." % stage)
