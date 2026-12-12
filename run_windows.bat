@echo off
rem ==========================================================================
rem  PCB2LBurn Studio - one-click start from source (Windows)
rem
rem  Double-click this file. The first start creates a private Python
rem  environment (.venv) and installs all dependencies (needs internet once);
rem  later starts open the app directly.
rem
rem  No Python? Use the portable build instead (no install needed):
rem  https://github.com/nazmuremon/PCB-fabrication-using-LIGHTBURN-laser-fiber/releases
rem ==========================================================================
setlocal EnableExtensions
cd /d "%~dp0"

set "VENV=.venv"
set "VPY=%VENV%\Scripts\python.exe"
set "STAMP=%VENV%\.deps-installed"

if exist "%VPY%" goto :deps

set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY where python >nul 2>nul && set "PY=python"
if not defined PY (
    echo [ERROR] Python 3.10+ was not found.
    echo         Install it from https://www.python.org/downloads/ and tick
    echo         "Add python.exe to PATH", or download the portable build from
    echo         the Releases page of this project.
    pause
    exit /b 1
)
%PY% -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)"
if errorlevel 1 (
    echo [ERROR] Python 3.10 or newer is required.
    pause
    exit /b 1
)
echo First start: creating the Python environment ...
%PY% -m venv "%VENV%" || goto :fail

:deps
rem (re)install when requirements.txt is newer than the last install
set "NEED="
if not exist "%STAMP%" set "NEED=1"
if not defined NEED (
    for /f %%r in ('powershell -NoProfile -Command "if ((Get-Item 'requirements.txt').LastWriteTime -gt (Get-Item '%STAMP%').LastWriteTime) { 'yes' }"') do set "NEED=1"
)
if defined NEED (
    echo Installing dependencies - this happens only once ...
    "%VPY%" -m pip install --disable-pip-version-check -q --upgrade pip || goto :fail
    "%VPY%" -m pip install --disable-pip-version-check -q -r requirements.txt || goto :fail
    echo ok> "%STAMP%"
)

rem pythonw = no console window; files given to this script are opened
if exist "%VENV%\Scripts\pythonw.exe" (
    start "" "%VENV%\Scripts\pythonw.exe" -m pcb2lburn %*
) else (
    start "" "%VPY%" -m pcb2lburn %*
)
exit /b 0

:fail
echo.
echo Setup FAILED - check your internet connection and try again.
pause
exit /b 1
