"""Encrypted API keys backup file (Settings export/import)."""
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import server
from fastapi.testclient import TestClient

client = TestClient(server.app)
ROOT = Path(__file__).resolve().parents[1]


def test_settings_backup_ui():
    html = client.get("/settings").text
    for needle in ("exportKeysBtn", "importKeysBtn",
                   "importKeysFile", "backupPassword",
                   "private rakho", "v2026.12.17c"):
        assert needle in html, needle
    js = (ROOT / "web" / "keys.js").read_text()
    assert "AES-GCM" in js and "PBKDF2" in js
    assert "210000" in js
    # Keys never sent to server for backup.
    assert "/api/settings/backup" not in js


def test_crypto_roundtrip_node():
    node = subprocess.run(["node", "--version"],
                          capture_output=True, text=True)
    if node.returncode != 0:
        return
    script = r"""
global.window = {}; global.document = {
  readyState: "complete",
  getElementById: () => null,
  addEventListener: () => {}};
global.localStorage = {getItem: () => null, setItem: () => {}};
require(process.argv[1]);
const b = window.__smKeysBackup;
(async () => {
  const payload = {keys: {pixabayKey: "secret-1234"},
                   defaults: {defaultPlatform: "TikTok"}};
  const file = await b.encrypt(payload, "password-123");
  const raw = JSON.stringify(file);
  if (raw.includes("secret-1234")) throw new Error("plaintext!");
  const back = await b.decrypt(file, "password-123");
  if (back.keys.pixabayKey !== "secret-1234") throw new Error("mismatch");
  let failed = false;
  try { await b.decrypt(file, "wrong-password"); }
  catch (e) { failed = true; }
  if (!failed) throw new Error("wrong password opened file");
  console.log("CRYPTO_OK");
})();
"""
    proc = subprocess.run(
        ["node", "-e", script, str(ROOT / "web" / "keys.js")],
        capture_output=True, text=True, timeout=60)
    assert "CRYPTO_OK" in proc.stdout, proc.stderr
