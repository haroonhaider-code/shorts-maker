/* API key save (Haroon 2026-12-14: "API key save ka option nahi
   aata"). Keys are saved only in this browser on this laptop
   (localStorage), auto-filled on reopen, shown masked, clearable
   per key. Never sent anywhere except to their own API by the
   existing form submit. Settings export strips secrets server-side. */
(function () {
  "use strict";
  var FIELDS = ["pixabayKey", "coverrKey", "pexelsKey",
    "cloudflareAccountId", "cloudflareToken", "openaiKey",
    "geminiKey", "llmKey"];
  var PREFIX = "sm-saved-key-";

  function mask(value) {
    if (!value) return "";
    return "••••" + value.slice(-4);
  }
  // Exposed for tests.
  window.__smKeyMask = mask;

  function setup(id) {
    var input = document.getElementById(id);
    if (!input) return;
    var saved = "";
    try { saved = localStorage.getItem(PREFIX + id) || ""; }
    catch (e) { saved = ""; }
    if (saved && !input.value) input.value = saved;
    if (input.type === "hidden") return;  // Settings page owns UI

    var row = document.createElement("div");
    row.className = "btn-row key-save-row";
    var saveBtn = document.createElement("button");
    saveBtn.type = "button";
    saveBtn.className = "btn btn-secondary key-save-btn";
    saveBtn.textContent = "Save key on this laptop";
    var clearBtn = document.createElement("button");
    clearBtn.type = "button";
    clearBtn.className = "btn btn-secondary key-clear-btn";
    clearBtn.textContent = "Clear saved key";
    var note = document.createElement("p");
    note.className = "hint key-save-note";
    function showNote() {
      var current = "";
      try { current = localStorage.getItem(PREFIX + id) || ""; }
      catch (e) { current = ""; }
      note.textContent = current
        ? "Saved on this laptop: " + mask(current) +
          ". It fills itself next time."
        : "Not saved. Paste the key and press Save, then it " +
          "fills itself next time.";
      clearBtn.hidden = !current;
    }
    saveBtn.addEventListener("click", function () {
      var value = input.value.trim();
      if (!value) {
        note.textContent = "Paste the key first, then press Save.";
        return;
      }
      try { localStorage.setItem(PREFIX + id, value); }
      catch (e) { /* storage unavailable */ }
      showNote();
    });
    clearBtn.addEventListener("click", function () {
      try { localStorage.removeItem(PREFIX + id); }
      catch (e) { /* storage unavailable */ }
      input.value = "";
      showNote();
    });
    row.appendChild(saveBtn);
    row.appendChild(clearBtn);
    input.parentNode.insertBefore(row, input.nextSibling);
    row.parentNode.insertBefore(note, row.nextSibling);
    showNote();
  }

  function init() { FIELDS.forEach(setup); }
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else { init(); }
})();
