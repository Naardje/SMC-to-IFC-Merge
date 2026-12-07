@echo off
rem Starts SMC to IFC Merge.
rem First run: creates a private Python environment in the ".venv" folder next to
rem this file and installs the required packages there. Later runs reuse it, so
rem nothing is downloaded again (unless requirements.txt changes).
setlocal
cd /d "%~dp0"

set "VENV=%~dp0.venv"
set "VPY=%VENV%\Scripts\python.exe"
set "STAMP=%VENV%\requirements.installed"

if exist "%VPY%" goto check

set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY (
    where python >nul 2>nul && set "PY=python"
)
if not defined PY (
    echo Python 3 was not found.
    echo Install it from https://www.python.org/downloads/ and tick "Add python.exe to PATH".
    pause
    exit /b 1
)
echo First start: creating the program environment in "%VENV%" ...
%PY% -m venv "%VENV%"
if errorlevel 1 (
    echo Creating the environment failed.
    pause
    exit /b 1
)

:check
rem (re)install only when requirements.txt differs from what was installed
fc /b "requirements.txt" "%STAMP%" >nul 2>nul
if not errorlevel 1 goto run
echo Installing required packages, this only happens once...
"%VPY%" -m pip install --upgrade pip >nul
"%VPY%" -m pip install -r requirements.txt
if errorlevel 1 (
    echo Installing the packages failed.
    pause
    exit /b 1
)
copy /y "requirements.txt" "%STAMP%" >nul

:run
"%VPY%" app.py
if errorlevel 1 pause
