/* API key save + test (Haroon 2026-12-14 save, 2026-12-15:
   "jo API add kro us ko test kr ka bi byta da k yha sai hai
   yha nhi"). Keys are saved only in this browser on this
   laptop (localStorage), auto-filled on reopen, shown masked,
   clearable per key. Test asks the local server to make one
   lightweight validation call to that key's own provider and
   shows sai hai / nahi with the plain reason. Save also runs
   the test automatically. Keys never go anywhere except to
   their own API. Settings export strips secrets server-side. */
(function () {
  "use strict";
  var FIELDS = ["pixabayKey", "coverrKey", "pexelsKey",
    "cloudflareAccountId", "cloudflareToken", "openaiKey",
    "geminiKey", "llmKey"];
  var PROVIDERS = {
    pixabayKey: "pixabay",
    coverrKey: "coverr",
    pexelsKey: "pexels",
    cloudflareAccountId: "cloudflare",
    cloudflareToken: "cloudflare",
    openaiKey: "openai",
    geminiKey: "gemini",
    llmKey: "llm"
  };
  var PREFIX = "sm-saved-key-";

  function mask(value) {
    if (!value) return "";
    return "••••" + value.slice(-4);
  }
  // Exposed for tests.
  window.__smKeyMask = mask;
  window.__smKeyProviders = PROVIDERS;

  function fieldValue(id) {
    var el = document.getElementById(id);
    if (el && el.value.trim()) return el.value.trim();
    try { return localStorage.getItem(PREFIX + id) || ""; }
    catch (e) { return ""; }
  }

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
    var testBtn = document.createElement("button");
    testBtn.type = "button";
    testBtn.className = "btn btn-secondary key-test-btn";
    testBtn.textContent = "Test key";
    var clearBtn = document.createElement("button");
    clearBtn.type = "button";
    clearBtn.className = "btn btn-secondary key-clear-btn";
    clearBtn.textContent = "Clear saved key";
    var note = document.createElement("p");
    note.className = "hint key-save-note";
    var result = document.createElement("p");
    result.className = "hint key-test-note";
    result.setAttribute("role", "status");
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
    function showResult(text, kind) {
      result.textContent = text;
      result.className = "hint key-test-note" +
        (kind ? " key-test-" + kind : "");
    }
    function runTest() {
      var provider = PROVIDERS[id];
      var payload = { provider: provider, key: "", account_id: "" };
      if (provider === "cloudflare") {
        payload.key = fieldValue("cloudflareToken");
        payload.account_id = fieldValue("cloudflareAccountId");
        if (!payload.key || !payload.account_id) {
          showResult("Cloudflare Account ID aur API Token " +
            "dono paste karo, phir Test dabao.", "bad");
          return;
        }
      } else {
        payload.key = fieldValue(id);
        if (!payload.key) {
          showResult("Pehle key paste karo, phir Test dabao.",
            "bad");
          return;
        }
      }
      testBtn.disabled = true;
      showResult("Test ho raha hai...", "");
      fetch("/api/settings/test-key", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload)
      }).then(function (resp) {
        return resp.json();
      }).then(function (data) {
        var kind = data.ok ? "ok"
          : (data.status === "limit" ? "warn" : "bad");
        showResult((data.ok ? "✓ " : "✗ ") +
          (data.message || "Test ka jawab nahi aaya."), kind);
      }).catch(function () {
        showResult("✗ Test nahi ho saka. Software chal raha " +
          "hai ya nahi, check karke dobara Test karo.", "bad");
      }).then(function () {
        testBtn.disabled = false;
      });
    }
    saveBtn.addEventListener("click", function () {
      var value = input.value.trim();
      if (id === "cloudflareAccountId" && value &&
          !/^[0-9a-fA-F]{32}$/.test(value)) {
        showResult("✗ Ye Token lag raha hai, Account ID " +
          "alag hota hai. Account ID 32 characters ka hota " +
          "hai (sirf 0-9 aur a-f). Token neeche wale API " +
          "Token box mein dalo.", "bad");
        return;
      }
      if (id === "cloudflareToken" &&
          /^[0-9a-fA-F]{32}$/.test(value)) {
        showResult("✗ Ye Account ID lag raha hai. Token " +
          "cfut_ se shuru hota hai; Account ID upar wale " +
          "box mein dalo.", "bad");
        return;
      }
      if (!value) {
        note.textContent = "Paste the key first, then press Save.";
        return;
      }
      try { localStorage.setItem(PREFIX + id, value); }
      catch (e) { /* storage unavailable */ }
      showNote();
      runTest();  // Save ke baad khud test karke bata do.
    });
    testBtn.addEventListener("click", runTest);
    clearBtn.addEventListener("click", function () {
      try { localStorage.removeItem(PREFIX + id); }
      catch (e) { /* storage unavailable */ }
      input.value = "";
      showResult("", "");
      showNote();
    });
    row.appendChild(saveBtn);
    row.appendChild(testBtn);
    row.appendChild(clearBtn);
    input.parentNode.insertBefore(row, input.nextSibling);
    row.parentNode.insertBefore(note, row.nextSibling);
    note.parentNode.insertBefore(result, note.nextSibling);
    showNote();
  }

  function init() { FIELDS.forEach(setup); }
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else { init(); }
})();
