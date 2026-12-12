@echo off
rem ==========================================================================
rem  PCB2LBurn Studio - one-click Windows portable build
rem
rem  Double-click this file. It creates a private build environment, installs
rem  every dependency, builds the app with PyInstaller and packs it as
rem
rem     dist\PCB2LBurnStudio\PCB2LBurnStudio.exe          (portable folder)
rem     dist\PCB2LBurnStudio-<version>-windows-portable.zip
rem
rem  The result runs on any 64-bit Windows 10/11 PC without Python.
rem  Requires Python 3.10+ (python.org or "py" launcher) only on the build PC.
rem ==========================================================================
setlocal EnableExtensions
cd /d "%~dp0"

set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY where python >nul 2>nul && set "PY=python"
if not defined PY (
    echo [ERROR] Python 3.10+ was not found. Install it from https://www.python.org/downloads/
    echo         and tick "Add python.exe to PATH".
    goto :fail
)

%PY% -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)"
if errorlevel 1 (
    echo [ERROR] Python 3.10 or newer is required.
    goto :fail
)

set "VENV=build\venv-win"
if not exist "%VENV%\Scripts\python.exe" (
    echo === Creating build environment in %VENV% ...
    %PY% -m venv "%VENV%" || goto :fail
)
set "VPY=%VENV%\Scripts\python.exe"

echo === Installing dependencies ...
"%VPY%" -m pip install --disable-pip-version-check -q --upgrade pip || goto :fail
"%VPY%" -m pip install --disable-pip-version-check -q -r requirements-dev.txt || goto :fail

for /f "delims=" %%v in ('call "%VPY%" -c "import pcb2lburn; print(pcb2lburn.__version__)"') do set "VER=%%v"
if not defined VER (
    echo [ERROR] Could not read the program version.
    goto :fail
)

echo === Building PCB2LBurn Studio %VER% ...
"%VPY%" -m PyInstaller --noconfirm --clean pcb2lburn.spec || goto :fail

echo === Self-test of the built program ...
"dist\PCB2LBurnStudio\PCB2LBurnStudio.exe" convert reference_design.svg -o "build\selftest.lbrn2" -q
if errorlevel 1 (
    echo [ERROR] The built program failed to convert the reference design.
    goto :fail
)

copy /y "packaging\README-portable.txt" "dist\PCB2LBurnStudio\README.txt" >nul

set "ZIP=dist\PCB2LBurnStudio-%VER%-windows-portable.zip"
echo === Packing %ZIP% ...
if exist "%ZIP%" del /q "%ZIP%"
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "Compress-Archive -Path 'dist\PCB2LBurnStudio' -DestinationPath '%ZIP%' -CompressionLevel Optimal" || goto :fail

echo.
echo Done.
echo   Portable folder : dist\PCB2LBurnStudio\PCB2LBurnStudio.exe
echo   Portable zip    : %ZIP%
echo.
if not defined CI pause
exit /b 0

:fail
echo.
echo Build FAILED.
if not defined CI pause
exit /b 1
