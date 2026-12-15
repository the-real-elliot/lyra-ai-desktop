@echo off
chcp 65001 >nul
cd /d "%~dp0"

powershell -NoProfile -Command "if (Get-NetTCPConnection -LocalPort 8765 -State Listen -ErrorAction SilentlyContinue) { exit 0 } else { exit 1 }"
if %errorlevel%==0 (
    echo [TOGGLE OFF] Stopping LYRA Desktop App on port 8765...
    powershell -NoProfile -Command "Get-NetTCPConnection -LocalPort 8765 -State Listen -ErrorAction SilentlyContinue | ForEach-Object { Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue }"
    echo Desktop App stopped ^(Localhost Server on port 8766 untouched^).
    timeout /t 2 >nul
    exit /b 0
)

echo [TOGGLE ON] Starting FreeLLMAPI + LYRA Desktop App ^(port 8765^)...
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
