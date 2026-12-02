@echo off
rem ============================================================
rem  TP Transcriber - one-time setup
rem
rem  run.bat calls this automatically the first time. You can also
rem  double-click it yourself to repair or refresh the install.
rem
rem  What it does:
rem    1. finds a Python 3.11+ interpreter (offers to install one via winget)
rem    2. creates .venv next to this file
rem    3. installs PyTorch (CUDA build if an NVIDIA GPU is present, else CPU)
rem    4. installs the app and its dependencies (pip install -e .)
rem    5. fetches a private copy of ffmpeg if none is on PATH
rem    6. offers to put a shortcut on the desktop
rem
rem  Set TP_TORCH=cpu before running to force the CPU build of PyTorch.
rem ============================================================
setlocal EnableDelayedExpansion
cd /d "%~dp0"
title TP Transcriber - setup

echo.
echo  ==========================================
echo    TP Transcriber  -  setup
echo  ==========================================
echo.

rem ---------- 1. locate Python 3.11+ -------------------------------------
set "PY="
for %%C in ("py -3.12" "py -3.11" "py -3.13" "py -3" "python") do (
    if not defined PY (
        %%~C -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1 && set "PY=%%~C"
    )
)

if defined PY (
    for /f "delims=" %%V in ('%PY% -c "import sys; print(sys.version.split()[0])"') do set "PYVER=%%V"
    echo  [1/5] Python !PYVER!  ^(%PY%^)
    goto venv
)

echo  Python 3.11 or newer was not found on this computer.
where winget >nul 2>&1
if errorlevel 1 (
    echo  Install it from https://www.python.org/downloads/
    echo  ^(tick "Add python.exe to PATH" in the installer^), then run run.bat again.
    exit /b 1
)
set "ANS=y"
set /p "ANS= Install Python 3.12 now with winget? [Y/n] "
if /i "!ANS!"=="n" (
    echo  Install it from https://www.python.org/downloads/ and run run.bat again.
    exit /b 1
)
winget install -e --id Python.Python.3.12 --accept-package-agreements --accept-source-agreements
if errorlevel 1 (
    echo  winget could not install Python. Install it from https://www.python.org/downloads/
    exit /b 1
)
echo.
echo  Python installed. Please close this window and double-click run.bat again
echo  so the new install is picked up.
exit /b 1

rem ---------- 2. virtual environment ------------------------------------
:venv
set "VPY=.venv\Scripts\python.exe"
if exist "%VPY%" (
    echo  [2/5] Virtual environment already exists - reusing .venv
) else (
    echo  [2/5] Creating virtual environment in .venv ...
    %PY% -m venv .venv
    if errorlevel 1 goto fail
)
"%VPY%" -m pip install --upgrade pip wheel --quiet --disable-pip-version-check
if errorlevel 1 goto fail

rem ---------- 3. PyTorch (GPU or CPU build) ------------------------------
set "TORCH_INDEX="
if /i "%TP_TORCH%"=="cpu" (
    echo  [3/5] TP_TORCH=cpu set - installing CPU build of PyTorch
) else (
    where nvidia-smi >nul 2>&1
    if not errorlevel 1 (
        echo  [3/5] NVIDIA GPU detected - installing CUDA build of PyTorch
        echo        ^(first time only: this is a ~3 GB download, go grab a coffee^)
        set "TORCH_INDEX=--index-url https://download.pytorch.org/whl/cu128"
    ) else (
        echo  [3/5] No NVIDIA GPU detected - installing CPU build of PyTorch
    )
)
"%VPY%" -m pip install torch !TORCH_INDEX! --disable-pip-version-check
if errorlevel 1 goto fail

rem ---------- 4. the app + everything else -------------------------------
echo  [4/5] Installing TP Transcriber and dependencies ...
"%VPY%" -m pip install -e . --disable-pip-version-check
if errorlevel 1 goto fail

rem ---------- 5. ffmpeg ---------------------------------------------------
echo  [5/5] Checking for ffmpeg ...
"%VPY%" -c "import shutil, static_ffmpeg; had = shutil.which('ffmpeg') is not None; static_ffmpeg.add_paths(weak=True); print('        using system ffmpeg' if had else '        private ffmpeg copy ready')"
if errorlevel 1 goto fail

rem ---------- done --------------------------------------------------------
echo ok> ".venv\.tp_ready"
echo.
echo  Setup complete.
echo.
set "ANS=y"
set /p "ANS= Put a 'TP Transcriber' shortcut on your desktop? [Y/n] "
if /i not "!ANS!"=="n" call :shortcut
echo.
exit /b 0

rem ---------- helpers -----------------------------------------------------
:shortcut
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$d=[Environment]::GetFolderPath('Desktop');" ^
  "$s=(New-Object -ComObject WScript.Shell).CreateShortcut($d + '\TP Transcriber.lnk');" ^
  "$s.TargetPath='%~dp0run.bat';" ^
  "$s.WorkingDirectory='%~dp0';" ^
  "$s.WindowStyle=7;" ^
  "$s.Description='TP Transcriber - local Whisper transcription studio';" ^
  "$s.IconLocation='%~dp0.venv\Scripts\pythonw.exe,0';" ^
  "$s.Save(); Write-Host '  Shortcut created on the desktop.'"
exit /b 0

:fail
echo.
echo  ------------------------------------------------------------
echo  Setup failed - see the error above.
echo  Common fixes:
echo    * no internet / proxy blocking pip   -^> retry once online
echo    * disk full                          -^> the CUDA PyTorch build needs ~6 GB free
echo    * stale or broken .venv              -^> delete the .venv folder and run again
echo  ------------------------------------------------------------
exit /b 1
