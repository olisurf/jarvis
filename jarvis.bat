@echo off
rem Starts Jarvis. Double-click for voice mode, or run "jarvis text" in a terminal for typing mode.
cd /d "%~dp0"
if /i "%1"=="text" (
    ".venv\Scripts\python.exe" jarvis.py
) else (
    ".venv\Scripts\python.exe" jarvis.py --voice
)
pause
