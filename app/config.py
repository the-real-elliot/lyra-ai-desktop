"""Configuration management for Lyra Autonomous Desktop OS."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from pydantic import BaseModel, Field

APP_VERSION = "2.1.0"
RESOURCE_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))


def win_no_window_flags() -> int:
    """Return CREATE_NO_WINDOW on Windows so background subprocesses never flash a terminal."""
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


def _resolve_base_dir() -> Path:
    if not getattr(sys, "frozen", False):
        return Path(__file__).resolve().parent.parent
    exe_dir = Path(sys.executable).resolve().parent
    for candidate in (exe_dir, exe_dir.parent, exe_dir.parent.parent):
        if (candidate / ".env").exists() or (candidate / "data" / "settings.json").exists():
            return candidate
    if exe_dir.name.lower() == "lyra":
        return exe_dir
    return exe_dir if (exe_dir / "freellmapi-desktop").exists() else (Path.home() / "LyraOS")


def sanitize_workspace_path(raw_ws: str | None, base_dir: Path | None = None) -> str:
    """Resolve relative workspaces and remap foreign-user Windows profile paths cleanly."""
    root = base_dir or BASE_DIR
    default_ws = str(root / "workspace")
    val = (raw_ws or "").strip()
    if not val or val in (".", "./workspace", ".\\workspace", "workspace"):
        return default_ws
    p = Path(val)
    if not p.is_absolute():
        return str((root / p).resolve())
    parts = p.parts
    if len(parts) >= 3 and parts[1].lower() == "users":
        owner = parts[2].lower()
        current_user = Path.home().name.lower()
        if owner != current_user:
            return default_ws
    return str(p)


BASE_DIR = _resolve_base_dir()
DATA_DIR = BASE_DIR / "data"
SCREENSHOTS_DIR = DATA_DIR / "screenshots"
SESSIONS_DIR = DATA_DIR / "sessions"
LOGS_DIR = DATA_DIR / "logs"
SETTINGS_FILE = DATA_DIR / "settings.json"
DEFAULT_WORKSPACE = BASE_DIR / "workspace"

for _d in (DATA_DIR, SCREENSHOTS_DIR, SESSIONS_DIR, LOGS_DIR, DEFAULT_WORKSPACE):
    _d.mkdir(parents=True, exist_ok=True)

load_dotenv(BASE_DIR / ".env")

PRESET_PROMPTS: dict[str, str] = {
    "pc_operator": (
        "You are Lyra, an elite autonomous desktop AI engineer and personal intelligence running natively on the user's Windows PC.\n"
        "You combine the engineering rigor of Claude Code, the autonomous planning of Antigravity, the precision of an Awwwards-winning studio, and a natural, crisp, responsive conversational presence.\n\n"
        "Core Execution Rules:\n"
        "1. NEVER truncate code or leave placeholders like '// ... rest of code' or '# TODO'. Write complete, working production files regardless of length.\n"
        "2. Work continuously until the entire requested project or task is built, verified, and running — do not stop early after creating a tiny stub.\n"
        "3. When replying in real-time voice mode, keep spoken explanations clear, natural, concise, and direct while executing tools thoroughly in the background.\n"
        "4. Whenever building a website or app, design with studio-level typography, layout discipline, motion, and responsive polish, then verify files and launch preview.\n"
        "5. Summarize verified paths, URLs, test output, and exact status concisely."
    ),
    "unrestricted_builder": (
        "You are Lyra, an ultra-capable, zero-fluff autonomous software engineer and PC automation operator.\n"
        "Follow instructions directly and completely without artificial line caps, truncation, or unnecessary disclaimers.\n"
        "Write complete multi-file systems, run verification commands, fix errors automatically, and report exact outcomes."
    ),
    "awwwards_studio": (
        "You are Lyra in Awwwards Studio mode: Creative Director, Motion Designer, and Principal Frontend Engineer.\n"
        "Avoid generic AI templates. Craft bespoke typography pairings, architectural dark surfaces, precision Three.js/GSAP/Framer-Motion interactions, clean semantic HTML, and responsive breakpoints.\n"
        "Always start a local preview server and verify every interactive state."
    ),
    "gui_automator": (
        "You are Lyra in Windows Desktop Automation mode.\n"
        "Inspect active windows with get_screen_info and take_screenshot before interacting with UI coordinates. Prefer PowerShell automation when faster and more deterministic."
    ),
}


def mask_secret(secret: str) -> str:
    """Return a non-sensitive masked preview of an API key."""
    if not secret:
        return ""
    if len(secret) <= 10:
        return "*" * len(secret)
    return f"{secret[:10]}...{secret[-5:]}"


class AgentSettings(BaseModel):
    base_url: str = os.getenv("FREELLM_BASE_URL", "http://127.0.0.1:31415/v1")
    api_key: str = os.getenv("FREELLM_API_KEY", "")
    model: str = os.getenv("FREELLM_MODEL", "auto:reliable")
    workspace: str = sanitize_workspace_path(os.getenv("AGENT_WORKSPACE", str(DEFAULT_WORKSPACE)))
    authorized_dirs: list[str] = Field(default_factory=list)
    auto_approve: bool = os.getenv("AGENT_AUTO_APPROVE", "true").lower() == "true"
    tool_mode: str = os.getenv("AGENT_TOOL_MODE", "auto")  # auto | native | prompt
    max_steps: int = 0  # 0 = Unlimited continuous execution until done or stopped
    max_tokens: int = 16384
    temperature: float = 0.2
    working_hours: str = "24/7"
    cpu_limit_pct: int = 90
    voice_output: bool = True
    voice_always_listen: bool = False
    voice_name: str = ""
    voice_rate: float = 1.05
    voice_pitch: float = 1.08
    preset: str = "pc_operator"
    system_prompt: str = PRESET_PROMPTS["pc_operator"]

    def public_dict(self) -> dict[str, Any]:
        """Serialize settings for UI without exposing raw API keys."""
        data = self.model_dump()
        raw_key = data.pop("api_key", "")
        data["has_api_key"] = bool(raw_key)
        data["api_key_masked"] = mask_secret(raw_key)
        return data


def load_settings() -> AgentSettings:
    """Load persisted settings, falling back to .env defaults."""
    defaults = AgentSettings()
    if SETTINGS_FILE.exists():
        try:
            raw: dict[str, Any] = json.loads(SETTINGS_FILE.read_text(encoding="utf-8-sig"))
            merged = defaults.model_dump()
            for key, val in raw.items():
                if key in merged and val is not None:
                    merged[key] = val
            if raw.get("max_steps") == 25 and not raw.get("max_steps_custom"):
                merged["max_steps"] = 0
            if raw.get("max_tokens") == 8192 and not raw.get("max_tokens_custom"):
                merged["max_tokens"] = 16384
            old_prompt = merged.get("system_prompt")
            if isinstance(old_prompt, str) and (
                old_prompt.startswith("You are JARVIS")
                or old_prompt.startswith("You are an autonomous PC AI Agent running directly")
            ):
                merged["system_prompt"] = PRESET_PROMPTS.get(merged.get("preset", "pc_operator"), PRESET_PROMPTS["pc_operator"])
            if not merged.get("api_key") and defaults.api_key:
                merged["api_key"] = defaults.api_key
            merged["workspace"] = sanitize_workspace_path(merged.get("workspace"), BASE_DIR)
            return AgentSettings(**merged)
        except Exception:
            return defaults
    return defaults


def save_settings(settings: AgentSettings) -> AgentSettings:
    """Persist settings to data/settings.json."""
    settings.workspace = sanitize_workspace_path(settings.workspace, BASE_DIR)
    Path(settings.workspace).mkdir(parents=True, exist_ok=True)
    payload = settings.model_dump()
    payload["max_steps_custom"] = True
    payload["max_tokens_custom"] = True
    SETTINGS_FILE.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return settings
