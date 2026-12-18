/* Shorts Maker — custom frontend logic.
   Plain fetch / EventSource, no frameworks, no emojis.
   All API text is inserted with textContent, never innerHTML. */

(function () {
  "use strict";

  /* ---------- Element helpers ---------- */

  function el(id) { return document.getElementById(id); }

  function setStatus(box, message, kind) {
    box.textContent = message || "";
    box.classList.remove("error", "success");
    if (kind) box.classList.add(kind);
  }

  function setTrackerStep(n) {
    var steps = document.querySelectorAll(".tracker-step");
    steps.forEach(function (s) {
      s.classList.toggle("current", s.getAttribute("data-step") === String(n));
    });
  }

  /* ---------- State ---------- */

  var token = null;          // job token from find-hooks / project load
  var photoId = null;        // photo_id from /api/photo
  // Cover thumbnail: position = fraction through the clip.
  // Regenerate cycles these; the last previewed position is sent
  // with Export so the saved cover JPG matches the preview.
  var coverPositions = [0.5, 0.25, 0.75, 0.1, 0.9];
  var coverPosIndex = 0;
  var coverPosition = coverPositions[0];
  var videoDuration = null;  // seconds, from the chosen video file
  var videoFileName = "";
  var savedVideoId = null;  // downloaded video from /download
                            // (?saved_video=), ready for Find Hooks
  var config = null;
  var eventSource = null;

  /* ---------- Last-project restore (2026-12-11) ---------- */

  // Navigating Main -> Batch/Crop -> Main used to wipe the video and
  // clips table: the page kept no state at all, and the auto-saved
  // project on disk could only come back through a manual Load.
  // Now the project name is remembered in localStorage after Find
  // Hooks (or a manual Load), and the page auto-restores it on load
  // through the existing load endpoint - no re-transcription, the
  // video + clips table come back exactly as they were. Deleting
  // the remembered project forgets the pointer. All guarded: a
  // browser without storage just skips the restore.
  var CURRENT_PROJECT_KEY = "shortsMaker.currentProject";

  function rememberCurrentProject(name) {
    try { if (name) localStorage.setItem(CURRENT_PROJECT_KEY, name); } catch (e) { /* no storage */ }
  }

  function forgetCurrentProject() {
    try { localStorage.removeItem(CURRENT_PROJECT_KEY); } catch (e) { /* no storage */ }
  }

  function currentProjectName() {
    try { return localStorage.getItem(CURRENT_PROJECT_KEY) || ""; } catch (e) { return ""; }
  }

  /* ---------- Fallback config (used only if GET /api/config fails) ---------- */

  var FALLBACK_CONFIG = {
    platforms: ["YouTube Shorts", "Instagram Reels", "TikTok", "Facebook Reels"],
    platform_rules: {
      "YouTube Shorts": { max_seconds: 300, durations: [15, 30, 60, 90, 120, 180, "Custom"], note: "YouTube Shorts: clips up to 300 seconds (5 minutes). 180 = 3 minutes." },
      "Instagram Reels": { max_seconds: 300, durations: [15, 30, 60, 90, 120, 180, "Custom"], note: "Instagram Reels: clips up to 300 seconds (5 minutes). 180 = 3 minutes." },
      "TikTok": { max_seconds: 300, durations: [15, 30, 60, 90, 120, 180, "Custom"], note: "TikTok: clips up to 300 seconds (5 minutes). 180 = 3 minutes." },
      "Facebook Reels": { max_seconds: 300, durations: [15, 30, 60, 90, 120, 180, "Custom"], note: "Facebook Reels: clips up to 300 seconds (5 minutes). 180 = 3 minutes." }
    },
    clip_durations: [15, 30, 60, 90, 120, 180, "Custom"],
    transcribe_models: [
      { id: "auto", label: "Auto - smart (recommended)" },
      { id: "tiny", label: "Fast - tiny (fastest, less accurate)" },
      { id: "base", label: "Balanced - base (fast)" },
      { id: "small", label: "Accurate - small (best for Urdu, slowest)" }
    ],
    video_sizes: [
      "9:16 Reel - 1080x1920",
      "9:16 Small - 720x1280",
      "16:9 Feed - 1920x1080",
      "1:1 Square - 1080x1080",
      "4:5 Portrait - 1080x1350"
    ],
    caption_styles: [
      "yellow highlight", "white", "green", "pink highlight",
      "orange highlight", "blue highlight", "cyan highlight",
      "red highlight", "yellow all"
    ],
    languages: ["auto", "Urdu", "Hindi", "English"],
    safe_zone_guide: "Facebook safe zone: keep text in the top 70% and centre. Bottom 20% is covered by the caption and buttons, right side is covered by Like, Comment and Share."
  };

  /* ---------- Select helpers (config values may be strings or objects) ---------- */

  function optionValue(item) {
    if (item && typeof item === "object") return String(item.id || item.value || item.name);
    return String(item);
  }

  function optionLabel(item) {
    if (item && typeof item === "object") return String(item.label || item.name || item.id || item.value);
    return String(item);
  }

  function fillSelect(select, items, defaultValue) {
    select.textContent = "";
    items.forEach(function (item) {
      var opt = document.createElement("option");
      opt.value = optionValue(item);
      opt.textContent = optionLabel(item);
      select.appendChild(opt);
    });
    if (defaultValue !== undefined && defaultValue !== null) {
      select.value = String(defaultValue);
    }
  }

  function fillDurationSelect(select, durations, defaultValue) {
    select.textContent = "";
    durations.forEach(function (d) {
      var opt = document.createElement("option");
      if (d === "Custom" || String(d).toLowerCase() === "custom") {
        opt.value = "Custom";
        opt.textContent = "Custom";
      } else {
        var secs = parseInt(String(d), 10);
        opt.value = String(secs);
        opt.textContent = secs + " seconds" + (secs >= 120 ? " (" + (secs/60) + " minutes)" : "");
      }
      select.appendChild(opt);
    });
    if (defaultValue !== undefined && defaultValue !== null) {
      select.value = String(defaultValue);
    }
  }

  /* ---------- Platform rules + durations ---------- */

  function currentPlatform() { return el("platform").value; }

  function updatePlatformUI() {
    var name = currentPlatform();
    var rules = config && config.platform_rules ? config.platform_rules[name] : null;
    var rulesLine = el("platformRules");
    if (rules && rules.note) {
      rulesLine.textContent = rules.note;
    } else if (rules && rules.max_seconds) {
      rulesLine.textContent = name + ": clips up to " + rules.max_seconds + " seconds.";
    } else {
      rulesLine.textContent = "";
    }
    var durations = (rules && rules.durations) || (config && config.clip_durations) || FALLBACK_CONFIG.clip_durations;
    var keep = el("clipDuration").value;
    var allowed = durations.map(function (d) { return d === "Custom" ? "Custom" : String(parseInt(String(d), 10)); });
    var next = allowed.indexOf(keep) !== -1 ? keep : (allowed.indexOf("30") !== -1 ? "30" : allowed[0]);
    fillDurationSelect(el("clipDuration"), durations, next);
    updateCustomDurationState();
  }

  function updateCustomDurationState() {
    var isCustom = el("clipDuration").value === "Custom";
    el("customDuration").disabled = !isCustom;
    if (!isCustom) el("customDuration").value = "";
  }

  /* ---------- Completion ---------- */

  // Completion line (Haroon 2026-12-09): the old estimate line
  // (processing count under the pasted link) is gone. This line
  // only reports what really happened: nothing before the run,
  // real time + clip count after Find Hooks finishes.
  // Mirrors app.py _completion_line, parsing the same status text
  // the backend returns ("Found N clips ... Completed in N seconds.").
  function completionLineFromStatus(status) {
    var text = String(status || "");
    var clips = text.match(/Found (\d+) clips/);
    var secs = text.match(/Completed in (\d+) seconds/);
    if (text.indexOf("Found") === 0 && clips && secs) {
      return "Completed in " + secs[1] + " seconds - " + clips[1] + " clips found.";
    }
    if (text.indexOf("Found") === 0) return "Completed.";
    if (text.indexOf("No clips found") !== -1) return "Completed - no clips found.";
    if (text.indexOf("Error:") === 0) return "Not completed - see status.";
    return "Not completed yet.";
  }

  function setCompletion(text) {
    el("completionLine").textContent = text;
  }

  /* ---------- Video file input ---------- */

  function onVideoChosen(file) {
    if (!file) return;
    savedVideoId = null;
    videoFileName = file.name;
    el("fileNameLine").textContent = "Selected: " + file.name;
    el("dropText").textContent = file.name;
    el("youtubeUrl").value = "";
    var url = URL.createObjectURL(file);
    var probe = document.createElement("video");
    probe.preload = "metadata";
    probe.onloadedmetadata = function () {
      videoDuration = probe.duration;
      URL.revokeObjectURL(url);
    };
    probe.onerror = function () {
      videoDuration = null;
      URL.revokeObjectURL(url);
    };
    probe.src = url;
  }

  /* ---------- Clips table ---------- */

  function renderClips(clips) {
    var body = el("clipsBody");
    body.textContent = "";
    // New clips = fresh run: hide the old preview and export results,
    // show their "what to do next" empty states again.
    el("previewWrap").hidden = true;
    el("previewEmpty").hidden = false;
    el("resultsWrap").hidden = true;
    el("exportEmpty").hidden = false;
    // Fresh clips: reset the cover frame choice to the middle and
    // refresh the cover preview (shows the "tick a clip" note
    // until a clip is ticked).
    coverPosIndex = 0;
    coverPosition = coverPositions[0];
    if (el("coverTick").checked) loadCoverPreview();
    if (!clips || clips.length === 0) {
      el("clipsEmpty").hidden = false;
      el("clipsTableWrap").hidden = true;
      return;
    }
    el("clipsEmpty").hidden = true;
    el("clipsTableWrap").hidden = false;
    clips.forEach(function (clip) {
      var index = (clip.index !== undefined && clip.index !== null) ? clip.index : clips.indexOf(clip);
      var label = clip.label || ("Clip " + (index + 1));
      var start = clip.start_fmt || clip.start;
      var end = clip.end_fmt || clip.end;
      var tr = document.createElement("tr");

      var tdCheck = document.createElement("td");
      var cb = document.createElement("input");
      cb.type = "checkbox";
      cb.className = "clip-check";
      cb.value = String(index);
      cb.setAttribute("aria-label", "Select " + label);
      cb.addEventListener("change", function () {
        tr.classList.toggle("selected", cb.checked);
        // Cover preview follows the ticked clip when the cover
        // tick is on, so ticking a clip after the cover tick
        // still shows a preview instead of the "tick a clip" note.
        if (el("coverTick").checked) loadCoverPreview();
      });
      tdCheck.appendChild(cb);
      tr.appendChild(tdCheck);

      var tdLabel = document.createElement("td");
      tdLabel.textContent = label;
      tr.appendChild(tdLabel);

      var tdStart = document.createElement("td");
      tdStart.textContent = String(start);
      tr.appendChild(tdStart);

      var tdEnd = document.createElement("td");
      tdEnd.textContent = String(end);
      tr.appendChild(tdEnd);

      // Score as a coloured badge + bar: high score = pink, low = grey.
      var tdScore = document.createElement("td");
      tdScore.className = "score-cell";
      var scoreNum = parseFloat(clip.score);
      if (!isFinite(scoreNum)) scoreNum = 0;
      var badge = document.createElement("span");
      badge.className = "score-badge " + (scoreNum >= 50 ? "score-high" : scoreNum >= 25 ? "score-mid" : "score-low");
      badge.textContent = String(clip.score) + " / 100";
      tdScore.appendChild(badge);
      var bar = document.createElement("div");
      bar.className = "score-bar";
      var fill = document.createElement("div");
      fill.className = "score-fill " + (scoreNum >= 50 ? "score-fill-high" : scoreNum >= 25 ? "score-fill-mid" : "");
      fill.style.width = Math.max(0, Math.min(100, scoreNum)) + "%";
      bar.appendChild(fill);
      tdScore.appendChild(bar);
      tr.appendChild(tdScore);

      var tdReason = document.createElement("td");
      tdReason.textContent = clip.reason || "";
      tr.appendChild(tdReason);

      body.appendChild(tr);
    });
  }

  function selectedClipIndexes() {
    var out = [];
    document.querySelectorAll(".clip-check:checked").forEach(function (cb) {
      out.push(parseInt(cb.value, 10));
    });
    return out;
  }

  function firstSelectedClipIndex() {
    var list = selectedClipIndexes();
    return list.length ? list[0] : null;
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

  /* ---------- Find Hooks ---------- */

  function closeEventSource() {
    if (eventSource) { eventSource.close(); eventSource = null; }
  }

  function handleFindHooksResult(result) {
    token = result.token || token;
    if (result.project) rememberCurrentProject(result.project);
    if (result.status) setStatus(el("statusBox"), result.status, "success");
    setCompletion(completionLineFromStatus(result.status));
    renderClips(result.clips || []);
    el("transcript").value = result.transcript || "";
    if (!result.clips || result.clips.length === 0) {
      setStatus(el("statusBox"), "No clips found. Try a different video or a different duration.", "error");
      return;
    }
    setTrackerStep(2);
  }


  function renderDiskCleanup(disk) {
    var box = el("diskCleanupBox"); if (!box || !disk) return;
    box.hidden = false;
    el("diskFreeLine").textContent = "Disk free: " + disk.free_text +
      ". Neeche purani files hain, kul " + disk.cleanup_total_text +
      ". Jo delete karna hai us ke saamne Delete dabao.";
    var list = el("diskCleanupList"); list.innerHTML = "";
    (disk.items || []).forEach(function (item) {
      var row = document.createElement("div");
      row.textContent = item.label + ": " + item.name + " (" + item.size_text + ") ";
      var btn = document.createElement("button");
      btn.type = "button"; btn.className = "btn"; btn.textContent = "Delete";
      btn.addEventListener("click", function () {
        if (!window.confirm("Delete kar dun? " + item.name + " (" + item.size_text + ")")) return;
        var form = new FormData();
        form.append("kind", item.kind); form.append("name", item.name);
        fetch("/api/disk-cleanup/delete", { method: "POST", body: form })
          .then(function (r) { return r.json(); })
          .then(function (d) { renderDiskCleanup(d);
            if (d.message) setStatus(el("statusBox"), d.message, "success"); });
      });
      row.appendChild(btn); list.appendChild(row);
    });
  }

  function browseLocal(path) {
    fetch("/api/local-browse?path=" + encodeURIComponent(path || ""))
      .then(function (r) { return r.json(); })
      .then(function (d) {
        var box = el("localBrowser"); box.hidden = false; box.innerHTML = "";
        var head = document.createElement("p");
        head.className = "hint"; head.textContent = d.folder || d.error || "";
        box.appendChild(head);
        if (d.parent) {
          var up = document.createElement("button");
          up.type = "button"; up.className = "btn"; up.textContent = "Upar wala folder";
          up.addEventListener("click", function () { browseLocal(d.parent); });
          box.appendChild(up);
        }
        (d.dirs || []).forEach(function (dir) {
          var b = document.createElement("button");
          b.type = "button"; b.className = "btn"; b.textContent = dir.name + "/";
          b.addEventListener("click", function () { browseLocal(dir.path); });
          box.appendChild(b);
        });
        (d.videos || []).forEach(function (v) {
          var b = document.createElement("button");
          b.type = "button"; b.className = "btn btn-primary";
          b.textContent = v.name + " (" + v.size_text + ")";
          b.addEventListener("click", function () {
            el("localPath").value = v.path;
            el("localPathLine").textContent = v.name + " (" + v.size_text + ") chuni gayi. Ab Find Hooks dabao, copy nahi banegi.";
            box.hidden = true;
          });
          box.appendChild(b);
        });
      });
  }

  function runFindHooks() {
    var file = el("videoInput").files[0];
    var youtubeUrl = el("youtubeUrl").value.trim();
    var localPath = (el("localPath") ? el("localPath").value.trim() : "");
    if (!file && !youtubeUrl && !savedVideoId && !localPath) {
      setStatus(el("statusBox"), "Upload a video file or paste a YouTube, Snapchat Spotlight, TikTok or Pinterest link first.", "error");
      return;
    }
    closeEventSource();
    setStatus(el("statusBox"), "Finding hooks. This can take a while on the first run.");
    setCompletion("Finding hooks...");
    el("findHooksBtn").disabled = true;
    showProgress(0.02, "Starting...");

    var form = new FormData();
    if (file) form.append("file", file);
    if (!file && localPath) form.append("local_path", localPath);
    if (youtubeUrl) form.append("youtube_url", youtubeUrl);
    if (!file && !youtubeUrl && savedVideoId) {
      form.append("saved_video", savedVideoId);
    }
    form.append("language", el("language").value);
    form.append("captions_on", el("captionsOn").checked ? "true" : "false");
    // Backend expects the full label ("15 seconds", "30 seconds", ...),
    // the select itself keeps bare numbers.
    var durValue = el("clipDuration").value;
    form.append("clip_duration", durValue === "Custom" ? "Custom" : durValue + " seconds");
    form.append("custom_duration", el("customDuration").value.trim());
    form.append("platform", currentPlatform());
    // Backend expects the full model label; the fallback config uses
    // short ids ("tiny"/"base"/"small"), so map them to labels here.
    var modelValue = el("transcribeModel").value;
    var modelLabels = {
      "auto": "Auto - smart (recommended)",
      "tiny": "Fast - tiny (fastest, less accurate)",
      "base": "Balanced - base (fast)",
      "small": "Accurate - small (best for Urdu, slowest)"
    };
    form.append("transcribe_model", modelLabels[modelValue] || modelValue);
    form.append("skip_transcription", el("skipTranscription").checked ? "true" : "false");

    fetch("/api/find-hooks", { method: "POST", body: form })
      .then(function (res) {
        return res.json().catch(function () { return {}; }).then(function (data) {
          if (!res.ok) { if (data.disk) renderDiskCleanup(data.disk);
            throw new Error(data.error || ("Find Hooks upload failed (HTTP " + res.status + "). Check disk space and drag the file in again.")); }
          return data;
        });
      })
      .then(function (data) {
        if (data.error) throw new Error(data.error);
        if (!data.job_id) throw new Error("Find Hooks failed: no job id returned.");
        token = data.token || token;
        try {
          sessionStorage.setItem("sm-main-job", JSON.stringify(
            { job_id: data.job_id, token: token }));
        } catch (e) { /* storage unavailable */ }
        listenForJobEvents(data.job_id);
      })
      .catch(function (err) {
        el("findHooksBtn").disabled = false;
        hideProgress();
        setCompletion("Not completed - see status.");
        setStatus(el("statusBox"), err.message || "Find Hooks failed. Try again.", "error");
      });
  }

  function showJobProgress(data) {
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
    if (typeof data.progress === "number") {
      showProgress(data.progress, stage);
    } else if (stage) {
      el("progressStage").textContent = stage;
    }
  }

  function pollJob(jobId, tries) {
    fetch("/api/jobs/" + encodeURIComponent(jobId))
      .then(function (res) { return res.json(); })
      .then(function (data) {
        if (data.done) {
          try { sessionStorage.removeItem("sm-main-job"); }
          catch (e) { /* storage unavailable */ }
          el("findHooksBtn").disabled = false;
          hideProgress();
          if (data.error) {
            setCompletion("Not completed - see status.");
            setStatus(el("statusBox"), data.error, "error");
            return;
          }
          if (data.result) {
            handleFindHooksResult(data.result);
            refreshProjects();
          }
          return;
        }
        showJobProgress(data);
        setTimeout(function () { pollJob(jobId, 0); }, 2000);
      })
      .catch(function () {
        if (tries < 15) {
          setTimeout(function () { pollJob(jobId, tries + 1); }, 2000);
          return;
        }
        el("findHooksBtn").disabled = false;
        hideProgress();
        setCompletion("Not completed - see status.");
        setStatus(el("statusBox"), "Connection to the job was lost. Try Find Hooks again.", "error");
      });
  }

  function listenForJobEvents(jobId) {
    eventSource = new EventSource("/api/jobs/" + encodeURIComponent(jobId) + "/events");
    eventSource.onmessage = function (event) {
      var data;
      try { data = JSON.parse(event.data); } catch (e) { return; }
      if (data.done) {
        closeEventSource();
        try { sessionStorage.removeItem("sm-main-job"); }
        catch (e) { /* storage unavailable */ }
        el("findHooksBtn").disabled = false;
        hideProgress();
        if (data.error) {
          setCompletion("Not completed - see status.");
          setStatus(el("statusBox"), data.error, "error");
          return;
        }
        if (data.result) {
          handleFindHooksResult(data.result);
          refreshProjects();
        }
        return;
      }
      showJobProgress(data);
    };
    eventSource.onerror = function () {
      // Stream dropped (long download/transcription): the job
      // is probably still running on the server. Poll its
      // status instead of declaring failure (Haroon
      // 2026-12-13: URL Find Hooks "video nhi bnti").
      closeEventSource();
      pollJob(jobId, 0);
    };
  }


  /* ---------- Captions / music / end card extras (2026-12-12) ---------- */

  var builtinMusic = [];

  function captionColourValue() {
    var choice = el("captionColour").value;
    if (choice === "custom") return el("captionColourCustom").value;
    return choice;
  }

  function extrasPayload() {
    return {
      captions_on: el("captionsOn").checked,
      caption_style: el("captionStyle").value,
      caption_colour: captionColourValue(),
      caption_font: el("captionFont").value,
      music_track: el("musicTrack").value,
      music_volume: parseFloat(el("musicVolume").value) || 0.15,
      end_card: el("endCardOn").checked,
      end_card_text: el("endCardText").value.trim(),
      end_card_preset: el("endCardPreset").value,
      end_card_duration: parseFloat(el("endCardDuration").value) || 2
    };
  }

  function updateCaptionSample() {
    var colours = { white: "#FFFFFF", yellow: "#FFFF00", green: "#00FF00",
                    pink: "#EC4899", orange: "#FF7A00" };
    var choice = el("captionColour").value;
    var colour = choice === "custom"
      ? el("captionColourCustom").value : (colours[choice] || "#FFFF00");
    el("captionSampleWord").style.color = colour;
    el("captionSample").style.fontFamily = el("captionFont").value;
    el("captionColourCustom").hidden = choice !== "custom";
  }

  function updateCaptionLanguageHint() {
    var lang = el("language").value || "auto";
    var text;
    if (lang === "Urdu") {
      text = "Video language is Urdu, so captions will be in Urdu script.";
    } else if (lang === "English") {
      text = "Video language is English, so captions will be in English.";
    } else if (lang === "Hindi") {
      text = "Video language is Hindi, so captions will follow the Hindi speech.";
    } else {
      text = "Caption language follows the video language (Settings, now: auto). Pick Urdu there for Urdu script captions.";
    }
    el("captionLanguageHint").textContent = text;
  }

  function updateCaptionControls() {
    var on = el("captionsOn").checked;
    el("captionStyle").disabled = !on;
    el("captionColour").disabled = !on;
    el("captionColourCustom").disabled = !on;
    el("captionFont").disabled = !on;
    updateCaptionSample();
  }

  function fillMusicSelect(builtin, uploaded) {
    builtinMusic = builtin || [];
    var select = el("musicTrack");
    var current = select.value;
    select.textContent = "";
    var none = document.createElement("option");
    none.value = "";
    none.textContent = "None";
    select.appendChild(none);
    builtinMusic.forEach(function (track) {
      var opt = document.createElement("option");
      opt.value = "builtin:" + track.id;
      opt.textContent = track.title + " (built-in, copyright free)";
      select.appendChild(opt);
    });
    (uploaded || []).forEach(function (name) {
      var opt = document.createElement("option");
      opt.value = "uploaded:" + name;
      opt.textContent = name + " (my uploaded music)";
      select.appendChild(opt);
    });
    if (current) select.value = current;
    updateMusicAttribution();
  }

  function refreshMusic() {
    fetch("/api/music")
      .then(function (res) { return res.json(); })
      .then(function (data) {
        fillMusicSelect(data.builtin || [], data.music || []);
      })
      .catch(function () { fillMusicSelect([], []); });
  }

  function updateMusicAttribution() {
    var value = el("musicTrack").value;
    var line = "";
    if (value.indexOf("builtin:") === 0) {
      var id = value.slice(8);
      builtinMusic.forEach(function (track) {
        if (track.id === id) line = track.attribution || "";
      });
      if (line) line += " - copy this into your video description if you like (not required).";
    }
    el("musicAttribution").textContent = line;
  }

  function playMusicTrack() {
    var value = el("musicTrack").value;
    var player = el("musicPlayer");
    if (!value) {
      el("musicAttribution").textContent = "Pick a music track first, then press Play track.";
      return;
    }
    if (value.indexOf("builtin:") === 0) {
      player.src = "/api/music/library/preview?track_id=" +
        encodeURIComponent(value.slice(8));
    } else {
      player.src = "/api/music/preview?name=" +
        encodeURIComponent(value.slice(9));
    }
    player.hidden = false;
    player.play();
  }

  function uploadMusic() {
    var file = el("musicUpload").files[0];
    if (!file) return;
    var form = new FormData();
    form.append("file", file);
    el("musicUploadStatus").textContent = "Saving music...";
    fetch("/api/music", { method: "POST", body: form })
      .then(function (res) { return res.json(); })
      .then(function (data) {
        if (data.error) throw new Error(data.error);
        fillMusicSelect(builtinMusic, data.music || []);
        el("musicTrack").value = "uploaded:" + data.name;
        updateMusicAttribution();
        el("musicUploadStatus").textContent = "Music saved and selected: " + data.name;
      })
      .catch(function (err) {
        el("musicUploadStatus").textContent = err.message || "Music upload failed. Try again.";
      });
  }

  var ENDCARD_KEY = "shortsMaker.endCard";

  function rememberEndCard() {
    try {
      localStorage.setItem(ENDCARD_KEY, JSON.stringify({
        on: el("endCardOn").checked,
        text: el("endCardText").value,
        preset: el("endCardPreset").value,
        duration: el("endCardDuration").value
      }));
    } catch (e) { /* no storage */ }
  }

  function restoreEndCard() {
    try {
      var saved = JSON.parse(localStorage.getItem(ENDCARD_KEY) || "null");
      if (!saved) return;
      el("endCardOn").checked = !!saved.on;
      el("endCardText").value = saved.text || "";
      if (saved.preset) el("endCardPreset").value = saved.preset;
      if (saved.duration) el("endCardDuration").value = saved.duration;
    } catch (e) { /* no storage */ }
    updateEndCardControls();
  }

  function updateEndCardControls() {
    var on = el("endCardOn").checked;
    el("endCardLogo").disabled = !on;
    el("endCardText").disabled = !on;
    el("endCardPreset").disabled = !on;
    el("endCardDuration").disabled = !on;
    el("endCardLogoRemove").disabled = !on;
    rememberEndCard();
  }

  function showEndCardLogo(data) {
    var img = el("endCardLogoPreview");
    if (data && data.logo_url) {
      img.src = data.logo_url + "?t=" + Date.now();
      img.hidden = false;
      el("endCardLogoStatus").textContent =
        "Logo saved. Upload another any time to change it.";
    } else {
      img.hidden = true;
      el("endCardLogoStatus").textContent =
        "No logo yet. Text-only card will be used.";
    }
  }

  function refreshEndCardLogo() {
    fetch("/api/endcard/logo")
      .then(function (res) { return res.json(); })
      .then(showEndCardLogo)
      .catch(function () { showEndCardLogo(null); });
  }

  function uploadEndCardLogo() {
    var file = el("endCardLogo").files[0];
    if (!file) return;
    var form = new FormData();
    form.append("file", file);
    el("endCardLogoStatus").textContent = "Saving logo...";
    fetch("/api/endcard/logo", { method: "POST", body: form })
      .then(function (res) { return res.json(); })
      .then(function (data) {
        if (data.error) throw new Error(data.error);
        showEndCardLogo(data);
      })
      .catch(function (err) {
        el("endCardLogoStatus").textContent =
          err.message || "Logo upload failed. Try again.";
      });
  }

  function removeEndCardLogo() {
    fetch("/api/endcard/logo", { method: "DELETE" })
      .then(function (res) { return res.json(); })
      .then(function () { showEndCardLogo(null); })
      .catch(function () { showEndCardLogo(null); });
  }

  /* ---------- Preview ---------- */

  function runPreview() {
    if (!token) {
      el("previewNote").textContent = "Run Find Hooks first.";
      return;
    }
    var clipIndex = firstSelectedClipIndex();
    if (clipIndex === null) {
      el("previewNote").textContent = "Tick one clip in the table first.";
      return;
    }
    el("previewNote").textContent = "Cutting preview clip...";
    fetch("/api/preview", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        token: token,
        clip_index: clipIndex,
        start_adj: el("adjustStart").value.trim(),
        end_adj: el("adjustEnd").value.trim(),
        voice_preset: el("voicePreset").value,
        jump_cuts: el("jumpCuts").value,
        silence_removal: el("silenceRemoval") ? el("silenceRemoval").checked : false,
        hook_effect: el("hookEffect") ? el("hookEffect").value : "none",
        blur_text: el("blurText") ? el("blurText").value : "off",
        captions_on: extrasPayload().captions_on,
        caption_style: extrasPayload().caption_style,
        caption_colour: extrasPayload().caption_colour,
        caption_font: extrasPayload().caption_font,
        music_track: extrasPayload().music_track,
        music_volume: extrasPayload().music_volume,
        end_card: extrasPayload().end_card,
        end_card_text: extrasPayload().end_card_text,
        end_card_preset: extrasPayload().end_card_preset,
        end_card_duration: extrasPayload().end_card_duration
      })
    })
      .then(function (res) {
        if (!res.ok) throw new Error("Preview failed (HTTP " + res.status + ").");
        return res.json();
      })
      .then(function (data) {
        if (data.error) throw new Error(data.error);
        if (!data.preview_url) throw new Error("Preview failed: no preview video returned.");
        el("previewPlayer").src = data.preview_url;
        el("previewWrap").hidden = false;
        el("previewEmpty").hidden = true;
        el("previewNote").textContent = data.note || "Preview ready. Watch it, then adjust or export.";
        setTrackerStep(3);
      })
      .catch(function (err) {
        el("previewNote").textContent = err.message || "Preview failed. Try again.";
      });
  }

  /* ---------- Transcript ---------- */

  function saveTranscript() {
    if (!token) {
      el("transcriptStatus").textContent = "Run Find Hooks first.";
      return;
    }
    el("transcriptStatus").textContent = "Saving...";
    fetch("/api/transcript", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ token: token, transcript: el("transcript").value })
    })
      .then(function (res) {
        if (!res.ok) throw new Error("Save failed (HTTP " + res.status + ").");
        return res.json();
      })
      .then(function (data) {
        el("transcriptStatus").textContent = data.message || "Transcript saved.";
      })
      .catch(function (err) {
        el("transcriptStatus").textContent = err.message || "Save failed. Try again.";
      });
  }

  /* ---------- Photo ---------- */

  function uploadPhoto() {
    var file = el("photoInput").files[0];
    if (!file) return;
    el("photoStatus").textContent = "Uploading photo...";
    var form = new FormData();
    form.append("file", file);
    fetch("/api/photo", { method: "POST", body: form })
      .then(function (res) {
        if (!res.ok) throw new Error("Photo upload failed (HTTP " + res.status + ").");
        return res.json();
      })
      .then(function (data) {
        if (data.error) throw new Error(data.error);
        photoId = data.photo_id || null;
        el("photoStatus").textContent = "Photo selected: " + file.name;
      })
      .catch(function (err) {
        el("photoStatus").textContent = err.message || "Photo upload failed. Try again.";
      });
  }

  /* ---------- Memes ---------- */

  function fillMemeSelect(memes) {
    var select = el("memeSelect");
    select.textContent = "";
    var none = document.createElement("option");
    none.value = "";
    none.textContent = "No meme";
    select.appendChild(none);
    (memes || []).forEach(function (m) {
      var opt = document.createElement("option");
      opt.value = optionValue(m);
      opt.textContent = optionLabel(m);
      select.appendChild(opt);
    });
  }

  function refreshMemes() {
    fetch("/api/memes")
      .then(function (res) { return res.json(); })
      .then(function (data) { fillMemeSelect(data.memes || []); })
      .catch(function () { fillMemeSelect([]); });
  }

  function saveMeme() {
    var file = el("memeInput").files[0];
    if (!file) {
      el("memeNote").textContent = "Choose a meme video file first.";
      return;
    }
    el("memeNote").textContent = "Saving meme to storage...";
    var form = new FormData();
    form.append("file", file);
    fetch("/api/memes", { method: "POST", body: form })
      .then(function (res) {
        if (!res.ok) throw new Error("Meme save failed (HTTP " + res.status + ").");
        return res.json();
      })
      .then(function (data) {
        if (data.error) throw new Error(data.error);
        fillMemeSelect(data.memes || []);
        el("memeNote").textContent = data.note || "Meme saved to storage.";
      })
      .catch(function (err) {
        el("memeNote").textContent = err.message || "Meme save failed. Try again.";
      });
  }

  /* ---------- Cover preview ---------- */

  function loadCoverPreview() {
    var note = el("coverPreviewNote");
    var img = el("coverPreviewImg");
    var clipIndex = firstSelectedClipIndex();
    if (!token || clipIndex === null) {
      img.hidden = true;
      note.textContent = "Tick a clip in Step 2 first, then the cover preview will show here.";
      return;
    }
    note.textContent = "Making cover preview...";
    fetch("/api/cover-preview", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        token: token,
        clip_index: clipIndex,
        position: coverPosition,
        video_size: el("videoSize").value
      })
    })
      .then(function (res) {
        if (!res.ok) throw new Error("Cover preview failed (HTTP " + res.status + ").");
        return res.json();
      })
      .then(function (data) {
        if (data.error) throw new Error(data.error);
        if (!data.cover_url) throw new Error("Cover preview failed: no image returned.");
        img.src = data.cover_url;
        img.hidden = false;
        note.textContent = "This frame will be saved as the cover JPG. Looks odd? Click Regenerate cover for a different frame.";
      })
      .catch(function (err) {
        img.hidden = true;
        note.textContent = err.message || "Cover preview failed. Try again.";
      });
  }

  function regenerateCover() {
    coverPosIndex = (coverPosIndex + 1) % coverPositions.length;
    coverPosition = coverPositions[coverPosIndex];
    loadCoverPreview();
  }

  function onCoverTick() {
    var on = el("coverTick").checked;
    el("coverPreviewWrap").hidden = !on;
    if (on) loadCoverPreview();
  }

  /* ---------- Export ---------- */

  function runExport() {
    if (!token) {
      setStatus(el("exportStatus"), "Run Find Hooks first.", "error");
      return;
    }
    var indexes = selectedClipIndexes();
    if (indexes.length === 0) {
      setStatus(el("exportStatus"), "Tick at least one clip in Step 2 first.", "error");
      return;
    }
    setStatus(el("exportStatus"), "Exporting " + indexes.length + " clip(s)...");
    el("exportBtn").disabled = true;
    fetch("/api/export", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        token: token,
        clip_indexes: indexes,
        start_adj: el("adjustStart").value.trim(),
        end_adj: el("adjustEnd").value.trim(),
        captions_on: extrasPayload().captions_on,
        caption_style: extrasPayload().caption_style,
        caption_colour: extrasPayload().caption_colour,
        caption_font: extrasPayload().caption_font,
        music_track: extrasPayload().music_track,
        music_volume: extrasPayload().music_volume,
        end_card: extrasPayload().end_card,
        end_card_text: extrasPayload().end_card_text,
        end_card_preset: extrasPayload().end_card_preset,
        end_card_duration: extrasPayload().end_card_duration,
        platform: currentPlatform(),
        photo_id: photoId,
        photo_side: el("photoSide").value,
        meme_tick: el("memeTick").checked,
        meme_choice: el("memeSelect").value,
        cover_tick: el("coverTick").checked,
        cover_position: coverPosition,
        voice_preset: el("voicePreset").value,
        jump_cuts: el("jumpCuts").value,
        silence_removal: el("silenceRemoval") ? el("silenceRemoval").checked : false,
        hook_effect: el("hookEffect") ? el("hookEffect").value : "none",
        blur_text: el("blurText") ? el("blurText").value : "off",
        video_size: el("videoSize").value
      })
    })
      .then(function (res) {
        if (!res.ok) throw new Error("Export failed (HTTP " + res.status + ").");
        return res.json();
      })
      .then(function (data) {
        el("exportBtn").disabled = false;
        if (data.error) throw new Error(data.error);
        if (!data.video_url) throw new Error("Export failed: no video returned.");
        setStatus(el("exportStatus"), data.status || "Export complete.", "success");
        el("exportPlayer").src = data.video_url;
        el("mp4Link").href = data.video_url;
        var srt = el("srtLink");
        if (data.srt_url) { srt.href = data.srt_url; srt.hidden = false; } else { srt.hidden = true; }
        var cover = el("coverLink");
        if (data.cover_url) { cover.href = data.cover_url; cover.hidden = false; } else { cover.hidden = true; }
        // Multi-clip export: one download row per clip.
        var list = el("exportList");
        list.textContent = "";
        (data.exports || []).forEach(function (item, i) {
          var li = document.createElement("li");
          li.textContent = "Clip " + ((item.clip_index != null ? item.clip_index : i) + 1) + ": ";
          [["MP4", item.video_url], ["SRT", item.srt_url], ["Cover JPG", item.cover_url]].forEach(function (pair) {
            if (!pair[1]) return;
            var a = document.createElement("a");
            a.href = pair[1];
            a.setAttribute("download", "");
            a.textContent = pair[0];
            li.appendChild(a);
            li.appendChild(document.createTextNode(" "));
          });
          list.appendChild(li);
        });
        el("titlesBox").value = data.titles || "";
        el("resultsWrap").hidden = false;
        el("exportEmpty").hidden = true;
        setTrackerStep(4);
      })
      .catch(function (err) {
        el("exportBtn").disabled = false;
        setStatus(el("exportStatus"), err.message || "Export failed. Try again.", "error");
      });
  }

  /* ---------- Saved projects ---------- */

  function refreshProjects() {
    fetch("/api/projects")
      .then(function (res) { return res.json(); })
      .then(function (data) {
        var select = el("savedProjects");
        select.textContent = "";
        var projects = data.projects || [];
        if (projects.length === 0) {
          var none = document.createElement("option");
          none.value = "";
          none.textContent = "No saved projects yet";
          select.appendChild(none);
          return;
        }
        projects.forEach(function (p) {
          var opt = document.createElement("option");
          opt.value = p.name;
          opt.textContent = p.saved_at ? p.name + " (" + p.saved_at + ")" : p.name;
          select.appendChild(opt);
        });
      })
      .catch(function () { /* projects list is optional; leave as-is */ });
  }

  function loadProject() {
    var name = el("savedProjects").value;
    if (!name) {
      el("projectNote").textContent = "No saved project selected.";
      return;
    }
    el("projectNote").textContent = "Loading project...";
    fetch("/api/projects/" + encodeURIComponent(name) + "/load", { method: "POST" })
      .then(function (res) {
        if (!res.ok) throw new Error("Load failed (HTTP " + res.status + ").");
        return res.json();
      })
      .then(function (data) {
        if (data.error) throw new Error(data.error);
        token = data.token || token;
        rememberCurrentProject(name);
        renderClips(data.clips || []);
        el("transcript").value = data.transcript || "";
        if (data.video_name) {
          videoFileName = data.video_name;
          el("fileNameLine").textContent = "Selected: " + data.video_name;
        }
        setStatus(el("statusBox"), data.status || ("Loaded project: " + (data.video_name || name)), "success");
        el("projectNote").textContent = "Loaded: " + name;
        setTrackerStep(2);
      })
      .catch(function (err) {
        el("projectNote").textContent = err.message || "Load failed. Try again.";
      });
  }

  // Last-project restore: on page load, bring back the project the
  // user was last working on (same load endpoint as the manual Load
  // button, so the token, clips and transcript come back identical).
  // A missing project (deleted on another tab) just forgets the
  // pointer and leaves the empty state.
  function restoreCurrentProject() {
    var name = currentProjectName();
    if (!name) return;
    fetch("/api/projects/" + encodeURIComponent(name) + "/load", { method: "POST" })
      .then(function (res) {
        if (!res.ok) throw new Error("Load failed (HTTP " + res.status + ").");
        return res.json();
      })
      .then(function (data) {
        if (data.error) throw new Error(data.error);
        token = data.token || token;
        renderClips(data.clips || []);
        el("transcript").value = data.transcript || "";
        if (data.video_name) {
          videoFileName = data.video_name;
          el("fileNameLine").textContent = "Selected: " + data.video_name;
        }
        var select = el("savedProjects");
        if (select) select.value = name;
        setStatus(el("statusBox"), "Restored your last project: " + name, "success");
        setTrackerStep(2);
      })
      .catch(function () {
        forgetCurrentProject();
      });
  }

  function deleteProject() {
    var name = el("savedProjects").value;
    if (!name) {
      el("projectNote").textContent = "No saved project selected.";
      return;
    }
    el("projectNote").textContent = "Deleting project...";
    fetch("/api/projects/" + encodeURIComponent(name), { method: "DELETE" })
      .then(function (res) {
        if (!res.ok) throw new Error("Delete failed (HTTP " + res.status + ").");
        return res.json();
      })
      .then(function (data) {
        if (data.error) throw new Error(data.error);
        el("projectNote").textContent = data.message || "Project deleted.";
        if (name === currentProjectName()) forgetCurrentProject();
        refreshProjects();
      })
      .catch(function (err) {
        el("projectNote").textContent = err.message || "Delete failed. Try again.";
      });
  }

  /* ---------- Config load ---------- */

  function applyConfig(cfg) {
    config = cfg;
    fillSelect(el("platform"), cfg.platforms || FALLBACK_CONFIG.platforms, "YouTube Shorts");
    fillSelect(el("language"), cfg.languages || FALLBACK_CONFIG.languages, "auto");
    fillSelect(el("transcribeModel"), cfg.transcribe_models || FALLBACK_CONFIG.transcribe_models, "Auto - smart (recommended)");
    fillSelect(el("captionStyle"), cfg.caption_styles || FALLBACK_CONFIG.caption_styles);
    fillSelect(el("videoSize"), cfg.video_sizes || FALLBACK_CONFIG.video_sizes);
    if (cfg.safe_zone_guide) {
      var safeZone = document.querySelector(".safe-zone");
      if (safeZone) safeZone.textContent = cfg.safe_zone_guide;
    }
    updatePlatformUI();
  }

  function loadConfig() {
    fetch("/api/config")
      .then(function (res) {
        if (!res.ok) throw new Error("config HTTP " + res.status);
        return res.json();
      })
      .then(function (cfg) { applyConfig(cfg); })
      .catch(function () {
        // Backend not reachable yet: fall back to built-in defaults so the
        // page stays usable.
        applyConfig(FALLBACK_CONFIG);
      });
  }


  // Download-page handoff: /?saved_video=<file>&name=<file> opens
  // the main page with the downloaded video ready for Find Hooks.
  // The file already sits in storage/videos/ on the server, so
  // nothing is uploaded or downloaded again.
  function restoreDownloadedVideo() {
    var params;
    try {
      params = new URLSearchParams(window.location.search);
    } catch (e) { return false; }
    var id = params.get("saved_video");
    if (!id) return false;
    savedVideoId = id;
    videoFileName = params.get("name") || id;
    el("fileNameLine").textContent = "Selected: " + videoFileName;
    el("dropText").textContent = videoFileName;
    el("youtubeUrl").value = "";
    setStatus(el("statusBox"),
      "Downloaded video ready: " + videoFileName +
      ". Press Find Hooks.", "success");
    return true;
  }

  // Page-switch fix: a Find Hooks job keeps running on the
  // server while Haroon visits other pages; returning to Main
  // re-attaches to the same job and progress (2026-12-14).
  function reattachMainJob() {
    var saved = null;
    try {
      saved = JSON.parse(
        sessionStorage.getItem("sm-main-job") || "null");
    } catch (e) { saved = null; }
    if (!saved || !saved.job_id) return;
    token = saved.token || token;
    el("findHooksBtn").disabled = true;
    setCompletion("Finding hooks...");
    setStatus(el("statusBox"),
      "Your task is still running. Progress continues here.");
    showProgress(0.02, "Reconnecting to your task...");
    listenForJobEvents(saved.job_id);
  }

  /* ---------- Wire up ---------- */

  function init() {
    loadConfig();
    refreshMemes();
    refreshMusic();
    refreshProjects();
    refreshEndCardLogo();
    restoreEndCard();
    if (!restoreDownloadedVideo()) restoreCurrentProject();
    reattachMainJob();
    updateCaptionControls();
    updateCaptionLanguageHint();

    el("platform").addEventListener("change", updatePlatformUI);
    el("clipDuration").addEventListener("change", function () {
      updateCustomDurationState();
    });

    el("captionsOn").addEventListener("change", updateCaptionControls);
    el("captionColour").addEventListener("change", updateCaptionSample);
    el("captionColourCustom").addEventListener("input", updateCaptionSample);
    el("captionFont").addEventListener("change", updateCaptionSample);
    el("language").addEventListener("change", updateCaptionLanguageHint);
    el("musicTrack").addEventListener("change", updateMusicAttribution);
    el("musicPlayBtn").addEventListener("click", playMusicTrack);
    el("musicUpload").addEventListener("change", uploadMusic);
    el("musicVolume").addEventListener("input", function () {
      el("musicVolumeLabel").textContent =
        "Quiet (" + parseFloat(el("musicVolume").value).toFixed(2) + ")";
    });
    el("endCardOn").addEventListener("change", updateEndCardControls);
    el("endCardText").addEventListener("input", rememberEndCard);
    el("endCardPreset").addEventListener("change", rememberEndCard);
    el("endCardDuration").addEventListener("change", rememberEndCard);
    el("endCardLogo").addEventListener("change", uploadEndCardLogo);
    el("endCardLogoRemove").addEventListener("click", removeEndCardLogo);

    // Drop area
    var dropArea = el("dropArea");
    var videoInput = el("videoInput");
    dropArea.addEventListener("click", function () { videoInput.click(); });
    dropArea.addEventListener("keydown", function (e) {
      if (e.key === "Enter" || e.key === " ") { e.preventDefault(); videoInput.click(); }
    });
    dropArea.addEventListener("dragover", function (e) {
      e.preventDefault();
      dropArea.classList.add("drag-over");
    });
    dropArea.addEventListener("dragleave", function () { dropArea.classList.remove("drag-over"); });
    dropArea.addEventListener("drop", function (e) {
      e.preventDefault();
      dropArea.classList.remove("drag-over");
      var file = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0];
      if (file) {
        videoInput.files = e.dataTransfer.files;
        onVideoChosen(file);
      }
    });
    videoInput.addEventListener("change", function () { onVideoChosen(videoInput.files[0]); });

    el("findHooksBtn").addEventListener("click", runFindHooks);
  if (el("browseLocalBtn")) el("browseLocalBtn").addEventListener("click", function () { browseLocal(el("localPath").value.trim()); });
  if (el("checkLocalBtn")) el("checkLocalBtn").addEventListener("click", function () {
    var form = new FormData(); form.append("local_path", el("localPath").value.trim());
    fetch("/api/local-file/check", { method: "POST", body: form })
      .then(function (r) { return r.json(); })
      .then(function (d) { el("localPathLine").textContent = d.message || d.error || ""; });
  });
    el("previewBtn").addEventListener("click", runPreview);
    el("saveTranscriptBtn").addEventListener("click", saveTranscript);
    el("photoInput").addEventListener("change", uploadPhoto);
    el("saveMemeBtn").addEventListener("click", saveMeme);
    el("coverTick").addEventListener("change", onCoverTick);
    el("coverRegenBtn").addEventListener("click", regenerateCover);
    el("exportBtn").addEventListener("click", runExport);
    el("loadProjectBtn").addEventListener("click", loadProject);
    el("deleteProjectBtn").addEventListener("click", deleteProject);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();

/* Dashboard stat cards (admin-dashboard-ui pattern, real numbers
   only): saved projects + saved videos counted live from the API,
   count-up on load. Tools = 7 real pages. No fake stats. */
(function () {
  "use strict";
  function countUp(el, target) {
    if (!el) return;
    var start = null;
    function step(ts) {
      if (!start) start = ts;
      var p = Math.min(1, (ts - start) / 700);
      el.textContent = String(Math.round(target * p));
      if (p < 1) requestAnimationFrame(step);
    }
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
      el.textContent = String(target);
    } else {
      requestAnimationFrame(step);
    }
  }
  function loadStats() {
    var proj = document.getElementById("statProjects");
    var vids = document.getElementById("statVideos");
    if (!proj && !vids) return;
    fetch("/api/projects").then(function (r) { return r.json(); })
      .then(function (d) {
        countUp(proj, Array.isArray(d) ? d.length
          : (d.projects || []).length);
      }).catch(function () { if (proj) proj.textContent = "0"; });
    fetch("/api/crop/videos").then(function (r) { return r.json(); })
      .then(function (d) {
        countUp(vids, Array.isArray(d) ? d.length : 0);
      }).catch(function () { if (vids) vids.textContent = "0"; });
  }
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", loadStats);
  } else { loadStats(); }
})();

/* Dashboard activity: running jobs + recent real work. */
(function () {
  "use strict";
  function loadActivity() {
    var now = document.getElementById("activityNow");
    var list = document.getElementById("activityList");
    if (!now || !list) return;
    fetch("/api/activity").then(function (r) { return r.json(); })
      .then(function (d) {
        if (d.running && d.running.length) {
          now.textContent = "Running now: " + d.running.map(
            function (j) {
              return j.stage + " " +
                Math.round((j.progress || 0) * 100) + "%";
            }).join(" · ");
        } else {
          now.textContent = "Nothing running right now.";
        }
        list.innerHTML = "";
        var items = d.recent || [];
        if (!items.length) {
          var li = document.createElement("li");
          li.className = "activity-empty";
          li.textContent = "No activity yet. Make your first " +
            "video above, or pick a tool.";
          list.appendChild(li);
          return;
        }
        items.forEach(function (item) {
          var li = document.createElement("li");
          li.textContent = item.label +
            (item.when ? " — " + item.when : "");
          list.appendChild(li);
        });
      }).catch(function () { /* dashboard stays usable offline */ });
  }
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", loadActivity);
  } else { loadActivity(); }
})();
