@echo off
REM Shorts Maker - one-click installer for Windows
REM Double-click this file in D:\shorts-maker. It does everything:
REM  1. checks Python 3.10+ and FFmpeg
REM  2. creates .venv, installs requirements + PyInstaller
REM  3. builds dist\ShortsMaker\ShortsMaker.exe
REM  4. copies your storage\ (videos, projects, music, settings)
REM     into the built app, so nothing is lost
REM  5. creates a Desktop shortcut "Shorts Maker"
REM Then double-click the Desktop shortcut to run the app.
REM Needs internet once (packages + Whisper model on first app run).
REM The built folder is big (hundreds of MB) - do NOT commit it to
REM GitHub. Only this script + shorts-maker.spec + launcher.py +
REM BUILD_EXE.md belong in the repo.

setlocal
cd /d "%~dp0"

echo ================================================
echo  Shorts Maker - Installer
echo ================================================
echo.

REM --- 0. Are we in the right folder? ---
if not exist shorts-maker.spec (
  echo This file must be run from the shorts-maker folder
  echo (the folder that has shorts-maker.spec, server.py, web).
  echo You are in: %CD%
  pause
  exit /b 1
)

REM --- 1. Python 3.10+ ---
echo [1/6] Checking Python ...
where.exe python >nul 2>&1
if errorlevel 1 (
  echo Python not found. Install Python 3.10 or newer from:
  echo   https://www.python.org/downloads/
  echo Tick "Add python.exe to PATH" during install, then run this again.
  pause
  exit /b 1
)
python -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)"
if errorlevel 1 (
  echo Your Python is too old. Shorts Maker needs Python 3.10 or newer.
  echo Install a newer Python from https://www.python.org/downloads/
  echo and tick "Add python.exe to PATH", then run this again.
  pause
  exit /b 1
)
for /f "tokens=*" %%v in ('python --version 2^>^&1') do echo Found %%v

REM --- 2. FFmpeg ---
echo [2/6] Checking FFmpeg ...
where.exe ffmpeg >nul 2>&1
if errorlevel 1 (
  echo WARNING: FFmpeg not found. The app needs FFmpeg to cut and
  echo export videos. Get it from:
  echo   https://www.gyan.dev/ffmpeg/builds/
  echo Download the "release full" zip, unzip it, and add its bin
  echo folder to PATH. Then run this installer again.
  echo.
  echo Press any key to continue anyway (the build will still work,
  echo but export will fail until FFmpeg is installed), or close
  echo this window now with the X button.
  pause
) else (
  echo Found FFmpeg.
)

REM --- 3. Virtual environment + packages ---
echo [3/6] Setting up the environment ...
if not exist .venv (
  echo Creating virtual environment .venv ...
  python -m venv .venv
  if errorlevel 1 (
    echo Could not create .venv. See the error above.
    pause
    exit /b 1
  )
)
call .venv\Scripts\activate.bat
if errorlevel 1 (
  echo Could not activate .venv. Delete the .venv folder and try again.
  pause
  exit /b 1
)
echo Upgrading pip ...
python -m pip install --upgrade pip
echo Installing requirements (this can take a few minutes) ...
pip install -r requirements.txt
if errorlevel 1 (
  echo pip install failed. Check your internet and try again.
  pause
  exit /b 1
)
echo Installing PyInstaller ...
pip install pyinstaller
if errorlevel 1 (
  echo PyInstaller install failed. Check your internet and try again.
  pause
  exit /b 1
)

REM --- 4. Build ---
echo [4/6] Building ShortsMaker.exe (takes several minutes) ...
pyinstaller --noconfirm --clean shorts-maker.spec
if errorlevel 1 (
  echo Build failed. See the error above.
  pause
  exit /b 1
)
if not exist dist\ShortsMaker\ShortsMaker.exe (
  echo Build finished but ShortsMaker.exe was not found in dist\ShortsMaker.
  echo See the build log above.
  pause
  exit /b 1
)
echo Build OK.

REM --- 5. Copy your storage into the built app ---
echo [5/6] Copying your videos, projects and settings into the app ...
if exist storage (
  robocopy storage dist\ShortsMaker\_internal\storage /E /XD cache outputs /XF test_video.mp4 test_music.mp3 >nul
  if errorlevel 8 (
    echo Copying storage failed. Your old videos and projects are
    echo still safe in the storage folder. You can copy them by hand
    echo into dist\ShortsMaker\_internal\storage later.
    pause
    exit /b 1
  )
  echo Storage copied.
) else (
  echo No storage folder yet, nothing to copy.
)

REM --- 6. Desktop shortcut ---
echo [6/6] Creating a Desktop shortcut ...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$d=[Environment]::GetFolderPath('Desktop'); $s=(New-Object -ComObject WScript.Shell).CreateShortcut($d + '\Shorts Maker.lnk'); $s.TargetPath='%CD%\dist\ShortsMaker\ShortsMaker.exe'; $s.WorkingDirectory='%CD%\dist\ShortsMaker'; $s.Description='Shorts Maker - long video se Shorts and Reels clips'; $s.Save()"
if errorlevel 1 (
  echo Could not create the Desktop shortcut. The app still works:
  echo just double-click dist\ShortsMaker\ShortsMaker.exe
) else (
  echo Desktop shortcut created.
)

echo.
echo ================================================
echo  DONE. Shorts Maker is installed.
echo.
echo  Double-click "Shorts Maker" on your Desktop.
echo  It opens http://127.0.0.1:8000 in your browser.
echo.
echo  Your videos, projects and settings live in:
echo    dist\ShortsMaker\_internal\storage
echo  First run needs internet once for the Whisper model (~466 MB).
echo ================================================
pause
