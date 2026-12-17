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

/* Encrypted keys backup (Haroon 2026-12-17: "ek file mein upload
   karo wahan ja kar save ho jaye"). AES-GCM + PBKDF2, all in the
   browser: keys never reach the server or any log. */
(function () {
  "use strict";
  var KEY_FIELDS = ["pixabayKey", "coverrKey", "pexelsKey",
    "cloudflareAccountId", "cloudflareToken", "openaiKey",
    "geminiKey", "llmKey"];
  var DEFAULT_FIELDS = ["defaultPlatform", "defaultVideoSize",
    "defaultClipDuration", "defaultTranscribeModel",
    "defaultStockSource", "defaultDownloadQuality", "defaultVoice",
    "defaultVoiceStyle", "defaultMusicVolume", "defaultCaptionsOn",
    "defaultCaptionColour", "defaultCaptionFont"];
  var KEY_PREFIX = "sm-saved-key-";
  var DEF_PREFIX = "sm-default-";

  function b64(bytes) {
    var s = "";
    bytes.forEach(function (b) { s += String.fromCharCode(b); });
    return btoa(s);
  }
  function unb64(text) {
    var s = atob(text);
    var out = new Uint8Array(s.length);
    for (var i = 0; i < s.length; i++) out[i] = s.charCodeAt(i);
    return out;
  }
  function derive(password, salt) {
    return crypto.subtle.importKey("raw",
      new TextEncoder().encode(password), "PBKDF2", false,
      ["deriveKey"]).then(function (base) {
      return crypto.subtle.deriveKey(
        { name: "PBKDF2", salt: salt, iterations: 210000,
          hash: "SHA-256" },
        base, { name: "AES-GCM", length: 256 }, false,
        ["encrypt", "decrypt"]);
    });
  }
  function encryptBackup(payload, password) {
    var salt = crypto.getRandomValues(new Uint8Array(16));
    var iv = crypto.getRandomValues(new Uint8Array(12));
    return derive(password, salt).then(function (key) {
      return crypto.subtle.encrypt({ name: "AES-GCM", iv: iv }, key,
        new TextEncoder().encode(JSON.stringify(payload)));
    }).then(function (cipher) {
      return { format: "shorts-maker-keys-backup", version: 1,
        kdf: "PBKDF2-SHA256-210000", cipher: "AES-GCM-256",
        salt: b64(salt), iv: b64(iv),
        data: b64(new Uint8Array(cipher)) };
    });
  }
  function decryptBackup(file, password) {
    if (!file || file.format !== "shorts-maker-keys-backup") {
      return Promise.reject(new Error("bad-format"));
    }
    return derive(password, unb64(file.salt)).then(function (key) {
      return crypto.subtle.decrypt(
        { name: "AES-GCM", iv: unb64(file.iv) }, key,
        unb64(file.data));
    }).then(function (plain) {
      return JSON.parse(new TextDecoder().decode(plain));
    });
  }

  var TXT_LABELS = {
    pixabay: "pixabayKey", pixabaykey: "pixabayKey",
    coverr: "coverrKey", coverrkey: "coverrKey",
    pexels: "pexelsKey", pexelskey: "pexelsKey",
    cloudflareaccountid: "cloudflareAccountId",
    cloudflareid: "cloudflareAccountId",
    accountid: "cloudflareAccountId",
    cfaccountid: "cloudflareAccountId",
    cloudflaretoken: "cloudflareToken",
    cloudflareapitoken: "cloudflareToken",
    cftoken: "cloudflareToken",
    chatgpt: "openaiKey", chatgptkey: "openaiKey",
    openai: "openaiKey", openaikey: "openaiKey",
    gemini: "geminiKey", geminikey: "geminiKey",
    scriptai: "llmKey", scriptaikey: "llmKey",
    llm: "llmKey", llmkey: "llmKey", groq: "llmKey",
    groqkey: "llmKey"
  };
  var TXT_TEMPLATE = [
    "Shorts Maker API keys",
    "Har line mein colon ke baad apni key likho. Jo key nahi hai, wo line khaali chhor do.",
    "WARNING: ye Notepad file password se mehfooz nahi hai. Isay private rakho, kisi ko mat bhejo.",
    "",
    "Pixabay: ",
    "Coverr: ",
    "Pexels: ",
    "Cloudflare Account ID: ",
    "Cloudflare Token: ",
    "ChatGPT: ",
    "Gemini: ",
    "Script AI: ",
    ""
  ].join("\r\n");
  function parseTxtKeys(text) {
    var keys = {};
    String(text || "").replace(/^\uFEFF/, "").split(/\r?\n/)
      .forEach(function (line) {
        var m = line.match(/^\s*([^:=#]+?)\s*[:=]\s*(.*?)\s*$/);
        if (!m) return;
        var label = m[1].toLowerCase().replace(/[^a-z0-9]/g, "");
        var id = TXT_LABELS[label];
        var value = m[2].replace(/^["']|["']$/g, "").trim();
        if (!id || !value) return;
        if (/^(yahan|your[-_ ]?key|placeholder|xxx+|<.*>)$/i
            .test(value)) return;
        keys[id] = value;
      });
    return { keys: keys, defaults: {} };
  }
  window.__smKeysBackup = { encrypt: encryptBackup,
    parseTxt: parseTxtKeys, txtTemplate: TXT_TEMPLATE,
    decrypt: decryptBackup, keyFields: KEY_FIELDS,
    defaultFields: DEFAULT_FIELDS };

  function status(text, ok) {
    var el = document.getElementById("keysBackupStatus");
    if (el) {
      el.textContent = text;
      el.className = "hint" + (ok === true ? " key-test-ok"
        : ok === false ? " key-test-bad" : "");
    }
  }
  function gather() {
    var keys = {}, defaults = {};
    KEY_FIELDS.forEach(function (id) {
      var el = document.getElementById(id);
      var value = (el && el.value.trim()) || "";
      if (!value) {
        try { value = localStorage.getItem(KEY_PREFIX + id) || ""; }
        catch (e) { value = ""; }
      }
      if (value) keys[id] = value;
    });
    DEFAULT_FIELDS.forEach(function (id) {
      var el = document.getElementById(id);
      var value = null;
      if (el) value = el.type === "checkbox"
        ? String(el.checked) : el.value;
      if (value === null || value === "") {
        try { value = localStorage.getItem(DEF_PREFIX + id); }
        catch (e) { value = null; }
      }
      if (value !== null && value !== "") defaults[id] = value;
    });
    return { keys: keys, defaults: defaults,
      savedAt: new Date().toISOString() };
  }
  function restore(payload) {
    var restored = [];
    KEY_FIELDS.forEach(function (id) {
      var value = payload.keys && payload.keys[id];
      if (!value || typeof value !== "string") return;
      try { localStorage.setItem(KEY_PREFIX + id, value); }
      catch (e) { /* storage unavailable */ }
      var el = document.getElementById(id);
      if (el) el.value = value;
      restored.push(id + " (••••" + value.slice(-4) + ")");
    });
    var defCount = 0;
    DEFAULT_FIELDS.forEach(function (id) {
      var value = payload.defaults && payload.defaults[id];
      if (value === undefined || value === null) return;
      value = String(value);
      try { localStorage.setItem(DEF_PREFIX + id, value); }
      catch (e) { /* storage unavailable */ }
      var el = document.getElementById(id);
      if (el) {
        if (el.type === "checkbox") el.checked = value === "true";
        else el.value = value;
        el.dispatchEvent(new Event("change", { bubbles: true }));
      }
      defCount++;
    });
    return { keys: restored, defaults: defCount };
  }
  function init() {
    var exportBtn = document.getElementById("exportKeysBtn");
    var importBtn = document.getElementById("importKeysBtn");
    var templateBtn = document.getElementById("downloadKeysTemplateBtn");
    if (templateBtn) {
      templateBtn.addEventListener("click", function () {
        var blob = new Blob([TXT_TEMPLATE],
          { type: "text/plain;charset=utf-8" });
        var a = document.createElement("a");
        a.href = URL.createObjectURL(blob);
        a.download = "shorts-maker-keys-template.txt";
        document.body.appendChild(a);
        a.click();
        a.remove();
        setTimeout(function () { URL.revokeObjectURL(a.href); },
          5000);
        status("✓ Notepad template download ho gaya. Keys likh " +
          "kar save karo, phir yahin Import karo. File private " +
          "rakho, ye password se mehfooz nahi hai.", true);
      });
    }
    if (!exportBtn || !importBtn) return;
    exportBtn.addEventListener("click", function () {
      var password = document.getElementById("backupPassword").value;
      if (!password || password.length < 8) {
        status("✗ Password kam se kam 8 characters ka rakho.", false);
        return;
      }
      var payload = gather();
      if (!Object.keys(payload.keys).length) {
        status("✗ Pehle koi API key save karo, phir backup banao.",
          false);
        return;
      }
      exportBtn.disabled = true;
      encryptBackup(payload, password).then(function (file) {
        var blob = new Blob([JSON.stringify(file, null, 2)],
          { type: "application/json" });
        var a = document.createElement("a");
        a.href = URL.createObjectURL(blob);
        a.download = "shorts-maker-keys-backup.smkeys";
        document.body.appendChild(a);
        a.click();
        a.remove();
        setTimeout(function () { URL.revokeObjectURL(a.href); },
          5000);
        status("✓ Backup file download ho gayi (" +
          Object.keys(payload.keys).length +
          " keys, encrypted). Isay private rakho, password yaad rakho.",
          true);
      }).catch(function () {
        status("✗ Backup nahi bana. Dobara try karo.", false);
      }).then(function () { exportBtn.disabled = false; });
    });
    importBtn.addEventListener("click", function () {
      var input = document.getElementById("importKeysFile");
      var password = document.getElementById("importPassword").value;
      if (!input.files || !input.files[0]) {
        status("✗ Pehle .smkeys ya Notepad .txt file choose karo.",
          false);
        return;
      }
      var isTxt = /\.txt$/i.test(input.files[0].name);
      if (!isTxt && !password) {
        status("✗ Us file ka password likho. Notepad .txt file " +
          "ke liye password nahi chahiye.", false);
        return;
      }
      importBtn.disabled = true;
      input.files[0].text().then(function (text) {
        if (isTxt) {
          var parsed = parseTxtKeys(text);
          if (!Object.keys(parsed.keys).length) {
            throw new Error("no-keys-in-txt");
          }
          return parsed;
        }
        return decryptBackup(JSON.parse(text), password);
      }).then(function (payload) {
        var done = restore(payload);
        status("✓ Keys wapas aa gayin: " +
          (done.keys.join(", ") || "koi key nahi") + ". " +
          done.defaults + " defaults bhi restore ho gaye.",
          true);
      }).catch(function () {
        status(isTxt
          ? "✗ Notepad file mein koi key nahi mili. Har line is " +
            "tarah likho: Pixabay: tumhari-key"
          : "✗ File nahi khuli. Password ghalat hai ya file " +
            "Shorts Maker backup nahi hai.", false);
      }).then(function () { importBtn.disabled = false; });
    });
  }
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else { init(); }
})();
