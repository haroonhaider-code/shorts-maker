# Shorts Maker - Free

Free local tool. Upload a long video, find the best hook moments, export
9:16 clips (1080x1920) ready for Shorts, Reels and TikTok, with a separate
SRT file for CapCut.

CapCut helper, NOT a CapCut replacement. Final editing happens in CapCut.
Original voice only, no voiceover, no paid API, no Phase 3 faceless module.

## What it does

1. Upload a video (MP4, MOV, MKV, WebM) or paste a YouTube URL.
   Use your own content or content you have permission to use.
2. The tool transcribes once, before hook detection, and caches the
   transcript. You can edit the transcript before export, because Urdu
   and Roman Urdu transcription often needs correction.
3. Hook detection is rule-based (audio energy + text signals), no paid LLM.
   You get 3 to 10 clips, 15 to 45 seconds each, with a score out of 100.
4. Preview, select one or more clips, adjust start / end times.
5. Optional extras, only if you tick them:
   - Captions ON (default OFF) - burns word-by-word captions into the video.
   - Photo on one side of the frame.
   - Add Meme - uses videos from the `meme-storage` folder. No tick, no meme.
6. Export: MP4, H.264 + AAC, 1080x1920, CRF 24, plus a separate SRT file
   and 3 title options with Facebook and TikTok hashtags for upload time.

## How to run on Windows 10/11

Run each command on its own line in PowerShell. Do not join commands
with `&&`.

First, install Python 3.10 or newer from python.org, and FFmpeg from
ffmpeg.org, and make sure FFmpeg is on PATH. Check with:

```powershell
python --version
ffmpeg -version
```

Then:

```powershell
git clone https://github.com/haroonhaider-code/shorts-maker.git
cd shorts-maker
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
```

## Custom frontend (recommended)

The custom frontend is plain HTML/CSS/JS, served by the FastAPI backend
in `server.py`. Free, local only, 127.0.0.1 only, no paid API.

```powershell
python server.py
```

Open http://127.0.0.1:8000 in the browser.

To stop the app, press Ctrl + C in the terminal.

## Gradio UI (fallback)

The original Gradio interface in `app.py` still works as a fallback:

```powershell
python app.py
```

Open the link shown in the terminal, normally http://127.0.0.1:7860

To stop the app, press Ctrl + C in the terminal.

## First run notes

- The faster-whisper small model is downloaded once on first run.
  You need internet for that one download. After that it works offline.
- The small model needs about 1 GB RAM. A 10 minute video takes a few
  minutes to transcribe on CPU only. A GPU is optional.
- If a video has no audio track, the app shows a clear error and stops.
  It does not crash.

## Files

- `app.py` - Gradio UI, the entry point (Team 4).
- `server.py` - FastAPI backend for the custom frontend, serves `web/`
  on http://127.0.0.1:8000. Reuses all logic from `app.py`.
- `web/` - custom frontend, plain HTML/CSS/JS.
- `core/` - probe, transcribe, hooks, clipper, reframe, captions, export,
  meme and photo modules (other teams).
- `storage/cache/` - cached transcripts and extracted audio.
- `storage/outputs/` - exported clips and SRT files.
- `requirements.txt` - free packages only.

## Troubleshooting

- `FFmpeg is not installed or not on PATH` - install FFmpeg and restart
  the terminal so PATH is reloaded.
- `Whisper model is not available yet` - faster-whisper is not installed,
  or the model download failed. Run `pip install -r requirements.txt`
  again with internet on, then try again. Hook scoring will use audio
  only until transcription works.
- `yt-dlp is not installed yet` - upload a video file instead, or install
  yt-dlp with `pip install yt-dlp`.
- Captions look wrong - edit the transcript in Step 2 and press
  "Save Edited Transcript" before export.
