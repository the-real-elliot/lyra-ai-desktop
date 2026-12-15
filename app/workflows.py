"""Visual Automation Center workflows stored in SQLite with natural-language builder."""

from __future__ import annotations

import json
import re
import time
import uuid
from typing import Any

from app.db import get_conn


def list_workflows() -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM workflows ORDER BY created_at DESC LIMIT 100").fetchall()
    out = []
    for r in rows:
        item = dict(r)
        for src, dst in (("actions_json", "actions"), ("logs_json", "logs")):
            try:
                item[dst] = json.loads(item.get(src) or "[]")
            except Exception:
                item[dst] = []
        out.append(item)
    return out


def get_workflow(wf_id: str) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM workflows WHERE id = ?", (wf_id,)).fetchone()
    if not row:
        return None
    item = dict(row)
    item["actions"] = json.loads(item.get("actions_json") or "[]")
    item["logs"] = json.loads(item.get("logs_json") or "[]")
    return item


def create_workflow(
    name: str,
    description: str,
    trigger_type: str,
    schedule_spec: str,
    condition_expr: str,
    actions: list[dict[str, Any]],
    requires_approval: bool = True,
    enabled: bool = False,
) -> dict[str, Any]:
    wf_id = uuid.uuid4().hex[:12]
    now = time.time()
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO workflows (
                id, name, description, trigger_type, schedule_spec, condition_expr,
                actions_json, requires_approval, enabled, last_run_at, last_status, logs_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 'draft', '[]', ?)
            """,
            (
                wf_id,
                name.strip(),
                description.strip(),
                trigger_type,
                schedule_spec.strip(),
                condition_expr.strip(),
                json.dumps(actions),
                1 if requires_approval else 0,
                1 if enabled else 0,
                now,
            ),
        )
    return get_workflow(wf_id) or {}


def create_workflow_from_nl(instruction: str) -> dict[str, Any]:
    """Parse an ordinary-language automation request into structured Trigger->Condition->Actions nodes."""
    text = instruction.strip()
    low = text.lower()

    trigger_type = "manual"
    schedule_spec = "manual"
    if any(k in low for k in ("every morning", "daily", "each morning", "9am", "8am")):
        trigger_type = "schedule"
        schedule_spec = "09:00 daily"
    elif m := re.search(r"every\s+(\d+)\s*(minute|min|hour|hr|second|sec)", low):
        trigger_type = "schedule"
        schedule_spec = f"every {m.group(1)} {m.group(2)}"
    elif any(k in low for k in ("when ", "whenever ", "on new ")):
        trigger_type = "event"
        schedule_spec = "event-watched"

    actions: list[dict[str, Any]] = []
    requires_approval = False
    if "email" in low or "gmail" in low or "inbox" in low:
        actions.append({"node": "gmail_search", "label": "Check authorized Gmail inbox", "args": {"query": "is:unread OR label:important"}})
        if "summar" in low:
            actions.append({"node": "ai_summarize", "label": "Summarize important client requests", "args": {}})
        if "repl" in low or "draft" in low or "send" in low:
            actions.append({"node": "gmail_create_draft", "label": "Prepare draft replies (requires approval to send)", "args": {}})
            requires_approval = True
    if "download" in low or "desktop" in low or "organiz" in low or "clean" in low:
        folder = "Desktop" if "desktop" in low else "Downloads"
        actions.append({"node": "organize_folder", "label": f"Inspect & organize {folder} safely", "args": {"path": f"%USERPROFILE%\\{folder}", "dry_run": True}})
        requires_approval = True
    if "website" in low or "build" in low or "app" in low:
        actions.append({"node": "orchestrator_task", "label": "Plan, build, verify & preview project", "args": {"prompt": text}})
    if "error" in low or "test" in low or "check" in low:
        actions.append({"node": "verify_code", "label": "Run syntax/test verification", "args": {"path": "."}})

    if not actions:
        actions.append({"node": "agent_task", "label": "Execute autonomous Lyra directive", "args": {"prompt": text}})

    condition_expr = "requires_user_approval" if requires_approval else "auto_ready"
    name = text[:52] + ("..." if len(text) > 52 else "")
    return create_workflow(
        name=name,
        description=text,
        trigger_type=trigger_type,
        schedule_spec=schedule_spec,
        condition_expr=condition_expr,
        actions=actions,
        requires_approval=requires_approval,
        enabled=False,
    )


def set_workflow_enabled(wf_id: str, enabled: bool) -> dict[str, Any] | None:
    with get_conn() as conn:
        conn.execute(
            "UPDATE workflows SET enabled = ?, last_status = ? WHERE id = ?",
            (1 if enabled else 0, "active" if enabled else "paused", wf_id),
        )
    return get_workflow(wf_id)


def record_workflow_run(wf_id: str, status: str, log_entry: str) -> None:
    wf = get_workflow(wf_id)
    if not wf:
        return
    logs = list(wf.get("logs") or [])
    logs.insert(0, {"ts": time.time(), "status": status, "detail": log_entry[:500]})
    with get_conn() as conn:
        conn.execute(
            "UPDATE workflows SET last_run_at = ?, last_status = ?, logs_json = ? WHERE id = ?",
            (time.time(), status, json.dumps(logs[:30]), wf_id),
        )


def delete_workflow(wf_id: str) -> bool:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM workflows WHERE id = ?", (wf_id,))
    return cur.rowcount > 0
