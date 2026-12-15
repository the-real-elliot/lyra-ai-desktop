@echo off
chcp 65001 >nul
cd /d "C:\Users\vishu\.gemini\antigravity\scratch\pc-ai-agent"

powershell -NoProfile -Command "if (Get-NetTCPConnection -LocalPort 8765 -ErrorAction SilentlyContinue) { exit 0 } else { exit 1 }"
if %errorlevel%==0 (
    echo [TOGGLE OFF] Stopping PC AI Agent server on port 8765...
    powershell -NoProfile -Command "Get-NetTCPConnection -LocalPort 8765 -ErrorAction SilentlyContinue | ForEach-Object { Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue }"
    echo Stopped.
    timeout /t 2 >nul
    exit /b 0
)

echo [TOGGLE ON] Starting FreeLLMAPI + PC AI Agent App...
start "" "C:\Users\vishu\.gemini\antigravity\scratch\pc-ai-agent\freellmapi-desktop\FreeLLMAPI.exe"
timeout /t 2 >nul
".venv\Scripts\python.exe" launch_desktop.py
