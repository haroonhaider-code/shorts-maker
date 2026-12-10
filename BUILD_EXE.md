# Shorts Maker — One-click Windows installer (.exe)

Haroon: `python server.py` chalaane ke bajaye, ek .exe ban jata hai.
Double-click karo, browser khud khul jata hai.

## Option 1 — Installer (laptop par, recommended)

1. Is folder (`D:\shorts-maker`) mein `build_windows.bat` par double-click karo.
   (Ya PowerShell mein, ek line at a time: `.\build_windows.bat`)
2. Installer khud karta hai, step by step:
   - **[1/6] Python check** — Python 3.10+ chahiye. Nahi mila ya purana hai
     to saaf message dega (https://www.python.org/downloads/ se install
     karo, "Add python.exe to PATH" tick karo).
   - **[2/6] FFmpeg check** — FFmpeg nahi mila to warning dega aur link
     dega (https://www.gyan.dev/ffmpeg/builds/ — "release full" zip lo,
     unzip karo, `bin` folder PATH mein daalo). Aap chaaho to aage bhi
     barh sakte ho, build phir bhi banega, lekin export tab tak nahi
     chalega jab tak FFmpeg install na ho.
   - **[3/6] Environment** — `.venv` banata hai, `pip install -r
     requirements.txt` aur PyInstaller install karta hai.
   - **[4/6] Build** — `pyinstaller --noconfirm --clean shorts-maker.spec`
     chalata hai (kuch minute lagte hain). Result:
     `dist\ShortsMaker\ShortsMaker.exe`
   - **[5/6] Storage copy** — aapki `storage\` (videos, projects, music,
     settings) built app ke andar `dist\ShortsMaker\_internal\storage`
     mein copy hoti hai, taake kuch kho na jaye. `cache/` aur `outputs/`
     (temporary files) copy nahi hote, aur test files bhi nahi.
   - **[6/6] Desktop shortcut** — Desktop par "Shorts Maker" shortcut
     ban jata hai.
3. **Desktop par "Shorts Maker" par double-click karo.** Browser khud
   khul jata hai: http://127.0.0.1:8000

Har step fail ho to installer ruk kar saaf message dikhata hai — koi
bare traceback nahi.

## Option 2 — GitHub Actions se ready .exe download karo

Agar laptop par build nahi karna, to GitHub khud Windows par build
karke deta hai:

1. GitHub par repo kholo: https://github.com/haroonhaider-code/shorts-maker
2. Upar **Actions** tab kholo.
3. Left side **"Build Windows installer"** select karo.
4. Latest run kholo, neeche **Artifacts** mein **ShortsMaker-Windows**
   download karo, unzip karo.
5. Unzip ki hui folder mein `ShortsMaker.exe` par double-click karo.

Notes:
- Ye build tab chalta hai jab `main` par workflow file ya build inputs
  (code, requirements, spec, web) change hon, ya jab aap Actions tab se
  **Run workflow** dabao (manual).
- Artifact mein sirf built app hoti hai — aapki apni `storage/` usmein
  nahi hoti. Apni videos/projects usmein chahiye to unhe
  `ShortsMaker\_internal\storage` mein copy kar do, ya Option 1
  (installer) use karo jo ye khud kar deta hai.
- Artifact GitHub par limited time rehta hai (default 90 din). Uske
  baad dobara build karna parta hai (Run workflow).

## Run

`ShortsMaker.exe` par double-click karo (Desktop shortcut se ya
`dist\ShortsMaker\ShortsMaker.exe` se).
Server `http://127.0.0.1:8000` par chalta hai, browser khud khul jata hai.
Band karne ke liye console window band kar do.

## Notes

- **FFmpeg alag se chahiye** — .exe mein bundled nahi hai. Windows par
  FFmpeg install karke PATH mein daalo (jaise source run mein bhi tha).
  Link: https://www.gyan.dev/ffmpeg/builds/
- **Whisper model pehli run par download hota hai** (~466 MB, small model),
  internet ek dafa chahiye. Uske baad offline chalta hai.
- **Videos/projects/settings** `dist\ShortsMaker\_internal\storage` mein
  rehte hain (exe ke saath wale `_internal` folder mein). Installer
  purani `D:\shorts-maker\storage` wali files wahan khud copy kar deta hai.
- **.exe ko GitHub par commit NAHI karna** — folder bohot bara hota hai
  (hundreds of MB). Repo mein sirf `shorts-maker.spec`, `launcher.py`,
  `build_windows.bat`, `.github/workflows/build-windows.yml` aur ye file
  hain. `.gitignore` mein `dist/` aur `build/` hain.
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
- Linux VM build (2026-12-09): PyInstaller 6.22.3, build completed
  (exit 0, 397 MB onedir bundle). Smoke test passed: the built exe
  served `/` 200, `/batch` 200, `/api/health` ok, and a real Find
  Hooks job on the 60 s test video returned 2 clips with 0 tracebacks
  (librosa audio analysis works inside the bundle). This Linux binary
  will NOT run on Windows — the real Haroon run needs the Windows
  build from `build_windows.bat` on his laptop. Build log warnings:
  "Hidden import librosa/yt_dlp/sse_starlette not found" proved to be
  false alarms (those modules were collected via other paths and the
  exe works); "ntdll/user32/msvcrt not found" is Linux-only noise.
- Installer (2026-12-10): `build_windows.bat` hardened into a full
  one-click installer (Python + FFmpeg checks, storage copy,
  Desktop shortcut). GitHub Actions workflow added
  (`.github/workflows/build-windows.yml`) — Windows build + artifact
  `ShortsMaker-Windows`. No Windows binary was built in the Linux VM
  (no Wine); the first real Windows .exe comes from the Actions run
  or from `build_windows.bat` on Haroon's laptop.
