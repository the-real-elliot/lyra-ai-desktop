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
if exist "%~dp0dist\Lyra.exe" (
    powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup_freellmapi.ps1"
    start "" "%~dp0dist\Lyra.exe"
    exit /b 0
)

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup_env.ps1"
if errorlevel 1 (
    pause
    exit /b 1
)

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup_freellmapi.ps1"
if exist "%~dp0.venv\Scripts\pythonw.exe" (
    start "" /d "%~dp0" "%~dp0.venv\Scripts\pythonw.exe" "%~dp0launch_desktop.py"
) else (
    "%~dp0.venv\Scripts\python.exe" "%~dp0launch_desktop.py"
)
