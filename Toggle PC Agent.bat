@echo off
chcp 65001 >nul
cd /d "%~dp0"

powershell -NoProfile -Command "if (Get-NetTCPConnection -LocalPort 8765 -ErrorAction SilentlyContinue) { exit 0 } else { exit 1 }"
if %errorlevel%==0 (
    echo [TOGGLE OFF] Stopping LYRA server on port 8765...
    powershell -NoProfile -Command "Get-NetTCPConnection -LocalPort 8765 -ErrorAction SilentlyContinue | ForEach-Object { Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue }"
    echo Stopped.
    timeout /t 2 >nul
    exit /b 0
)

echo [TOGGLE ON] Starting FreeLLMAPI + LYRA Desktop...
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup_freellmapi.ps1"
if exist "%~dp0dist\Lyra.exe" (
    start "" "%~dp0dist\Lyra.exe"
) else if exist "%~dp0.venv\Scripts\pythonw.exe" (
    start "" "%~dp0.venv\Scripts\pythonw.exe" launch_desktop.py
) else (
    python launch_desktop.py
)
