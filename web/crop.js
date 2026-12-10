// Shorts Maker — Crop page.
// Upload or pick a video, choose a crop rectangle, preview it, export it.
// Plain JavaScript, no framework. Talks to /api/crop/* on the same server.
(function () {
  "use strict";

  var $ = function (id) { return document.getElementById(id); };

  var state = {
    video: null, // {id, name, width, height, duration, url}
  };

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
    $("videoInfo").textContent = video.name + " — " + video.width + "x" + video.height +
      ", " + fmtTime(video.duration) + ".";
    var preview = $("sourcePreview");
    preview.src = video.url;
    $("sourcePreviewWrap").hidden = false;
    $("previewWrap").hidden = true;
    $("exportResult").hidden = true;
    $("previewStatus").textContent = "";
    $("exportStatus").textContent = "";
    // Default rectangle: the full frame, even-sized.
    setInputs({
      x: 0,
      y: 0,
      w: evenDown(video.width),
      h: evenDown(video.height),
    });
    $("aspect").value = "custom";
    $("position").value = "center";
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

  function bind() {
    var dropArea = $("dropArea");
    var input = $("cropInput");
    dropArea.addEventListener("click", function () { input.click(); });
    dropArea.addEventListener("keydown", function (e) {
      if (e.key === "Enter" || e.key === " ") { e.preventDefault(); input.click(); }
    });
    dropArea.addEventListener("dragover", function (e) { e.preventDefault(); });
    dropArea.addEventListener("drop", function (e) {
      e.preventDefault();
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

    $("savedVideo").addEventListener("change", function () {
      var select = $("savedVideo");
      var opt = select.options[select.selectedIndex];
      if (!opt || !opt.dataset.video) {
        return;
      }
      setVideo(JSON.parse(opt.dataset.video));
    });

    ["cropX", "cropY", "cropW", "cropH"].forEach(function (id) {
      $(id).addEventListener("input", updateRectInfo);
    });
    $("applyPresetBtn").addEventListener("click", applyPreset);

    $("previewBtn").addEventListener("click", async function () {
      var r = validRect();
      if (!r) {
        return;
      }
      $("previewStatus").textContent = "Making a 5-second preview ...";
      try {
        var data = await postJson("/api/crop/preview", {
          video_id: state.video.id, x: r.x, y: r.y, w: r.w, h: r.h,
        });
        $("previewPlayer").src = data.preview_url;
        $("previewWrap").hidden = false;
        $("previewStatus").textContent = "Preview ready — " + r.w + "x" + r.h + ".";
      } catch (err) {
        $("previewStatus").textContent = err.message;
      }
    });

    $("exportBtn").addEventListener("click", async function () {
      var r = validRect();
      if (!r) {
        $("exportStatus").textContent = $("previewStatus").textContent;
        return;
      }
      $("exportStatus").textContent = "Cropping the full video ...";
      try {
        var data = await postJson("/api/crop/export", {
          video_id: state.video.id, x: r.x, y: r.y, w: r.w, h: r.h,
        });
        $("exportPlayer").src = data.download_url;
        var link = $("downloadLink");
        link.href = data.download_url;
        link.setAttribute("download", data.filename);
        link.textContent = "Download cropped video (" + data.filename + ")";
        $("exportResult").hidden = false;
        $("exportStatus").textContent = "Done — cropped to " +
          data.width + "x" + data.height + ".";
      } catch (err) {
        $("exportStatus").textContent = err.message;
      }
    });
  }

  document.addEventListener("DOMContentLoaded", function () {
    bind();
    loadSavedVideos().catch(function () {
      $("videoInfo").textContent = "Could not list saved videos.";
    });
  });
})();
