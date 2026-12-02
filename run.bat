@echo off
rem ============================================================
rem  TP Transcriber - launcher
rem
rem  Double-click this file to start the app.
rem  The first time, it runs setup.bat automatically (creates the
rem  virtual environment, installs dependencies, fetches ffmpeg).
rem
rem  Options:
rem    run.bat            start the app (no console window)
rem    run.bat --console  start with a visible console (for debugging)
rem    run.bat --setup    force a re-run of setup (after pulling updates)
rem ============================================================
setlocal
cd /d "%~dp0"

set "VENV_PY=.venv\Scripts\python.exe"
set "VENV_PYW=.venv\Scripts\pythonw.exe"
set "READY=.venv\.tp_ready"

if /i "%~1"=="--setup"   goto setup
if /i "%~1"=="--console" goto console

if not exist "%VENV_PYW%" goto setup
if not exist "%READY%"    goto setup

rem Normal launch: detach a windowless Python so this console can close.
start "" "%VENV_PYW%" main.py
exit /b 0

:console
if not exist "%READY%" (
    call setup.bat
    if errorlevel 1 goto failed
)
echo.
echo  Starting TP Transcriber with console output (close the window to quit)...
echo.
"%VENV_PY%" main.py
echo.
echo  App exited with code %errorlevel%.
pause
exit /b 0

:setup
call setup.bat
if errorlevel 1 goto failed
echo.
echo  Launching TP Transcriber...
start "" "%VENV_PYW%" main.py
exit /b 0

:failed
echo.
echo  Setup did not complete. Fix the error above and double-click run.bat again.
pause
exit /b 1
