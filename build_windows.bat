@echo off
REM Shorts Maker - build the one-click Windows .exe (PyInstaller)
REM Run this ONCE on Windows, from this folder (D:\shorts-maker).
REM It creates dist\ShortsMaker\ShortsMaker.exe - double-click that file
REM to run the app (browser opens at http://127.0.0.1:8000).
REM Needs: Python 3.10+, FFmpeg on PATH, internet once (packages +
REM Whisper model download on first run of the app itself).
REM The built .exe folder is big (hundreds of MB) - do NOT commit it
REM to GitHub. Only this script + shorts-maker.spec + launcher.py
REM belong in the repo.

setlocal
cd /d "%~dp0"

where.exe python >nul 2>&1
if errorlevel 1 (
  echo Python not found on PATH. Install Python 3.10+ from python.org
  echo and tick "Add python.exe to PATH", then run this again.
  pause
  exit /b 1
)

where.exe ffmpeg >nul 2>&1
if errorlevel 1 (
  echo WARNING: FFmpeg not found on PATH. The app needs FFmpeg to
  echo cut/export videos. Install it from https://ffmpeg.org/download.html
  echo and add it to PATH, then continue anyway or stop here with Ctrl+C.
  pause
)

if not exist .venv (
  echo Creating virtual environment .venv ...
  python -m venv .venv
)
call .venv\Scripts\activate.bat

echo Installing requirements ...
pip install -r requirements.txt
if errorlevel 1 (
  echo pip install failed. See the error above.
  pause
  exit /b 1
)

echo Installing PyInstaller ...
pip install pyinstaller
if errorlevel 1 (
  echo PyInstaller install failed. See the error above.
  pause
  exit /b 1
)

echo Building ShortsMaker.exe (this takes several minutes) ...
pyinstaller --noconfirm --clean shorts-maker.spec
if errorlevel 1 (
  echo Build failed. See the error above.
  pause
  exit /b 1
)

echo.
echo DONE. Double-click: dist\ShortsMaker\ShortsMaker.exe
echo It starts the server and opens http://127.0.0.1:8000 in your browser.
echo Your videos, projects and settings live in dist\ShortsMaker\storage
pause
