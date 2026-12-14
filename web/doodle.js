/* Doodle page: song clip -> lyrics with word timing -> style +
   editable lines/poses -> doodle video. Jobs reuse the shared
   SSE/polling + Cancel infra (state.js adds the Cancel button).
   Lines/token persist in sessionStorage so page switches and
   returns do not reset the work. */
(function () {
  "use strict";
  function el(id) { return document.getElementById(id); }
  var POSES = ["happy", "love", "angry", "sad", "cool", "flower",
               "point", "sleep"];
  var state = { token: null, lines: [] };
  try {
    var saved = JSON.parse(
      sessionStorage.getItem("sm-doodle") || "null");
    if (saved && saved.token) state = saved;
  } catch (e) { /* fresh */ }

  function persist() {
    try {
      sessionStorage.setItem("sm-doodle", JSON.stringify(state));
    } catch (e) { /* storage unavailable */ }
  }
  function setStatus(text, kind) {
    var box = el("doodleStatus");
    box.textContent = text || "";
    box.className = "status-box" + (kind ? " " + kind : "");
  }
  function showProgress(progress, stage) {
    el("doodleProgressWrap").hidden = false;
    var pct = Math.max(0, Math.min(100, Math.round(progress * 100)));
    el("doodleProgressFill").style.width = pct + "%";
    el("doodleProgressBar").setAttribute("aria-valuenow", String(pct));
    if (stage) el("doodleProgressStage").textContent = stage;
  }
  function busy(on) {
    el("doodleLyricsBtn").disabled = on;
    el("doodleExportBtn").disabled = on;
    if (!on) el("doodleProgressWrap").hidden = true;
  }

  function renderLines() {
    var box = el("doodleLines");
    box.innerHTML = "";
    state.lines.forEach(function (line, i) {
      var row = document.createElement("div");
      row.className = "field doodle-line";
      var label = document.createElement("label");
      label.textContent = "Line " + (i + 1);
      var input = document.createElement("input");
      input.type = "text";
      input.value = line.text;
      input.setAttribute("aria-label", "Line " + (i + 1) + " text");
      input.addEventListener("input", function () {
        state.lines[i].text = input.value;
        persist();
      });
      var select = document.createElement("select");
      select.setAttribute("aria-label", "Line " + (i + 1) + " pose");
      POSES.forEach(function (pose) {
        var opt = document.createElement("option");
        opt.value = pose;
        opt.textContent = pose;
        if (pose === line.pose) opt.selected = true;
        select.appendChild(opt);
      });
      select.addEventListener("change", function () {
        state.lines[i].pose = select.value;
        persist();
      });
      row.appendChild(label);
      row.appendChild(input);
      row.appendChild(select);
      box.appendChild(row);
    });
    el("doodleEditCard").hidden = !state.lines.length;
  }

  function listen(jobId, onResult) {
    var source = new EventSource(
      "/api/jobs/" + encodeURIComponent(jobId) + "/events");
    function handle(data) {
      if (data.done) {
        source.close();
        busy(false);
        if (data.error) { setStatus(data.error, "error"); return; }
        onResult(data.result || {});
        return;
      }
      if (typeof data.progress === "number") {
        showProgress(data.progress, data.stage);
      }
    }
    source.onmessage = function (event) {
      try { handle(JSON.parse(event.data)); } catch (e) { /* skip */ }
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

  function start(url, options, onResult) {
    busy(true);
    setStatus("");
    fetch(url, options)
      .then(function (r) {
        return r.json().then(function (d) { return { ok: r.ok, d: d }; });
      })
      .then(function (res) {
        if (!res.ok || !res.d.job_id) {
          busy(false);
          setStatus(res.d.error || "Something went wrong.", "error");
          return;
        }
        listen(res.d.job_id, onResult);
      })
      .catch(function () {
        busy(false);
        setStatus("Could not reach the server. Try again.", "error");
      });
  }

  el("doodleLyricsBtn").addEventListener("click", function () {
    var file = el("doodleFile").files[0];
    if (!file) {
      setStatus("Choose a song clip first.", "error");
      return;
    }
    var form = new FormData();
    form.append("file", file);
    form.append("language", el("doodleLanguage").value);
    start("/api/doodle/lyrics", { method: "POST", body: form },
      function (result) {
        state = { token: result.token, lines: result.lines || [] };
        persist();
        renderLines();
        setStatus("Lyrics ready. Style chuno, lines theek karo, " +
                  "phir Make Doodle Video dabao.", "success");
      });
  });

  el("doodleExportBtn").addEventListener("click", function () {
    if (!state.token) {
      setStatus("Upload the song clip again first.", "error");
      return;
    }
    start("/api/doodle/export", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        token: state.token,
        template: el("doodleTemplate").value,
        size: el("doodleSize").value,
        lines: state.lines
      })
    }, function (result) {
      el("doodleVideo").src = result.video_url || "";
      el("doodleDownloadLink").href = result.video_url || "#";
      el("doodleResult").hidden = false;
      setStatus(result.status || "Doodle video ready.", "success");
    });
  });

  if (state.lines.length) renderLines();
})();
