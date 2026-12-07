@echo off
rem Starts SMC to IFC Merge. Installs the required Python packages on first run.
setlocal
cd /d "%~dp0"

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

%PY% -c "import ifcopenshell, javaobj, tkinter" >nul 2>nul
if errorlevel 1 (
    echo Installing required packages, this only happens once...
    %PY% -m pip install --user -r requirements.txt
    if errorlevel 1 (
        echo Installing the packages failed.
        pause
        exit /b 1
    )
)

%PY% app.py
if errorlevel 1 pause
