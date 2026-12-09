"""Team 5 unit tests for the Shorts Maker pipeline (M1).

Run from the code/ folder:
    python -m unittest discover -s tests -v

These tests use only FFmpeg, the stdlib and NumPy. They verify the two
prototype fixes and the core pipeline steps:
  1. audio is extracted to WAV before analysis (librosa cannot read MP4)
  2. NumPy float32 values are converted to Python float before JSON
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import numpy as np

import helpers

HERE = os.path.dirname(os.path.abspath(__file__))
CODE = os.path.dirname(HERE)
TEST_VIDEO = os.path.join(CODE, "storage", "test_video.mp4")


def make_video(path, duration=5, with_audio=True, size="478x850"):
    """Small synthetic video for tests (tone audio if requested)."""
    cmd = ["ffmpeg", "-y", "-v", "error",
           "-f", "lavfi", "-i", "testsrc=size=%s:rate=15:duration=%d" % (size, duration)]
    if with_audio:
        cmd += ["-f", "lavfi", "-i", "sine=frequency=440:duration=%d" % duration,
                "-c:a", "aac"]
    cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-shortest", path]
    subprocess.run(cmd, check=True)


class TestPipeline(unittest.TestCase):
    def test_01_ffmpeg_available(self):
        self.assertTrue(helpers.ffmpeg_available(), "ffmpeg must be on PATH")

    def test_02_audio_extract_to_wav(self):
        """Fix 1: WAV extraction from MP4 works, WAV is 16 kHz mono."""
        with tempfile.TemporaryDirectory() as d:
            src = os.path.join(d, "in.mp4")
            wav = os.path.join(d, "out.wav")
            make_video(src, duration=5)
            self.assertTrue(helpers.has_audio(src))
            helpers.extract_wav(src, wav)
            self.assertTrue(os.path.exists(wav))
            samples, rate = helpers.read_wav_mono(wav)
            self.assertEqual(rate, 16000)
            self.assertTrue(len(samples) > 4 * rate)

    def test_03_no_audio_video_is_detected(self):
        """A video with no audio track must be detected, not crash."""
        with tempfile.TemporaryDirectory() as d:
            src = os.path.join(d, "silent.mp4")
            make_video(src, duration=3, with_audio=False)
            self.assertFalse(helpers.has_audio(src))

    def test_04_float32_is_json_serialisable(self):
        """Fix 2: NumPy float32 must convert to plain float for JSON."""
        bad = {"score": np.float32(87.5), "rms": np.array([0.1, 0.2], dtype=np.float32)}
        good = helpers.to_jsonable(bad)
        text = json.dumps(good)  # must not raise TypeError
        parsed = json.loads(text)
        self.assertEqual(parsed["score"], 87.5)
        self.assertIsInstance(parsed["score"], float)

    def test_05_loud_segment_scores_higher_than_quiet(self):
        """Audio-energy hook scoring: loud part must beat the quiet part."""
        samples = np.concatenate([
            np.sin(np.linspace(0, 100, 16000)) * 0.05,   # quiet, 1s
            np.sin(np.linspace(0, 100, 16000)) * 0.9,    # loud, 1s
        ]).astype(np.float32)
        rms = helpers.rms_per_second(samples, 16000)
        self.assertEqual(len(rms), 2)
        self.assertGreater(rms[1], rms[0] * 5)

    def test_06_reframe_produces_1080x1920(self):
        """Clip cut + 9:16 reframe must output exactly 1080x1920."""
        with tempfile.TemporaryDirectory() as d:
            src = os.path.join(d, "in.mp4")
            out = os.path.join(d, "clip.mp4")
            make_video(src, duration=20)
            helpers.cut_and_reframe(src, 2, 17, out)
            self.assertTrue(os.path.exists(out))
            self.assertEqual(helpers.video_size(out), (1080, 1920))

    def test_07_text_score_rewards_hook_words(self):
        hook = helpers.text_score("Never make this mistake, the secret is here?")
        plain = helpers.text_score("This is a video about my daily routine today.")
        self.assertGreater(hook, plain)

    def test_08_clips_do_not_overlap(self):
        rms = [0.1] * 10 + [0.9] * 10 + [0.2] * 40
        words = [{"start": float(i), "end": float(i) + 0.4, "word": "hello"}
                 for i in range(60)]
        clips = helpers.score_clips(rms, words)
        self.assertTrue(0 < len(clips) <= 10)
        for a in clips:
            for b in clips:
                if a is not b:
                    self.assertTrue(a["end"] <= b["start"] or a["start"] >= b["end"])
        # All scores must be plain floats, JSON-safe.
        json.dumps(helpers.to_jsonable(clips))


if __name__ == "__main__":
    unittest.main()
