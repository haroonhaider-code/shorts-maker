/* Editor page (Haroon 2026-12-15): apni clip seedha edit karo,
   Find Hooks ke baghair. Same Step 2/3 pipeline reuse hoti hai:
   /api/editor/open clip ko one-candidate state banata hai, phir
   /api/preview + /api/export + /api/transcript waisa hi chalta hai
   jaisa Main page par. Token/settings sessionStorage mein, page
   badalne par kaam reset nahi hota. */
(function () {
  "use strict";
  function el(id) { return document.getElementById(id); }
  var state = { token: null, duration: 0, photoId: null };
  try {
    var saved = JSON.parse(sessionStorage.getItem("sm-editor") || "null");
    if (saved && saved.token) state = saved;
  } catch (e) { /* fresh */ }
  function persist() {
    try { sessionStorage.setItem("sm-editor", JSON.stringify(state)); }
    catch (e) { /* storage unavailable */ }
  }
  function setStatus(text, kind) {
    var box = el("edStatus");
    box.textContent = text || "";
    box.className = "status-box" + (kind ? " " + kind : "");
  }
  function busy(on) {
    ["edOpenBtn", "edPreviewBtn", "edExportBtn", "edTranscribeBtn"]
      .forEach(function (id) { el(id).disabled = on; });
    if (!on) el("edProgressWrap").hidden = true;
  }
  function showProgress(p, stage) {
    el("edProgressWrap").hidden = false;
    var pct = Math.max(0, Math.min(100, Math.round(p * 100)));
    el("edProgressFill").style.width = pct + "%";
    el("edProgressBar").setAttribute("aria-valuenow", String(pct));
    if (stage) el("edProgressStage").textContent = stage;
  }
  function listen(jobId, onResult) {
    var source = new EventSource(
      "/api/jobs/" + encodeURIComponent(jobId) + "/events");
    function handle(data) {
      if (data.done) {
        source.close(); busy(false);
        if (data.error) { setStatus(data.error, "error"); return; }
        onResult(data.result || {});
        return;
      }
      if (typeof data.progress === "number") {
        showProgress(data.progress, data.stage);
      }
    }
    source.onmessage = function (e) {
      try { handle(JSON.parse(e.data)); } catch (err) { /* skip */ }
    };
    source.onerror = function () {
      source.close();
      (function poll(tries) {
        fetch("/api/jobs/" + encodeURIComponent(jobId))
          .then(function (r) { return r.json(); })
          .then(function (data) {
            handle(data);
            if (!data.done) setTimeout(function () { poll(0); }, 2000);
          })
          .catch(function () {
            if (tries < 5) setTimeout(function () { poll(tries + 1); }, 2000);
            else { busy(false); setStatus("Lost connection. Try again.", "error"); }
          });
      })(0);
    };
  }
  function postJson(url, body) {
    return fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body)
    }).then(function (r) { return r.json(); });
  }
  function trimValues() {
    var d = state.duration || 0;
    var start = d * Number(el("edTrimStart").value) / 100;
    var end = d * Number(el("edTrimEnd").value) / 100;
    if (end <= start) end = Math.min(d, start + 1);
    el("edTrimLabel").textContent = d
      ? ("Trim: " + start.toFixed(1) + "s to " + end.toFixed(1) +
         "s (" + (end - start).toFixed(1) + "s clip)")
      : "Full clip";
    return { start: start, end: end };
  }
  function editPayload() {
    var t = trimValues();
    return {
      token: state.token, clip_index: 0,
      start_adj: String(t.start.toFixed(2)),
      end_adj: String(t.end.toFixed(2)),
      voice_preset: el("edVoice").value,
      jump_cuts: el("edJumpCuts").value,
      captions_on: el("edCaptionsOn").checked,
      caption_style: el("edCaptionStyle").value,
      caption_colour: el("edCaptionColour").value,
      caption_font: el("edCaptionFont").value,
      music_track: el("edMusic").value,
      music_volume: Number(el("edMusicVolume").value),
      end_card: el("edEndCard").checked,
      end_card_text: el("edEndText").value,
      end_card_preset: el("edEndPreset").value,
      colour_filter: el("edFilter").value,
      silence_removal: el("edSilence").checked,
      hook_effect: el("edHookEffect").value,
      blur_text: el("edBlurText").value
    };
  }
  function needClip() {
    if (!state.token) {
      setStatus("Pehle clip open karo (Step 1).", "error");
      return true;
    }
    return false;
  }

  function openClip() {
    var fd = new FormData();
    var file = el("edFile").files[0];
    if (file) fd.append("file", file);
    else if (el("edSaved").value) fd.append("saved_video", el("edSaved").value);
    else { setStatus("Clip file chuno ya saved video chuno.", "error"); return; }
    busy(true); setStatus("Clip khul rahi hai...");
    fetch("/api/editor/open", { method: "POST", body: fd })
      .then(function (r) { return r.json(); })
      .then(function (d) {
        busy(false);
        if (d.error) { setStatus(d.error, "error"); return; }
        state.token = d.token; state.duration = d.duration;
        persist();
        el("edPlayer").src = d.video_url;
        el("edPlayer").hidden = false;
        el("edClipInfo").textContent =
          d.name + " — " + d.duration.toFixed(1) + " seconds. Ab edit karo.";
        el("edTrimStart").value = 0; el("edTrimEnd").value = 100;
        trimValues();
        setStatus("Clip tayyar hai. Filter, cuts, captions set karke Preview dabao.");
      })
      .catch(function () { busy(false); setStatus("Clip nahi khuli. Dobara try karo.", "error"); });
  }

  el("edOpenBtn").addEventListener("click", openClip);
  var drop = el("edDrop");
  ["dragover", "dragenter"].forEach(function (ev) {
    drop.addEventListener(ev, function (e) { e.preventDefault(); });
  });
  drop.addEventListener("drop", function (e) {
    e.preventDefault();
    if (e.dataTransfer.files.length) {
      el("edFile").files = e.dataTransfer.files;
      openClip();
    }
  });
  ["edTrimStart", "edTrimEnd"].forEach(function (id) {
    el(id).addEventListener("input", trimValues);
  });

  el("edTranscribeBtn").addEventListener("click", function () {
    if (needClip()) return;
    var fd = new FormData();
    fd.append("token", state.token);
    busy(true); setStatus("");
    fetch("/api/editor/transcribe", { method: "POST", body: fd })
      .then(function (r) { return r.json(); })
      .then(function (d) {
        if (d.error) { busy(false); setStatus(d.error, "error"); return; }
        listen(d.job_id, function (result) {
          el("edTranscript").value = result.transcript || "";
          el("edCaptionsOn").checked = true;
          setStatus("Captions tayyar hain. Text check karke Preview dabao.");
        });
      })
      .catch(function () { busy(false); setStatus("Captions nahi bane. Dobara try karo.", "error"); });
  });
  el("edSaveTextBtn").addEventListener("click", function () {
    if (needClip()) return;
    postJson("/api/transcript", {
      token: state.token, transcript: el("edTranscript").value
    }).then(function (d) {
      setStatus(d.message || d.error || "Caption text save ho gaya.");
    });
  });
  el("edPhoto").addEventListener("change", function () {
    var file = el("edPhoto").files[0];
    if (!file) return;
    var fd = new FormData(); fd.append("file", file);
    fetch("/api/photo", { method: "POST", body: fd })
      .then(function (r) { return r.json(); })
      .then(function (d) {
        if (d.error) { el("edPhotoStatus").textContent = d.error; return; }
        state.photoId = d.photo_id; persist();
        el("edPhotoStatus").textContent = "Photo lag gayi: " + d.name;
      });
  });
  el("edPreviewBtn").addEventListener("click", function () {
    if (needClip()) return;
    busy(true); setStatus("Preview ban raha hai...");
    postJson("/api/preview", editPayload())
      .then(function (d) {
        busy(false);
        if (d.error) { setStatus(d.error, "error"); return; }
        el("edPlayer").src = d.preview_url;
        el("edPlayer").hidden = false;
        el("edPlayer").play();
        setStatus(d.note || "Preview tayyar hai.");
      })
      .catch(function () { busy(false); setStatus("Preview nahi bana. Dobara try karo.", "error"); });
  });
  el("edExportBtn").addEventListener("click", function () {
    if (needClip()) return;
    var body = editPayload();
    body.clip_indexes = [0];
    body.platform = el("edPlatform").value;
    body.video_size = el("edSize").value;
    body.cover_tick = el("edCover").checked;
    body.photo_id = state.photoId || null;
    body.photo_side = "Left";
    body.meme_tick = el("edMemeTick").checked;
    body.meme_choice = el("edMeme").value;
    busy(true); setStatus("Export ho raha hai...");
    postJson("/api/export", body)
      .then(function (d) {
        busy(false);
        if (d.error) { setStatus(d.error, "error"); return; }
        el("edResult").hidden = false;
        el("edResultVideo").src = d.video_url;
        el("edMp4").href = d.video_url;
        el("edSrt").hidden = !d.srt_url;
        if (d.srt_url) el("edSrt").href = d.srt_url;
        el("edCoverLink").hidden = !d.cover_url;
        if (d.cover_url) el("edCoverLink").href = d.cover_url;
        el("edTitles").value = d.titles || "";
        setStatus(d.status || "Export tayyar hai.");
      })
      .catch(function () { busy(false); setStatus("Export nahi hua. Dobara try karo.", "error"); });
  });

  /* Config-driven options + saved videos + memes + music. */
  fetch("/api/config").then(function (r) { return r.json(); })
    .then(function (cfg) {
      function fill(id, values) {
        var sel = el(id);
        (values || []).forEach(function (v) {
          var o = document.createElement("option");
          o.value = v; o.textContent = v; sel.appendChild(o);
        });
      }
      fill("edCaptionStyle", cfg.caption_styles); el("edCaptionStyle").value="punchy big (3 words)";
      fill("edPlatform", cfg.platforms);
      fill("edSize", cfg.video_sizes);
      (cfg.builtin_music || []).forEach(function (t) {
        var o = document.createElement("option");
        o.value = "builtin:" + t.id;
        o.textContent = t.title || t.id;
        el("edMusic").appendChild(o);
      });
    }).catch(function () { /* defaults stay */ });
  fetch("/api/editor/saved-videos").then(function (r) { return r.json(); })
    .then(function (d) {
      (d.videos || []).forEach(function (name) {
        var o = document.createElement("option");
        o.value = name; o.textContent = name;
        el("edSaved").appendChild(o);
      });
    }).catch(function () { /* none */ });
  fetch("/api/memes").then(function (r) { return r.json(); })
    .then(function (d) {
      (d.memes || []).forEach(function (name) {
        var o = document.createElement("option");
        o.value = name; o.textContent = name;
        el("edMeme").appendChild(o);
      });
    }).catch(function () { /* none */ });

  /* Handoff: /editor?saved_video=name opens it directly. */
  var params = new URLSearchParams(location.search);
  if (params.get("saved_video")) {
    el("edSaved").value = params.get("saved_video");
    setTimeout(openClip, 300);
  } else if (state.token) {
    el("edClipInfo").textContent =
      "Pichli clip wapas mil gayi (" +
      (state.duration || 0).toFixed(1) + " seconds). Edit jaari rakho.";
    trimValues();
  }
})();
