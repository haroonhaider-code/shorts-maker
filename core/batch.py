"""Batch generation (MoneyPrinterTurbo feature, free version).

What this is for: run Find Hooks on MULTIPLE videos in one run
instead of one at a time. Each video is processed by the same
handle_find_hooks engine as a single video, so results, scoring,
transcription cache and auto-save behave exactly the same.
What this is NOT for: batch export, batch voiceover, or generating
videos from a topic. Export still happens per video, one clip at a
time, from the batch results.

The app module is imported lazily inside run_batch (not at the top
of this file): app.py imports core modules at its own module level,
so a top-level `import app` here would be circular.
"""

from pathlib import Path


def run_batch(video_paths, options=None, progress_cb=None):
    """Run Find Hooks on each video in video_paths.

    options: dict with the same keys handle_find_hooks takes:
    language, captions_on, clip_duration, custom_duration,
    platform, transcribe_model, skip_transcription.
    progress_cb: optional callable(index, total, value, desc) called
    with the per-video progress Gradio reports, so a caller can show
    "Video 2 of 5: Transcription...".

    Returns a list with one dict per video, in input order:
    {"name", "status", "clips", "transcript", "state", "error"}.
    "clips" is the list of candidate dicts (start/end/score/reason).
    "state" is the app.py state dict for that video (or None when
    the video failed). A failed video never stops the batch: its
    dict carries "error" and the batch continues with the next one.
    """
    import app as app_module  # noqa: PLC0415 - deferred, avoids circular import

    opts = dict(options or {})
    language = opts.get("language", "auto")
    captions_on = bool(opts.get("captions_on", False))
    clip_duration = opts.get("clip_duration", "30 seconds")
    custom_duration = opts.get("custom_duration")
    platform = opts.get("platform", "YouTube Shorts")
    transcribe_model = opts.get(
        "transcribe_model", "Accurate - small (best for Urdu, slowest)")
    skip_transcription = bool(opts.get("skip_transcription", False))

    results = []
    paths = [str(p) for p in (video_paths or [])]
    total = len(paths)
    for index, video_path in enumerate(paths):
        name = Path(video_path).name
        record = {"name": name, "status": "", "clips": [],
                  "transcript": "", "state": None, "error": None}

        def _record(value, desc=None, _index=index, _total=total):
            if progress_cb is not None:
                try:
                    progress_cb(_index, _total, value, desc)
                except Exception:
                    pass

        try:
            (state, status, _rows, transcript_text, _video_path,
             _note) = app_module.handle_find_hooks(
                video_path, "", language, captions_on, clip_duration,
                custom_duration, platform, transcribe_model,
                skip_transcription, progress=_record)
        except Exception as exc:  # noqa: BLE001 - one bad video must not kill the batch
            record["error"] = str(exc)
            record["status"] = "Error: " + str(exc)
            results.append(record)
            continue
        record["status"] = status or ""
        record["transcript"] = transcript_text or ""
        if not state.get("video") or not state.get("candidates"):
            record["error"] = status or "Find Hooks failed."
            results.append(record)
            continue
        record["clips"] = [
            {"start": float(c["start"]), "end": float(c["end"]),
             "score": float(c["score"]), "reason": str(c.get("reason", ""))}
            for c in state.get("candidates", [])
        ]
        record["state"] = state
        results.append(record)
    return results
