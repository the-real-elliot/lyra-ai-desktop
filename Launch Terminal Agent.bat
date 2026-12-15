@echo off
chcp 65001 >nul
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
title LYRA AI Agent Terminal (FreeLLMAPI)
cd /d "%~dp0"

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup_env.ps1"
if errorlevel 1 (
    pause
    exit /b 1
)

"%~dp0.venv\Scripts\python.exe" "%~dp0cli_agent.py" %*
pause
