@echo off
chcp 65001 >nul
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
title PC AI Agent Terminal (FreeLLMAPI)
cd /d "C:\Users\vishu\.gemini\antigravity\scratch\pc-ai-agent"
".venv\Scripts\python.exe" cli_agent.py %*
pause
