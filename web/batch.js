/* Shorts Maker — Batch / Create / History pages.
   One shared script; each page wires only its own controls.
   Plain fetch / EventSource, no frameworks, no emojis.
   Same design tokens as the main page (style.css). */

(function () {
  "use strict";

  /* ---------- Helpers ---------- */

  function el(id) { return document.getElementById(id); }

  function setStatus(box, message, kind) {
    if (!box) return;
    box.textContent = message || "";
    box.classList.remove("error", "success");
    if (kind) box.classList.add(kind);
  }

  function scoreBadgeClass(score) {
    return score >= 50 ? "score-high" : score >= 25 ? "score-mid" : "score-low";
  }

  function bestClipIndex(clips) {
    var best = -1;
    var bestScore = -1;
    (clips || []).forEach(function (clip, i) {
      var score = Number(clip.score) || 0;
      if (score > bestScore) { bestScore = score; best = i; }
    });
    return best;
  }

  /* ---------- State ---------- */

  // Videos currently shown in the results table. Each entry:
  // {name, clips, token, status, error}. Set by a batch run or by
  // loading a saved project from the history table.
  var batchVideos = [];
  var eventSource = null;
  var batchFiles = [];

  /* ---------- Fallback config (used only if GET /api/config fails) ---------- */

  var fallbackConfig = {
    platforms: ["YouTube Shorts", "Instagram Reels", "TikTok", "Facebook Reels"],
    platform_rules: {
      "YouTube Shorts": { max_seconds: 300 },
      "Instagram Reels": { max_seconds: 300 },
      "TikTok": { max_seconds: 300 },
      "Facebook Reels": { max_seconds: 300 }
    },
    clip_durations: ["15 seconds", "30 seconds", "60 seconds", "90 seconds", "120 seconds (2 minutes)", "180 seconds (3 minutes)", "Custom"],
    transcribe_models: ["Auto - smart (recommended)",
      "Fast - tiny (fastest, less accurate)",
      "Balanced - base (fast)",
      "Accurate - small (best for Urdu, slowest)"],
    caption_styles: ["yellow highlight", "white", "green",
      "pink highlight", "orange highlight", "blue highlight",
      "cyan highlight", "red highlight", "yellow all"],
    word_by_word_captions: false
  };

  var config = fallbackConfig;

  function currentPlatform() {
    var select = el("platform");
    return (select && select.value) || "YouTube Shorts";
  }

  function val(id, fallback) {
    var node = el(id);
    return node ? node.value : fallback;
  }

  function fillSelect(select, values, selectedValue) {
    if (!select) return;
    select.textContent = "";
    values.forEach(function (value) {
      var option = document.createElement("option");
      option.value = value;
      option.textContent = value;
      if (value === selectedValue) option.selected = true;
      select.appendChild(option);
    });
  }

  function updatePlatformRules() {
    if (!el("platformRules")) return;
    var rules = (config.platform_rules || {})[currentPlatform()];
    el("platformRules").textContent = rules && rules.max_seconds
      ? "Clips up to " + rules.max_seconds + " seconds for " + currentPlatform() + "."
      : "";
  }

  function loadConfig() {
    fetch("/api/config")
      .then(function (res) {
        if (!res.ok) throw new Error("config failed");
        return res.json();
      })
      .then(function (data) { config = data; applyConfig(); })
      .catch(function () { applyConfig(); });
  }

  function applyConfig() {
    fillSelect(el("platform"), config.platforms || fallbackConfig.platforms, "YouTube Shorts");
    fillSelect(el("clipDuration"), config.clip_durations || fallbackConfig.clip_durations, "30 seconds");
    fillSelect(el("transcribeModel"), config.transcribe_models || fallbackConfig.transcribe_models,
      "Auto - smart (recommended)");
    updatePlatformRules();
    var styles = (config.caption_styles || fallbackConfig.caption_styles).slice();
    if (config.word_by_word_captions && styles.indexOf("Word by word") === -1) {
      styles.push("Word by word");
    }
    fillSelect(el("captionStyle"), styles, "yellow highlight");
    fillSelect(el("topicCaptionStyle"), styles, "yellow highlight");
  }

  /* ---------- File picker ---------- */

  function showFileNames() {
    if (!batchFiles.length) {
      el("fileNameLine").textContent = "";
      el("dropText").textContent = "Drop video files here or click to upload";
      return;
    }
    el("dropText").textContent = batchFiles.length + " video" + (batchFiles.length > 1 ? "s" : "") + " selected";
    el("fileNameLine").textContent = batchFiles.map(function (f) { return f.name; }).join(", ");
  }

  function setFiles(fileList) {
    batchFiles = Array.prototype.slice.call(fileList || []);
    showFileNames();
  }

  function initDropArea() {
    var dropArea = el("dropArea");
    var input = el("batchInput");
    dropArea.addEventListener("click", function () { input.click(); });
    dropArea.addEventListener("keydown", function (event) {
      if (event.key === "Enter" || event.key === " ") { event.preventDefault(); input.click(); }
    });
    input.addEventListener("change", function () { setFiles(input.files); });
    ["dragenter", "dragover"].forEach(function (name) {
      dropArea.addEventListener(name, function (event) {
        event.preventDefault();
        dropArea.classList.add("drag-over");
      });
    });
    ["dragleave", "drop"].forEach(function (name) {
      dropArea.addEventListener(name, function (event) {
        event.preventDefault();
        dropArea.classList.remove("drag-over");
      });
    });
    dropArea.addEventListener("drop", function (event) {
      if (event.dataTransfer && event.dataTransfer.files) setFiles(event.dataTransfer.files);
    });
  }

  /* ---------- Progress ---------- */

  function showProgress(progress, stage) {
    el("progressWrap").hidden = false;
    var pct = Math.max(0, Math.min(100, Math.round(progress * 100)));
    el("progressFill").style.width = pct + "%";
    el("progressBar").setAttribute("aria-valuenow", String(pct));
    if (stage !== undefined && stage !== null) el("progressStage").textContent = stage;
  }

  function hideProgress() { el("progressWrap").hidden = true; }

  function closeEventSource() {
    if (eventSource) { eventSource.close(); eventSource = null; }
  }

  /* ---------- Batch run ---------- */

  function runBatch() {
    if (!batchFiles.length) {
      setStatus(el("statusBox"), "Select at least one video file first.", "error");
      return;
    }
    closeEventSource();
    setStatus(el("statusBox"), "Running batch. Each video is processed in turn.");
    el("runBatchBtn").disabled = true;
    showProgress(0.02, "Starting...");

    var form = new FormData();
    batchFiles.forEach(function (file) { form.append("files", file); });
    form.append("platform", currentPlatform());
    form.append("clip_duration", el("clipDuration").value);
    form.append("custom_duration", "");
    form.append("transcribe_model", el("transcribeModel").value);
    form.append("skip_transcription", el("skipTranscription").checked ? "true" : "false");
    form.append("language", "auto");
    form.append("captions_on", "false");

    fetch("/api/batch", { method: "POST", body: form })
      .then(function (res) {
        if (!res.ok) throw new Error("Batch failed (HTTP " + res.status + ").");
        return res.json();
      })
      .then(function (data) {
        if (data.error) throw new Error(data.error);
        if (!data.job_id) throw new Error("Batch failed: no job id returned.");
        listenForJobEvents(data.job_id);
      })
      .catch(function (err) {
        el("runBatchBtn").disabled = false;
        hideProgress();
        setStatus(el("statusBox"), err.message || "Batch failed. Try again.", "error");
      });
  }

  // Polling fallback: if the event stream drops during a long
  // job, keep checking the job status instead of declaring
  // failure while it is still running (Haroon 2026-12-13).
  function pollJob(jobId, handler, onGiveUp, tries) {
    fetch("/api/jobs/" + encodeURIComponent(jobId))
      .then(function (res) { return res.json(); })
      .then(function (data) {
        handler(data);
        if (!data.done) {
          setTimeout(function () {
            pollJob(jobId, handler, onGiveUp, 0);
          }, 2000);
        }
      })
      .catch(function () {
        if (tries < 15) {
          setTimeout(function () {
            pollJob(jobId, handler, onGiveUp, tries + 1);
          }, 2000);
        } else {
          onGiveUp();
        }
      });
  }

  function stageWithElapsed(data) {
    var stage = data.stage || "";
    if (typeof data.progress === "number") {
      stage += " - " + Math.round(data.progress * 100) + "%";
    }
    if (typeof data.elapsed === "number" && data.elapsed >= 5) {
      var m = Math.floor(data.elapsed / 60);
      var s = data.elapsed % 60;
      stage += " (" + m + ":" + (s < 10 ? "0" : "") + s + " elapsed";
      if (typeof data.eta === "number" && data.eta >= 10) {
        stage += ", takreeban " + Math.max(1, Math.round(data.eta / 60)) +
          " min baaki";
      }
      stage += ")";
    }
    return stage;
  }

  function listenForJobEvents(jobId) {
    eventSource = new EventSource("/api/jobs/" + encodeURIComponent(jobId) + "/events");
    eventSource.onmessage = function (event) {
      var data;
      try { data = JSON.parse(event.data); } catch (e) { return; }
      handleBatchJobData(data);
    };
    eventSource.onerror = function () {
      closeEventSource();
      pollJob(jobId, handleBatchJobData, function () {
        el("runBatchBtn").disabled = false;
        hideProgress();
        setStatus(el("statusBox"), "Lost connection to the server. Try again.", "error");
      }, 0);
    };
  }

  function handleBatchJobData(data) {
      if (data.done) {
        closeEventSource();
        el("runBatchBtn").disabled = false;
        hideProgress();
        if (data.error) {
          setStatus(el("statusBox"), data.error, "error");
          return;
        }
        if (data.result) {
          renderBatchResults(data.result.videos || []);
          refreshHistory();
        }
        return;
      }
      if (typeof data.progress === "number") {
        showProgress(data.progress, stageWithElapsed(data));
      } else if (data.stage) {
        el("progressStage").textContent = stageWithElapsed(data);
      }
  }

  /* ---------- Batch results ---------- */

  function renderBatchResults(videos) {
    batchVideos = videos || [];
    var body = el("resultsBody");
    body.textContent = "";
    el("exportsWrap").hidden = true;
    el("exportsList").textContent = "";
    el("exportsNote").textContent = "";
    if (!batchVideos.length) {
      el("resultsEmpty").hidden = false;
      el("resultsTableWrap").hidden = true;
      el("exportAllRow").hidden = true;
      return;
    }
    el("resultsEmpty").hidden = true;
    el("resultsTableWrap").hidden = false;
    var anyOk = false;
    batchVideos.forEach(function (video, i) {
      var clips = video.clips || [];
      var ok = Boolean(video.token) && clips.length > 0;
      if (ok) anyOk = true;
      var best = bestClipIndex(clips);
      var bestScore = best >= 0 ? Number(clips[best].score) || 0 : 0;

      var tr = document.createElement("tr");

      var tdName = document.createElement("td");
      tdName.textContent = video.name || "Video " + (i + 1);
      tr.appendChild(tdName);

      var tdCount = document.createElement("td");
      tdCount.textContent = String(clips.length);
      tr.appendChild(tdCount);

      var tdScore = document.createElement("td");
      if (ok) {
        var badge = document.createElement("span");
        badge.className = "score-badge " + scoreBadgeClass(bestScore);
        badge.textContent = String(Math.round(bestScore));
        tdScore.appendChild(badge);
      } else {
        tdScore.textContent = "-";
      }
      tr.appendChild(tdScore);

      var tdStatus = document.createElement("td");
      var statusBadge = document.createElement("span");
      statusBadge.className = "status-badge " + (ok ? "status-ok" : "status-failed");
      statusBadge.textContent = ok ? "Done" : "Failed";
      tdStatus.appendChild(statusBadge);
      if (!ok && video.error) {
        var err = document.createElement("div");
        err.className = "hint";
        err.textContent = video.error;
        tdStatus.appendChild(err);
      }
      tr.appendChild(tdStatus);

      var tdExport = document.createElement("td");
      var btn = document.createElement("button");
      btn.type = "button";
      btn.className = "btn btn-secondary";
      btn.textContent = "Export best clip";
      btn.disabled = !ok;
      btn.addEventListener("click", function () { exportBest(i, btn); });
      tdExport.appendChild(btn);
      tr.appendChild(tdExport);

      body.appendChild(tr);
    });
    el("exportAllRow").hidden = !anyOk;
    var done = batchVideos.filter(function (v) { return v.token && (v.clips || []).length > 0; }).length;
    var failed = batchVideos.length - done;
    setStatus(el("statusBox"),
      "Batch finished: " + done + " video" + (done === 1 ? "" : "s") + " done"
      + (failed ? ", " + failed + " failed." : "."),
      failed ? "error" : "success");
  }

  /* ---------- Export (best clip) ---------- */

  function musicSettings() {
    if (!el("musicTick")) {
      return { musicTick: false, musicId: null, musicVolume: 0.15 };
    }
    var ticked = el("musicTick").checked;
    var musicId = el("musicSelect").value || null;
    if (ticked && !musicId) {
      return { error: "Tick the music box only after choosing a music file below, or untick it." };
    }
    var volume = parseFloat(el("musicVolume").value);
    if (isNaN(volume)) volume = 0.15;
    volume = Math.max(0.05, Math.min(0.30, volume));
    return { musicTick: ticked, musicId: ticked ? musicId : null, musicVolume: volume };
  }

  function updateMusicVolumeLabel() {
    if (!el("musicVolume")) return;
    var volume = parseFloat(el("musicVolume").value);
    if (isNaN(volume)) volume = 0.15;
    el("musicVolumeValue").textContent = volume.toFixed(2);
  }

  function updateMusicPreview() {
    if (!el("musicSelect")) return;
    var name = el("musicSelect").value || "";
    var audio = el("musicPreview");
    if (!name) {
      audio.removeAttribute("src");
      audio.hidden = true;
      el("musicPreviewHint").textContent = "Choose a saved music file above to listen before export.";
      return;
    }
    audio.src = "/api/music/preview?name=" + encodeURIComponent(name);
    audio.hidden = false;
    el("musicPreviewHint").textContent = "Preview: " + name + ". The volume slider sets how loud it sits under your voice in the export.";
  }

  function exportBest(index, button) {
    var video = batchVideos[index];
    if (!video || !video.token) return;
    var best = bestClipIndex(video.clips || []);
    if (best < 0) return;
    var music = musicSettings();
    if (music.error) {
      setStatus(el("statusBox"), music.error, "error");
      return;
    }
    if (button) button.disabled = true;
    setStatus(el("statusBox"), "Exporting best clip of " + (video.name || "") + "...");
    fetch("/api/export", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        token: video.token,
        clip_indexes: [best],
        captions_on: el("batchCaptions").checked,
        caption_style: el("captionStyle").value || "yellow highlight",
        clip_speed: parseFloat(el("clipSpeed").value) || 1,
        fade_in_out: el("fadeToggle").checked,
        platform: currentPlatform(),
        photo_side: "Left",
        meme_tick: false,
        meme_choice: "",
        cover_tick: false,
        video_size: "9:16 Reel - 1080x1920",
        music_tick: music.musicTick,
        music_id: music.musicId,
        music_volume: music.musicVolume
      })
    })
      .then(function (res) { return res.json(); })
      .then(function (data) {
        if (button) button.disabled = false;
        if (data.error) {
          setStatus(el("statusBox"), data.error, "error");
          return;
        }
        addExportLink(video.name || "", data.video_url);
        setStatus(el("statusBox"), data.status || "Exported.", "success");
      })
      .catch(function (err) {
        if (button) button.disabled = false;
        setStatus(el("statusBox"), err.message || "Export failed.", "error");
      });
  }

  function addExportLink(videoName, videoUrl) {
    el("exportsWrap").hidden = false;
    var li = document.createElement("li");
    var a = document.createElement("a");
    a.href = videoUrl;
    a.download = "";
    a.textContent = "Download best clip - " + videoName;
    li.appendChild(a);
    el("exportsList").appendChild(li);
  }

  function exportAllBest() {
    var music = musicSettings();
    if (music.error) {
      setStatus(el("statusBox"), music.error, "error");
      return;
    }
    var targets = [];
    batchVideos.forEach(function (video, i) {
      if (video.token && (video.clips || []).length > 0) targets.push(i);
    });
    if (!targets.length) {
      setStatus(el("statusBox"), "No successful videos to export.", "error");
      return;
    }
    el("exportAllBtn").disabled = true;
    setStatus(el("statusBox"), "Exporting best clip of " + targets.length + " videos...");
    var done = 0;
    var failed = 0;
    var chain = Promise.resolve();
    targets.forEach(function (index) {
      chain = chain.then(function () {
        return exportBestPromise(index, music);
      }).then(function (ok) {
        if (ok) done += 1; else failed += 1;
      });
    });
    chain.then(function () {
      el("exportAllBtn").disabled = false;
      el("exportsNote").textContent = done + " exported" + (failed ? ", " + failed + " failed." : ".");
      setStatus(el("statusBox"),
        "Export all finished: " + done + " exported" + (failed ? ", " + failed + " failed." : "."),
        failed ? "error" : "success");
    });
  }

  function exportBestPromise(index, music) {
    var video = batchVideos[index];
    var best = bestClipIndex(video.clips || []);
    if (best < 0) return Promise.resolve(false);
    return fetch("/api/export", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        token: video.token,
        clip_indexes: [best],
        captions_on: el("batchCaptions").checked,
        caption_style: el("captionStyle").value || "yellow highlight",
        clip_speed: parseFloat(el("clipSpeed").value) || 1,
        fade_in_out: el("fadeToggle").checked,
        platform: currentPlatform(),
        photo_side: "Left",
        meme_tick: false,
        meme_choice: "",
        cover_tick: false,
        video_size: "9:16 Reel - 1080x1920",
        music_tick: music.musicTick,
        music_id: music.musicId,
        music_volume: music.musicVolume
      })
    })
      .then(function (res) { return res.json(); })
      .then(function (data) {
        if (data.error) return false;
        addExportLink(video.name || "", data.video_url);
        return true;
      })
      .catch(function () { return false; });
  }

  /* ---------- Task history ---------- */

  function refreshHistory() {
    if (!el("historyBody")) return;
    fetch("/api/projects")
      .then(function (res) { return res.json(); })
      .then(function (data) { renderHistory(data.projects || []); })
      .catch(function () {
        setStatus(el("historyStatus"), "Could not load saved projects.", "error");
      });
  }

  function renderHistory(projects) {
    var body = el("historyBody");
    body.textContent = "";
    setStatus(el("historyStatus"), "");
    if (!projects.length) {
      el("historyEmpty").hidden = false;
      el("historyTableWrap").hidden = true;
      return;
    }
    el("historyEmpty").hidden = true;
    el("historyTableWrap").hidden = false;
    projects.forEach(function (project) {
      var tr = document.createElement("tr");

      var tdName = document.createElement("td");
      tdName.textContent = project.name || "";
      tr.appendChild(tdName);

      var tdSaved = document.createElement("td");
      tdSaved.textContent = project.saved_at || "-";
      tr.appendChild(tdSaved);

      var tdClips = document.createElement("td");
      tdClips.textContent = String(project.clips === undefined ? "" : project.clips);
      tr.appendChild(tdClips);

      var tdPlatform = document.createElement("td");
      tdPlatform.textContent = project.platform || "-";
      tr.appendChild(tdPlatform);

      var tdActions = document.createElement("td");
      var loadBtn = document.createElement("button");
      loadBtn.type = "button";
      loadBtn.className = "btn btn-secondary";
      loadBtn.textContent = "Load";
      loadBtn.addEventListener("click", function () { loadProject(project.name, loadBtn); });
      tdActions.appendChild(loadBtn);
      var delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "btn btn-secondary";
      delBtn.textContent = "Delete";
      delBtn.addEventListener("click", function () { deleteProject(project.name); });
      tdActions.appendChild(delBtn);
      tr.appendChild(tdActions);

      body.appendChild(tr);
    });
  }

  function loadProject(name, button) {
    if (!el("batch-title")) {
      try { sessionStorage.setItem("sm-load-project", name); } catch (e) {}
      window.location.href = "/batch";
      return;
    }
    if (button) button.disabled = true;
    setStatus(el("historyStatus"), "Loading " + name + "...");
    fetch("/api/projects/" + encodeURIComponent(name) + "/load", { method: "POST" })
      .then(function (res) { return res.json(); })
      .then(function (data) {
        if (button) button.disabled = false;
        if (data.error) {
          setStatus(el("historyStatus"), data.error, "error");
          return;
        }
        setStatus(el("historyStatus"), data.status || "Loaded.", "success");
        renderBatchResults([{
          name: data.video_name || name,
          clips: data.clips || [],
          token: data.token,
          status: data.status || "",
          error: null
        }]);
        var title = document.getElementById("batch-title");
        if (title) title.scrollIntoView();
      })
      .catch(function (err) {
        if (button) button.disabled = false;
        setStatus(el("historyStatus"), err.message || "Load failed.", "error");
      });
  }

  function deleteProject(name) {
    setStatus(el("historyStatus"), "Deleting " + name + "...");
    fetch("/api/projects/" + encodeURIComponent(name), { method: "DELETE" })
      .then(function (res) { return res.json(); })
      .then(function (data) {
        setStatus(el("historyStatus"), data.message || "Deleted.", "success");
        renderHistory(data.projects || []);
      })
      .catch(function (err) {
        setStatus(el("historyStatus"), err.message || "Delete failed.", "error");
      });
  }

  /* ---------- Background music ---------- */

  function refreshMusic() {
    if (!el("musicSelect")) return;
    fetch("/api/music")
      .then(function (res) { return res.json(); })
      .then(function (data) { renderMusic(data.music || []); })
      .catch(function () {
        if (el("musicEmpty")) {
          el("musicEmpty").textContent = "Could not load saved music.";
        }
      });
  }

  function renderMusic(names) {
    var select = el("musicSelect");
    select.textContent = "";
    if (!names.length) {
      el("musicEmpty").textContent = "No music saved yet. Upload a file above first.";
      el("musicTick").checked = false;
      updateMusicPreview();
      return;
    }
    el("musicEmpty").textContent = "";
    names.forEach(function (name) {
      var option = document.createElement("option");
      option.value = name;
      option.textContent = name;
      select.appendChild(option);
    });
    updateMusicPreview();
  }

  function uploadMusic() {
    var file = el("musicInput").files[0];
    if (!file) {
      el("musicStatus").textContent = "Choose a music file first.";
      return;
    }
    el("uploadMusicBtn").disabled = true;
    el("musicStatus").textContent = "Saving " + file.name + "...";
    var form = new FormData();
    form.append("file", file);
    fetch("/api/music", { method: "POST", body: form })
      .then(function (res) { return res.json(); })
      .then(function (data) {
        el("uploadMusicBtn").disabled = false;
        if (data.error) {
          el("musicStatus").textContent = data.error;
          return;
        }
        el("musicStatus").textContent = "Saved: " + (data.name || file.name);
        renderMusic(data.music || []);
        if (data.name) el("musicSelect").value = data.name;
        updateMusicPreview();
      })
      .catch(function (err) {
        el("uploadMusicBtn").disabled = false;
        el("musicStatus").textContent = err.message || "Upload failed.";
      });
  }

  /* ---------- Voiceover (second page only) ---------- */

  var topicEventSource = null;
  var currentDraftId = null;

  function loadVoices() {
    fetch("/api/voices")
      .then(function (res) { return res.json(); })
      .then(function (data) {
        [el("voVoice"), el("topicVoice")].forEach(function (select) {
          if (!select) return;
          select.textContent = "";
          (data.voices || []).forEach(function (voice) {
            var option = document.createElement("option");
            option.value = voice.name;
            option.textContent = voice.label + " (" + voice.name + ")";
            select.appendChild(option);
          });
        });
        // Role voice dropdowns: Auto (recommended) + every voice.
        document.querySelectorAll("select[data-role]").forEach(
          function (select) {
            select.textContent = "";
            var auto = document.createElement("option");
            auto.value = "auto";
            auto.textContent = "Auto (recommended)";
            select.appendChild(auto);
            (data.voices || []).forEach(function (voice) {
              var option = document.createElement("option");
              option.value = voice.name;
              option.textContent = voice.label;
              select.appendChild(option);
            });
          });
      })
      .catch(function () {
        // Dropdowns stay empty; the server validates the voice anyway.
      });
  }

  function roleVoices() {
    var picked = {};
    document.querySelectorAll("select[data-role]").forEach(
      function (select) {
        if (select.value && select.value !== "auto") {
          picked[select.getAttribute("data-role")] = select.value;
        }
      });
    return picked;
  }

  var ROLE_SAMPLES = {
    child: "[Child] Papa, look at this! This is so much fun!",
    man: "[Man] Come here, beta. Let me show you how it works.",
    old_man: "[Old Man] Listen to me, beta. Patience always wins.",
    woman: "[Woman] Food is ready, everyone. Come and eat."
  };
  var ROLE_SAMPLES_UR = {
    child: "[Bacha] Papa, ye dekho! Kitna maza aa raha hai!",
    man: "[Aadmi] Idhar aao beta, main tumhein samjhata hun.",
    old_man: "[Budha] Meri baat suno beta, sabar hamesha jeet-ta hai.",
    woman: "[Aurat] Khana tayyar hai, sab aa kar kha lo."
  };

  var ROLE_SAMPLES_DE = {
    child: "[Kind] Papa, schau mal! Das macht so viel Spa\u00df!",
    man: "[Mann] Komm her, mein Sohn. Ich zeige dir, wie es geht.",
    old_man: "[Alter Mann] H\u00f6r mir zu. Geduld gewinnt immer.",
    woman: "[Frau] Das Essen ist fertig, alle kommen an den Tisch."
  };

  function listenRole(role, btn) {
    btn.disabled = true;
    // Explicit dropdown choice wins: sample language follows the
    // selected voice, so changing the option is clearly audible
    // (Haroon 2026-12-14: change karne par koi change nahi aata).
    var select = document.querySelector(
      'select[data-role="' + role + '"]');
    var picked = select ? select.value : "auto";
    var narrator = el("topicVoice") ? el("topicVoice").value : "";
    var pickedVoice = picked !== "auto" ? picked : narrator;
    var sample = pickedVoice.indexOf("de-") === 0
      ? (ROLE_SAMPLES_DE[role] || ROLE_SAMPLES_DE.man)
      : pickedVoice.indexOf("ur-") === 0
        ? (ROLE_SAMPLES_UR[role] || ROLE_SAMPLES_UR.man)
        : (ROLE_SAMPLES[role] || ROLE_SAMPLES.man);
    var pickedLabel = select && select.selectedIndex >= 0
      ? select.options[select.selectedIndex].textContent : picked;
    fetch("/api/voiceover", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        script: sample,
        voice: el("topicVoice").value,
        role_voices: roleVoices(),
        voice_style: el("voiceStyle") ? el("voiceStyle").value : "normal"
      })
    })
      .then(function (res) { return res.json(); })
      .then(function (data) {
        btn.disabled = false;
        if (data.error) {
          setStatus(el("topicStatus"), data.error, "error");
          return;
        }
        var audio = el("roleSampleAudio");
        audio.src = data.audio_url + "?v=" + Date.now();
        setStatus(el("topicStatus"),
          "Playing " + role.replace("_", " ") + " voice: " +
          pickedLabel, "success");
        audio.hidden = false;
        audio.play();
      })
      .catch(function (err) {
        btn.disabled = false;
        setStatus(el("topicStatus"),
          err.message || "Voice sample failed.", "error");
      });
  }

  function generateVoiceover() {
    var script = el("voScript").value.trim();
    if (!script) {
      setStatus(el("voStatus"), "Write a script first.", "error");
      return;
    }
    el("generateVoBtn").disabled = true;
    el("voAudio").hidden = true;
    setStatus(el("voStatus"), "Generating voiceover (free Edge TTS, needs internet)...");
    fetch("/api/voiceover", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ script: script, voice: el("voVoice").value, role_voices: roleVoices(), voice_style: el("voiceStyle") ? el("voiceStyle").value : "normal" })
    })
      .then(function (res) { return res.json(); })
      .then(function (data) {
        el("generateVoBtn").disabled = false;
        if (data.error) {
          setStatus(el("voStatus"), data.error, "error");
          return;
        }
        var audio = el("voAudio");
        audio.src = data.audio_url + "?v=" + Date.now();
        audio.hidden = false;
        var secs = Math.round(Number(data.duration) || 0);
        setStatus(el("voStatus"),
          "Voiceover ready (" + secs + " seconds). Listen below.",
          "success");
      })
      .catch(function (err) {
        el("generateVoBtn").disabled = false;
        setStatus(el("voStatus"), err.message || "Voiceover failed.", "error");
      });
  }

  /* ---------- Topic video (second page only) ---------- */

  function showTopicProgress(progress, stage) {
    el("topicProgressWrap").hidden = false;
    var pct = Math.max(0, Math.min(100, Math.round(progress * 100)));
    el("topicProgressFill").style.width = pct + "%";
    el("topicProgressBar").setAttribute("aria-valuenow", String(pct));
    if (stage !== undefined && stage !== null) el("topicProgressStage").textContent = stage;
  }


  function copyText(text, btn) {
    function done() { if (btn) btn.textContent = "Copied"; }
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(done, function () {});
    } else {
      var area = document.createElement("textarea");
      area.value = text;
      document.body.appendChild(area);
      area.select();
      try { document.execCommand("copy"); } catch (e) {}
      area.remove();
      done();
    }
  }

  function renderImagePrompts(box, prompts) {
    box.innerHTML = "";
    (prompts || []).forEach(function (prompt, i) {
      var wrap = document.createElement("div");
      wrap.className = "field";
      var label = document.createElement("label");
      label.textContent = "Scene " + (i + 1) + " image prompt";
      var area = document.createElement("textarea");
      area.rows = 3;
      area.readOnly = true;
      area.value = prompt;
      var btn = document.createElement("button");
      btn.type = "button";
      btn.className = "btn btn-secondary";
      btn.textContent = "Copy prompt " + (i + 1);
      btn.addEventListener("click", function () {
        copyText(prompt, btn);
      });
      wrap.appendChild(label);
      wrap.appendChild(area);
      wrap.appendChild(btn);
      box.appendChild(wrap);
    });
    if ((prompts || []).length > 1) {
      var all = document.createElement("button");
      all.type = "button";
      all.className = "btn btn-secondary";
      all.textContent = "Copy all prompts";
      all.addEventListener("click", function () {
        copyText(prompts.map(function (prompt, i) {
          return "Scene " + (i + 1) + ": " + prompt;
        }).join("\n\n"), all);
      });
      box.appendChild(all);
    }
  }

  function updateImageProvider() {
    if (!el("imageProvider")) return;
    var provider = el("imageProvider").value;
    el("cloudflareFields").hidden = provider !== "cloudflare";
    el("openaiFields").hidden = provider !== "openai";
    el("geminiFields").hidden = provider !== "gemini";
  }

  function updateMaterialMode() {
    if (!el("materialMode")) return;
    var mode = el("materialMode").value;
    el("aiImagesBox").hidden = mode !== "ai_images";
    el("cloudflareBox").hidden = mode !== "ai_generate";
    if (mode === "ai_images" || mode === "ai_generate") {
      /* Retention defaults: captions on, word-by-word highlight.
         The user can change both afterwards. */
      el("topicCaptions").checked = true;
      setSelectValue(el("topicCaptionStyle"), "Word by word");
    }
    updateImageProvider();
  }

  function getImagePrompts() {
    var topic = el("topicInput").value.trim();
    if (!topic && !el("topicScript").value.trim()) {
      setStatus(el("topicStatus"), "Write a topic first.", "error");
      return;
    }
    el("getPromptsBtn").disabled = true;
    setStatus(el("topicStatus"), "Making image prompts...");
    var form = new FormData();
    form.append("topic", topic);
    form.append("script", el("topicScript").value.trim());
    form.append("length", el("topicLength").value);
    form.append("llm_provider", el("llmProvider").value);
    form.append("llm_key", el("llmKey").value.trim());
    form.append("image_style", el("imageStyle") ? el("imageStyle").value : "");
    fetch("/api/topic-prompts", { method: "POST", body: form })
      .then(function (res) { return res.json(); })
      .then(function (data) {
        el("getPromptsBtn").disabled = false;
        if (data.error) throw new Error(data.error);
        if (data.script) el("topicScript").value = data.script;
        renderImagePrompts(el("imagePromptsBox"),
                           data.image_prompts || []);
        setStatus(el("topicStatus"),
          (data.prompt_note || "Image prompts ready.")
          + " Make one image per prompt, upload them below, "
          + "then press Generate Topic Video.", "success");
      })
      .catch(function (err) {
        el("getPromptsBtn").disabled = false;
        setStatus(el("topicStatus"),
          err.message || "Image prompts failed.", "error");
      });
  }

  function generateTopicVideo() {
    var topic = el("topicInput").value.trim();
    if (!topic) {
      setStatus(el("topicStatus"), "Write a topic first.", "error");
      return;
    }
    var mode = el("materialMode").value;
    var material = mode === "ai_images"
      ? el("topicImages").files : el("topicMaterial").files;
    if (mode === "ai_images" && !material.length) {
      setStatus(el("topicStatus"),
        "Upload the generated images first. Get the image prompts above if you need them.",
        "error");
      return;
    }
    if (mode === "own" && !material.length) {
      setStatus(el("topicStatus"),
        "Upload your own clips below first.", "error");
      return;
    }
    if (mode === "ai_generate") {
      var provider = el("imageProvider").value;
      if (provider === "cloudflare"
          && (!el("cloudflareAccountId").value.trim()
              || !el("cloudflareToken").value.trim())) {
        setStatus(el("topicStatus"),
          "Add your free Cloudflare account ID and API token, or choose AI images and upload your own images.",
          "error");
        return;
      }
      if (provider === "openai" && !el("openaiKey").value.trim()) {
        setStatus(el("topicStatus"),
          "Add your own OpenAI API key, or choose the free Cloudflare provider.",
          "error");
        return;
      }
      if (provider === "gemini" && !el("geminiKey").value.trim()
          && !(el("llmProvider").value === "gemini"
               && el("llmKey").value.trim())) {
        setStatus(el("topicStatus"),
          "Add your own Gemini API key, or choose the free Cloudflare provider.",
          "error");
        return;
      }
    }
    if (mode === "stock" && !material.length && !el("pixabayKey").value.trim() && !el("coverrKey").value.trim() && !el("pexelsKey").value.trim()) {
      setStatus(el("topicStatus"),
        "No stock key yet. Get a free key: Pixabay - pixabay.com/api/docs (log in, key is shown on the page) or Coverr - coverr.co/developers. Paste it in the Pixabay or Coverr box above, then press Generate again. Or upload your own clips below.",
        "error");
      return;
    }
    el("generateTopicBtn").disabled = true;
    el("topicResult").hidden = true;
    setStatus(el("topicStatus"), "Making your topic video...");
    showTopicProgress(0.02, "Starting...");

    var form = new FormData();
    Array.prototype.forEach.call(material, function (file) {
      form.append("files", file);
    });
    form.append("topic", topic);
    form.append("script", el("topicScript").value.trim());
    form.append("voice", el("topicVoice").value);
    form.append("role_voices", JSON.stringify(roleVoices()));
    form.append("voice_style",
      el("voiceStyle") ? el("voiceStyle").value : "normal");
    form.append("llm_provider", el("llmProvider").value);
    form.append("llm_key", el("llmKey").value.trim());
    form.append("pexels_key", el("pexelsKey").value.trim());
    form.append("pixabay_key", el("pixabayKey").value.trim());
    form.append("coverr_key", el("coverrKey").value.trim());
    form.append("material_mode", mode);
    form.append("cloudflare_account_id",
                el("cloudflareAccountId").value.trim());
    form.append("cloudflare_token", el("cloudflareToken").value.trim());
    form.append("image_provider", el("imageProvider").value);
    form.append("openai_key", el("openaiKey").value.trim());
    form.append("gemini_key", el("geminiKey").value.trim());
    form.append("stock_source", el("stockSource").value);
    form.append("length", el("topicLength").value);
    form.append("captions_on", el("topicCaptions").checked ? "true" : "false");
    form.append("caption_style", el("topicCaptionStyle").value || "yellow highlight");
    form.append("clip_speed", el("topicClipSpeed").value || "1");
    form.append("fade_in_out", el("topicFadeToggle").checked ? "true" : "false");
    form.append("image_style", el("imageStyle") ? el("imageStyle").value : "");

    fetch("/api/topic-video", { method: "POST", body: form })
      .then(function (res) {
        if (!res.ok) return res.json().then(function (data) {
          throw new Error((data && data.error) || ("Topic video failed (HTTP " + res.status + ")."));
        });
        return res.json();
      })
      .then(function (data) {
        if (data.error) throw new Error(data.error);
        if (!data.job_id) throw new Error("Topic video failed: no job id returned.");
        listenForTopicJob(data.job_id);
      })
      .catch(function (err) {
        el("generateTopicBtn").disabled = false;
        el("topicProgressWrap").hidden = true;
        setStatus(el("topicStatus"), err.message || "Topic video failed.", "error");
      });
  }

  function closeTopicEventSource() {
    if (topicEventSource) { topicEventSource.close(); topicEventSource = null; }
  }

  function listenForTopicJob(jobId) {
    topicEventSource = new EventSource("/api/jobs/" + encodeURIComponent(jobId) + "/events");
    topicEventSource.onmessage = function (event) {
      var data;
      try { data = JSON.parse(event.data); } catch (e) { return; }
      handleTopicJobData(data);
    };
    topicEventSource.onerror = function () {
      closeTopicEventSource();
      pollJob(jobId, handleTopicJobData, function () {
        el("generateTopicBtn").disabled = false;
        el("topicProgressWrap").hidden = true;
        setStatus(el("topicStatus"), "Lost connection to the server. Try again.", "error");
      }, 0);
    };
  }

  function handleTopicJobData(data) {
      if (data.done) {
        closeTopicEventSource();
        el("generateTopicBtn").disabled = false;
        el("topicProgressWrap").hidden = true;
        if (data.error) {
          setStatus(el("topicStatus"), data.error, "error");
          return;
        }
        if (data.result) {
          var result = data.result;
          currentDraftId = result.draft_id || null;
          var video = el("topicVideo");
          video.src = result.video_url || "";
          el("topicResult").hidden = false;
          el("topicDownloadRow").hidden = true;
          el("approveTopicBtn").disabled = false;
          var srtLink = el("topicSrtLink");
          if (result.srt_url) {
            srtLink.href = result.srt_url;
            srtLink.parentElement.hidden = false;
          } else {
            srtLink.parentElement.hidden = true;
          }
          el("topicScriptNote").textContent = (result.script_note || "")
            + (result.material_note ? " " + result.material_note : "");
          el("topicScriptBox").textContent = result.script || "";
          el("topicCaptionsBox").textContent = result.captions || "No captions for this draft.";
          renderImagePrompts(el("topicPromptsBox"),
                             result.image_prompts || []);
          el("topicDraftSettings").textContent =
            "Captions: " + (result.caption_style || "yellow highlight")
            + " - Speed: " + (result.clip_speed || 1) + "x"
            + " - Fade: " + (result.fade_in_out ? "on" : "off") + ".";
          setStatus(el("topicStatus"),
            result.status || "Awaiting approval.", "success");
        }
        return;
      }
      if (typeof data.progress === "number") {
        showTopicProgress(data.progress, stageWithElapsed(data));
      } else if (data.stage) {
        el("topicProgressStage").textContent = stageWithElapsed(data);
      }
  }

  /* ---------- Topic draft review + approve ---------- */

  function approveTopicDraft() {
    if (!currentDraftId) return;
    el("approveTopicBtn").disabled = true;
    setStatus(el("topicStatus"), "Approving draft and exporting...");
    fetch("/api/topic-video/approve", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ draft_id: currentDraftId })
    })
      .then(function (res) { return res.json(); })
      .then(function (data) {
        if (data.error) {
          el("approveTopicBtn").disabled = false;
          setStatus(el("topicStatus"), data.error, "error");
          return;
        }
        var link = el("topicDownloadLink");
        link.href = data.video_url || "";
        el("topicDownloadRow").hidden = false;
        setStatus(el("topicStatus"),
          data.status || "Approved. Topic video exported.", "success");
      })
      .catch(function (err) {
        el("approveTopicBtn").disabled = false;
        setStatus(el("topicStatus"), err.message || "Approve failed.", "error");
      });
  }

  function regenerateTopic() {
    generateTopicVideo();
  }

  /* ---------- Settings backup (second page only) ---------- */

  function currentSettings() {
    return {
      platform: currentPlatform(),
      clip_duration: val("clipDuration", "30 seconds"),
      caption_style: val("captionStyle", "yellow highlight"),
      clip_speed: parseFloat(val("clipSpeed", "1")) || 1,
      music_choice: val("musicSelect", ""),
      music_volume: parseFloat(val("musicVolume", "0.15")) || 0.15,
      voice: val("topicVoice", "") || val("voVoice", ""),
      topic_length: val("topicLength", "medium"),
      stock_source: val("stockSource", "auto"),
      fade_in_out: el("fadeToggle") ? el("fadeToggle").checked : true
    };
  }

  function exportSettings() {
    setStatus(el("settingsStatus"), "Preparing settings file...");
    fetch("/api/settings/export", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(currentSettings())
    })
      .then(function (res) {
        if (!res.ok) throw new Error("Export failed (HTTP " + res.status + ").");
        return res.blob();
      })
      .then(function (blob) {
        var url = URL.createObjectURL(blob);
        var a = document.createElement("a");
        a.href = url;
        a.download = "shorts-maker-settings.json";
        document.body.appendChild(a);
        a.click();
        a.remove();
        setTimeout(function () { URL.revokeObjectURL(url); }, 1000);
        setStatus(el("settingsStatus"), "Settings exported. No keys are ever in the file.", "success");
      })
      .catch(function (err) {
        setStatus(el("settingsStatus"), err.message || "Export failed.", "error");
      });
  }

  function importSettingsFile(file) {
    if (!file) return;
    var reader = new FileReader();
    reader.onload = function () {
      var data;
      try { data = JSON.parse(reader.result); }
      catch (e) {
        setStatus(el("settingsStatus"), "That file is not valid JSON.", "error");
        return;
      }
      fetch("/api/settings/import", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(data)
      })
        .then(function (res) { return res.json(); })
        .then(function (result) {
          if (result.error) {
            setStatus(el("settingsStatus"), result.error, "error");
            return;
          }
          applySettings(result.settings || {});
          var ignored = result.ignored || [];
          setStatus(el("settingsStatus"),
            "Settings applied." + (ignored.length ? " Ignored: " + ignored.join(", ") + "." : ""),
            "success");
        })
        .catch(function (err) {
          setStatus(el("settingsStatus"), err.message || "Import failed.", "error");
        });
    };
    reader.readAsText(file);
  }

  function setSelectValue(select, value) {
    if (!select || value === undefined || value === null || value === "") return;
    for (var i = 0; i < select.options.length; i++) {
      if (select.options[i].value === String(value)) {
        select.value = String(value);
        return;
      }
    }
  }

  function applySettings(settings) {
    if (!settings) return;
    if (settings.platform) {
      setSelectValue(el("platform"), settings.platform);
      updatePlatformRules();
    }
    setSelectValue(el("clipDuration"), settings.clip_duration);
    setSelectValue(el("captionStyle"), settings.caption_style);
    setSelectValue(el("topicCaptionStyle"), settings.caption_style);
    if (settings.clip_speed !== undefined) {
      setSelectValue(el("clipSpeed"), settings.clip_speed);
      setSelectValue(el("topicClipSpeed"), settings.clip_speed);
    }
    if (settings.music_choice !== undefined) {
      setSelectValue(el("musicSelect"), settings.music_choice);
      updateMusicPreview();
    }
    if (settings.music_volume !== undefined && el("musicVolume")) {
      el("musicVolume").value = settings.music_volume;
      updateMusicVolumeLabel();
    }
    if (settings.voice) {
      setSelectValue(el("voVoice"), settings.voice);
      setSelectValue(el("topicVoice"), settings.voice);
    }
    setSelectValue(el("topicLength"), settings.topic_length);
    setSelectValue(el("stockSource"), settings.stock_source);
    if (settings.fade_in_out !== undefined) {
      if (el("fadeToggle")) el("fadeToggle").checked = !!settings.fade_in_out;
      if (el("topicFadeToggle")) el("topicFadeToggle").checked = !!settings.fade_in_out;
    }
  }

  /* ---------- Init (page-safe: Batch / Create / History share
     this file, each page only wires the controls it has) ---------- */

  function on(id, event, handler) {
    var node = el(id);
    if (node) node.addEventListener(event, handler);
  }

  on("platform", "change", updatePlatformRules);
  on("runBatchBtn", "click", runBatch);
  on("exportAllBtn", "click", exportAllBest);
  on("uploadMusicBtn", "click", uploadMusic);
  on("musicVolume", "input", updateMusicVolumeLabel);
  on("musicSelect", "change", updateMusicPreview);
  on("batchCaptions", "change", function () {
    el("captionStyle").disabled = !el("batchCaptions").checked;
  });
  on("generateVoBtn", "click", generateVoiceover);
  on("copyRoleTemplateBtn", "click", function () {
    var box = el("roleTemplate");
    if (box) copyText(box.textContent, el("copyRoleTemplateBtn"));
  });
  document.querySelectorAll("button[data-listen-role]").forEach(
    function (btn) {
      btn.addEventListener("click", function () {
        listenRole(btn.getAttribute("data-listen-role"), btn);
      });
    });
  on("generateTopicBtn", "click", generateTopicVideo);
  on("materialMode", "change", updateMaterialMode);
  on("getPromptsBtn", "click", getImagePrompts);
  on("imageProvider", "change", updateImageProvider);
  updateMaterialMode();
  on("approveTopicBtn", "click", approveTopicDraft);
  on("regenerateTopicBtn", "click", regenerateTopic);
  on("exportSettingsBtn", "click", exportSettings);
  on("importSettingsBtn", "click", function () { el("importSettingsInput").click(); });
  on("importSettingsInput", "change", function () {
    importSettingsFile(el("importSettingsInput").files[0]);
    el("importSettingsInput").value = "";
  });
  if (el("dropArea")) initDropArea();
  updateMusicVolumeLabel();
  loadConfig();
  loadVoices();
  refreshHistory();
  refreshMusic();
  // Arrived from History > Load: open that project here.
  try {
    var pendingProject = sessionStorage.getItem("sm-load-project");
    if (pendingProject && el("batch-title")) {
      sessionStorage.removeItem("sm-load-project");
      loadProject(pendingProject, null);
    }
  } catch (e) { /* storage unavailable: nothing to restore */ }
})();
