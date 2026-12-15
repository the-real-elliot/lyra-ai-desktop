"""Dedicated permission system, safety policies, and auditable activity log."""

from __future__ import annotations

import json
import re
import time
import uuid
from pathlib import Path
from typing import Any

from app.db import get_conn

DESTRUCTIVE_CMD_PATTERNS = [
    re.compile(r"(?i)\brm\s+-rf\b"),
    re.compile(r"(?i)\bremove-item\b.*-recurse"),
    re.compile(r"(?i)\bdel\s+/[sqf]"),
    re.compile(r"(?i)\brd\s+/s"),
    re.compile(r"(?i)\bformat(\.com)?\s+[a-z]:"),
    re.compile(r"(?i)\breg\s+delete\b"),
    re.compile(r"(?i)\bshutdown\b"),
    re.compile(r"(?i)\bstop-computer\b"),
]

INSTALL_CMD_PATTERNS = [
    re.compile(r"(?i)\bwinget\s+install\b"),
    re.compile(r"(?i)\bchoco\s+install\b"),
    re.compile(r"(?i)\bpip\s+install\b"),
    re.compile(r"(?i)\bnpm\s+install\b"),
    re.compile(r"(?i)\bmsiexec\b"),
]


def log_audit(
    actor: str,
    action: str,
    target: str,
    status: str,
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Append an auditable event to SQLite audit_logs."""
    entry = {
        "id": uuid.uuid4().hex[:12],
        "timestamp": time.time(),
        "actor": actor,
        "action": action,
        "target": target[:500],
        "status": status,
        "details_json": json.dumps(details or {}),
    }
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO audit_logs (id, timestamp, actor, action, target, status, details_json)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                entry["id"],
                entry["timestamp"],
                entry["actor"],
                entry["action"],
                entry["target"],
                entry["status"],
                entry["details_json"],
            ),
        )
    return entry


def list_audit_logs(limit: int = 120) -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM audit_logs ORDER BY timestamp DESC LIMIT ?",
            (min(500, max(1, limit)),),
        ).fetchall()
    result = []
    for r in rows:
        item = dict(r)
        try:
            item["details"] = json.loads(item.get("details_json") or "{}")
        except Exception:
            item["details"] = {}
        result.append(item)
    return result


def is_path_authorized(raw_path: str, workspace: str, authorized_dirs: list[str]) -> bool:
    """Check if raw_path falls inside the active workspace or an explicitly authorized directory."""
    try:
        p = Path(raw_path)
        resolved = p.resolve() if p.is_absolute() else (Path(workspace) / p).resolve()
    except Exception:
        return False

    roots = [Path(workspace).resolve()]
    for d in authorized_dirs:
        try:
            roots.append(Path(d).resolve())
        except Exception:
            continue

    for root in roots:
        if resolved == root or root in resolved.parents:
            return True
    return False


def classify_action_policy(
    tool_name: str,
    args: dict[str, Any],
    workspace: str,
    authorized_dirs: list[str],
    auto_approve: bool,
) -> tuple[bool, str]:
    """
    Determine whether an action requires explicit user approval.
    Returns (requires_approval, reason).
    """
    # Always require approval before sending external emails or installing/destroying outside auto rules
    if tool_name == "gmail_send_email":
        return True, "Sending external email via Gmail requires explicit user approval."

    if tool_name == "organize_folder" and not bool(args.get("dry_run", True)):
        return True, f"Moving/organizing files inside `{args.get('path', '')}` requires explicit approval."

    if tool_name == "run_command":
        cmd = str(args.get("command", ""))
        if any(p.search(cmd) for p in DESTRUCTIVE_CMD_PATTERNS):
            return True, "Potentially destructive system/file command detected."
        if any(p.search(cmd) for p in INSTALL_CMD_PATTERNS) and not auto_approve:
            return True, "Software or package installation requires approval."
        if not auto_approve:
            return True, "Terminal command execution in confirmation mode."
        return False, ""

    if tool_name in {"write_file", "edit_file", "write_file_chunk"}:
        path = str(args.get("path", ""))
        if path and not is_path_authorized(path, workspace, authorized_dirs):
            if not auto_approve:
                return True, f"Writing outside authorized workspace/directories: {path}"
        return False, ""

    if tool_name in {"mouse_click", "type_text", "press_key", "scroll_screen", "start_background_app", "stop_background_app", "browser_click", "browser_type"}:
        if not auto_approve:
            return True, f"Desktop/Browser interaction `{tool_name}` requires approval in confirmation mode."
        return False, ""

    return False, ""
