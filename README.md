# LYRA Desktop AI OS

> Autonomous Windows Desktop AI Companion & Software Engineering Platform — Obsidian & Brushed-Champagne Pre-Rendered 3D Core, Natural Feminine Voice (ElevenLabs + Offline Neural Fallbacks), Unlimited Multi-Step Execution, and In-Built Chromium Visual Inspector.

---

## Install on Windows (Step by Step)

Choose whichever method suits you best:

### Option 1 — One-Click `LYRA_Setup.exe` (No Python Required)

1. **Download the Installer**
   - Download **[`LYRA_Setup.exe` (v2.0.0)](https://github.com/the-real-elliot/lyra-ai-desktop/releases/latest/download/LYRA_Setup.exe)** from the [Releases page](https://github.com/the-real-elliot/lyra-ai-desktop/releases).
2. **Run `LYRA_Setup.exe`**
   - Double-click `LYRA_Setup.exe`.
   - It installs `Lyra.exe` cleanly into `%LOCALAPPDATA%\Programs\LYRA`, sets up your local config templates, runs FreeLLMAPI detection, creates a **`LYRA`** Desktop shortcut + Start Menu entry, and opens LYRA automatically.
3. **Add Your API Keys Inside Settings**
   - Open **Settings** from the left sidebar:
     - **FreeLLMAPI Endpoint**: `http://127.0.0.1:31415/v1` (or your routed FreeLLMAPI Desktop instance — click setup or run `setup_freellmapi.ps1` if you haven't installed [FreeLLMAPI Desktop](https://github.com/tashfeenahmed/freellmapi/releases) yet).
     - **FreeLLMAPI API Key**: Paste your key and click **Save Configuration**.
     - **ElevenLabs API Key *(Optional)***: Add your ElevenLabs key for low-latency streaming voice (`eleven_flash_v2_5`). Leave blank to use built-in adult feminine Edge Neural TTS / Windows SAPI voices automatically.

---

### Option 2 — Single-File Installer (`Install_LYRA_AI.bat`) / Antigravity Install

Want to install from source in one click or hand one file to Antigravity?

1. Download **[`Install_LYRA_AI.bat`](https://raw.githubusercontent.com/the-real-elliot/lyra-ai-desktop/main/Install_LYRA_AI.bat)** directly.
2. **Double-click `Install_LYRA_AI.bat`** *(or drop that single file into Antigravity on Windows)*.
3. It automatically downloads this repository, creates a `.venv` Python environment, installs `requirements.txt`, initializes `data/settings.json` and `data/voice_config.json`, adds Desktop & Start Menu **`LYRA`** shortcuts, and starts LYRA.

---

### Option 3 — Manual Developer Setup (PowerShell)

```powershell
# 1. Clone the repository
git clone https://github.com/the-real-elliot/lyra-ai-desktop.git
cd lyra-ai-desktop

# 2. Create virtual environment & install dependencies (Python 3.11+)
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\playwright.exe install chromium

# 3. Initialize config files (add your keys inside data/settings.json & data/voice_config.json)
Copy-Item data\settings.example.json data\settings.json
Copy-Item data\voice_config.example.json data\voice_config.json

# 4. Launch FreeLLMAPI gateway (optional helper if FreeLLMAPI Desktop is installed)
powershell -ExecutionPolicy Bypass -File .\setup_freellmapi.ps1

# 5. Run automated checks (all 10 suites)
.\.venv\Scripts\python.exe tests\test_agent_app.py

# 6. Start LYRA Desktop App (or launch http://127.0.0.1:8765 in browser)
.\.venv\Scripts\python.exe launch_desktop.py
```

Inside **Settings -> Windows PC Installer**, you can also click **Install LYRA on PC (Desktop + Start Menu)** or **Download Installer (.bat)** at any time.

---

## Key Capabilities

- **Adaptive Pre-Rendered 3D LYRA Core**: Layered WebP obsidian-titanium & brushed-champagne rings (`ECO` / `BALANCED` / `HIGH QUALITY`) with CPU-light GPU CSS transitions across `Idle`, `Listening`, `Thinking`, `Speaking`, and `Offline` states.
- **Resilient Unlimited Execution (`max_steps = 0`)**: Streams tokens live with formatted `.code-card` blocks, supports `max_tokens = 16384` per turn with automatic downgrade fallback, auto-salvages truncated `write_file` payloads and continues seamlessly with `append=true`, and compacts long histories without orphaning tool call IDs.
- **Natural Feminine Voice Pipeline**: Configurable ElevenLabs voices (including `Irina`, `Laura`, `Sarah`, `Alice`) with instant barge-in microphone interruption and seamless offline Edge-TTS / Windows SAPI fallbacks.
- **In-Built Chromium Browser & AI Inspector**: Inspect live desktop & mobile (`390px`) layouts, console errors, failed HTTP requests, broken images, and overflow right inside the **Browser** tab or autonomously via agent tools.
- **Automation, IDE, CRM & Background Queue**: Built-in workspace code editor, PowerShell terminal, scheduled workflows, approval-gated Gmail & CRM pipeline, and persistent SQLite memories.

---

## Packaging Local Installers Yourself

- Build standalone executable (`dist/Lyra.exe`):
  ```bat
  build_desktop_exe.bat
  ```
- Pack secret-free public installer (`dist/LYRA_Setup_Public.exe`):
  ```powershell
  powershell -ExecutionPolicy Bypass -File .\build_setup_exe.ps1 -Public
  ```

---

## Security

- Personal API keys, `.env`, `data/*.json` (other than `*.example.json`), SQLite databases, and local build artifacts (`*.exe`, `dist/`) are excluded from Git tracking via `.gitignore`.
- Destructive shell commands, external email sends, and writes outside the configured workspace require explicit approval.
