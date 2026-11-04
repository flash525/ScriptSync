@echo off
rem Double-click this file to open the ScriptSync website in your browser.
cd /d "%~dp0"
echo Starting ScriptSync... your browser will open in a few seconds.
echo Keep this window open while you use the website. Close it to stop ScriptSync.
".venv\Scripts\scriptsync.exe" ui --port 8502
pause
