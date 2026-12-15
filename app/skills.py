"""Modular LYRA 2.0 Skills Registry — separates domain workflows from core persona."""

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
            "- Use witty, playful warmth without repeating canned catchphrases."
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
            "- Prefer speakable plain sentences with natural pauses over bullet lists when answering casually.\n"
            "- Keep spoken answers concise so conversation stays responsive and easy to interrupt."
        ),
    },
    {
        "id": "software_engineering",
        "name": "Software Engineering",
        "category": "Development",
        "enabled": True,
        "keywords": ["code", "python", "fastapi", "bug", "fix", "refactor", "test", "api", "backend", "script", "app"],
        "description": "Production code authoring, debugging, automated verification, and complete unlimited file creation.",
        "instructions": (
            "- Write complete, idiomatic files with zero artificial line limits or truncation.\n"
            "- Inspect relevant files before editing and verify behavior with actual tests or commands."
        ),
    },
    {
        "id": "website_development",
        "name": "Website Development",
        "category": "Development",
        "enabled": True,
        "keywords": ["website", "landing page", "saas", "portfolio", "frontend", "react", "next.js", "tailwind", "html", "three.js"],
        "description": "Awwwards-caliber art direction, responsive implementation, in-built browser preview, screenshot inspection, and refinement.",
        "instructions": (
            "- Establish original visual hierarchy, refined typography, and purposeful motion (not generic AI gradients).\n"
            "- Build complete interactive pages, serve locally, and ALWAYS run `browser_inspect` (desktop + mobile screenshots, console errors, broken images, overflow) via your in-built Chromium inspector before finishing; fix every reported bug or visual flaw iteratively."
        ),
    },
    {
        "id": "ui_ux_design",
        "name": "UI / UX Design",
        "category": "Design",
        "enabled": True,
        "keywords": ["ui", "ux", "design", "layout", "typography", "palette", "animation", "theme", "css"],
        "description": "Editorial typography, restrained palette discipline, spatial rhythm, and accessible micro-interactions.",
        "instructions": (
            "- Prioritize clear hierarchy, breathing room, accessible contrast, and smooth hardware-light transitions."
        ),
    },
    {
        "id": "pc_automation",
        "name": "PC Automation",
        "category": "System",
        "enabled": True,
        "keywords": ["open", "launch", "folder", "downloads", "file", "organize", "powershell", "window", "screenshot", "desktop"],
        "description": "Safe Windows desktop operations, terminal automation, file management, and permission-checked actions.",
        "instructions": (
            "- Inspect existing files/windows before acting. Request approval before destructive deletions or external sends."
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
            "- Report only verified facts observed from files, tools, or live lookups. Flag gaps honestly."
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
            "- Draft personalized outreach and track pipeline state cleanly; always obtain approval before sending emails."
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
    """Select active relevant skills cleanly without inflating every prompt."""
    p = (prompt or "").lower()
    skills = [s for s in load_skills() if s.get("enabled", True)]
    selected: list[dict[str, Any]] = []
    for s in skills:
        if s["id"] == "conversation":
            selected.append(s)
            continue
        if any(kw in p for kw in s.get("keywords", [])):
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
