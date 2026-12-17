import sys; sys.path.insert(0, ".")
from core.effects import parse_silences, plan_silence_removal, hook_effect_filter, HOOK_EFFECTS
from core.captions import generate_ass, STYLE_PRESETS
from core.topic_video import IMAGE_STYLE_PRESETS, apply_image_style, build_image_prompts

def test_silence_parse_and_plan():
    err = "silence_start: 2.0\nsilence_end: 4.0 | silence_duration: 2\n"
    assert parse_silences(err) == [(2.0, 4.0)]
    keeps = plan_silence_removal(10.0, [(2.0, 4.0)])
    assert keeps[0][0] == 0.0 and keeps[-1][1] == 10.0
    assert sum(e-s for s,e in keeps) < 8.5

def test_hook_effects():
    for fx in HOOK_EFFECTS[1:]:
        assert hook_effect_filter(fx, 1080, 1920)
    assert hook_effect_filter("none", 1080, 1920) == ""

def test_punchy_caption():
    words=[{"text":w,"start":i*0.4,"end":i*0.4+0.35} for i,w in enumerate("this is a very big caption test".split())]
    ass=generate_ass(words, preset="punchy")
    assert "THIS" in ass and ",76," in ass
    assert ass.count("Dialogue:") >= 3  # 3 words per line

def test_image_styles():
    assert len(IMAGE_STYLE_PRESETS) >= 20
    out=apply_image_style(["A scene."],"dark_moody")
    assert "dark moody" in out[0]
    scenes,prompts,_=build_image_prompts("sabr","Sabr is strength. Allah is with patient.","", "", style="islamic_nature")
    assert prompts and "Islamic" in prompts[0]

def test_ui_wiring():
    ed=open("web/editor.html").read(); cr=open("web/create.html").read()
    assert "edSilence" in ed and "edHookEffect" in ed
    assert "imageStyle" in cr and "Cinematic" in cr
    assert "v2026.12.17d" in ed

def test_pill_caption_no_overflow():
    from core.captions import render_pill_caption_png, STYLE_PRESETS
    assert "pill" in STYLE_PRESETS
    words=[{"text":w,"start":i*.4,"end":i*.4+.35} for i,w in enumerate("extraordinary unbelievable captions everywhere".split())]
    img=render_pill_caption_png(words,1,540,960)
    bbox=img.getbbox()
    assert bbox[0] >= 540*0.04 and bbox[2] <= 540*0.96

def test_auto_editor_page():
    html=open("web/auto-editor.html").read()
    assert "Auto Editor" in html and "edSilence\" checked" in html
    assert "/auto-editor" in open("web/index.html").read()
    assert "auto-editor" in open("web/sidebar.js").read()
    assert '"/auto-editor"' in open("server.py").read()

def test_glitch_filter_actually_runs():
    # Regression 2026-12-16 testing round: rgbashift int options
    # rejected expression values, glitch preview/export failed.
    import shutil, subprocess, tempfile, os
    from core.effects import apply_hook_effect
    with tempfile.TemporaryDirectory() as td:
        src=os.path.join(td,"c.mp4")
        subprocess.run(["ffmpeg","-y","-v","error","-f","lavfi",
          "-i","color=c=blue:s=360x640:r=30:d=2","-f","lavfi",
          "-i","sine=frequency=440","-shortest","-c:v","libx264",
          "-pix_fmt","yuv420p","-c:a","aac",src],check=True)
        assert apply_hook_effect(src,"glitch") is True
        assert os.path.getsize(src)>0

def test_all_pages_no_cache():
    src=open("server.py").read()
    for route in ('"/main"','"/editor"','"/auto-editor"','"/settings"'):
        assert route in src.split("Cache-Control")[0].rsplit("if path in",1)[1]

def test_urdu_ass_layout_cached_fast():
    # Regression 2026-12-16: Islamic generate very slow/failed.
    # generate_ass Urdu layout must use cached word metrics.
    import time
    from core import captions as C
    script=("ایک ہی عمل کسی کو جنت اور کسی کو جہنم تک لے جا سکتا ہے۔ "
            "فرق صرف نیت کا ہوتا ہے۔ نبی صلی اللہ علیہ وسلم نے فرمایا "
            "اعمال کا دارومدار نیتوں پر ہے۔")
    words=[{"text":w,"start":i*0.5,"end":i*0.5+0.45}
           for i,w in enumerate(script.split())]
    t=time.time()
    ass=C.generate_ass(words,preset="yellow_highlight",words_per_line=7,
                       position="middle",font_size=58,
                       reference="صحیح بخاری، حدیث نمبر 1",duration=20)
    assert time.time()-t < 20
    assert "Dialogue:" in ass

def test_topic_video_skips_ass_for_urdu():
    src=open("core/topic_video.py").read()
    urdu=src.index("contains_urdu_script")
    branch=src[urdu:src.index("else:",urdu)]
    assert "captions_module.generate_ass" not in branch
