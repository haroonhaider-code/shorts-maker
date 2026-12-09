# Shorts Maker — One-click Windows bundle (.exe)

Haroon: `python server.py` chalaane ke bajaye, ek .exe ban jata hai.
Double-click karo, browser khud khul jata hai.

## Build (Windows, ek dafa)

1. Is folder mein `build_windows.bat` par double-click karo.
   (Ya PowerShell mein, ek line at a time: `.\build_windows.bat`)
2. Script khud karta hai: `.venv` banana, `pip install -r requirements.txt`,
   PyInstaller install, phir build (kuch minute lagte hain).
3. Result: `dist\ShortsMaker\ShortsMaker.exe`

## Run

`dist\ShortsMaker\ShortsMaker.exe` par double-click karo.
Server `http://127.0.0.1:8000` par chalta hai, browser khud khul jata hai.
Band karne ke liye console window band kar do.

## Notes

- **FFmpeg alag se chahiye** — .exe mein bundled nahi hai. Windows par
  FFmpeg install karke PATH mein daalo (jaise source run mein bhi tha).
- **Whisper model pehli run par download hota hai** (~466 MB, small model),
  internet ek dafa chahiye. Uske baad offline chalta hai.
- **Videos/projects/settings** `dist\ShortsMaker\storage` mein rehte hain.
  Purani `D:\shorts-maker\storage` wali files wahan copy kar sakte ho.
- **.exe ko GitHub par commit NAHI karna** — folder bohot bara hota hai
  (hundreds of MB). Repo mein sirf `shorts-maker.spec`, `launcher.py`,
  `build_windows.bat` aur ye file hain.
- **Gradio fallback** (`python app.py`) .exe mein nahi hai — .exe sirf
  custom frontend (server.py) chalata hai. Gradio chahiye to source
  se chalao: `python app.py`.

## How the bundle works (technical)

- Entry point `launcher.py`: uvicorn start karta hai (127.0.0.1:8000,
  local only) aur server ready hote hi browser kholta hai.
- PyInstaller spec `shorts-maker.spec` **onedir** mode use karti hai,
  onefile nahi. Wajah: `app.py`/`server.py` `Path(__file__).parent`
  ko `BASE_DIR` mante hain aur `storage/` wahan banate hain. Onefile
  mein `__file__` read-only temp dir hota aur writes fail hote.
  Onedir mein exe apne folder se chalta hai, to `storage/` exe ke
  saath banta hai aur app bina code change ke kaam karta hai.
- `web/` spec mein data ke tor par bundled hai, is liye main page
  aur second page (Batch & History) dono .exe mein chalte hain.

## Build status

- Spec + launcher + build script: reviewed, committed 2026-12-09.
- VM build: attempted in the Linux VM on 2026-12-09 — see the
  coordinator report for whether it completed there. Windows build
  is the supported path (PyInstaller Windows .exe must be built on
  Windows anyway for a real Haroon laptop run; a Linux-built exe
  would not run on Windows).
