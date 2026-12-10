# Shorts Maker — One-click Windows installer (.exe)

Haroon: `python server.py` chalaane ke bajaye, ek .exe ban jata hai.
Double-click karo, browser khud khul jata hai.

## Option 1 — Installer (laptop par, recommended)

1. Is folder (`D:\shorts-maker`) mein `build_windows.bat` par double-click karo.
   (Ya PowerShell mein, ek line at a time: `.\build_windows.bat`)
2. Installer khud karta hai, step by step:
   - **[0] Folder check** — `shorts-maker.spec` isi folder mein hona chahiye.
   - **[1/7] Git** — Git nahi mila to **winget se khud install** karta hai
     (`winget install --id Git.Git`). Agar install na ho sake to warning
     dekar aage barhta hai, kyunke build ke liye Git zaroori nahi.
   - **[2/7] Python check + auto-install** — Python 3.10+ chahiye. Nahi
     mila ya purana hai to **winget se Python 3.11 khud install** karta
     hai (`winget install --id Python.Python.3.11`). Install ke baad
     PATH refresh karta hai; agar Python PATH mein phir bhi na aaye to
     uski asal jagah (`%LOCALAPPDATA%\Programs\Python\Python311\`) se
     use karta hai. Python phir bhi na mile to ruk jata hai aur saaf
     message deta hai.
   - **[3/8] FFmpeg check + auto-install** — FFmpeg nahi mila to **winget
     se khud install** karta hai (`winget install --id Gyan.FFmpeg`).
     Agar install na ho sake to warning dekar aage barhta hai, build
     phir bhi banega, lekin export tab tak nahi chalega jab tak FFmpeg
     install na ho.
   - **[4/8] Deno check + auto-install** — Deno YouTube download ke liye
     chahiye (naya yt-dlp bina JavaScript runtime ke fail hota hai).
     Nahi mila to **winget se khud install** karta hai
     (`winget install --id DenoLand.Deno`). Agar install na ho sake to
     warning dekar aage barhta hai; app phir bhi chalegi, bas YouTube
     download tab tak nahi chalega jab tak Deno install na ho. Video
     file upload karke use karna hamesha chalta hai.
   - **[5/8] Environment** — `.venv` banata hai, `pip install -r
     requirements.txt` aur PyInstaller install karta hai.
   - **[6/8] Build** — `pyinstaller --noconfirm --clean shorts-maker.spec`
     chalata hai (kuch minute lagte hain). Result:
     `dist\ShortsMaker\ShortsMaker.exe`
   - **[7/8] Storage copy** — aapki `storage\` (videos, projects, music,
     settings) built app ke andar `dist\ShortsMaker\_internal\storage`
     mein copy hoti hai, taake kuch kho na jaye. `cache/` aur `outputs/`
     (temporary files) copy nahi hote, aur test files bhi nahi.
   - **[8/8] Desktop shortcut** — Desktop par "Shorts Maker" shortcut
     ban jata hai.
3. **Desktop par "Shorts Maker" par double-click karo.** Browser khud
   khul jata hai: http://127.0.0.1:8000

Har step fail ho to installer ruk kar saaf message dikhata hai — koi
bare traceback nahi. **Har cheez dobara chalane par bhi safe hai:**
jo kuch pehle se installed hai, use dobara install nahi karta, sirf
rebuild karta hai.

## Auto-install kaise kaam karta hai (winget)

- **winget** (Windows Package Manager) Windows 10/11 mein pehle se hota
  hai (App Installer ke saath). Installer sirf tab winget use karta hai
  jab koi cheez missing ho — jo pehle se hai, use chherta nahi.
- **PATH refresh:** winget install ke baad naya tool is window ko PATH
  mein turant nahi dikhta. Installer registry se PATH dobara parh kar
  is window mein refresh karta hai, phir dobara check karta hai.
- **Fallback jagah:** agar tool PATH mein phir bhi na aaye to installer
  uski mashhoor install jagah bhi check karta hai (Python:
  `%LOCALAPPDATA%\Programs\Python\Python311\`, Git: `%ProgramFiles%\Git\`,
  FFmpeg: WinGet packages folder, Deno: `%USERPROFILE%\.deno\bin`).
- **Har install sirf ek dafa try hoti hai** — kabhi infinite loop nahi.
- **winget nahi mila** (purana Windows 10, App Installer nahi hai) to
  installer ruk kar batata hai: Microsoft Store se **"App Installer"**
  install karo, phir dobara chalao. Ya haath se install karo:
  Git https://git-scm.com/download/win, Python
  https://www.python.org/downloads/ ("Add python.exe to PATH" tick
  karo), FFmpeg https://www.gyan.dev/ffmpeg/builds/ ("release full"
  zip lo, unzip karo, `bin` folder PATH mein daalo).
- **Install fail ho jaye** to message deta hai: window band karo,
  `build_windows.bat` par right-click karke **"Run as administrator"**
  chunno, phir dobara chalao. Ya upar wale manual links se install karo.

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

- **FFmpeg alag se chahiye** — .exe mein bundled nahi hai. Installer
  ise winget se khud install kar deta hai; agar woh na ho sake to
  haath se install karo: Windows par FFmpeg install karke PATH mein
  daalo (jaise source run mein bhi tha).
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
- Auto-install (2026-12-10): `build_windows.bat` ab missing cheezein
  **khud install** karta hai — Git, Python 3.11, FFmpeg aur Deno
  winget se, PATH refresh + install-jagah fallback ke saath. winget
  na ho to App Installer / manual links batata hai; install fail ho
  to "Run as administrator" batata hai; har install sirf ek dafa try
  hoti hai. Script ko dobara chalana safe hai (pehle se installed
  cheezein skip hoti hain). Workflow `build_windows.bat` ko watch
  karta hai, is liye is push par GitHub Actions ka naya Windows
  build khud shuru ho jata hai aur naya `ShortsMaker-Windows`
  artifact ban jata hai. .bat ko Linux VM mein chalaya nahi gaya
  (chal hi nahi sakta) — line by line review kiya gaya hai; pehli
  asli run Haroon ke laptop par hogi.

- Deno auto-install (2026-12-10): naya yt-dlp YouTube download ke
  liye JavaScript runtime (deno, ya node) mangta hai; bina iske
  "No supported JavaScript runtime" warning ke saath fail hota hai.
  `app.py` ab pehle deno phir node dhoondhta hai aur
  `--js-runtimes` pass karta hai; kuch na mile to saaf message deta
  hai (winget install DenoLand.Deno). `build_windows.bat` [4/8] aur
  Setup.exe (.iss) Deno khud install karte hain; Deno na ho to bhi
  app install hoti hai, bas YouTube download nahi chalega.

- FFmpeg auto-install in Setup.exe (2026-12-10): the Inno Setup
  installer checks for `ffmpeg.exe`; if it is missing it installs it
  with winget (Gyan.FFmpeg) during setup. No manual PATH step is
  needed. Only if that automatic install fails does it show a message
  telling you to download the "release full" zip from
  https://www.gyan.dev/ffmpeg/builds/ and add its `bin` folder to PATH.
  Shorts Maker itself installs successfully either way.
