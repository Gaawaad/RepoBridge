@echo off
rem Starts ProjectSync. The first run creates .venv in this folder and installs Qt.
setlocal
cd /d "%~dp0"

set "PYTHON="
for %%C in ("py -3" "python") do (
    if not defined PYTHON (
        %%~C -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>&1 && set "PYTHON=%%~C"
    )
)
if not exist ".venv\Scripts\python.exe" (
    if not defined PYTHON (
        echo ProjectSync needs Python 3.11 or newer.
        echo Install it from https://www.python.org/downloads/ and run this file again.
        goto :failed
    )
    echo Preparing ProjectSync. This happens once and takes a minute or two...
    %PYTHON% -m venv .venv || goto :failed
)

rem Install again only when the requirements changed.
fc /b pyproject.toml ".venv\installed.toml" >nul 2>&1
if errorlevel 1 (
    ".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -q -e . || goto :failed
    copy /y pyproject.toml ".venv\installed.toml" >nul
)

if "%~1"=="--setup-only" exit /b 0
start "" ".venv\Scripts\pythonw.exe" -m projectsync
exit /b 0

:failed
echo.
echo ProjectSync could not be started. The message above says why.
if not "%~1"=="--setup-only" pause
exit /b 1
