import subprocess, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.export_errors import plain_export_error
import app as app_module


def test_classifier_exact_reasons():
    cases = [
        ("No space left on device", "disk is full"),
        ("Unknown encoder 'libx264'", "encoder"),
        ("moov atom not found", "adhoori"),
        ("Permission denied", "Windows ne file"),
        ("Command timed out", "dair"),
        ("Error initializing filter ass", "caption"),
    ]
    for detail, needle in cases:
        msg = plain_export_error(detail, "burning captions")
        assert needle.lower() in msg.lower(), msg
        assert "different video" not in msg.lower()
    msg = plain_export_error(r"C:\Users\RDP\Downloads\x.mp4: Invalid data found", "encoding")
    assert "RDP" not in msg


def _make(path, audio=True, seconds=6):
    cmd = ["ffmpeg", "-y", "-v", "error", "-f", "lavfi",
           "-i", "testsrc=size=640x360:rate=25:duration=%d" % seconds]
    if audio:
        cmd += ["-f", "lavfi", "-i", "sine=frequency=440:duration=%d" % seconds,
                "-shortest", "-c:a", "aac"]
    cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)]
    subprocess.run(cmd, check=True)


def test_export_no_audio_and_in_place(tmp_path):
    src = tmp_path / "in place video.mp4"
    _make(src, audio=False)
    out = tmp_path / "out.mp4"
    app_module.export_clip(str(src), {"start": 0, "end": 5}, out,
                           False, [], video_size="9:16 Small - 720x1280")
    assert out.is_file() and out.stat().st_size > 1000


def test_handle_export_captions_music_endcard(tmp_path, monkeypatch):
    src = tmp_path / "src.mp4"
    _make(src, audio=True)
    monkeypatch.setattr(app_module, "OUTPUT_DIR", tmp_path)
    words = [{"start": 0.2, "end": 0.8, "text": "Assalam"},
             {"start": 0.9, "end": 1.5, "text": "alaikum"}]
    state = {"video": str(src), "words": words,
             "candidates": [{"start": 0, "end": 5}]}
    exports = []
    video, srt, status, titles, cover = app_module.handle_export(
        state, ["Clip 1"], "", "", True, "yellow highlight",
        "Facebook", None, "Left", False, None, False,
        "9:16 Small - 720x1280", end_card=True,
        end_card_text="Kdarama", exports_out=exports)
    assert exports and Path(exports[0]["video"]).is_file(), status
    assert "Error" not in status
