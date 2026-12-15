@echo off
chcp 65001 >nul
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
title LYRA AI Agent Terminal (FreeLLMAPI)
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" cli_agent.py %*
) else (
    python cli_agent.py %*
)
pause
