"""Team 3 tests: reframe, captions, export, photo, meme.

Run from the code/ folder:  python3 -m tests.test_team3
Uses only FFmpeg + ffprobe, no paid services, no network.
"""
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core import captions, export, meme, photo, reframe

ROOT = Path(__file__).resolve().parents[1] / "storage" / "outputs" / "team3_test"
ROOT.mkdir(parents=True, exist_ok=True)


def run(cmd):
    r = subprocess.run(cmd, capture_output=True, text=True)
    assert r.returncode == 0, f"FAILED: {' '.join(cmd)}\n{r.stderr[-800:]}"
    return r


def probe(path):
    r = run(["ffprobe", "-v", "quiet", "-print_format", "json",
             "-show_streams", "-select_streams", "v:0", str(path)])
    s = json.loads(r.stdout)["streams"][0]
    return int(s["width"]), int(s["height"]), s["codec_name"]


def main():
    # 1. Generate a 10 sec landscape test video with audio.
    src = ROOT / "source_landscape.mp4"
    run(["ffmpeg", "-y",
         "-f", "lavfi", "-i", "testsrc=size=1280x720:rate=30:duration=10",
         "-f", "lavfi", "-i", "sine=frequency=440:duration=10",
         "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p",
         "-c:a", "aac", str(src)])
    print("source:", probe(src))

    # 2. Reframe: blur and crop modes on landscape source.
    for mode in ("blur", "crop"):
        out = ROOT / f"reframed_{mode}.mp4"
        reframe.reframe_video(src, out, mode=mode)
        w, h, codec = probe(out)
        print(f"reframe {mode}:", w, h, codec)
        assert (w, h) == (1080, 1920), f"{mode} gave {w}x{h}"
        assert codec == "h264"

    # 3. Reframe: already-vertical source, scale only.
    src_v = ROOT / "source_vertical.mp4"
    run(["ffmpeg", "-y",
         "-f", "lavfi", "-i", "testsrc=size=720x1280:rate=30:duration=5",
         "-f", "lavfi", "-i", "sine=frequency=440:duration=5",
         "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p",
         "-c:a", "aac", str(src_v)])
    out_v = ROOT / "reframed_scale.mp4"
    reframe.reframe_video(src_v, out_v, mode="blur")  # forced to scale
    w, h, _ = probe(out_v)
    print("reframe scale (was vertical):", w, h)
    assert (w, h) == (1080, 1920)

    # 4. Captions: ASS + SRT from fake transcript words.
    words = [
        {"text": "Hello", "start": 0.0, "end": 0.5},
        {"text": "friends", "start": 0.5, "end": 1.0},
        {"text": "watch", "start": 1.0, "end": 1.4},
        {"text": "this", "start": 1.4, "end": 1.8},
        {"text": "secret", "start": 2.0, "end": 2.6},
    ]
    ass_path = captions.write_ass(words, ROOT / "test.ass",
                                  preset="yellow_highlight")
    srt_path = captions.write_srt(words, ROOT / "test.srt")
    ass_text = Path(ass_path).read_text(encoding="utf-8")
    srt_text = Path(srt_path).read_text(encoding="utf-8")
    assert "Hello" in ass_text and "\\k" in ass_text
    assert "secret" in srt_text and "-->" in srt_text
    print("ASS lines:", len(ass_text.splitlines()), "| SRT:", srt_text.splitlines()[2])
    for preset in ("white", "green"):
        captions.generate_ass(words, preset=preset)
    print("caption presets ok: yellow_highlight, white, green")
    print("escaped Windows path:", captions.escape_ass_path("C:\\Users\\x\\test.ass"))

    # 5. Burn captions into the reframed clip (relative path, Linux).
    import os
    os.chdir(ROOT)
    burned = ROOT / "burned.mp4"
    captions.burn_captions("reframed_blur.mp4", "test.ass", burned)
    w, h, _ = probe(burned)
    print("burned captions:", w, h)
    assert (w, h) == (1080, 1920)

    # 6. Photo: generate a test image, place on the right side.
    img = ROOT / "photo.jpg"
    run(["ffmpeg", "-y", "-f", "lavfi", "-i",
         "color=c=orange:size=800x800:duration=1",
         "-frames:v", "1", str(img)])
    photo_out, applied = photo.place_photo(
        "reframed_blur.mp4", img, ROOT / "with_photo.mp4", side="right")
    print("photo applied:", applied, probe(photo_out)[:2])
    assert applied is True
    assert probe(photo_out)[:2] == (1080, 1920)
    # No photo = skip, not an error.
    skipped, applied2 = photo.place_photo("reframed_blur.mp4", None,
                                          ROOT / "no_photo.mp4")
    print("photo skipped (no photo):", applied2, skipped)
    assert applied2 is False

    # 7. Meme: generate a 2 sec meme clip, insert ticked and unticked.
    meme_clip = ROOT / "meme.mp4"
    run(["ffmpeg", "-y",
         "-f", "lavfi", "-i", "testsrc=size=640x360:rate=30:duration=2",
         "-f", "lavfi", "-i", "sine=frequency=880:duration=2",
         "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p",
         "-c:a", "aac", str(meme_clip)])
    print("memes in storage:", meme.list_memes())
    meme_out, applied3 = meme.insert_meme(
        "reframed_blur.mp4", meme_clip, ROOT / "with_meme.mp4",
        insert_at=3.0, ticked=True)
    print("meme applied (ticked):", applied3, probe(meme_out)[:2])
    assert applied3 is True
    assert probe(meme_out)[:2] == (1080, 1920)
    _, applied4 = meme.insert_meme(
        "reframed_blur.mp4", meme_clip, ROOT / "no_meme.mp4",
        insert_at=3.0, ticked=False)
    print("meme skipped (not ticked):", applied4)
    assert applied4 is False

    # 8. Full export pipeline: cut 0-5 sec, blur, captions, SRT.
    result = export.export_clip(
        src, ROOT / "final_clip.mp4", 0, 5,
        preset="youtube_shorts", reframe_mode="blur",
        ass_path="test.ass", srt_path=ROOT / "final.srt", words=words,
    )
    print("export result:", result)
    assert (result["width"], result["height"]) == (1080, 1920)
    assert result["crf"] == 24
    assert result["captions_burned"] is True
    assert Path(result["srt"]).exists()
    # Export without captions / photo / meme still works.
    result2 = export.export_clip(
        src, ROOT / "final_plain.mp4", 1, 4,
        preset="tiktok", reframe_mode="crop")
    print("export plain:", result2)
    assert (result2["width"], result2["height"]) == (1080, 1920)
    assert result2["captions_burned"] is False

    print("ALL TEAM 3 TESTS PASSED")


if __name__ == "__main__":
    main()
