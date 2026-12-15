"""Persistent, searchable, secret-safe memory system."""

from __future__ import annotations

import re
import time
import uuid
from typing import Any

from app.db import get_conn

VALID_SCOPES = {
    "user_preference",
    "project_context",
    "coding_convention",
    "workflow",
    "business_info",
}

SECRET_PATTERNS = [
    re.compile(r"freellmapi-[a-zA-Z0-9]{16,}"),
    re.compile(r"sk-[a-zA-Z0-9_-]{20,}"),
    re.compile(r"AIza[0-9A-Za-z_-]{25,}"),
    re.compile(r"(?i)(api[_-]?key|password|secret|oauth[_-]?token|bearer)\s*[:=]\s*\S{8,}"),
]


def contains_secret(text: str) -> bool:
    """Return True if text appears to contain an API key, password, or token."""
    return any(p.search(text or "") for p in SECRET_PATTERNS)


def redact_secrets(text: str) -> str:
    """Scrub secret-looking strings before storing conversational memory."""
    cleaned = text
    for p in SECRET_PATTERNS:
        cleaned = p.sub("[REDACTED_SECRET]", cleaned)
    return cleaned


def add_memory(
    scope: str,
    title: str,
    content: str,
    tags: str = "",
    project: str = "",
) -> dict[str, Any]:
    """Store a memory entry after checking for accidental secrets."""
    safe_scope = scope if scope in VALID_SCOPES else "user_preference"
    if contains_secret(content) or contains_secret(title):
        content = redact_secrets(content)
        title = redact_secrets(title)
    now = time.time()
    mem_id = uuid.uuid4().hex[:12]
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO memories (id, scope, title, content, tags, project, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (mem_id, safe_scope, title.strip(), content.strip(), tags.strip(), project.strip(), now, now),
        )
    return get_memory(mem_id) or {}


def get_memory(mem_id: str) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM memories WHERE id = ?", (mem_id,)).fetchone()
    return dict(row) if row else None


def list_memories(scope: str = "", query: str = "", project: str = "") -> list[dict[str, Any]]:
    sql = "SELECT * FROM memories WHERE 1=1"
    params: list[Any] = []
    if scope:
        sql += " AND scope = ?"
        params.append(scope)
    if project:
        sql += " AND (project = ? OR project = '')"
        params.append(project)
    if query:
        q = f"%{query.strip()}%"
        sql += " AND (title LIKE ? OR content LIKE ? OR tags LIKE ?)"
        params.extend([q, q, q])
    sql += " ORDER BY updated_at DESC LIMIT 200"
    with get_conn() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [dict(r) for r in rows]


def update_memory(mem_id: str, **fields: Any) -> dict[str, Any] | None:
    existing = get_memory(mem_id)
    if not existing:
        return None
    title = redact_secrets(str(fields.get("title", existing["title"])))
    content = redact_secrets(str(fields.get("content", existing["content"])))
    scope = str(fields.get("scope", existing["scope"]))
    if scope not in VALID_SCOPES:
        scope = existing["scope"]
    tags = str(fields.get("tags", existing["tags"]))
    project = str(fields.get("project", existing["project"]))
    now = time.time()
    with get_conn() as conn:
        conn.execute(
            """
            UPDATE memories
            SET scope = ?, title = ?, content = ?, tags = ?, project = ?, updated_at = ?
            WHERE id = ?
            """,
            (scope, title, content, tags, project, now, mem_id),
        )
    return get_memory(mem_id)


def delete_memory(mem_id: str) -> bool:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM memories WHERE id = ?", (mem_id,))
    return cur.rowcount > 0


def build_memory_context(prompt: str, project: str = "") -> str:
    """Select top relevant memories without leaking credentials."""
    all_items = list_memories(project=project)
    if not all_items:
        return ""
    words = {w.lower() for w in re.findall(r"[a-zA-Z0-9_]{3,}", prompt)}
    scored: list[tuple[int, dict[str, Any]]] = []
    for item in all_items:
        hay = f"{item['title']} {item['content']} {item['tags']} {item['scope']}".lower()
        hits = sum(1 for w in words if w in hay)
        if item["scope"] in {"user_preference", "coding_convention", "business_info"}:
            hits += 1
        if project and item["project"] == project:
            hits += 2
        if hits > 0:
            scored.append((hits, item))
    scored.sort(key=lambda x: (x[0], x[1]["updated_at"]), reverse=True)
    top = [item for _, item in scored[:10]]
    if not top:
        top = all_items[:5]
    lines = ["Persistent Memory Context:"]
    for m in top:
        lines.append(f"- [{m['scope']}] {m['title']}: {m['content'][:400]}")
    return "\n".join(lines)
