# LYRA Desktop AI OS

> Autonomous Windows Desktop AI Companion & Engineering Platform — Obsidian & Brushed-Champagne Pre-Rendered 3D Core, Natural Feminine Voice (ElevenLabs + Offline Neural Fallbacks), Unlimited Multi-Step Execution, Unified Connections Hub, and In-Built Chromium Visual Inspector.

---

## Install or Update LYRA on Windows (Choose One)

> Every installer works for **both fresh installs and in-place upgrades** (automatically migrating legacy paths/settings inside **your own** `%LOCALAPPDATA%\Programs\LYRA` folder without deleting saved API keys or workspaces).

### Method 1 — 1-Click `LYRA_Setup.exe` (Fastest · Fresh Install or Update)

1. **Download [`LYRA_Setup.exe` (v2.1.0)](https://github.com/the-real-elliot/lyra-ai-desktop/releases/latest/download/LYRA_Setup.exe)** from [GitHub Releases](https://github.com/the-real-elliot/lyra-ai-desktop/releases).
2. **Double-click `LYRA_Setup.exe`** — automatically updates any running `Lyra.exe` or installs fresh into `%LOCALAPPDATA%\Programs\LYRA`, sets up FreeLLMAPI automatically, preserves your existing API keys while migrating old paths, creates **`LYRA.lnk`** on your Desktop & Start Menu, and opens LYRA.
3. On a fresh install, open **Settings** inside LYRA and enter your **FreeLLMAPI key** (plus optional **ElevenLabs API key** — free offline feminine neural voices work out of the box).

---

### Method 2 — One-Line PowerShell Install or Update Old Cloned Folder

Open PowerShell on any Windows 10/11 PC (or inside an existing older `lyra-ai-desktop` folder) and paste:

```powershell
irm https://raw.githubusercontent.com/the-real-elliot/lyra-ai-desktop/main/install.ps1 | iex
```

*(When run inside an existing `lyra-ai-desktop` folder, it automatically updates all source files and `.bat` launchers from `main` while preserving your `data/`, `.env`, `.venv/`, and `workspace/`.)*

---

### Method 3 — Single-File Antigravity Installer (`Install_LYRA_AI.bat`)

1. Download [`Install_LYRA_AI.bat`](https://raw.githubusercontent.com/the-real-elliot/lyra-ai-desktop/main/Install_LYRA_AI.bat).
2. Double-click it *(or drop that single file directly into Antigravity)* — handles download, dependencies, FreeLLMAPI gateway check, Desktop shortcut creation, and launch automatically.

---

### Method 4 — Developer Setup from Source

```powershell
git clone https://github.com/the-real-elliot/lyra-ai-desktop.git
cd lyra-ai-desktop

py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\playwright.exe install chromium

Copy-Item data\settings.example.json data\settings.json
Copy-Item data\voice_config.example.json data\voice_config.json
powershell -ExecutionPolicy Bypass -File .\setup_freellmapi.ps1

.\.venv\Scripts\python.exe tests\test_agent_app.py
.\.venv\Scripts\python.exe launch_desktop.py
```

---

## Desktop Controls & Connections

- **Window Drag, Maximize & Fullscreen**: Drag anywhere along the top bar in `Lyra.exe`, double-click the top bar to maximize/restore, or press `F11` / click the top-right Fullscreen, Minimize, Maximize, and Close buttons.
- **Connected Services Hub (`Settings -> Connected Services`)**: Monitor live health of FreeLLMAPI Gateway, ElevenLabs Voice, Gmail OAuth (`Upload OAuth JSON` right inside **Notes -> CRM & Gmail**), Chromium Visual Inspector, and Windows Desktop installation, plus customize **AI Training Rules & Active Skills**.
- **Voice Mode**: Press `Alt + Space` for voice input, toggle **Hands-Free**, or press `Esc` / **STOP** (plus instant voice barge-in) to interrupt immediately.

---

## Packaging & Security

- Build desktop executable: `build_desktop_exe.bat` -> `dist/Lyra.exe`
- Pack secret-free public release installer: `powershell -ExecutionPolicy Bypass -File .\build_setup_exe.ps1 -Public`
- `.gitignore` excludes all `.env`, `data/*.json` (except `.example.json`), SQLite databases, and `.exe` builds so personal API keys are never pushed to GitHub.
