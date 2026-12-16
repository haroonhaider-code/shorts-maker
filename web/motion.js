/* Motion page: reference style save + motion graphics export. */
(function () {
  "use strict";
  function $(id) { return document.getElementById(id); }
  function loadStyles(selected) {
    fetch("/api/motion/styles").then(function (r) { return r.json(); })
      .then(function (data) {
        var sel = $("motionStyle");
        sel.innerHTML = "";
        (data.styles || []).forEach(function (s) {
          var o = document.createElement("option");
          o.value = s.id;
          o.textContent = s.name + " (" + s.bg + " / " + s.accent + ")";
          sel.appendChild(o);
        });
        if (selected) sel.value = selected;
      }).catch(function () {});
  }
  loadStyles();
  $("refBtn").addEventListener("click", function () {
    var f = $("refFile").files[0];
    if (!f) { $("refStatus").textContent = "Reference image ya clip choose karo."; return; }
    var fd = new FormData();
    fd.append("file", f);
    fd.append("name", $("refName").value || "My style");
    $("refStatus").textContent = "Style nikal raha hai...";
    fetch("/api/motion/reference", { method: "POST", body: fd })
      .then(function (r) { return r.json(); })
      .then(function (data) {
        if (data.error) { $("refStatus").textContent = data.error; return; }
        $("refStatus").textContent = data.status +
          " Rang: " + (data.palette || []).join(", ");
        loadStyles(data.style.id);
      }).catch(function () {
        $("refStatus").textContent = "Style save nahi hua, dobara try karo.";
      });
  });
  $("motionBtn").addEventListener("click", function () {
    var body = {
      title: $("motionTitle").value,
      script: $("motionScript").value,
      template: $("motionTemplate").value,
      style_id: $("motionStyle").value || "default",
      voice: $("motionVoice").checked,
      voice_name: $("motionVoiceName").value
    };
    if (!body.script.trim()) {
      $("motionStatus").textContent = "Script likho pehle, har line ek scene.";
      return;
    }
    $("motionProgressWrap").hidden = false;
    $("motionStatus").textContent = "";
    fetch("/api/motion/export", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body)
    }).then(function (r) { return r.json(); })
      .then(function (data) {
        if (data.error) { $("motionStatus").textContent = data.error; return; }
        poll(data.job_id);
      }).catch(function () {
        $("motionStatus").textContent = "Video shuru nahi hui, dobara try karo.";
      });
  });
  function poll(jobId) {
    fetch("/api/jobs/" + encodeURIComponent(jobId))
      .then(function (r) { return r.json(); })
      .then(function (data) {
        $("motionProgressFill").style.width =
          Math.round((data.progress || 0) * 100) + "%";
        $("motionProgressStage").textContent = data.stage || "";
        if (!data.done) { setTimeout(function () { poll(jobId); }, 1500); return; }
        $("motionProgressWrap").hidden = true;
        if (data.error) { $("motionStatus").textContent = data.error; return; }
        var res = data.result || {};
        $("motionStatus").textContent = res.status || "Video ready.";
        if (res.video_url) {
          $("motionResult").hidden = false;
          $("motionVideo").src = res.video_url;
          $("motionDownload").href = res.video_url;
        }
      }).catch(function () {
        setTimeout(function () { poll(jobId); }, 2500);
      });
  }
})();
