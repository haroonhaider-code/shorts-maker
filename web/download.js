/* Shorts Maker — Download page.
   Paste a public video link, download it, then save the MP4 or
   send it to the main page ("Use in Shorts Maker"). The download
   itself is the same engine as the main-page link box; this page
   only gives it its own place in the header. Plain fetch /
   EventSource, no frameworks. All API text goes in with
   textContent, never innerHTML. */

(function () {
  "use strict";

  function el(id) { return document.getElementById(id); }

  var result = null;      // last download result from the job
  var eventSource = null;

  function setStatus(message, kind) {
    var box = el("statusBox");
    box.textContent = message || "";
    box.classList.remove("error", "success");
    if (kind) box.classList.add(kind);
  }

  function showProgress(progress, stage) {
    var pct = Math.round(Math.max(0, Math.min(1, progress || 0)) * 100);
    el("progressWrap").hidden = false;
    el("progressFill").style.width = pct + "%";
    el("progressBar").setAttribute("aria-valuenow", String(pct));
    if (stage) el("progressStage").textContent = stage;
  }

  function hideProgress() { el("progressWrap").hidden = true; }

  function closeEventSource() {
    if (eventSource) { eventSource.close(); eventSource = null; }
  }

  function fmtSize(bytes) {
    if (!bytes && bytes !== 0) return "";
    if (bytes < 1024) return bytes + " B";
    if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + " KB";
    return (bytes / (1024 * 1024)).toFixed(1) + " MB";
  }

  function fmtTime(seconds) {
    seconds = Math.max(0, Math.round(seconds || 0));
    var m = Math.floor(seconds / 60);
    var s = seconds % 60;
    return m + ":" + (s < 10 ? "0" : "") + s;
  }

  function showResult(data) {
    result = data;
    el("resultCard").hidden = false;
    var player = el("resultPlayer");
    if (data.url) player.src = data.url;
    var parts = [];
    if (data.filename) parts.push(data.filename);
    if (data.size_bytes) parts.push(fmtSize(data.size_bytes));
    if (data.duration) parts.push(fmtTime(data.duration) + " long");
    if (data.width && data.height) {
      parts.push(data.width + "x" + data.height);
    }
    el("resultInfo").textContent = parts.join(" · ");
    var save = el("saveLink");
    save.textContent = data.is_audio ? "Download MP3"
                                     : "Download MP4";
    el("useBtn").hidden = !!data.is_audio;
    player.hidden = !!data.is_audio;
    save.href = data.download_url || data.url || "#";
    if (data.filename) save.setAttribute("download", data.filename);
    el("resultCard").scrollIntoView({ behavior: "smooth" });
  }

  function listenForJobEvents(jobId) {
    eventSource = new EventSource(
      "/api/jobs/" + encodeURIComponent(jobId) + "/events");
    eventSource.onmessage = function (event) {
      var data;
      try { data = JSON.parse(event.data); } catch (e) { return; }
      handleJobData(data);
    };
    eventSource.onerror = function () {
      // Stream dropped: job may still be running. Poll instead
      // of declaring failure (Haroon 2026-12-13).
      closeEventSource();
      pollJob(jobId, 0);
    };
  }

  function pollJob(jobId, tries) {
    fetch("/api/jobs/" + encodeURIComponent(jobId))
      .then(function (res) { return res.json(); })
      .then(function (data) {
        handleJobData(data);
        if (!data.done) {
          setTimeout(function () { pollJob(jobId, 0); }, 2000);
        }
      })
      .catch(function () {
        if (tries < 15) {
          setTimeout(function () { pollJob(jobId, tries + 1); }, 2000);
          return;
        }
        el("downloadBtn").disabled = false;
        hideProgress();
        setStatus("Download failed. Try again.", "error");
      });
  }

  function handleJobData(data) {
      if (data.done) {
        closeEventSource();
        el("downloadBtn").disabled = false;
        hideProgress();
        if (data.error) {
          setStatus(data.error, "error");
          return;
        }
        if (data.result) {
          setStatus("Download complete.", "success");
          showResult(data.result);
        }
        return;
      }
      var stage = data.stage || "";
      if (typeof data.elapsed === "number" && data.elapsed >= 5) {
        var m = Math.floor(data.elapsed / 60);
        var s = data.elapsed % 60;
        stage += " (" + m + ":" + (s < 10 ? "0" : "") + s
          + " elapsed)";
      }
      if (typeof data.progress === "number") {
        showProgress(data.progress, stage);
      } else if (stage) {
        el("progressStage").textContent = stage;
      }
  }

  function preferredQuality() {
    try {
      return localStorage.getItem(
        "sm-default-defaultDownloadQuality") || "best";
    } catch (e) { return "best"; }
  }

  function runDownload(formatChoice) {
    var url = el("videoUrl").value.trim();
    if (!url) {
      setStatus("Paste a YouTube, Snapchat Spotlight, TikTok or " +
                "Pinterest link first.", "error");
      return;
    }
    if (!formatChoice) { fetchInfo(url); return; }
    closeEventSource();
    el("resultCard").hidden = true;
    result = null;
    setStatus("Downloading. This can take a while for a long video.");
    el("downloadBtn").disabled = true;
    showProgress(0.02, "Starting...");

    fetch("/api/download", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url: url,
                             format_choice: formatChoice })
    })
      .then(function (res) {
        return res.json().then(function (data) {
          if (!res.ok || data.error) {
            throw new Error(data.error ||
              ("Download failed (HTTP " + res.status + ")."));
          }
          return data;
        });
      })
      .then(function (data) {
        if (!data.job_id) throw new Error("Download failed. Try again.");
        listenForJobEvents(data.job_id);
      })
      .catch(function (err) {
        el("downloadBtn").disabled = false;
        hideProgress();
        setStatus(err.message || "Download failed. Try again.", "error");
      });
  }

  function useInShortsMaker() {
    if (!result || !result.video_id) return;
    // Main page reads ?saved_video= and keeps this video ready
    // for Find Hooks (no re-upload, no second download).
    window.location.href = "/main?saved_video=" +
      encodeURIComponent(result.video_id) +
      "&name=" + encodeURIComponent(result.filename || result.video_id);
  }

  function fetchInfo(url) {
    setStatus("Reading the link...");
    el("downloadBtn").disabled = true;
    showProgress(0.05, "Reading the link...");
    fetch("/api/download/info", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url: url })
    })
      .then(function (res) {
        return res.json().then(function (data) {
          if (!res.ok || data.error) {
            throw new Error(data.error ||
              "Could not read this link. Try again.");
          }
          return data;
        });
      })
      .then(function (data) {
        el("downloadBtn").disabled = false;
        hideProgress();
        setStatus("Choose a quality below.", "success");
        el("videoInfo").hidden = false;
        var thumb = el("infoThumb");
        if (data.thumbnail) { thumb.src = data.thumbnail; }
        thumb.hidden = !data.thumbnail;
        el("infoTitle").textContent = data.title || "Video";
        var meta = [];
        if (data.service) meta.push(data.service);
        if (data.uploader) meta.push(data.uploader);
        if (data.duration) meta.push(fmtTime(data.duration) + " long");
        el("infoMeta").textContent = meta.join(" \u00b7 ");
        var row = el("qualityRow");
        row.innerHTML = "";
        (data.options || [{ choice: "best",
          label: "MP4 - Best quality" }]).forEach(function (opt) {
          var btn = document.createElement("button");
          btn.type = "button";
          btn.className = "btn btn-primary quality-btn";
          btn.textContent = opt.label +
            (opt.size_bytes ? " (" + fmtSize(opt.size_bytes) + ")"
                            : "") +
            (opt.choice === preferredQuality()
              ? " (your default)" : "");
          btn.addEventListener("click", function () {
            runDownload(opt.choice);
          });
          row.appendChild(btn);
        });
        el("videoInfo").scrollIntoView({ behavior: "smooth" });
      })
      .catch(function (err) {
        // Haroon 2026-12-14: link paste kiya, error aaya, download
        // hi nahi hua. Reading the info can fail (bot wall on the
        // info request) while the actual download would still
        // work through the fallback chain, so never dead-end
        // here: offer a direct best-quality download button.
        el("downloadBtn").disabled = false;
        hideProgress();
        setStatus((err.message || "Could not read this link.") +
          " You can still try downloading directly below.",
          "error");
        el("videoInfo").hidden = false;
        el("infoThumb").hidden = true;
        el("infoTitle").textContent = "Video";
        el("infoMeta").textContent = "";
        var row = el("qualityRow");
        row.innerHTML = "";
        var btn = document.createElement("button");
        btn.type = "button";
        btn.className = "btn btn-primary quality-btn";
        btn.textContent = "Download MP4 - Best quality";
        btn.addEventListener("click", function () {
          runDownload("best");
        });
        row.appendChild(btn);
      });
  }

  el("downloadBtn").addEventListener("click", function () {
    runDownload();
  });
  el("videoUrl").addEventListener("paste", function () {
    setTimeout(function () {
      var url = el("videoUrl").value.trim();
      if (/^https?:\/\//i.test(url)) fetchInfo(url);
    }, 50);
  });
  el("videoUrl").addEventListener("keydown", function (e) {
    if (e.key === "Enter") runDownload();
  });
  el("useBtn").addEventListener("click", useInShortsMaker);
})();
