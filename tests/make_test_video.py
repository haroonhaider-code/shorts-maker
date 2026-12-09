"""Generate the Team 5 test video: 60 seconds, 478x850, with speech audio.

Audio plan (English, hook keywords included, different loudness per part):
  0-8s   quiet intro   "Hello and welcome to this video about my daily routine."
  10-20s LOUD hook     "Never make this mistake! This is the secret nobody tells you!"
  30-40s medium        "Here is the third tip, and it is very important for beginners."
  48-56s medium-loud   "Do you want to know the secret to success? Watch till the end."

Speech is generated with gTTS (free, test-fixture only, not part of the
product). If gTTS is unavailable, the script falls back to sine tones at
different volumes so audio-energy hook scoring is still testable.

Output: storage/test_video.mp4 (default, relative to the code/ folder).
Run:  python tests/make_test_video.py
"""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
CODE = os.path.dirname(HERE)
OUT = os.path.join(CODE, "storage", "test_video.mp4")
TMP = os.path.join(CODE, "storage", "cache", "test_audio")

SEGMENTS = [
    # (start_sec, volume, text)
    (0, 0.5, "Hello and welcome to this video about my daily routine."),
    (10, 1.0, "Never make this mistake! This is the secret nobody tells you!"),
    (30, 0.7, "Here is the third tip, and it is very important for beginners."),
    (48, 0.9, "Do you want to know the secret to success? Watch till the end."),
]


def run(cmd):
    print("+", " ".join(cmd))
    subprocess.run(cmd, check=True)


def speech_files():
    """Return list of (start, volume, mp3_path) using gTTS, or None."""
    try:
        from gtts import gTTS
    except ImportError:
        print("gTTS not installed, falling back to tones.")
        return None
    os.makedirs(TMP, exist_ok=True)
    files = []
    for i, (start, vol, text) in enumerate(SEGMENTS):
        path = os.path.join(TMP, "seg%d.mp3" % i)
        if not os.path.exists(path):
            gTTS(text=text, lang="en").save(path)
        files.append((start, vol, path))
    return files


def tone_files():
    """Fallback: sine tones at different volumes, one file per segment."""
    os.makedirs(TMP, exist_ok=True)
    files = []
    for i, (start, vol, _text) in enumerate(SEGMENTS):
        path = os.path.join(TMP, "tone%d.wav" % i)
        if not os.path.exists(path):
            dur = 8 if i in (0, 2) else 10
            run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi",
                 "-i", "sine=frequency=%d:duration=%d" % (440 + i * 110, dur),
                 "-af", "volume=%s" % vol, path])
        files.append((start, vol, path))
    return files


def main():
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    files = speech_files()
    if files is None:
        files = tone_files()
        print("Using tone fallback (no speech). Whisper accuracy cannot be judged on this audio.")

    # Build the mixed audio track: delay each segment, apply volume, mix.
    inputs = []
    filters = []
    for i, (start, vol, path) in enumerate(files):
        inputs += ["-i", path]
        filters.append("[%d:a]adelay=%d|%d,volume=%s[a%d]" % (i, start * 1000, start * 1000, vol, i))
    mix = "".join("[a%d]" % i for i in range(len(files)))
    filters.append("%samix=inputs=%d:duration=longest,apad=whole_dur=60[aout]" % (mix, len(files)))
    audio_out = os.path.join(TMP, "mixed.wav")
    run(["ffmpeg", "-y", "-v", "error"] + inputs +
        ["-filter_complex", ";".join(filters), "-map", "[aout]",
         "-ac", "1", "-ar", "16000", audio_out])

    # Video: 478x850 test pattern, 30 fps, 60 seconds.
    run(["ffmpeg", "-y", "-v", "error",
         "-f", "lavfi", "-i", "testsrc2=size=478x850:rate=30:duration=60",
         "-i", audio_out,
         "-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", "30",
         "-c:a", "aac", "-b:a", "128k", "-shortest", OUT])
    print("Wrote", OUT)
    run(["ffprobe", "-v", "error", "-show_entries",
         "stream=codec_type,width,height,duration", "-of", "default=noprint_wrappers=1", OUT])


if __name__ == "__main__":
    main()
