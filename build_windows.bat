@echo off
REM Shorts Maker - one-click installer for Windows
REM Double-click this file in D:\shorts-maker. It does everything:
REM  1. checks Git, Python 3.10+, FFmpeg and Deno - and INSTALLS any
REM     missing one automatically with winget (Windows Package
REM     Manager). On a fresh system you do not need to download
REM     anything by hand. (Deno is needed for YouTube download:
REM     newer yt-dlp fails without a JavaScript runtime.)
REM  2. creates .venv, installs requirements + PyInstaller
REM  3. builds dist\ShortsMaker\ShortsMaker.exe
REM  4. copies your storage\ (videos, projects, music, settings)
REM     into the built app, so nothing is lost
REM  5. creates a Desktop shortcut "Shorts Maker"
REM Then double-click the Desktop shortcut to run the app.
REM Needs internet (winget installs + packages + Whisper model on
REM first app run). If winget itself is missing (old Windows 10
REM without App Installer), the script tells you how to get it.
REM If an install fails, try again as administrator: right-click
REM this file, "Run as administrator".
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
echo [0] Checking folder ...
if not exist shorts-maker.spec (
  echo This file must be run from the shorts-maker folder
  echo (the folder that has shorts-maker.spec, server.py, web).
  echo You are in: %CD%
  pause
  exit /b 1
)
echo OK.

REM The Python command used by the rest of the script. Normally just
REM "python"; if Python was installed without PATH, this becomes the
REM full path to python.exe (see :PY_FALLBACK).
set "PY=python"

call :CHECK_GIT
if errorlevel 1 exit /b 1
call :CHECK_PYTHON
if errorlevel 1 exit /b 1
call :CHECK_FFMPEG
if errorlevel 1 exit /b 1
call :CHECK_DENO
if errorlevel 1 exit /b 1

REM --- 5. Virtual environment + packages ---
echo [5/8] Setting up the environment ...
if not exist .venv (
  echo Creating virtual environment .venv ...
  "%PY%" -m venv .venv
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

REM --- 6. Build ---
echo [6/8] Building ShortsMaker.exe (takes several minutes) ...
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

REM --- 7. Copy your storage into the built app ---
echo [7/8] Copying your videos, projects and settings into the app ...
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

REM --- 8. Desktop shortcut ---
echo [8/8] Creating a Desktop shortcut ...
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
exit /b 0

REM ============================================================
REM  Subroutines below. The main flow never falls through here
REM  (it ends with exit /b 0 above). Each check tries its winget
REM  install ONCE, verifies, then continues or stops with a
REM  plain-language message. Nothing loops forever.
REM ============================================================

:CHECK_GIT
echo [1/8] Checking Git ...
where.exe git >nul 2>&1
if not errorlevel 1 (
  echo Found Git.
  exit /b 0
)
echo Git not found. Installing it automatically (winget) ...
call :ENSURE_WINGET
if errorlevel 1 exit /b 1
winget install --id Git.Git -e --accept-source-agreements --accept-package-agreements
if errorlevel 1 echo winget reported a problem - checking if Git is there anyway ...
call :REFRESH_PATH
where.exe git >nul 2>&1
if not errorlevel 1 (
  echo Git installed.
  exit /b 0
)
if exist "%ProgramFiles%\Git\bin\git.exe" (
  set "PATH=%PATH%;%ProgramFiles%\Git\bin"
  echo Found Git at %ProgramFiles%\Git\bin\git.exe
  exit /b 0
)
if exist "%ProgramFiles%\Git\cmd\git.exe" (
  set "PATH=%PATH%;%ProgramFiles%\Git\cmd"
  echo Found Git at %ProgramFiles%\Git\cmd\git.exe
  exit /b 0
)
echo WARNING: Git could not be installed. The build does not need
echo Git, so continuing anyway. To use git pull later, install Git
echo by hand: https://git-scm.com/download/win
echo Or run this installer again as administrator: close this window,
echo right-click build_windows.bat, "Run as administrator".
exit /b 0

:CHECK_PYTHON
echo [2/8] Checking Python ...
where.exe python >nul 2>&1
if errorlevel 1 goto :PY_INSTALL
"%PY%" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
if not errorlevel 1 goto :PY_HAVE_IT
echo Your Python is too old. Installing Python 3.11 automatically ...
goto :PY_INSTALL
:PY_HAVE_IT
for /f "usebackq tokens=*" %%v in (`"%PY%" --version 2^>^&1`) do echo Found %%v
exit /b 0

:PY_INSTALL
echo Installing Python 3.11 automatically (winget) ...
call :ENSURE_WINGET
if errorlevel 1 exit /b 1
winget install --id Python.Python.3.11 -e --accept-source-agreements --accept-package-agreements
if errorlevel 1 echo winget reported a problem - checking if Python is there anyway ...
call :REFRESH_PATH
where.exe python >nul 2>&1
if not errorlevel 1 goto :PY_VERIFY
call :PY_FALLBACK
if "%PY%"=="python" goto :PY_FAIL
goto :PY_VERIFY

:PY_VERIFY
"%PY%" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
if not errorlevel 1 goto :PY_OK
if defined PY_TRIED_FALLBACK goto :PY_FAIL
set "PY_TRIED_FALLBACK=1"
call :PY_FALLBACK
if "%PY%"=="python" goto :PY_FAIL
goto :PY_VERIFY

:PY_OK
for /f "usebackq tokens=*" %%v in (`"%PY%" --version 2^>^&1`) do echo Found %%v
exit /b 0

:PY_FAIL
echo Python 3.10 or newer is still not available. The build cannot continue.
echo Try again as administrator: close this window, right-click
echo build_windows.bat, "Run as administrator".
echo Or install Python by hand: https://www.python.org/downloads/
echo Tick "Add python.exe to PATH" during install, then run this again.
pause
exit /b 1

:PY_FALLBACK
REM Python installed without PATH: look in the usual per-user folders.
REM Newest version found wins (310, 311, 312, 313 in that order).
for %%v in (310 311 312 313) do if exist "%LOCALAPPDATA%\Programs\Python\Python%%v\python.exe" set "PY=%LOCALAPPDATA%\Programs\Python\Python%%v\python.exe"
if "%PY%"=="python" exit /b 0
REM %PY:~0,-11% strips "\python.exe" (11 chars), leaving the folder.
set "PATH=%PATH%;%PY:~0,-11%"
exit /b 0

:CHECK_FFMPEG
echo [3/8] Checking FFmpeg ...
where.exe ffmpeg >nul 2>&1
if not errorlevel 1 (
  echo Found FFmpeg.
  exit /b 0
)
echo FFmpeg not found. Installing it automatically (winget) ...
call :ENSURE_WINGET
if errorlevel 1 exit /b 1
winget install --id Gyan.FFmpeg -e --accept-source-agreements --accept-package-agreements
if errorlevel 1 echo winget reported a problem - checking if FFmpeg is there anyway ...
call :REFRESH_PATH
where.exe ffmpeg >nul 2>&1
if not errorlevel 1 (
  echo FFmpeg installed.
  exit /b 0
)
REM Fallback: search the WinGet packages folder for ffmpeg.exe.
set "FFDIR="
for /f "delims=" %%f in ('where.exe /R "%LOCALAPPDATA%\Microsoft\WinGet\Packages" ffmpeg.exe 2^>nul') do if not defined FFDIR set "FFDIR=%%~dpf"
if defined FFDIR (
  set "PATH=%PATH%;%FFDIR%"
  echo Found FFmpeg at %FFDIR%ffmpeg.exe
  exit /b 0
)
echo WARNING: FFmpeg could not be installed automatically. The build
echo will still work, but export will fail until FFmpeg is installed.
echo Try again as administrator: close this window, right-click
echo build_windows.bat, "Run as administrator".
echo Or install FFmpeg by hand: https://www.gyan.dev/ffmpeg/builds/
echo Download the "release full" zip, unzip it, and add its bin
echo folder to PATH. Then run this installer again.
echo.
echo Press any key to continue anyway, or close this window now
echo with the X button.
pause
exit /b 0

:CHECK_DENO
echo [4/8] Checking Deno (needed for YouTube download) ...
where.exe deno >nul 2>&1
if not errorlevel 1 (
  echo Found Deno.
  exit /b 0
)
echo Deno not found. Installing it automatically (winget) ...
call :ENSURE_WINGET
if errorlevel 1 exit /b 1
winget install --id DenoLand.Deno -e --accept-source-agreements --accept-package-agreements
if errorlevel 1 echo winget reported a problem - checking if Deno is there anyway ...
call :REFRESH_PATH
where.exe deno >nul 2>&1
if not errorlevel 1 (
  echo Deno installed.
  exit /b 0
)
REM Fallback: Deno's own installer puts deno.exe in %USERPROFILE%\.deno\bin.
if exist "%USERPROFILE%\.deno\bin\deno.exe" (
  set "PATH=%PATH%;%USERPROFILE%\.deno\bin"
  echo Found Deno at %USERPROFILE%\.deno\bin\deno.exe
  exit /b 0
)
REM Fallback: search the WinGet packages folder for deno.exe.
set "DENODIR="
for /f "delims=" %%f in ('where.exe /R "%LOCALAPPDATA%\Microsoft\WinGet\Packages" deno.exe 2^>nul') do if not defined DENODIR set "DENODIR=%%~dpf"
if defined DENODIR (
  set "PATH=%PATH%;%DENODIR%"
  echo Found Deno at %DENODIR%deno.exe
  exit /b 0
)
echo WARNING: Deno could not be installed automatically. The app
echo will still work, but YouTube download will fail until Deno
echo is installed. You can still upload video files directly.
echo Try again as administrator: close this window, right-click
echo build_windows.bat, "Run as administrator".
echo Or install Deno by hand: https://deno.land/
echo Or in PowerShell: winget install DenoLand.Deno
echo Then run this installer again.
echo.
echo Press any key to continue anyway, or close this window now
echo with the X button.
pause
exit /b 0

:ENSURE_WINGET
REM winget is only needed when something actually has to be installed.
where.exe winget >nul 2>&1
if not errorlevel 1 exit /b 0
echo.
echo winget was not found on this computer. winget is the tool this
echo installer uses to install Git, Python, FFmpeg and Deno automatically.
echo.
echo Please install "App Installer" from the Microsoft Store, then
echo run this installer again. (In the Store, search "App Installer".)
echo.
echo Or install everything by hand and run this installer again:
echo   Git:     https://git-scm.com/download/win
echo   Python:  https://www.python.org/downloads/  (tick "Add python.exe to PATH")
echo   FFmpeg:  https://www.gyan.dev/ffmpeg/builds/  ("release full" zip, add bin to PATH)
echo   Deno:    https://deno.land/  (or: winget install DenoLand.Deno)
pause
exit /b 1

:REFRESH_PATH
REM winget adds tools to PATH in the registry, but this window does
REM not see it yet. Re-read the registry PATH (machine + user) so
REM where.exe can find the freshly installed tools.
echo Refreshing PATH for this window ...
for /f "delims=" %%p in ('powershell -NoProfile -Command "[Environment]::GetEnvironmentVariable('Path','Machine') + ';' + [Environment]::GetEnvironmentVariable('Path','User')"') do set "PATH=%%p"
exit /b 0
