/* Page-switch state restore (Haroon 2026-12-14: "main page par
   task chal raha hai, Download ya kisi aur page par jata hun to
   reset ho jata hai"). Filled fields on every page are kept in
   sessionStorage and restored on return. Password/key fields and
   file inputs are never stored here (keys have their own Save).
   Server jobs keep running in the background regardless. */
(function () {
  "use strict";
  var KEY = "sm-page-state-" + window.location.pathname;

  function fields() {
    return Array.prototype.slice.call(document.querySelectorAll(
      "input[id], select[id], textarea[id]")).filter(function (f) {
      var type = (f.getAttribute("type") || "").toLowerCase();
      return type !== "password" && type !== "file" &&
        type !== "hidden";
    });
  }

  function save() {
    var data = {};
    fields().forEach(function (f) {
      data[f.id] = f.type === "checkbox" ? f.checked : f.value;
    });
    try { sessionStorage.setItem(KEY, JSON.stringify(data)); }
    catch (e) { /* storage unavailable */ }
  }

  function restore() {
    var data = null;
    try { data = JSON.parse(sessionStorage.getItem(KEY) || "null"); }
    catch (e) { data = null; }
    if (!data) return;
    fields().forEach(function (f) {
      if (!(f.id in data)) return;
      if (f.type === "checkbox") {
        if (f.checked !== !!data[f.id]) {
          f.checked = !!data[f.id];
          f.dispatchEvent(new Event("change", { bubbles: true }));
        }
      } else if (f.value !== data[f.id] && data[f.id] !== "") {
        f.value = data[f.id];
        if (f.value === data[f.id]) {
          f.dispatchEvent(new Event("change", { bubbles: true }));
        }
      }
    });
  }

  function init() {
    restore();
    // Selects fill async from /api/config; retry restore so the
    // saved choice lands once options exist.
    setTimeout(restore, 600);
    setTimeout(restore, 1600);
    document.addEventListener("input", save, true);
    document.addEventListener("change", save, true);
    window.addEventListener("beforeunload", save);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else { init(); }
})();

/* Cancel button (Haroon: "cancel ka option bhi do"). One big
   Cancel beside every progress bar. The latest job id is captured
   from API responses / event streams; one click cancels on the
   server, hides progress, re-enables buttons, ready to re-run. */
(function () {
  "use strict";
  var currentJobId = null;

  var origFetch = window.fetch;
  window.fetch = function () {
    var result = origFetch.apply(this, arguments);
    result.then(function (res) {
      try {
        res.clone().json().then(function (d) {
          if (d && d.job_id) currentJobId = d.job_id;
        }).catch(function () {});
      } catch (e) { /* non-JSON response */ }
    }).catch(function () {});
    return result;
  };

  function cancel() {
    if (!currentJobId) return;
    var jobId = currentJobId;
    currentJobId = null;
    try { sessionStorage.removeItem("sm-main-job"); } catch (e) {}
    origFetch("/api/jobs/" + encodeURIComponent(jobId) + "/cancel",
      { method: "POST" }).catch(function () {});
    document.querySelectorAll(".progress-wrap").forEach(
      function (w) { w.hidden = true; });
    document.querySelectorAll("button[disabled]").forEach(
      function (b) { b.disabled = false; });
    var status = document.querySelector(".status-box");
    if (status) {
      status.textContent = "Cancelled. Nothing was saved. " +
        "Press the button again to re-run.";
    }
  }

  function addButtons() {
    document.querySelectorAll(".progress-wrap").forEach(
      function (wrap) {
        if (wrap.querySelector(".cancel-task-btn")) return;
        var btn = document.createElement("button");
        btn.type = "button";
        btn.className = "btn btn-secondary cancel-task-btn";
        btn.textContent = "Cancel";
        btn.addEventListener("click", cancel);
        wrap.appendChild(btn);
      });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", addButtons);
  } else { addButtons(); }
})();

/* Settings defaults (Haroon: "jo zarurat ho setting mein add kar
   dena"). Defaults saved on Settings page apply on every page;
   per-page controls can still override for that job. */
(function () {
  "use strict";
  var MAP = {
    defaultPlatform: ["platform"],
    defaultVideoSize: ["videoSize"],
    defaultClipDuration: ["clipDuration"],
    defaultTranscribeModel: ["transcribeModel"],
    defaultStockSource: ["stockSource"],
    defaultVoice: ["topicVoice", "voVoice"],
    defaultVoiceStyle: ["voiceStyle"],
    defaultMusicVolume: ["musicVolume"],
    defaultCaptionsOn: ["captionsOn"],
    defaultCaptionColour: ["captionColour"],
    defaultCaptionFont: ["captionFont"]
  };
  var PREFIX = "sm-default-";

  function saveDefaults() {
    Object.keys(MAP).concat(["defaultDownloadQuality"]).forEach(
      function (id) {
        var f = document.getElementById(id);
        if (!f) return;
        try {
          localStorage.setItem(PREFIX + id,
            f.type === "checkbox" ? String(f.checked) : f.value);
        } catch (e) { /* storage unavailable */ }
      });
  }

  function loadSettingsPage() {
    Object.keys(MAP).concat(["defaultDownloadQuality"]).forEach(
      function (id) {
        var f = document.getElementById(id);
        if (!f) return;
        var saved = null;
        try { saved = localStorage.getItem(PREFIX + id); }
        catch (e) { saved = null; }
        if (saved !== null) {
          if (f.type === "checkbox") f.checked = saved === "true";
          else f.value = saved;
        }
        f.addEventListener("change", saveDefaults);
        f.addEventListener("input", saveDefaults);
      });
  }

  function applyDefaults() {
    Object.keys(MAP).forEach(function (id) {
      var saved = null;
      try { saved = localStorage.getItem(PREFIX + id); }
      catch (e) { saved = null; }
      if (saved === null) return;
      MAP[id].forEach(function (targetId) {
        var f = document.getElementById(targetId);
        if (!f) return;
        if (f.type === "checkbox") {
          if (f.checked !== (saved === "true")) {
            f.checked = saved === "true";
            f.dispatchEvent(new Event("change",
              { bubbles: true }));
          }
        } else if (f.value !== saved) {
          f.value = saved;
          if (f.value === saved) {
            f.dispatchEvent(new Event("change",
              { bubbles: true }));
          }
        }
      });
    });
  }

  function init() {
    if (window.location.pathname === "/settings") {
      loadSettingsPage();
    } else {
      applyDefaults();
      setTimeout(applyDefaults, 700);
      setTimeout(applyDefaults, 1700);
    }
  }
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else { init(); }
})();

/* Generic copy buttons: data-copy-target="<element id>". */
(function () {
  "use strict";
  function init() {
    document.querySelectorAll("[data-copy-target]").forEach(
      function (btn) {
        btn.addEventListener("click", function () {
          var target = document.getElementById(
            btn.getAttribute("data-copy-target"));
          if (!target) return;
          var text = target.textContent;
          function done() { btn.textContent = "Copied"; }
          if (navigator.clipboard &&
              navigator.clipboard.writeText) {
            navigator.clipboard.writeText(text).then(done,
              function () {});
          } else {
            var area = document.createElement("textarea");
            area.value = text;
            document.body.appendChild(area);
            area.select();
            try { document.execCommand("copy"); } catch (e) {}
            area.remove();
            done();
          }
        });
      });
  }
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else { init(); }
})();
