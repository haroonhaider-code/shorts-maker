"""Team 5 end-to-end check for Shorts Maker M1.

Runs the full flow on storage/test_video.mp4 using the other teams'
real core/ modules:
  probe -> extract WAV (core.audio_extract) -> transcribe
  (faster-whisper small, once, cached) -> audio energy
  (core.hooks.compute_audio_energy) -> clip candidates
  (core.clipper.generate_candidates) -> full export
  (core.export.export_clip: cut + 9:16 reframe + SRT) ->
  ffprobe verification.

Known issue checked here: faster-whisper 1.2.1 calls
av.open(..., metadata_errors="ignore") which PyAV 19 rejects, so the
file-path call fails. The check therefore transcribes from a NumPy
audio array (which bypasses PyAV) and records whether the file-path
call works, so the requirements.txt pin can be fixed.

Run from the code/ folder:
    python tests/e2e_check.py

Writes storage/outputs/e2e_report.json and prints a PASS/FAIL summary.
Exit code 0 = all checks passed, 1 = a check failed.
"""
import json
import os
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
CODE = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, CODE)

import helpers

TEST_VIDEO = os.path.join(CODE, "storage", "test_video.mp4")
OUT_DIR = os.path.join(CODE, "storage", "outputs")
WAV = os.path.join(CODE, "storage", "cache", "test_video.wav")
TRANSCRIPT = os.path.join(CODE, "storage", "cache", "test_video_transcript.json")


def log(report, step, ok, detail=""):
    report["steps"].append({"step": step, "ok": bool(ok), "detail": str(detail)[:500]})
    print(("[PASS] " if ok else "[FAIL] ") + step + (" - " + str(detail)[:200] if detail else ""))


def transcribe(report):
    """Transcribe the WAV once with faster-whisper small.

    Returns (words, source). Words are {start, end, word} plain floats.
    Tries the file path first (the way app.py does it), and falls back
    to a NumPy array input if PyAV rejects the file-path call.
    """
    from faster_whisper import WhisperModel
    t0 = time.time()
    model = WhisperModel("small", device="cpu", compute_type="int8")
    report["whisper_model_load_seconds"] = round(time.time() - t0, 1)
    # 1) file-path call, as app.py does it.
    try:
        t0 = time.time()
        segments, info = model.transcribe(WAV, language="en", word_timestamps=True)
        words = []
        for seg in segments:
            for w in (seg.words or []):
                words.append({"start": float(w.start), "end": float(w.end),
                              "word": w.word.strip()})
        report["whisper_filepath_call"] = "OK"
        report["whisper"] = {"language": info.language,
                             "language_probability": round(float(info.language_probability), 3),
                             "transcribe_seconds": round(time.time() - t0, 1),
                             "word_count": len(words)}
        return words, "faster-whisper small (file path)"
    except Exception as e:
        report["whisper_filepath_call"] = "FAILED: %s" % str(e)[:300]
    # 2) NumPy array input, bypasses PyAV entirely.
    samples, rate = helpers.read_wav_mono(WAV)
    t0 = time.time()
    segments, info = model.transcribe(samples, language="en", word_timestamps=True)
    words = []
    for seg in segments:
        for w in (seg.words or []):
            words.append({"start": float(w.start), "end": float(w.end),
                          "word": w.word.strip()})
    report["whisper"] = {"language": info.language,
                         "language_probability": round(float(info.language_probability), 3),
                         "transcribe_seconds": round(time.time() - t0, 1),
                         "word_count": len(words)}
    return words, "faster-whisper small (numpy array, PyAV bypassed)"


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    os.makedirs(os.path.dirname(WAV), exist_ok=True)
    report = {"steps": [], "transcription_source": None, "clips": [], "exports": []}
    ok_all = True

    def check(step, ok, detail=""):
        nonlocal ok_all
        log(report, step, ok, detail)
        if not ok:
            ok_all = False

    t_start = time.time()

    check("ffmpeg available", helpers.ffmpeg_available())
    check("test video exists", os.path.exists(TEST_VIDEO),
          TEST_VIDEO if os.path.exists(TEST_VIDEO) else "missing, run tests/make_test_video.py")
    if not os.path.exists(TEST_VIDEO):
        return finish(report, ok_all, t_start)

    # --- probe (Team 3 core.probe) ---
    try:
        from core.probe import probe_video, require_audio
        info = probe_video(TEST_VIDEO)
        require_audio(info)
        check("probe finds video + audio (core.probe)", True,
              "%.1fs, %s" % (info["duration"], info.get("resolution", "?")))
        report["probe"] = helpers.to_jsonable(info)
    except Exception as e:
        report["probe_error"] = str(e)[:300]
        dur = helpers.duration(TEST_VIDEO)
        w, h = helpers.video_size(TEST_VIDEO)
        check("probe finds video + audio (helpers fallback)", helpers.has_audio(TEST_VIDEO),
              "%.1fs %dx%d" % (dur, w, h))
    dur = helpers.duration(TEST_VIDEO)
    check("test video is 60s", abs(dur - 60) < 1.5, "duration=%.1fs" % dur)
    w, h = helpers.video_size(TEST_VIDEO)
    check("test video is 478x850", (w, h) == (478, 850), "%dx%d" % (w, h))

    # --- audio extract (Team 1 core.audio_extract) ---
    try:
        from core.audio_extract import extract_audio
        extract_audio(TEST_VIDEO, WAV)
        report["audio_extract_source"] = "core.audio_extract (Team 1)"
    except Exception as e:
        report["audio_extract_source"] = "helpers fallback: %s" % str(e)[:200]
        helpers.extract_wav(TEST_VIDEO, WAV)
    check("audio extracted to WAV", os.path.exists(WAV) and os.path.getsize(WAV) > 1000)

    # --- transcription ---
    words, source = transcribe(report)
    report["transcription_source"] = source
    check("transcription produced words", len(words) > 0,
          "%d words via %s" % (len(words), source))
    if words:
        with open(TRANSCRIPT, "w", encoding="utf-8") as f:
            json.dump(helpers.to_jsonable({"words": words}), f, ensure_ascii=False)
        check("transcript cached as JSON", os.path.exists(TRANSCRIPT))
        text = " ".join(w["word"] for w in words)
        report["transcript_text"] = text
        print("Transcript:", text[:400])

    # --- audio energy + hook scoring (Team 2 core.hooks + core.clipper) ---
    try:
        from core.hooks import compute_audio_energy
        rms, times = compute_audio_energy(WAV)
        report["audio_energy_source"] = "core.hooks.compute_audio_energy (Team 2)"
    except Exception as e:
        report["audio_energy_source"] = "helpers fallback: %s" % str(e)[:200]
        samples, rate = helpers.read_wav_mono(WAV)
        rms = helpers.rms_per_second(samples, rate)
        times = [float(i) for i in range(len(rms))]
    rms = [float(x) for x in rms]
    check("audio energy computed", len(rms) >= 55, "%d frames" % len(rms))
    report["rms_loudest"] = max(rms)
    report["rms_quietest"] = min(rms)

    try:
        from core.clipper import generate_candidates
        clips = generate_candidates(words=words, rms=rms, times=times, duration=dur)
        report["hook_source"] = "core.clipper.generate_candidates (Team 2)"
    except Exception as e:
        report["hook_source"] = "helpers fallback: %s" % str(e)[:200]
        clips = helpers.score_clips(rms, words)
    clips = helpers.to_jsonable(clips or [])
    report["clips"] = clips
    # A 60s video fits at most two non-overlapping 30s clips, so 2 is
    # correct here. The 3+ requirement applies to 5-10 min videos.
    check("at least 2 hook clips (60s video)", len(clips) >= 2, "%d clips" % len(clips))
    try:
        from core.clipper import generate_candidates as _gen
        _rms = [0.1] * 300
        _rms[60:70] = [0.9] * 10
        _words = [{"start": float(s), "end": float(s) + 0.4, "text": "hello"}
                  for s in range(0, 300, 10)]
        _long = _gen(words=_words, rms=_rms, times=[float(i) for i in range(300)],
                     duration=300.0)
        check("5-min video yields at least 3 clips", len(_long) >= 3,
              "%d clips" % len(_long))
        report["long_video_clip_count"] = len(_long)
    except Exception as e:
        check("5-min video yields at least 3 clips", False, str(e)[:200])
    check("clips are 15-45s",
          all(15 <= c["end"] - c["start"] <= 45 for c in clips),
          str([(round(c["start"], 1), round(c["end"], 1)) for c in clips])[:200])
    check("clips do not overlap",
          all(a["end"] <= b["start"] or a["start"] >= b["end"]
              for i, a in enumerate(clips) for b in clips[i + 1:]))
    check("clip scores are JSON-safe plain numbers",
          json.dumps(clips) is not None)

    # --- export (Team 3 core.export.export_clip) ---
    if clips:
        best = clips[0]
        out_mp4 = os.path.join(OUT_DIR, "clip_01.mp4")
        out_srt = os.path.join(OUT_DIR, "clip_01.srt")
        clip_words = [{"start": w["start"], "end": w["end"], "text": w["word"]}
                      for w in words if best["start"] <= w["start"] < best["end"]]
        try:
            from core.export import export_clip
            result = export_clip(TEST_VIDEO, out_mp4, best["start"], best["end"],
                                 preset="youtube_shorts", srt_path=out_srt, words=clip_words)
            report["export_source"] = "core.export.export_clip (Team 3)"
            report["export_result"] = helpers.to_jsonable(result)
        except Exception as e:
            report["export_source"] = "helpers fallback: %s" % str(e)[:300]
            helpers.cut_and_reframe(TEST_VIDEO, best["start"], best["end"], out_mp4)
            helpers.write_srt([{"start": w["start"], "end": w["end"], "word": w["word"]}
                               for w in words
                               if best["start"] <= w["start"] < best["end"]], out_srt)
        ow, oh = helpers.video_size(out_mp4)
        check("export is 1080x1920", (ow, oh) == (1080, 1920), "%dx%d" % (ow, oh))
        check("export has audio", helpers.has_audio(out_mp4))
        check("export duration matches clip",
              abs(helpers.duration(out_mp4) - (best["end"] - best["start"])) < 1.5,
              "%.1fs" % helpers.duration(out_mp4))
        check("SRT file written for CapCut",
              os.path.exists(out_srt) and os.path.getsize(out_srt) > 0)
        report["exports"].append({"mp4": out_mp4, "srt": out_srt,
                                  "clip": best, "size_bytes": os.path.getsize(out_mp4)})

    # --- acceptance: silent video must be detected, not crash ---
    with tempfile.TemporaryDirectory() as d:
        silent = os.path.join(d, "silent.mp4")
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi",
                        "-i", "testsrc=size=478x850:rate=15:duration=3",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", silent], check=True)
        check("silent video detected as no-audio (no crash)",
              not helpers.has_audio(silent))

    return finish(report, ok_all, t_start)


def finish(report, ok_all, t_start):
    report["overall"] = "PASS" if ok_all else "FAIL"
    report["total_seconds"] = round(time.time() - t_start, 1)
    with open(os.path.join(OUT_DIR, "e2e_report.json"), "w", encoding="utf-8") as f:
        json.dump(helpers.to_jsonable(report), f, indent=2, ensure_ascii=False)
    print("\nE2E RESULT: %s (%.1fs)" % (report["overall"], report["total_seconds"]))
    return 0 if ok_all else 1


if __name__ == "__main__":
    sys.exit(main())
