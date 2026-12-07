@echo off
title ScriptSync Studio - keep this window open (minimise it)
rem Double-click to start ScriptSync Studio. The first time it installs everything (10-15 minutes).
cd /d "%~dp0"

if exist ".venv\Scripts\python.exe" goto run

echo ============================================================
echo  First start: installing ScriptSync Studio (one time only)
echo ============================================================
where python >nul 2>nul
if errorlevel 1 (
    echo.
    echo Python is not installed.
    echo Install Python 3.12 from https://www.python.org/downloads/
    echo and TICK "Add python.exe to PATH" during setup. Then double-click this file again.
    pause
    exit /b 1
)
python -m venv .venv || (echo Could not create the Python environment. & pause & exit /b 1)
".venv\Scripts\python.exe" -m pip install --upgrade pip
".venv\Scripts\python.exe" -m pip install -r requirements.txt || (echo Installing packages failed - check the internet and try again. & rmdir /s /q .venv & pause & exit /b 1)
".venv\Scripts\python.exe" -m pip install -e . --no-deps
where ffmpeg >nul 2>nul
if errorlevel 1 (
    echo Installing FFmpeg ^(video tool^)...
    winget install -e --id Gyan.FFmpeg --accept-source-agreements --accept-package-agreements
)
echo.
echo Installed. Starting the app...

:run
echo ScriptSync Studio is starting... the browser opens in a few seconds.
echo If it does not, open:  http://localhost:8504
echo Keep this window open while you use the app (you can minimise it).
start "" /b powershell -NoProfile -WindowStyle Hidden -Command "Start-Sleep 6; Start-Process 'http://localhost:8504'"
".venv\Scripts\python.exe" -m streamlit run studio\app.py --server.port 8504 --server.maxUploadSize 2000 --server.headless true --browser.gatherUsageStats false --client.toolbarMode minimal --theme.base dark --theme.primaryColor "#8b5cf6" --theme.backgroundColor "#0b0c11" --theme.secondaryBackgroundColor "#161722" --theme.textColor "#e8e9f0" > "%TEMP%\scriptsync-studio.log" 2>&1
echo.
echo ScriptSync Studio stopped. Details: %TEMP%\scriptsync-studio.log
pause
