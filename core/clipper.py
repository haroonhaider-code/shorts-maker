"""Clip generation for Shorts Maker (Team 2).

Takes a transcript (words with timestamps, from Team 1) and an
audio-energy series, scores candidate windows with core.hooks,
and returns ranked, non-overlapping clips.

Rules (per spec):
  * 3 to 10 candidate clips, each 15-45 seconds, score out of 100.
  * Clip boundaries snap to sentence ends, never stop mid-word.
  * Candidates must not overlap.
  * If the video is too short for the requested clip length, return
    fewer clips instead of failing.
  * No LLM, no paid API. Scoring is rule-based only (see hooks.py).

Transcript word format:
    {"word": "hello", "start": 1.20, "end": 1.55}
    "text" is also accepted as an alias for "word".
"""

from __future__ import annotations

try:
    from .hooks import (
        score_window,
        to_json_safe,
        to_python_float,
        words_to_sentences,
        _word_end,
        _word_start,
    )
except ImportError:  # run as a standalone script inside core/
    from hooks import (  # type: ignore
        score_window,
        to_json_safe,
        to_python_float,
        words_to_sentences,
        _word_end,
        _word_start,
    )

DEFAULT_MIN_CLIP = 15.0
DEFAULT_MAX_CLIP = 45.0
DEFAULT_TARGET_CLIP = 30.0
DEFAULT_MAX_CANDIDATES = 10


def _video_duration(words, rms_times, duration):
    """Best available video length in seconds, as a plain float."""
    if duration is not None and duration > 0:
        return to_python_float(duration)
    ends = []
    if words:
        ends.append(max(_word_end(w) for w in words))
    if rms_times:
        ends.append(max(float(t) for t in rms_times))
    return to_python_float(max(ends)) if ends else 0.0


def snap_to_sentence_end(sentences, target, min_end, max_end):
    """Pick the sentence end closest to `target`, within [min_end, max_end].

    Prefers a sentence end at or after the target; falls back to the
    nearest sentence end inside the range; falls back to the target
    itself when there are no sentence ends in range. Always returns
    a plain float.
    """
    ends = [s["end"] for s in sentences if min_end <= s["end"] <= max_end]
    if not ends:
        return to_python_float(min(max(target, min_end), max_end))
    after = [e for e in ends if e >= target]
    if after:
        return to_python_float(min(after))
    return to_python_float(max(ends))


def _opening_text(words, start, end):
    sentences = words_to_sentences(
        [w for w in words if start <= _word_start(w) < end]
    )
    return sentences[0]["text"] if sentences else ""


def _make_clip(words, rms, times, start, end, keywords=None):
    scored = score_window(words, rms, times, start, end, keywords=keywords)
    clip = {
        "start": to_python_float(start),
        "end": to_python_float(end),
        "duration": to_python_float(end - start),
        "score": to_python_float(scored["score"]),
        "audio_score": scored["audio_score"],
        "text_score": to_python_float(scored["text_score"]),
        "reason": "; ".join(scored["reasons"]),
        "opening_text": _opening_text(words, start, end),
    }
    return to_json_safe(clip)


def generate_candidates(words=None, rms=None, times=None, duration=None,
                        min_clip=DEFAULT_MIN_CLIP, max_clip=DEFAULT_MAX_CLIP,
                        target_clip=DEFAULT_TARGET_CLIP,
                        max_candidates=DEFAULT_MAX_CANDIDATES,
                        step=5.0, keywords=None):
    """Generate ranked, non-overlapping clip candidates.

    words: transcript words with start/end (may be empty/None, then
        clips are cut on a fixed time grid using audio only).
    rms, times: audio-energy series from hooks.compute_audio_energy
        (may be None, then scoring is text-only).
    duration: video length in seconds (inferred when not given).
    Returns a list of clip dicts sorted by score, best first.
    Every number in the result is a plain Python float/int, so the
    result is JSON serialisable without conversion.
    """
    words = list(words or [])
    rms = list(rms or []) if rms is not None else None
    times = list(times or []) if times is not None else None
    total = _video_duration(words, times, duration)
    if total <= 0:
        return []

    # Very short video: one clip covering the whole video, never fail.
    if total < min_clip:
        if total < 5.0:
            return []
        return [_make_clip(words, rms, times, 0.0, total, keywords)]

    sentences = words_to_sentences(words)
    sentence_starts = sorted({s["start"] for s in sentences})

    starts = []
    if sentence_starts:
        # Every sentence start is a candidate start, plus grid starts
        # so quiet stretches without speech still get a chance.
        starts = list(sentence_starts)
        t = 0.0
        while t < total - min_clip:
            if all(abs(t - s) > step / 2 for s in starts):
                starts.append(t)
            t += step
        starts.sort()
    else:
        t = 0.0
        while t < total - min_clip:
            starts.append(t)
            t += step

    scored = []
    for start in starts:
        if start > total - min_clip:
            continue
        target_end = start + target_clip
        end = snap_to_sentence_end(
            sentences, target_end, start + min_clip, start + max_clip
        )
        if end - start < min_clip:
            # No sentence end in range: extend to the next sentence
            # end after the minimum length, capped at max_clip.
            later = [s["end"] for s in sentences if s["end"] > start + min_clip]
            end = min(later[0], start + max_clip) if later else start + min_clip
        if end > total:
            end = total
        if end - start < min_clip:
            continue
        scored.append(_make_clip(words, rms, times, start, end, keywords))

    # Best first, then greedily keep only non-overlapping clips.
    scored.sort(key=lambda c: c["score"], reverse=True)
    chosen = []
    for clip in scored:
        overlaps = any(
            not (clip["end"] <= other["start"] or clip["start"] >= other["end"])
            for other in chosen
        )
        if not overlaps:
            chosen.append(clip)
        if len(chosen) >= max_candidates:
            break
    chosen.sort(key=lambda c: c["score"], reverse=True)
    return to_json_safe(chosen)


# Friendly alias used by the UI / API layers.
generate_clips = generate_candidates
