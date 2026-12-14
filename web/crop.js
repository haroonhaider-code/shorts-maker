// Shorts Maker — Crop page.
// Upload or pick a video, choose a crop rectangle, preview it, export it.
// Plain JavaScript, no framework. Talks to /api/crop/* on the same server.
(function () {
  "use strict";

  var $ = function (id) { return document.getElementById(id); };

  var state = {
    video: null, // {id, name, width, height, duration, url}
  };

  // Last-video restore (2026-12-11): same wipe-on-navigate bug as the
  // Main page - the Crop page kept no state, so coming back lost the
  // chosen video. The video id is remembered in localStorage when a
  // video is picked, and re-selected from the saved-videos list on
  // load. All guarded: a browser without storage just skips it.
  var CURRENT_CROP_VIDEO_KEY = "shortsMaker.currentCropVideo";

  function rememberCurrentCropVideo(id) {
    try { if (id) localStorage.setItem(CURRENT_CROP_VIDEO_KEY, id); } catch (e) { /* no storage */ }
  }

  function forgetCurrentCropVideo() {
    try { localStorage.removeItem(CURRENT_CROP_VIDEO_KEY); } catch (e) { /* no storage */ }
  }

  function currentCropVideoId() {
    try { return localStorage.getItem(CURRENT_CROP_VIDEO_KEY) || ""; } catch (e) { return ""; }
  }

  function fmtTime(seconds) {
    seconds = Math.max(0, Math.round(seconds || 0));
    var m = Math.floor(seconds / 60);
    var s = seconds % 60;
    return m + ":" + (s < 10 ? "0" : "") + s;
  }

  function evenDown(n) {
    n = Math.floor(Number(n) || 0);
    return n - (n % 2);
  }

  // ---- Visual crop geometry (Haroon 2026-12-14) ------------------
  // Pure functions in video pixels, unit-tested with node. The box
  // on the video and the X/Y/Width/Height numbers always agree.
  var MIN_CROP = 32;

  function clampRect(r, vw, vh) {
    var w = Math.max(MIN_CROP, Math.min(evenDown(r.w), evenDown(vw)));
    var h = Math.max(MIN_CROP, Math.min(evenDown(r.h), evenDown(vh)));
    return {
      x: Math.max(0, Math.min(Math.round(r.x), vw - w)),
      y: Math.max(0, Math.min(Math.round(r.y), vh - h)),
      w: w, h: h,
    };
  }

  function moveRect(r, dx, dy, vw, vh) {
    return clampRect({ x: r.x + dx, y: r.y + dy, w: r.w, h: r.h },
                     vw, vh);
  }

  // Resize by dragging one handle ("nw","n","ne","e","se","s","sw",
  // "w"). ratio > 0 locks width/height to that aspect (preset).
  function resizeRect(r, handle, dx, dy, vw, vh, ratio) {
    var x1 = r.x, y1 = r.y, x2 = r.x + r.w, y2 = r.y + r.h;
    if (handle.indexOf("w") !== -1) x1 += dx;
    if (handle.indexOf("e") !== -1) x2 += dx;
    if (handle.indexOf("n") !== -1) y1 += dy;
    if (handle.indexOf("s") !== -1) y2 += dy;
    if (ratio > 0) {
      var w = x2 - x1, h = y2 - y1;
      if (handle === "n" || handle === "s") {
        w = h * ratio;
        x1 = r.x + (r.w - w) / 2; x2 = x1 + w;
      } else if (handle === "e" || handle === "w") {
        h = w / ratio;
        y1 = r.y + (r.h - h) / 2; y2 = y1 + h;
      } else {
        h = w / ratio;
        if (handle.indexOf("n") !== -1) y1 = y2 - h; else y2 = y1 + h;
      }
    }
    if (x2 - x1 < MIN_CROP) {
      if (handle.indexOf("w") !== -1) x1 = x2 - MIN_CROP;
      else x2 = x1 + MIN_CROP;
    }
    if (y2 - y1 < MIN_CROP) {
      if (handle.indexOf("n") !== -1) y1 = y2 - MIN_CROP;
      else y2 = y1 + MIN_CROP;
    }
    return clampRect({ x: x1, y: y1, w: x2 - x1, h: y2 - y1 },
                     vw, vh);
  }

  function aspectRatio() {
    var a = $("aspect").value;
    if (a === "custom") return 0;
    var p = a.split(":");
    return Number(p[0]) / Number(p[1]);
  }

  // Fit the stage to the video shape so box % = video %.
  function fitStage() {
    var v = state.video;
    var stage = $("cropStage");
    if (!v || !stage) return;
    var wrap = $("sourcePreviewWrap");
    var maxW = wrap.clientWidth || 640;
    var maxH = 440;
    var scale = Math.min(maxW / v.width, maxH / v.height);
    stage.style.width = Math.round(v.width * scale) + "px";
    stage.style.height = Math.round(v.height * scale) + "px";
    syncBox();
  }

  function syncBox() {
    var v = state.video;
    var box = $("cropBox");
    if (!v || !box) return;
    var r = rectFromInputs();
    box.hidden = false;
    box.style.left = (r.x / v.width * 100) + "%";
    box.style.top = (r.y / v.height * 100) + "%";
    box.style.width = (r.w / v.width * 100) + "%";
    box.style.height = (r.h / v.height * 100) + "%";
  }

  function bindCropBox() {
    var box = $("cropBox");
    var stage = $("cropStage");
    if (!box || !stage) return;
    var drag = null;
    box.addEventListener("pointerdown", function (e) {
      if (!state.video) return;
      var handle = e.target.dataset
        ? e.target.dataset.handle : null;
      drag = {
        handle: handle || "move",
        startX: e.clientX, startY: e.clientY,
        rect: rectFromInputs(),
      };
      box.setPointerCapture(e.pointerId);
      e.preventDefault();
    });
    box.addEventListener("pointermove", function (e) {
      if (!drag || !state.video) return;
      var sr = stage.getBoundingClientRect();
      var dx = (e.clientX - drag.startX) / sr.width * state.video.width;
      var dy = (e.clientY - drag.startY) / sr.height * state.video.height;
      var r = drag.handle === "move"
        ? moveRect(drag.rect, dx, dy, state.video.width,
                   state.video.height)
        : resizeRect(drag.rect, drag.handle, dx, dy,
                     state.video.width, state.video.height,
                     aspectRatio());
      setInputs(r);
    });
    ["pointerup", "pointercancel"].forEach(function (ev) {
      box.addEventListener(ev, function () { drag = null; });
    });
    window.addEventListener("resize", fitStage);
  }

  function rectFromInputs() {
    return {
      x: parseInt($("cropX").value, 10) || 0,
      y: parseInt($("cropY").value, 10) || 0,
      w: parseInt($("cropW").value, 10) || 0,
      h: parseInt($("cropH").value, 10) || 0,
    };
  }

  function setInputs(rect) {
    $("cropX").value = rect.x;
    $("cropY").value = rect.y;
    $("cropW").value = rect.w;
    $("cropH").value = rect.h;
    updateRectInfo();
    syncBox();
  }

  // Trim time: accept what the video player shows, so nobody has to
  // convert minutes to seconds by hand (Haroon, 2026-12-11, 10-minute
  // video). "3:00" and "4:30" mean minutes:seconds, "1:02:30" means
  // hours:minutes:seconds, and a plain number still means seconds.
  // Returns null for empty, NaN for anything unreadable.
  function parseTrimTime(raw) {
    raw = String(raw || "").trim();
    if (raw === "") return null;
    if (raw.indexOf(":") === -1) return Number(raw);
    var parts = raw.split(":");
    if (parts.length < 2 || parts.length > 3) return NaN;
    var total = 0;
    for (var i = 0; i < parts.length; i++) {
      if (!/^\d+(\.\d+)?$/.test(parts[i].trim())) return NaN;
      var n = Number(parts[i]);
      // Minutes and seconds parts must stay under 60 ("3:90" is a typo).
      if (i > 0 && n >= 60) return NaN;
      total = total * 60 + n;
    }
    return total;
  }

  function trimFromInputs() {
    return {
      start: parseTrimTime($("trimStart").value),
      end: parseTrimTime($("trimEnd").value),
    };
  }

  // Trim validation (client-side; the server checks again).
  // Returns {ok: true, start, end} or {ok: false, message}.
  // start/end are null when the field is empty (full video).
  function validTrim() {
    var v = state.video;
    if (!v) {
      return { ok: false, message: "Pick a video first." };
    }
    var t = trimFromInputs();
    if (t.start !== null && (!isFinite(t.start) || t.start < 0)) {
      return { ok: false, message: "Start time is not clear. Write it like 3:00, or plain seconds like 180." };
    }
    if (t.start !== null && t.start >= v.duration) {
      return { ok: false, message: "Start is after the video ends (" +
        fmtTime(v.duration) + ")." };
    }
    if (t.end !== null && (!isFinite(t.end) || t.end <= 0)) {
      return { ok: false, message: "End time is not clear. Write it like 4:30, or plain seconds like 270." };
    }
    if (t.start !== null && t.end !== null && t.end <= t.start) {
      return { ok: false, message: "End must be after Start." };
    }
    if (t.end !== null && t.end > v.duration) {
      return { ok: false, message: "End is after the video ends (" +
        fmtTime(v.duration) + ")." };
    }
    return { ok: true, start: t.start, end: t.end };
  }

  // Clean frame (2026-12-12): logo/branding hatana bina object
  // kaate. Blur mode mein corner tick karo, poora frame rehta hai.
  // Edges mode mein percent edges kat-te hain aur aspect bachi hui
  // jagah ke centre mein fit hota hai (server hisaab karta hai,
  // preview aur export bilkul ek jaisay rehte hain).
  function cleanFromInputs() {
    var mode = $("cleanMode").value;
    if (mode === "blur") {
      var corners = [];
      if ($("logoTopLeft").checked) corners.push("top-left");
      if ($("logoTopRight").checked) corners.push("top-right");
      if ($("logoBottomLeft").checked) corners.push("bottom-left");
      if ($("logoBottomRight").checked) corners.push("bottom-right");
      if (!corners.length) {
        // Koi tick nahi = koi change nahi, error bhi nahi.
        return { ok: true, mode: "off", fields: { clean_mode: "off" } };
      }
      return { ok: true, mode: "blur", fields: {
        clean_mode: "blur", logo_corners: corners,
        logo_size: $("logoSize").value } };
    }
    if (mode === "edges") {
      var pct = {};
      var ids = { edge_left: "edgeLeft", edge_right: "edgeRight",
                  edge_top: "edgeTop", edge_bottom: "edgeBottom" };
      for (var key in ids) {
        var n = Number($(ids[key]).value);
        if (!isFinite(n) || n < 0 || n > 40) {
          return { ok: false,
            message: "Edge percent must be between 0 and 40." };
        }
        pct[key] = n;
      }
      if (pct.edge_left + pct.edge_right >= 80 ||
          pct.edge_top + pct.edge_bottom >= 80) {
        return { ok: false, message: "Edge trim is too much. Leave " +
          "at least 20 percent of the video in the middle." };
      }
      pct.clean_mode = "edges";
      pct.clean_aspect = $("aspect").value;
      return { ok: true, mode: "edges", fields: pct };
    }
    return { ok: true, mode: "off", fields: { clean_mode: "off" } };
  }

  function updateCleanRows() {
    var mode = $("cleanMode").value;
    $("logoCornersRow").hidden = mode !== "blur";
    $("logoSize").disabled = mode !== "blur";
    $("edgeTrimRow").hidden = mode !== "edges";
  }

  function updateRectInfo() {
    var v = state.video;
    var info = $("rectInfo");
    if (!v) {
      info.textContent = "Pick a video first, then set the rectangle.";
      return;
    }
    var r = rectFromInputs();
    if (r.w <= 0 || r.h <= 0) {
      info.textContent = "Width and height must be bigger than 0.";
      return;
    }
    if (r.x < 0 || r.y < 0 || r.x + r.w > v.width || r.y + r.h > v.height) {
      info.textContent = "Crop goes outside the video (" + v.width + "x" + v.height + ").";
      return;
    }
    info.textContent = "Crop: " + r.w + "x" + r.h + " at (" + r.x + ", " + r.y + ") of " +
      v.width + "x" + v.height + ".";
  }

  function setVideo(video) {
    state.video = video;
    rememberCurrentCropVideo(video.id);
    $("videoInfo").textContent = video.name + " — " + video.width + "x" + video.height +
      ", " + fmtTime(video.duration) + ".";
    var preview = $("sourcePreview");
    preview.src = video.url;
    $("sourcePreviewWrap").hidden = false;
    fitStage();
    $("previewWrap").hidden = true;
    $("exportResult").hidden = true;
    $("previewStatus").textContent = "";
    $("exportStatus").textContent = "";
    // Fresh video, fresh split: parts of the previous video must
    // not stay listed under the new one.
    $("splitStatus").textContent = "";
    $("partsList").textContent = "";
    $("splitProgressWrap").hidden = true;
    // Default rectangle: the full frame, even-sized.
    setInputs({
      x: 0,
      y: 0,
      w: evenDown(video.width),
      h: evenDown(video.height),
    });
    $("aspect").value = "custom";
    $("position").value = "center";
    // Fresh video, fresh trim: empty Start / End = full video.
    $("trimStart").value = "";
    $("trimEnd").value = "";
    // Fresh video, fresh clean frame: no corner ticked, edges 0,
    // taake pichli video ki setting galti se na lag jaye.
    ["logoTopLeft", "logoTopRight", "logoBottomLeft",
     "logoBottomRight"].forEach(function (id) { $(id).checked = false; });
    ["edgeLeft", "edgeRight", "edgeTop", "edgeBottom"].forEach(
      function (id) { $(id).value = 0; });
  }

  function applyPreset() {
    var v = state.video;
    if (!v) {
      $("rectInfo").textContent = "Pick a video first.";
      return;
    }
    var aspect = $("aspect").value;
    var position = $("position").value;
    var w;
    var h;
    if (aspect === "custom") {
      w = evenDown(parseInt($("cropW").value, 10) || v.width);
      h = evenDown(parseInt($("cropH").value, 10) || v.height);
    } else {
      var parts = aspect.split(":");
      var ratio = Number(parts[0]) / Number(parts[1]);
      h = v.height;
      w = Math.floor(h * ratio);
      if (w > v.width) {
        w = v.width;
        h = Math.floor(w / ratio);
      }
      w = evenDown(w);
      h = evenDown(h);
    }
    if (w <= 0 || h <= 0 || w > v.width || h > v.height) {
      $("rectInfo").textContent = "That rectangle does not fit this video.";
      return;
    }
    var x = Math.floor((v.width - w) / 2);
    var y = Math.floor((v.height - h) / 2);
    if (position === "top-left") { x = 0; y = 0; }
    else if (position === "top-center") { y = 0; }
    else if (position === "top-right") { x = v.width - w; y = 0; }
    else if (position === "center-left") { x = 0; }
    else if (position === "center-right") { x = v.width - w; }
    else if (position === "bottom-left") { x = 0; y = v.height - h; }
    else if (position === "bottom-center") { y = v.height - h; }
    else if (position === "bottom-right") { x = v.width - w; y = v.height - h; }
    setInputs({ x: x, y: y, w: w, h: h });
  }

  function validRect() {
    var v = state.video;
    if (!v) {
      $("previewStatus").textContent = "Pick a video first.";
      return null;
    }
    var r = rectFromInputs();
    r.w = evenDown(r.w);
    r.h = evenDown(r.h);
    $("cropW").value = r.w;
    $("cropH").value = r.h;
    if (r.w <= 0 || r.h <= 0) {
      $("previewStatus").textContent = "Width and height must be bigger than 0.";
      return null;
    }
    if (r.x < 0 || r.y < 0 || r.x + r.w > v.width || r.y + r.h > v.height) {
      $("previewStatus").textContent = "Crop goes outside the video (" +
        v.width + "x" + v.height + ").";
      return null;
    }
    return r;
  }

  async function postJson(url, body) {
    var res = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    var data = await res.json().catch(function () { return {}; });
    if (!res.ok) {
      throw new Error(data.detail || data.error || data.message ||
        ("Request failed: " + res.status));
    }
    return data;
  }

  async function uploadFile(file) {
    $("fileNameLine").textContent = "Uploading " + file.name + " ...";
    var form = new FormData();
    form.append("file", file);
    var res = await fetch("/api/crop/upload", { method: "POST", body: form });
    var data = await res.json().catch(function () { return {}; });
    if (!res.ok) {
      throw new Error(data.detail || data.error || data.message ||
        ("Upload failed: " + res.status));
    }
    $("fileNameLine").textContent = "Uploaded: " + file.name;
    setVideo(data);
    await loadSavedVideos(data.id);
  }

  async function loadSavedVideos(selectId) {
    var res = await fetch("/api/crop/videos");
    var data = await res.json().catch(function () { return []; });
    var select = $("savedVideo");
    select.innerHTML = '<option value="">— choose a saved video —</option>';
    (Array.isArray(data) ? data : []).forEach(function (v) {
      var opt = document.createElement("option");
      opt.value = v.id;
      opt.textContent = v.name + " (" + v.width + "x" + v.height + ", " +
        fmtTime(v.duration) + ")";
      opt.dataset.video = JSON.stringify(v);
      select.appendChild(opt);
    });
    if (selectId) {
      select.value = selectId;
    }
  }

  // Restore the last-picked video after the saved list loads: if the
  // remembered id is still there, select it exactly as a manual pick
  // would. A deleted video just forgets the pointer.
  function restoreCropVideo() {
    var savedId = currentCropVideoId();
    if (!savedId) return;
    var select = $("savedVideo");
    var opt = select.querySelector('option[value="' + savedId + '"]');
    if (!opt || !opt.dataset.video) {
      forgetCurrentCropVideo();
      return;
    }
    select.value = savedId;
    setVideo(JSON.parse(opt.dataset.video));
  }

  function bind() {
    $("splitBtn").addEventListener("click", runSplit);
    var dropArea = $("dropArea");
    var input = $("cropInput");
    dropArea.addEventListener("click", function () { input.click(); });
    dropArea.addEventListener("keydown", function (e) {
      if (e.key === "Enter" || e.key === " ") { e.preventDefault(); input.click(); }
    });
    dropArea.addEventListener("dragover", function (e) {
      e.preventDefault(); dropArea.classList.add("drag-over");
    });
    dropArea.addEventListener("dragleave", function () {
      dropArea.classList.remove("drag-over");
    });
    dropArea.addEventListener("drop", function (e) {
      e.preventDefault(); dropArea.classList.remove("drag-over");
      if (e.dataTransfer.files.length) {
        uploadFile(e.dataTransfer.files[0]).catch(function (err) {
          $("fileNameLine").textContent = err.message;
        });
      }
    });
    input.addEventListener("change", function () {
      if (input.files.length) {
        uploadFile(input.files[0]).catch(function (err) {
          $("fileNameLine").textContent = err.message;
        });
      }
    });

    bindCropBox();
    ["dragover", "drop"].forEach(function (ev) {
      document.addEventListener(ev, function (e) { e.preventDefault(); });
    });
    document.addEventListener("drop", function (e) {
      if (e.dataTransfer && e.dataTransfer.files.length &&
          !dropArea.contains(e.target)) {
        uploadFile(e.dataTransfer.files[0]).catch(function (err) {
          $("fileNameLine").textContent = err.message;
        });
      }
    });
    $("savedVideo").addEventListener("change", function () {
      var select = $("savedVideo");
      var opt = select.options[select.selectedIndex];
      if (!opt || !opt.dataset.video) {
        return;
      }
      setVideo(JSON.parse(opt.dataset.video));
    });
    ["cropX", "cropY", "cropW", "cropH"].forEach(function (id) {
      $(id).addEventListener("input", function () {
        updateRectInfo(); syncBox();
      });
    });
    $("applyPresetBtn").addEventListener("click", applyPreset);
    $("cleanMode").addEventListener("change", updateCleanRows);
    updateCleanRows();

    // Edges mode mein rectangle server edge percents se banata hai,
    // is liye X/Y/Width/Height check nahi hota; baaki modes mein
    // rectangle waisa hi check hota hai jaisa pehle hota tha.
    function rectForClean(clean, statusId) {
      if (!state.video) {
        $(statusId).textContent = "Pick a video first.";
        return null;
      }
      if (clean.mode === "edges") {
        return rectFromInputs();
      }
      return validRect();
    }

    $("previewBtn").addEventListener("click", async function () {
      var clean = cleanFromInputs();
      if (!clean.ok) {
        $("previewStatus").textContent = clean.message;
        return;
      }
      var r = rectForClean(clean, "previewStatus");
      if (!r) {
        return;
      }
      var t = validTrim();
      if (!t.ok) {
        $("previewStatus").textContent = t.message;
        return;
      }
      $("previewStatus").textContent = "Making a 5-second preview ...";
      try {
        var body = {
          video_id: state.video.id, x: r.x, y: r.y, w: r.w, h: r.h,
          start: t.start, end: t.end,
        };
        Object.assign(body, clean.fields);
        var data = await postJson("/api/crop/preview", body);
        $("previewPlayer").src = data.preview_url;
        $("previewWrap").hidden = false;
        $("previewStatus").textContent = "Preview ready — " +
          (data.width || r.w) + "x" + (data.height || r.h) +
          (data.preview_start !== null && data.preview_start !== undefined
            ? ", from " + data.preview_start + "s." : ".") +
          " Check the object is whole and no logo shows.";
      } catch (err) {
        $("previewStatus").textContent = err.message;
      }
    });

    $("exportBtn").addEventListener("click", async function () {
      var clean = cleanFromInputs();
      if (!clean.ok) {
        $("exportStatus").textContent = clean.message;
        return;
      }
      var r = rectForClean(clean, "exportStatus");
      if (!r) {
        if (clean.mode !== "edges") {
          $("exportStatus").textContent = $("previewStatus").textContent;
        }
        return;
      }
      var t = validTrim();
      if (!t.ok) {
        $("exportStatus").textContent = t.message;
        return;
      }
      $("exportStatus").textContent = "Cropping the full video ...";
      try {
        var body = {
          video_id: state.video.id, x: r.x, y: r.y, w: r.w, h: r.h,
          start: t.start, end: t.end,
        };
        Object.assign(body, clean.fields);
        var data = await postJson("/api/crop/export", body);
        $("exportPlayer").src = data.download_url;
        var link = $("downloadLink");
        link.href = data.download_url;
        link.setAttribute("download", data.filename);
        link.textContent = "Download cropped video (" + data.filename + ")";
        $("exportResult").hidden = false;
        $("exportStatus").textContent = "Done — cropped to " +
          data.width + "x" + data.height +
          (data.duration !== undefined && data.duration !== null
            ? ", " + Math.round(data.duration) + " seconds." : ".");
      } catch (err) {
        $("exportStatus").textContent = err.message;
      }
    });
  }


  // ---- Split a long video into parts (Haroon 2026-12-14) --------
  // Same job + progress pattern as the Download page: POST starts
  // a background job, SSE streams progress, polling is the
  // fallback. Parts are saved server-side in storage/videos/, so
  // "Use in Shorts Maker" is the same saved_video redirect the
  // Download page uses. No second upload, no re-download.
  var splitEventSource = null;

  function fmtHms(seconds) {
    seconds = Math.max(0, Math.round(seconds || 0));
    var h = Math.floor(seconds / 3600);
    var m = Math.floor((seconds % 3600) / 60);
    var sec = seconds % 60;
    var mm = h > 0 && m < 10 ? "0" + m : String(m);
    return (h > 0 ? h + ":" : "") + mm + ":" +
      (sec < 10 ? "0" : "") + sec;
  }

  function fmtSize(bytes) {
    if (!bytes && bytes !== 0) return "";
    if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + " KB";
    if (bytes < 1024 * 1024 * 1024) {
      return (bytes / (1024 * 1024)).toFixed(1) + " MB";
    }
    return (bytes / (1024 * 1024 * 1024)).toFixed(2) + " GB";
  }

  function showSplitProgress(progress, stage) {
    var pct = Math.round(Math.max(0, Math.min(1, progress || 0)) * 100);
    $("splitProgressWrap").hidden = false;
    $("splitProgressFill").style.width = pct + "%";
    $("splitProgressBar").setAttribute("aria-valuenow", String(pct));
    if (stage) $("splitProgressStage").textContent = stage;
  }

  function renderParts(parts) {
    var list = $("partsList");
    list.textContent = "";
    (parts || []).forEach(function (part) {
      var row = document.createElement("div");
      row.className = "btn-row";
      var label = document.createElement("span");
      label.textContent = "Part " + part.index + " \u2014 " +
        fmtHms(part.start) + " to " + fmtHms(part.end) + " \u00b7 " +
        fmtHms(part.duration) + " long" +
        (part.size_bytes ? " \u00b7 " + fmtSize(part.size_bytes) : "");
      var download = document.createElement("a");
      download.className = "btn btn-primary";
      download.textContent = "Download";
      download.href = part.download_url || part.url || "#";
      download.setAttribute("download", part.filename || "");
      var use = document.createElement("button");
      use.type = "button";
      use.className = "btn btn-secondary";
      use.textContent = "Use in Shorts Maker";
      use.addEventListener("click", function () {
        // Same handoff as the Download page: main page reads
        // ?saved_video= and keeps this part ready for Find Hooks.
        window.location.href = "/main?saved_video=" +
          encodeURIComponent(part.video_id) + "&name=" +
          encodeURIComponent(part.filename || part.video_id);
      });
      row.appendChild(label);
      row.appendChild(download);
      row.appendChild(use);
      list.appendChild(row);
    });
  }

  function handleSplitJobData(data) {
    if (data.done) {
      if (splitEventSource) { splitEventSource.close(); splitEventSource = null; }
      $("splitBtn").disabled = false;
      $("splitProgressWrap").hidden = true;
      if (data.error) {
        $("splitStatus").textContent = data.error;
        return;
      }
      if (data.result) {
        var parts = data.result.parts || [];
        $("splitStatus").textContent = parts.length +
          " part(s) ready. Download a part, or send it to the " +
          "main page and press Find Hooks there.";
        renderParts(parts);
        loadSavedVideos().catch(function () { /* list refresh only */ });
      }
      return;
    }
    var stage = data.stage || "";
    if (typeof data.elapsed === "number" && data.elapsed >= 5) {
      stage += " (" + fmtHms(data.elapsed) + " elapsed)";
    }
    if (typeof data.progress === "number") {
      showSplitProgress(data.progress, stage);
    } else if (stage) {
      $("splitProgressStage").textContent = stage;
    }
  }

  function pollSplitJob(jobId, tries) {
    fetch("/api/jobs/" + encodeURIComponent(jobId))
      .then(function (res) { return res.json(); })
      .then(function (data) {
        handleSplitJobData(data);
        if (!data.done) {
          setTimeout(function () { pollSplitJob(jobId, 0); }, 2000);
        }
      })
      .catch(function () {
        if (tries < 15) {
          setTimeout(function () { pollSplitJob(jobId, tries + 1); }, 2000);
          return;
        }
        $("splitBtn").disabled = false;
        $("splitProgressWrap").hidden = true;
        $("splitStatus").textContent =
          "Connection to the job was lost. Try again.";
      });
  }

  async function runSplit() {
    if (!state.video) {
      $("splitStatus").textContent = "Pick a video in Step 1 first.";
      return;
    }
    var minutes = parseInt($("partMinutes").value, 10) || 30;
    $("splitBtn").disabled = true;
    $("partsList").textContent = "";
    $("splitStatus").textContent = "";
    showSplitProgress(0.02, "Starting...");
    try {
      var data = await postJson("/api/crop/split", {
        video_id: state.video.id, part_minutes: minutes,
      });
      if (!data.job_id) throw new Error("Split failed. Try again.");
      splitEventSource = new EventSource(
        "/api/jobs/" + encodeURIComponent(data.job_id) + "/events");
      splitEventSource.onmessage = function (event) {
        var payload;
        try { payload = JSON.parse(event.data); } catch (e) { return; }
        handleSplitJobData(payload);
      };
      splitEventSource.onerror = function () {
        // Stream dropped: the job is probably still running.
        if (splitEventSource) { splitEventSource.close(); splitEventSource = null; }
        pollSplitJob(data.job_id, 0);
      };
    } catch (err) {
      $("splitBtn").disabled = false;
      $("splitProgressWrap").hidden = true;
      $("splitStatus").textContent = err.message || "Split failed. Try again.";
    }
  }


  /* ---------- Visual trim timeline (Haroon 2026-12-14) ---------- */
  function clampTrim(start, end, duration, minLen) {
    var d = Math.max(0, Number(duration) || 0);
    var min = Math.min(minLen || 1, d || 1);
    var s = Math.max(0, Math.min(Number(start) || 0, d));
    var e = Math.max(0, Math.min(
      end === null || end === undefined ? d : Number(end), d));
    if (e - s < min) {
      e = Math.min(d, s + min);
      s = Math.max(0, e - min);
    }
    return { start: s, end: e };
  }

  function syncTrimTimeline() {
    var video = $("sourcePreview");
    var bar = $("trimTimeline");
    if (!video || !bar || !video.duration) return;
    var t = trimFromInputs();
    var range = clampTrim(t.start || 0,
      t.end === null ? video.duration : t.end, video.duration);
    var pct = function (v) {
      return (v / video.duration * 100) + "%";
    };
    $("trimRange").style.left = pct(range.start);
    $("trimRange").style.width = pct(range.end - range.start);
    $("trimHandleStart").style.left = pct(range.start);
    $("trimHandleEnd").style.left = pct(range.end);
    $("trimPlayhead").style.left = pct(video.currentTime || 0);
  }

  function bindTrimTimeline() {
    var bar = $("trimTimeline");
    var video = $("sourcePreview");
    if (!bar || !video) return;
    var dragging = null;
    function timeAt(event) {
      var rect = bar.getBoundingClientRect();
      var frac = (event.clientX - rect.left) / rect.width;
      return Math.max(0, Math.min(1, frac)) *
        (video.duration || 0);
    }
    function apply(which, time) {
      var t = trimFromInputs();
      var start = t.start || 0;
      var end = t.end === null ? video.duration : t.end;
      if (which === "start") start = time; else end = time;
      var range = clampTrim(start, end, video.duration);
      $("trimStart").value = fmtTime(range.start);
      $("trimEnd").value = fmtTime(range.end);
      video.currentTime = which === "start"
        ? range.start : Math.max(range.start, range.end - 0.1);
      syncTrimTimeline();
    }
    bar.addEventListener("pointerdown", function (event) {
      if (!video.duration) return;
      var which = event.target.getAttribute("data-trim");
      if (!which) {
        video.currentTime = timeAt(event);
        syncTrimTimeline();
        return;
      }
      dragging = which;
      bar.setPointerCapture(event.pointerId);
      apply(which, timeAt(event));
    });
    bar.addEventListener("pointermove", function (event) {
      if (dragging) apply(dragging, timeAt(event));
    });
    ["pointerup", "pointercancel"].forEach(function (name) {
      bar.addEventListener(name, function () { dragging = null; });
    });
    ["trimStart", "trimEnd"].forEach(function (id) {
      $(id).addEventListener("input", syncTrimTimeline);
      $(id).addEventListener("change", syncTrimTimeline);
    });
    video.addEventListener("loadedmetadata", syncTrimTimeline);
    video.addEventListener("timeupdate", function () {
      var t = trimFromInputs();
      if (t.end !== null && video.currentTime >= t.end &&
          !video.paused) {
        video.pause();
        video.currentTime = t.start || 0;
      }
      syncTrimTimeline();
    });
  }

  var geometry = { clampRect: clampRect, moveRect: moveRect,
                   resizeRect: resizeRect, evenDown: evenDown,
                   clampTrim: clampTrim };
  if (typeof module !== "undefined" && module.exports) {
    module.exports = geometry;
  }
  if (typeof window !== "undefined") {
    window.__cropGeometry = geometry;
  }

  document.addEventListener("DOMContentLoaded", function () {
    bind();
    bindTrimTimeline();
    loadSavedVideos().then(function () {
      restoreCropVideo();
    }).catch(function () {
      $("videoInfo").textContent = "Could not list saved videos.";
    });
  });
})();
