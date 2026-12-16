import app as app_module


def _words(text, step=0.5):
    return [{"start": i * step, "end": i * step + step, "text": w}
            for i, w in enumerate(text.split())]


def test_urdu_titles_from_actual_words():
    text = ("جو شخص اللہ اور آخرت کے دن پر ایمان رکھتا ہے وہ اچھی بات کہے "
            "یا خاموش رہے۔ زبان کی حفاظت ایمان کی نشانی ہے۔ "
            "ایک اچھا لفظ صدقہ بن سکتا ہے۔")
    th = app_module.titles_and_hashtags(_words(text), {"start": 0, "end": 99})
    assert len(th["titles"]) == 3
    assert len(set(th["titles"])) == 3
    joined = " ".join(th["titles"])
    assert "ایمان" in joined or "زبان" in joined
    assert "Best Moment" not in joined
    assert "safe zone" not in (joined + th["facebook"]).lower()
    assert "#" in th["facebook"] and "viral" not in th["facebook"]


def test_english_question_hook_and_topic_tags():
    text = ("Why does your phone battery drain so fast? "
            "Background apps keep using battery all day. "
            "Turn off background refresh and battery lasts longer.")
    th = app_module.titles_and_hashtags(_words(text), {"start": 0, "end": 99})
    assert th["titles"][0].endswith("?")
    assert "battery" in th["facebook"].lower()
    assert "Best Moment" not in " ".join(th["titles"])


def test_no_transcript_plain_note_no_fake_titles():
    th = app_module.titles_and_hashtags([], {"start": 0, "end": 30})
    assert th["titles"] == [] and "transcript" in th["note"]
    assert "Best Moment" not in th["note"]


def test_edge_words_count():
    words = _words("alpha bravo charlie delta echo foxtrot")
    th = app_module.titles_and_hashtags(words, {"start": 0.4, "end": 2.6})
    assert th["titles"] and "bravo" in " ".join(th["titles"]).lower()
