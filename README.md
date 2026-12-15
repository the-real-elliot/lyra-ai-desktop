# LYRA Desktop AI OS

Autonomous Windows Desktop AI Companion & Engineering Platform powered by FastAPI, local/routed LLM execution (FreeLLMAPI), ElevenLabs feminine neural voice streaming, and an in-built Chromium Playwright visual/DOM inspector.

## Key Features
- **Pre-Rendered Layered 3D LYRA Core**: Sculptural obsidian-titanium and brushed champagne hardware core with CSS GPU-composited state motion (`Idle`, `Listening`, `Thinking`, `Speaking`, `Offline`) and adaptive quality modes (`ECO`, `BALANCED`, `HIGH QUALITY`) optimized for low-end laptops.
- **Feminine Voice Pipeline**: ElevenLabs low-latency streaming (`eleven_flash_v2_5`) with instant Stop/Interrupt controls and automatic offline neural/SAPI fallbacks.
- **In-Built Chromium Browser & AI Inspector**: Headless Chrome/Edge automation + live desktop/mobile (`390px`) layout, console error, HTTP error, and broken-image auditing inside the `Browser` tab and exposed as agent tools (`browser_navigate`, `browser_inspect`, `browser_click`, `browser_type`, `browser_scroll`).
- **Full Autonomous Desktop Capabilities**: Unlimited multi-step coding/file authoring (`max_steps=0` + auto-continuation), workspace IDE & PowerShell runner, background task queue, CRM & Gmail OAuth outreach (approval-gated), and persistent long-term memory.
- **Standalone Windows Executable**: Packageable via PyInstaller (`build_desktop_exe.bat` -> `dist/Lyra.exe`).

## Quick Start (Windows)
1. Copy `data/settings.example.json` -> `data/settings.json` and `data/voice_config.example.json` -> `data/voice_config.json`, then add your API keys.
2. Create/activate `.venv` and install dependencies (`fastapi`, `uvicorn`, `httpx`, `pillow`, `psutil`, `pyautogui`, `pywebview`, `edge-tts`, `playwright`, `google-api-python-client`).
3. Run tests: `.venv\Scripts\python.exe tests\test_agent_app.py`
4. Launch desktop backend: `.venv\Scripts\python.exe -m uvicorn app.server:app --host 127.0.0.1 --port 8765` or run `launch_desktop.py`.
