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
    var script = text;
    if (reference) {
      script += "\n[Narrator] Reference: " + reference + ".";
    }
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
    form.append("voice", "ur-PK-AsadNeural");
    form.append("voice_style", "islamic");
    form.append("preset", "islamic_hadees");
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
  el("approveHadeesBtn").addEventListener("click", approve);
})();
