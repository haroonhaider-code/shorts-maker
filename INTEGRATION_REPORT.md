# Shorts Maker M1 - Integration Report (Team 5)
Date: 9 December 2026 | Tester: Team 5 (Testing and GitHub)
Repo: https://github.com/haroonhaider-code/shorts-maker (PUBLIC)

## Verdict
M1 integration PASSES. End-to-end flow works on a real 60-second test
video: upload/probe, transcription, hook scoring, clip cut, 9:16 export
at 1080x1920 with audio, and a separate SRT for CapCut. Two integration
bugs were found during testing and fixed by Team 5 (see below).

## Test video
- storage/test_video.mp4 (generated, not committed): 60 s, 478x850,
  30 fps, H.264 + AAC. Speech generated with gTTS (free, test fixture
  only, not part of the product), 4 segments with different loudness:
  quiet intro, LOUD hook ("Never make this mistake! This is the
  secret nobody tells you!"), medium tip, medium-loud question.
- Regenerate with: python tests/make_test_video.py

## Whisper test (faster-whisper small, CPU only)
- Model download: WORKS. First download from HuggingFace took about
  105 s (model load, first run). Later runs use the cache.
- Transcription: 46 words from the 60 s test video, essentially
  perfect. All 4 test sentences transcribed exactly:
  "Hello and welcome to this video about my daily routine. Never make
  this mistake. This is the secret nobody tells you. Here is the third
  tip and it is very important for beginners. Do you want to know the
  secret to success? Watch till the end."
- Language detected: en, probability 1.0. Transcribe time after the
  model was cached: a few seconds for 60 s of audio.
- Accuracy note: this is clean synthetic English speech. Urdu / Roman
  Urdu accuracy on real videos is NOT yet verified and is expected to
  be lower. The transcript edit step exists for exactly this reason.
- RAM: small model (int8) ran on this 8 GB VM. No OOM. The VM was
  nearly full (about 7.7 GB used) while other teams worked in
  parallel, so on a 4 GB laptop the tiny model may be needed.

## Unit tests (Team 5)
- tests/test_ffmpeg_pipeline.py: 8 tests, ALL PASS (30 s).
  Covers: FFmpeg available, WAV extraction (fix 1), no-audio
  detection, NumPy float32 to JSON (fix 2), loud beats quiet in
  audio scoring, reframe to 1080x1920, hook keywords score higher,
  clips never overlap.
- Run: python -m unittest discover -s tests -v

## Team 1 tests
- tests/test_transcription.py (pytest): 10 passed in 34 s.
  Covers probe, audio_extract, transcribe_video, edit_transcript,
  transcript_text, transcript_to_srt. One warning only: the `slow`
  pytest mark is not registered (cosmetic).

## Team 3 tests
- tests/test_team3.py: ALL PASSED.
  Reframe blur/crop/scale all 1080x1920 H.264; captions ASS (13 lines)
  and SRT; burn-in 1080x1920; photo applied True / skipped False;
  meme applied True when ticked / False when not ticked; export
  presets YouTube Shorts and TikTok, CRF 24.

## End-to-end check (tests/e2e_check.py)
- Second run after fixes: E2E RESULT: PASS (64.6 s), 19/19 checks.
  - probe finds video + audio (core.probe), 60.0 s, 478x850
  - audio extracted to WAV (core.audio_extract)
  - transcription 46 words via faster-whisper small (file path)
  - transcript cached as JSON
  - audio energy computed, 121 frames (core.hooks)
  - 2 hook clips on the 60 s video (correct: at most two
    non-overlapping 30 s clips fit in 60 s); 5-min synthetic video
    yields 10 clips, so the 3+ requirement holds for 5-10 min videos
  - clips 15-45 s, non-overlapping, JSON-safe scores
  - export 1080x1920 with audio, duration matches clip (17.0 s)
  - SRT file written for CapCut
  - silent video detected as no-audio, no crash
- First e2e run was FAIL (2 checks) and led to the two fixes below.
- Report file: storage/outputs/e2e_report.json (generated, not committed)

## Integration bugs found and fixed by Team 5
1. SILENT EXPORTS (critical, fixed in core/export.py).
   reframe_video() uses -an, so every file after the cut was
   video-only. The final pass re-encoded with -c:a aac but there was
   no audio stream, so exports had no sound. Fix: the final pass now
   maps the audio back in from the cut clip (-map 0:v -map 1:a),
   only when the cut actually has audio. Verified: export now has
   audio, e2e check passes.
2. faster-whisper vs PyAV version (critical, fixed in
   requirements.txt). faster-whisper 1.2.1 calls av.open(...,
   metadata_errors="ignore"). PyAV 19 (pulled in by default) removed
   that argument, so transcription crashed with TypeError. Fix: pin
   av==15.1.0, which accepts the argument (verified). Do not upgrade
   av past 15.x without re-testing transcription.
3. core.transcribe wiring (minor, fixed in core/transcribe.py).
   app.py looks for core.transcribe.transcribe() returning a word
   list, but Team 1's entry point is transcribe_video() returning a
   result dict, so the module was never used. Fix: added a small
   transcribe() adapter that converts the result. Verified: returns
   46 words with {start, end, text} keys.
4. app.py checks hasattr(core_hooks, "score_clips"), but
   core/hooks.py has score_window, not score_clips. Harmless: app.py
   falls back to its own score_clips. Left as is, noted for Team 2/4
   to align the name later.

## What works (M1)
- Upload/probe, no-audio rejection, WAV extraction, transcription
  once + cache, transcript edit (core.transcribe.edit_transcript),
  audio + text hook scoring, non-overlapping 15-45 s clips with
  scores, sentence-end snapping, 9:16 reframe (blur/crop/scale),
  export H.264 + AAC CRF 24, separate SRT, Gradio UI (app.py),
  titles + hashtags (core.titles, 3 title options, Facebook and
  TikTok hashtags - Haroon's added feature).

## What is NOT verified yet
- Gradio UI was not launched and clicked through in this run
  (app.py compiles clean; UI testing is a manual step for Haroon).
- Urdu / Roman Urdu transcription accuracy on real videos.
- 5-10 minute real video end-to-end timing on a laptop.
- Windows run (tested on Linux here; FFmpeg ASS path note for
  Windows still applies).
- librosa is not installed in the venv; hooks fall back to the
  stdlib WAV reader, which works. If librosa is wanted, add it to
  the install step.
- Meme insert + original audio sync: when a meme is inserted the
  video gets longer but the audio is mapped from the original cut,
  so audio after the insert point is out of sync. Follow-up for
  Team 3 (M2).

## Left for M2
- Captions burn-in is implemented (core.captions, tested by Team 3)
  but the Gradio captions edit + style preset flow needs a manual
  UI check.
- Photo side option and meme tick option: implemented in
  core.photo / core.meme and tested by Team 3; needs a manual UI
  check with a real photo and a real meme from meme-storage/.
- Face tracking, silence removal, batch processing, history
  (M3), LLM scoring and auto titles are already partly in
  core.titles; final polish is M4 work.
- Phase 3 faceless explainer: REMOVED by Haroon, do not build.

## Files pushed to GitHub
- README.md, requirements.txt, app.py, core/*.py, tests/*.py,
  .gitignore, INTEGRATION_REPORT.md
- Not pushed: .venv/, __pycache__/, storage/cache/, storage/outputs/,
  test video and other media files (generated locally).
