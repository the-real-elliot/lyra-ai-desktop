"""Thread-safe SQLite database layer for JARVIS Desktop AI Platform."""

from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from typing import Iterator

from app.config import DATA_DIR

DB_PATH = DATA_DIR / "jarvis.db"
_INIT_LOCK = threading.Lock()
_INITIALIZED = False


def init_db() -> None:
    """Create all platform tables if they do not exist."""
    global _INITIALIZED
    with _INIT_LOCK:
        if _INITIALIZED:
            return
        conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
        try:
            conn.executescript(
                """
                PRAGMA journal_mode=WAL;

                CREATE TABLE IF NOT EXISTS memories (
                    id TEXT PRIMARY KEY,
                    scope TEXT NOT NULL,
                    title TEXT NOT NULL,
                    content TEXT NOT NULL,
                    tags TEXT DEFAULT '',
                    project TEXT DEFAULT '',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS tasks (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    prompt TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    agent_role TEXT DEFAULT 'orchestrator',
                    status TEXT NOT NULL,
                    progress INTEGER DEFAULT 0,
                    current_step TEXT DEFAULT '',
                    steps_json TEXT DEFAULT '[]',
                    files_modified_json TEXT DEFAULT '[]',
                    error TEXT DEFAULT '',
                    interval_sec INTEGER DEFAULT 0,
                    next_run_at REAL DEFAULT 0,
                    working_hours TEXT DEFAULT '24/7',
                    paused INTEGER DEFAULT 0,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS audit_logs (
                    id TEXT PRIMARY KEY,
                    timestamp REAL NOT NULL,
                    actor TEXT NOT NULL,
                    action TEXT NOT NULL,
                    target TEXT DEFAULT '',
                    status TEXT NOT NULL,
                    details_json TEXT DEFAULT '{}'
                );

                CREATE TABLE IF NOT EXISTS leads (
                    id TEXT PRIMARY KEY,
                    company TEXT NOT NULL,
                    contact_name TEXT DEFAULT '',
                    email TEXT DEFAULT '',
                    phone TEXT DEFAULT '',
                    website TEXT DEFAULT '',
                    industry TEXT DEFAULT '',
                    stage TEXT DEFAULT 'new',
                    score INTEGER DEFAULT 50,
                    notes TEXT DEFAULT '',
                    analysis_json TEXT DEFAULT '{}',
                    follow_up_at TEXT DEFAULT '',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS outreach_drafts (
                    id TEXT PRIMARY KEY,
                    lead_id TEXT DEFAULT '',
                    to_email TEXT NOT NULL,
                    subject TEXT NOT NULL,
                    body TEXT NOT NULL,
                    status TEXT DEFAULT 'draft',
                    gmail_draft_id TEXT DEFAULT '',
                    sent_at REAL DEFAULT 0,
                    created_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS workflows (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    description TEXT DEFAULT '',
                    trigger_type TEXT DEFAULT 'manual',
                    schedule_spec TEXT DEFAULT 'manual',
                    condition_expr TEXT DEFAULT '',
                    actions_json TEXT DEFAULT '[]',
                    requires_approval INTEGER DEFAULT 1,
                    enabled INTEGER DEFAULT 0,
                    last_run_at REAL DEFAULT 0,
                    last_status TEXT DEFAULT 'draft',
                    logs_json TEXT DEFAULT '[]',
                    created_at REAL NOT NULL
                );
                """
            )
            conn.commit()
            _INITIALIZED = True
        finally:
            conn.close()


@contextmanager
def get_conn() -> Iterator[sqlite3.Connection]:
    """Yield a SQLite connection with Row factory enabled."""
    init_db()
    conn = sqlite3.connect(str(DB_PATH), check_same_thread=False, timeout=15.0)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()
