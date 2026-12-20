/* Islamic Hadees page: one-click hadees shorts.
   Reuses the Create page engine (POST /api/topic-video with
   preset=islamic_hadees): Islamic voice style, nature stock,
   2-3 word yellow-highlight captions, soft filter, low music.
   No duplicated pipeline. */
(function () {
  "use strict";

  function el(id) { return document.getElementById(id); }

  function setStatus(text, kind) {
    var box = el("hadeesStatus");
    box.textContent = text || "";
    box.className = "status-box" + (kind ? " " + kind : "");
  }

  function showProgress(progress, stage) {
    el("hadeesProgressWrap").hidden = false;
    var pct = Math.max(0, Math.min(100, Math.round(progress * 100)));
    el("hadeesProgressFill").style.width = pct + "%";
    el("hadeesProgressBar").setAttribute("aria-valuenow", String(pct));
    if (stage) el("hadeesProgressStage").textContent = stage;
  }

  var currentDraftId = null;
  var eventSource = null;

  function stageWithElapsed(data) {
    var stage = data.stage || "";
    if (typeof data.elapsed === "number" && data.elapsed >= 5) {
      var m = Math.floor(data.elapsed / 60);
      var s = data.elapsed % 60;
      stage += " (" + m + ":" + (s < 10 ? "0" : "") + s + " elapsed)";
    }
    return stage;
  }

  function handleJob(data) {
    if (data.done) {
      if (eventSource) { eventSource.close(); eventSource = null; }
      el("generateHadeesBtn").disabled = false;
      el("hadeesProgressWrap").hidden = true;
      if (data.error) {
        setStatus(data.error, "error");
        return;
      }
      if (data.result) {
        currentDraftId = data.result.draft_id || null;
        el("hadeesVideo").src = data.result.video_url || "";
        el("hadeesResult").hidden = false;
        el("hadeesDownloadRow").hidden = true;
        el("approveHadeesBtn").disabled = false;
        el("hadeesNote").textContent =
          (data.result.material_note || "")
          + " Please verify the hadees and reference before publishing.";
        setStatus(data.result.status || "Awaiting approval.", "success");
      }
      return;
    }
    if (typeof data.progress === "number") {
      showProgress(data.progress, stageWithElapsed(data));
    }
  }

  function pollJob(jobId, tries) {
    fetch("/api/jobs/" + encodeURIComponent(jobId))
      .then(function (res) { return res.json(); })
      .then(function (data) {
        handleJob(data);
        if (!data.done) {
          setTimeout(function () { pollJob(jobId, 0); }, 2000);
        }
      })
      .catch(function () {
        if (tries < 5) {
          setTimeout(function () { pollJob(jobId, tries + 1); }, 2000);
        } else {
          el("generateHadeesBtn").disabled = false;
          el("hadeesProgressWrap").hidden = true;
          setStatus("Lost connection to the server. Try again.", "error");
        }
      });
  }

  function listen(jobId) {
    eventSource = new EventSource(
      "/api/jobs/" + encodeURIComponent(jobId) + "/events");
    eventSource.onmessage = function (event) {
      var data;
      try { data = JSON.parse(event.data); } catch (e) { return; }
      handleJob(data);
    };
    eventSource.onerror = function () {
      if (eventSource) { eventSource.close(); eventSource = null; }
      pollJob(jobId, 0);
    };
  }

  function generate() {
    var text = el("hadeesText").value.trim();
    if (!text) {
      setStatus("Write the hadees text first.", "error");
      return;
    }
    var reference = el("hadeesReference").value.trim();
    // Reference is a separate footer line in the video, never
    // part of the spoken script / caption stream (it scrambled
    // and cut off when mixed into Urdu captions).
    var script = text;
    var clips = el("hadeesClips").files;
    if (!clips.length
        && !el("pixabayKey").value.trim()
        && !el("coverrKey").value.trim()) {
      setStatus(
        "No stock key yet. Get a free key: Pixabay - pixabay.com/api/docs "
        + "(log in, key is shown on the page) or Coverr - "
        + "coverr.co/developers. Paste it in the Pixabay or Coverr box "
        + "above, then press Generate again. Or upload your own "
        + "background clip.", "error");
      return;
    }
    el("generateHadeesBtn").disabled = true;
    el("hadeesResult").hidden = true;
    setStatus("Making your hadees video...");
    showProgress(0.02, "Starting...");

    var form = new FormData();
    Array.prototype.forEach.call(clips, function (file) {
      form.append("files", file);
    });
    form.append("topic",
      el("hadeesBackground").value.trim() || "nature");
    form.append("script", script);
    var hadeesVoice = el("hadeesVoice")
      ? el("hadeesVoice").value : "ur-PK-AsadNeural";
    form.append("voice", hadeesVoice);
    // Islamic style forces the Urdu narrator; a manually
    // picked German voice must stay German, so normal style.
    form.append("voice_style",
      hadeesVoice.indexOf("de-") === 0 ? "normal" : "islamic");
    form.append("preset", "islamic_hadees");
    form.append("reference", reference);
    form.append("material_mode", clips.length ? "own" : "stock");
    form.append("stock_source", "auto");
    form.append("pixabay_key", el("pixabayKey").value.trim());
    form.append("coverr_key", el("coverrKey").value.trim());
    form.append("captions_on", "true");
    form.append("caption_style", "Word by word");
    form.append("length", "short");

    fetch("/api/topic-video", { method: "POST", body: form })
      .then(function (res) {
        if (!res.ok) {
          return res.json().then(function (data) {
            throw new Error((data && data.error)
              || ("Hadees video failed (HTTP " + res.status + ")."));
          });
        }
        return res.json();
      })
      .then(function (data) {
        if (data.error) throw new Error(data.error);
        if (!data.job_id) throw new Error("Hadees video failed: no job id returned.");
        listen(data.job_id);
      })
      .catch(function (err) {
        el("generateHadeesBtn").disabled = false;
        el("hadeesProgressWrap").hidden = true;
        setStatus(err.message || "Hadees video failed.", "error");
      });
  }

  function approve() {
    if (!currentDraftId) return;
    el("approveHadeesBtn").disabled = true;
    setStatus("Approving draft and exporting...");
    fetch("/api/topic-video/approve", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ draft_id: currentDraftId })
    })
      .then(function (res) { return res.json(); })
      .then(function (data) {
        if (data.error) {
          el("approveHadeesBtn").disabled = false;
          setStatus(data.error, "error");
          return;
        }
        el("hadeesDownloadLink").href = data.video_url || "";
        el("hadeesDownloadRow").hidden = false;
        setStatus(data.status || "Approved. Hadees video exported.",
          "success");
      })
      .catch(function (err) {
        el("approveHadeesBtn").disabled = false;
        setStatus(err.message || "Approve failed.", "error");
      });
  }

  el("generateHadeesBtn").addEventListener("click", generate);
  el("testVoiceBtn").addEventListener("click", function () {
    el("testVoiceBtn").disabled = true;
    setStatus("Awaz test ho rahi hai...");
    fetch("/api/voice/test", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({voice: el("hadeesVoice")
        ? el("hadeesVoice").value : "ur-PK-AsadNeural"})
    }).then(function (r) { return r.json(); }).then(function (d) {
      setStatus(d.message || "Test mukammal.", d.ok ? "success" : "error");
      if (d.audio_url) {
        el("testVoiceAudio").src = d.audio_url;
        el("testVoiceAudio").hidden = false;
        el("testVoiceAudio").play();
      }
    }).catch(function (e) {
      setStatus("Voice test failed [" + e + "]", "error");
    }).finally(function () { el("testVoiceBtn").disabled = false; });
  });
  el("approveHadeesBtn").addEventListener("click", approve);
})();

/* Quran Translation style (Haroon 2026-12-15): separate from
   Hadees, same page, style selector. Step 1 audio->Whisper lines
   or pasted lines->Islamic voiceover; Step 2 edit lines exactly,
   header/colour/reveal/size, export. Cancel comes from state.js
   (progress-wrap), fields persist via state.js, lines+token in
   sessionStorage so page switch does not lose work. */
(function () {
  "use strict";
  function el(id) { return document.getElementById(id); }
  if (!el("islamicStyle")) return;

  function applyStyle() {
    var quran = el("islamicStyle").value === "quran";
    el("hadeesStyle").hidden = quran;
    el("quranStyle").hidden = !quran;
  }
  el("islamicStyle").addEventListener("change", applyStyle);
  applyStyle();

  function setStatus(text, kind) {
    var box = el("quranStatus");
    box.textContent = text || "";
    box.className = "status-box" + (kind ? " " + kind : "");
  }
  function showProgress(progress, stage) {
    el("quranProgressWrap").hidden = false;
    var pct = Math.max(0, Math.min(100, Math.round(progress * 100)));
    el("quranProgressFill").style.width = pct + "%";
    el("quranProgressBar").setAttribute("aria-valuenow", String(pct));
    if (stage) el("quranProgressStage").textContent = stage;
  }
  function hideProgress() { el("quranProgressWrap").hidden = true; }

  var token = null;
  var lines = [];
  try {
    var saved = JSON.parse(
      sessionStorage.getItem("sm-quran-state") || "null");
    if (saved && saved.token && saved.lines) {
      token = saved.token; lines = saved.lines;
    }
  } catch (e) { /* fresh start */ }

  function saveState() {
    try {
      sessionStorage.setItem("sm-quran-state",
        JSON.stringify({ token: token, lines: lines }));
    } catch (e) { /* storage unavailable */ }
  }

  function renderLines() {
    var box = el("quranLines");
    box.innerHTML = "";
    lines.forEach(function (line, i) {
      var input = document.createElement("input");
      input.type = "text";
      input.value = line.text || "";
      input.dir = "rtl";
      input.lang = "ur";
      input.className = "quran-line-input";
      input.setAttribute("aria-label", "Line " + (i + 1));
      input.addEventListener("input", function () {
        lines[i].text = input.value;
        saveState();
      });
      box.appendChild(input);
    });
    el("quranStep2").hidden = !lines.length;
  }
  if (lines.length) renderLines();

  function listen(jobId, onDone) {
    var es = new EventSource(
      "/api/jobs/" + encodeURIComponent(jobId) + "/events");
    var finished = false;
    function handle(data) {
      if (finished) return;
      if (data.done) {
        finished = true;
        es.close();
        hideProgress();
        el("quranLinesBtn").disabled = false;
        el("quranExportBtn").disabled = false;
        if (data.error) { setStatus(data.error, "error"); return; }
        onDone(data.result || {});
        return;
      }
      if (typeof data.progress === "number") {
        showProgress(data.progress, data.stage || "");
      }
    }
    es.onmessage = function (event) {
      try { handle(JSON.parse(event.data)); } catch (e) { /* skip */ }
    };
    es.onerror = function () {
      es.close();
      (function poll(tries) {
        fetch("/api/jobs/" + encodeURIComponent(jobId))
          .then(function (r) { return r.json(); })
          .then(function (data) {
            handle(data);
            if (!data.done && !finished) {
              setTimeout(function () { poll(0); }, 2000);
            }
          })
          .catch(function () {
            if (tries < 5) {
              setTimeout(function () { poll(tries + 1); }, 2000);
            } else if (!finished) {
              finished = true;
              hideProgress();
              el("quranLinesBtn").disabled = false;
              el("quranExportBtn").disabled = false;
              setStatus("Lost connection to the server. Try again.",
                        "error");
            }
          });
      })(0);
    };
  }

  function postForm(url, form, onDone) {
    fetch(url, { method: "POST", body: form })
      .then(function (res) {
        if (!res.ok) {
          return res.json().then(function (data) {
            throw new Error((data && data.error)
              || ("Failed (HTTP " + res.status + ")."));
          });
        }
        return res.json();
      })
      .then(function (data) {
        if (data.error) throw new Error(data.error);
        if (!data.job_id) throw new Error("Failed: no job id.");
        listen(data.job_id, onDone);
      })
      .catch(function (err) {
        hideProgress();
        el("quranLinesBtn").disabled = false;
        el("quranExportBtn").disabled = false;
        setStatus(err.message || "Failed. Try again.", "error");
      });
  }

  el("quranLinesBtn").addEventListener("click", function () {
    var audio = el("quranAudio").files[0];
    var text = el("quranText").value.trim();
    if (!audio && !text) {
      setStatus("Upload an audio clip, or write the translation "
                + "lines first.", "error");
      return;
    }
    el("quranLinesBtn").disabled = true;
    setStatus(audio ? "Listening to your audio..."
                    : "Generating Islamic voiceover...");
    showProgress(0.02, "Starting...");
    var form = new FormData();
    if (audio) form.append("file", audio);
    form.append("text", text);
    form.append("voice", "ur-PK-AsadNeural");
    postForm("/api/islamic/quran/lines", form, function (result) {
      token = result.token || null;
      lines = result.lines || [];
      saveState();
      renderLines();
      setStatus(result.note
        || "Lines ready. Check every line exactly, then export.",
        "success");
    });
  });

  el("quranHeader").addEventListener("change", function () {
    var surah = el("quranHeader").value === "surah";
    el("quranSurahField").hidden = !surah;
    el("quranAayatField").hidden = !surah;
  });

  el("quranExportBtn").addEventListener("click", function () {
    if (!token || !lines.length) {
      setStatus("Do Step 1 first.", "error");
      return;
    }
    el("quranExportBtn").disabled = true;
    el("quranResult").hidden = true;
    setStatus("Making your Quran Translation video...");
    showProgress(0.02, "Starting...");
    var form = new FormData();
    form.append("token", token);
    form.append("lines", JSON.stringify(lines));
    form.append("header_mode", el("quranHeader").value);
    form.append("surah_name", el("quranSurah").value.trim());
    form.append("aayat", el("quranAayat").value.trim());
    form.append("colour", el("quranColour").value);
    form.append("reveal", el("quranReveal").value);
    form.append("size", el("quranSize").value);
    form.append("bg_topic", el("quranBgTopic").value.trim());
    form.append("pixabay_key", el("pixabayKey").value.trim());
    form.append("coverr_key", el("coverrKey").value.trim());
    var pexels = el("pexelsKey");
    form.append("pexels_key", pexels ? pexels.value.trim() : "");
    Array.prototype.forEach.call(el("quranBgFiles").files,
      function (file) { form.append("bg_files", file); });
    postForm("/api/islamic/quran/export", form, function (result) {
      el("quranVideo").src = result.video_url || "";
      el("quranDownloadLink").href = result.video_url || "";
      el("quranResult").hidden = false;
      setStatus(result.status || "Quran video ready.", "success");
    });
  });
})();
