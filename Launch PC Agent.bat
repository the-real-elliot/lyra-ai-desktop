@echo off
cd /d "%~dp0"
echo Launching Lyra Autonomous Desktop OS...
start "" ".venv\Scripts\pythonw.exe" launch_desktop.py
if errorlevel 1 (
    ".venv\Scripts\python.exe" launch_desktop.py
)
