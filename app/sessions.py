"""Chat session persistence for PC AI Agent."""

from __future__ import annotations

import json
import time
import uuid
from pathlib import Path
from typing import Any

from app.config import SESSIONS_DIR


def _session_path(session_id: str) -> Path:
    safe = "".join(c for c in session_id if c.isalnum() or c in "-_")
    return SESSIONS_DIR / f"{safe}.json"


def list_sessions() -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for path in SESSIONS_DIR.glob("*.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            items.append({
                "id": data["id"],
                "title": data.get("title", "New Session"),
                "updated_at": data.get("updated_at", 0),
                "message_count": len(data.get("ui_messages", [])),
            })
        except Exception:
            continue
    items.sort(key=lambda x: x["updated_at"], reverse=True)
    return items


def load_session(session_id: str) -> dict[str, Any]:
    path = _session_path(session_id)
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    now = time.time()
    return {
        "id": session_id,
        "title": "New Session",
        "created_at": now,
        "updated_at": now,
        "llm_messages": [],
        "ui_messages": [],
    }


def create_session(title: str = "New Session") -> dict[str, Any]:
    sid = uuid.uuid4().hex[:12]
    data = load_session(sid)
    data["title"] = title
    save_session(data)
    return data


def save_session(data: dict[str, Any]) -> None:
    data["updated_at"] = time.time()
    path = _session_path(data["id"])
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def delete_session(session_id: str) -> bool:
    path = _session_path(session_id)
    if path.exists():
        path.unlink()
        return True
    return False
