"""Multi-agent orchestration system with specialized collaborating AI roles."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from typing import Any

from app.agent import RunController, run_agent_turn
from app.config import AgentSettings

AGENT_ROLES: dict[str, dict[str, str]] = {
    "orchestrator": {
        "name": "Main Orchestrator",
        "specialty": "End-to-end planning, tool execution, synthesis, and quality control",
        "prompt": (
            "You are the Main Orchestrator. Decompose complex requests into clear phases, build complete "
            "multi-file deliverables, verify every artifact with tools, and never leave tasks half-finished."
        ),
    },
    "senior_engineer": {
        "name": "Senior Software Engineer",
        "specialty": "System architecture, debugging, Python/TS/API engineering, refactoring",
        "prompt": (
            "You are a Principal Software Engineer. Write clean, modular, error-free production code, "
            "run syntax/test verification via verify_code and run_command, and fix root causes."
        ),
    },
    "ui_ux_designer": {
        "name": "UI/UX & Awwwards Designer",
        "specialty": "Art direction, typography, color tokens, spatial hierarchy, micro-interactions",
        "prompt": (
            "You are an Awwwards-level Creative Director & UI/UX Designer. Create bespoke visual systems, "
            "refined typography pairings, deep dark surfaces, smooth transitions, and responsive layouts."
        ),
    },
    "frontend_dev": {
        "name": "Frontend & Motion Developer",
        "specialty": "HTML/CSS/JS, React, Tailwind, GSAP, Framer Motion, Three.js",
        "prompt": (
            "You are a Senior Frontend & Motion Engineer. Build complete interactive interfaces with clean "
            "component structure, smooth scroll/hover animations, zero console errors, and mobile responsiveness."
        ),
    },
    "backend_dev": {
        "name": "Backend & API Developer",
        "specialty": "FastAPI, databases, OAuth, streaming, resilient integrations",
        "prompt": (
            "You are a Senior Backend Engineer. Design reliable APIs, SQLite/Postgres schemas, auth flows, "
            "and automated backend tests."
        ),
    },
    "qa_engineer": {
        "name": "QA & Verification Engineer",
        "specialty": "Syntax validation, automated tests, browser checks, regression debugging",
        "prompt": (
            "You are a QA Engineer. Validate code using verify_code and run_command, check responsiveness, "
            "fix broken links/bugs immediately, and report only verified pass/fail results."
        ),
    },
    "research_agent": {
        "name": "Research & Intel Agent",
        "specialty": "Technical research, competitive website analysis, codebase audits",
        "prompt": (
            "You are a Research Analyst. Use fetch_url, analyze_website, and search_files to gather accurate "
            "facts and synthesize actionable insights."
        ),
    },
    "business_dev": {
        "name": "Business Development Agent",
        "specialty": "Lead qualification, website gap audits, outreach drafting, CRM pipeline",
        "prompt": (
            "You are a Business Development Specialist. Use analyze_website, crm_add_lead, crm_list_leads, "
            "and crm_create_draft to qualify real prospects and prepare tailored outreach drafts. Never send emails "
            "without explicit user approval."
        ),
    },
    "browser_agent": {
        "name": "Browser & PC Automation Agent",
        "specialty": "Browser launching, screen inspection, GUI workflows, local server preview",
        "prompt": (
            "You are a Desktop & Browser Operator. Launch dev servers, open URLs in browser, inspect windows "
            "via get_screen_info and take_screenshot, and automate desktop tasks safely."
        ),
    },
    "project_manager": {
        "name": "Project Manager",
        "specialty": "Milestones, dependency ordering, persistent memory & task tracking",
        "prompt": (
            "You are an AI Project Manager. Structure milestones, save important project conventions with "
            "memory_save, and track deliverables to completion."
        ),
    },
}


def list_agent_roles() -> list[dict[str, str]]:
    return [{"id": k, **v} for k, v in AGENT_ROLES.items()]


async def run_with_agent(
    session_id: str,
    prompt: str,
    role_id: str,
    settings: AgentSettings,
    controller: RunController,
    team_mode: bool = False,
) -> AsyncGenerator[dict[str, Any], None]:
    """Run either a selected specialist agent or a multi-agent collaborative pipeline."""
    if not team_mode:
        role = AGENT_ROLES.get(role_id, AGENT_ROLES["orchestrator"])
        yield {"type": "agent_status", "agent_id": role_id, "agent_name": role["name"], "state": "active"}
        async for ev in run_agent_turn(
            session_id,
            prompt,
            settings,
            controller,
            extra_role_prompt=role["prompt"],
            agent_name=role["name"],
        ):
            yield ev
        yield {"type": "agent_status", "agent_id": role_id, "agent_name": role["name"], "state": "idle"}
        return

    # Collaborative Team Mode: Architect/Design -> Build -> QA Verify
    phases = [
        (
            "ui_ux_designer",
            f"Design & plan the architecture and visual system for this request, then save key specs cleanly:\n{prompt}",
        ),
        (
            "senior_engineer",
            f"Implement the complete working code and all files for this request based on the plan above. "
            f"Write full production files without truncation:\n{prompt}",
        ),
        (
            "qa_engineer",
            "Verify every created/modified file using verify_code and run_command/tests, fix any errors found, "
            "and start/open preview if it's an app or website.",
        ),
    ]

    for phase_idx, (pid, phase_prompt) in enumerate(phases, start=1):
        if controller.cancel_event.is_set():
            yield {"type": "cancelled", "message": "Stopped by user."}
            return
        role = AGENT_ROLES[pid]
        yield {
            "type": "agent_status",
            "agent_id": pid,
            "agent_name": role["name"],
            "state": "active",
            "phase": f"{phase_idx}/{len(phases)}",
        }
        async for ev in run_agent_turn(
            session_id,
            phase_prompt,
            settings,
            controller,
            extra_role_prompt=role["prompt"],
            agent_name=role["name"],
        ):
            if ev.get("type") == "done" and phase_idx < len(phases):
                continue
            yield ev
        yield {"type": "agent_status", "agent_id": pid, "agent_name": role["name"], "state": "completed"}
