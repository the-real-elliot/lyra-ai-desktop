@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo Launching LYRA Autonomous Desktop OS...

if exist "%~dp0Lyra.exe" (
    powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup_freellmapi.ps1"
    start "" /d "%~dp0" "%~dp0Lyra.exe" --desktop
    exit /b 0
)
if exist "%~dp0dist\Lyra.exe" (
    powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup_freellmapi.ps1"
    start "" /d "%~dp0" "%~dp0dist\Lyra.exe" --desktop
    exit /b 0
)

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup_env.ps1"
if errorlevel 1 (
    pause
    exit /b 1
)

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup_freellmapi.ps1"
if exist "%~dp0.venv\Scripts\pythonw.exe" (
    start "" /d "%~dp0" "%~dp0.venv\Scripts\pythonw.exe" "%~dp0launch_desktop.py" --desktop
) else (
    "%~dp0.venv\Scripts\python.exe" "%~dp0launch_desktop.py" --desktop
)
