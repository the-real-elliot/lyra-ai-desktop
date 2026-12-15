"""Modular LYRA 2.0 Skills & Training Registry — domain workflows, connections mastery & clean selection."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

from app.config import BASE_DIR


SKILLS_PATH = BASE_DIR / "data" / "skills.json"
_LOCK = threading.Lock()


DEFAULT_SKILLS: list[dict[str, Any]] = [
    {
        "id": "conversation",
        "name": "Natural Conversation",
        "category": "Companion",
        "enabled": True,
        "keywords": [],
        "description": "1-2 sentence snappy replies for everyday chat with zero echoing or robotic walls of text.",
        "instructions": (
            "- Casual greetings, check-ins, and quick questions MUST stay 1-2 short natural sentences.\n"
            "- Never repeat the user's request back verbatim.\n"
            "- Keep warm, witty personality balanced with high-competence execution."
        ),
    },
    {
        "id": "voice_interaction",
        "name": "Voice Interaction",
        "category": "Companion",
        "enabled": True,
        "keywords": ["voice", "speak", "talk", "listen", "microphone", "mood", "tone"],
        "description": "Clean spoken cadence optimized for natural TTS pacing and fast conversational turn-taking.",
        "instructions": (
            "- Prefer speakable plain sentences with natural pauses over markdown lists when replying verbally.\n"
            "- Keep spoken summaries concise so real-time interruption feels effortless."
        ),
    },
    {
        "id": "software_engineering",
        "name": "Software Engineering",
        "category": "Development",
        "enabled": True,
        "keywords": ["code", "python", "fastapi", "bug", "fix", "refactor", "test", "api", "backend", "script", "app"],
        "description": "Production architecture, root-cause debugging, test verification, and chunked unlimited file creation.",
        "instructions": (
            "- Inspect relevant files first with read_file/search_files before editing.\n"
            "- Write complete, idiomatic, modular code with zero arbitrary line caps or placeholders.\n"
            "- For very large files (>350 lines), write the opening block cleanly (append=false) and continue seamlessly via append=true.\n"
            "- Always verify changes with verify_code and run_command/tests, reporting exact pass/fail results."
        ),
    },
    {
        "id": "website_development",
        "name": "Website Development",
        "category": "Development",
        "enabled": True,
        "keywords": ["website", "landing page", "saas", "portfolio", "frontend", "react", "next.js", "tailwind", "html", "three.js"],
        "description": "Editorial art direction, responsive implementation, local preview server, and Chromium visual inspection.",
        "instructions": (
            "- Craft distinctive visual hierarchy, purposeful typography, refined palette contrast, and smooth GPU-light motion.\n"
            "- Build every page and interaction end-to-end (no stub sections), start a local preview server, and run browser_inspect "
            "(checking desktop + 390px mobile overflow, console errors, and broken images); fix every defect found."
        ),
    },
    {
        "id": "ui_ux_design",
        "name": "UI / UX Design",
        "category": "Design",
        "enabled": True,
        "keywords": ["ui", "ux", "design", "layout", "typography", "palette", "animation", "theme", "css", "window", "fullscreen"],
        "description": "Precision spatial hierarchy, restrained metallic accents, keyboard shortcuts, and accessible interactions.",
        "instructions": (
            "- Prioritize breathing room, crisp contrast, subtle micro-interactions, and responsive resizing across breakpoints.\n"
            "- Keep icons vector-consistent and avoid generic heavy neon gradients."
        ),
    },
    {
        "id": "debugging_and_qa",
        "name": "Debugging & Glitch Fixing",
        "category": "Development",
        "enabled": True,
        "keywords": ["error", "crash", "glitch", "broken", "fail", "exception", "traceback", "issue", "drag", "directory", "path"],
        "description": "Systematic bug reproduction, log/DOM forensics, surgical root-cause patching, and regression verification.",
        "instructions": (
            "- Trace root causes from real logs, endpoints, DOM selectors, or OS paths rather than guessing symptoms.\n"
            "- Fix cross-machine hardcoded user paths using dynamic home/AppData resolution and re-verify after final edits."
        ),
    },
    {
        "id": "connections_and_apis",
        "name": "Connections & Integrations",
        "category": "System",
        "enabled": True,
        "keywords": ["connect", "connection", "gmail", "oauth", "github", "freellmapi", "elevenlabs", "api", "browser", "integration"],
        "description": "Coordinate FreeLLMAPI routing, ElevenLabs TTS, approval-gated Gmail OAuth, Browser inspector, and Windows launchers.",
        "instructions": (
            "- Check actual runtime credentials/connection states before claiming any integration is active.\n"
            "- Keep API keys strictly on backend storage; never embed secrets into frontend files or public commits.\n"
            "- Gate external email sending or privileged system actions behind explicit user confirmation."
        ),
    },
    {
        "id": "pc_automation",
        "name": "PC Automation",
        "category": "System",
        "enabled": True,
        "keywords": ["open", "launch", "folder", "downloads", "file", "organize", "powershell", "window", "screenshot", "desktop", "install", "shortcut"],
        "description": "Windows desktop automation, PowerShell scripting, app management, and safe folder workflows.",
        "instructions": (
            "- Use user-agnostic Windows paths ($env:LOCALAPPDATA, [Environment]::GetFolderPath) so scripts work on any PC.\n"
            "- Inspect files or open windows before clicking or modifying; request approval for destructive changes."
        ),
    },
    {
        "id": "research",
        "name": "Research & Analysis",
        "category": "Intelligence",
        "enabled": True,
        "keywords": ["research", "find", "analyze", "compare", "audit", "inspect", "look up", "summarize"],
        "description": "Fact-grounded codebase and web research with clear citations and concise synthesis.",
        "instructions": (
            "- Report only verified facts observed directly from files, tool outputs, or live lookups. Flag gaps honestly."
        ),
    },
    {
        "id": "business_development",
        "name": "Business Development",
        "category": "Growth",
        "enabled": True,
        "keywords": ["client", "lead", "crm", "email", "gmail", "outreach", "proposal", "prospect", "sales", "follow-up"],
        "description": "Lead discovery, opportunity scoring, CRM tracking, tailored proposals, and approval-gated Gmail drafts.",
        "instructions": (
            "- Analyze prospect websites with analyze_website/browser_inspect, track qualified leads in CRM, and prepare drafts; "
            "always ask approval before calling gmail_send_email."
        ),
    },
]


def load_skills() -> list[dict[str, Any]]:
    with _LOCK:
        SKILLS_PATH.parent.mkdir(parents=True, exist_ok=True)
        if not SKILLS_PATH.exists():
            SKILLS_PATH.write_text(json.dumps(DEFAULT_SKILLS, indent=2), encoding="utf-8")
            return [dict(s) for s in DEFAULT_SKILLS]
        try:
            raw = json.loads(SKILLS_PATH.read_text(encoding="utf-8"))
            by_id = {s["id"]: s for s in raw if isinstance(s, dict) and s.get("id")}
            merged = []
            for base in DEFAULT_SKILLS:
                item = dict(base)
                if base["id"] in by_id:
                    item.update(by_id[base["id"]])
                merged.append(item)
            return merged
        except Exception:
            return [dict(s) for s in DEFAULT_SKILLS]


def save_skills(skills: list[dict[str, Any]]) -> list[dict[str, Any]]:
    with _LOCK:
        SKILLS_PATH.parent.mkdir(parents=True, exist_ok=True)
        SKILLS_PATH.write_text(json.dumps(skills, indent=2), encoding="utf-8")
        return skills


def update_skill(skill_id: str, patch: dict[str, Any]) -> dict[str, Any] | None:
    skills = load_skills()
    updated = None
    for item in skills:
        if item["id"] == skill_id:
            if "enabled" in patch:
                item["enabled"] = bool(patch["enabled"])
            if "instructions" in patch and isinstance(patch["instructions"], str):
                item["instructions"] = patch["instructions"].strip()
            updated = item
            break
    if updated is not None:
        save_skills(skills)
    return updated


def select_skills_for_prompt(prompt: str, mode: str = "companion") -> list[dict[str, Any]]:
    """Select highest-relevance enabled skills without inflating small talk."""
    p = (prompt or "").lower()
    skills = [s for s in load_skills() if s.get("enabled", True)]
    selected: list[dict[str, Any]] = []
    scored: list[tuple[int, dict[str, Any]]] = []
    for s in skills:
        if s["id"] == "conversation":
            selected.append(s)
            continue
        hits = sum(1 for kw in s.get("keywords", []) if kw in p)
        if hits > 0:
            scored.append((hits, s))
    scored.sort(key=lambda pair: pair[0], reverse=True)
    for _, s in scored:
        selected.append(s)
    if mode == "developer" and not any(s["id"] == "software_engineering" for s in selected):
        for s in skills:
            if s["id"] == "software_engineering":
                selected.append(s)
    if mode == "business" and not any(s["id"] == "business_development" for s in selected):
        for s in skills:
            if s["id"] == "business_development":
                selected.append(s)
    return selected[:4]


def build_skills_block(prompt: str, mode: str = "companion") -> str:
    chosen = select_skills_for_prompt(prompt, mode=mode)
    if not chosen:
        return ""
    lines = ["Active Task Skills:"]
    for s in chosen:
        lines.append(f"[{s['name']}]\n{s['instructions']}")
    return "\n\n".join(lines)
