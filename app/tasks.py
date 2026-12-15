"""24/7 Persistent Background Task Queue, Scheduler, Crash Recovery, and System Telemetry."""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import subprocess
import time
import uuid
from typing import Any

import psutil

from app.agent import RunController
from app.config import load_settings, win_no_window_flags
from app.db import get_conn
from app.orchestrator import run_with_agent
from app.sessions import create_session
from app.tools import tool_list_background_apps

TASK_CONTROLLERS: dict[str, RunController] = {}
_WORKER_TASK: asyncio.Task[None] | None = None
psutil.cpu_percent(interval=None)  # Prime non-blocking CPU delta counter


def recover_interrupted_tasks() -> int:
    """Mark any tasks left in 'running' state after a crash/restart as 'interrupted'."""
    with get_conn() as conn:
        cur = conn.execute(
            "UPDATE tasks SET status = 'interrupted', updated_at = ? WHERE status = 'running'",
            (time.time(),),
        )
    return cur.rowcount


def list_tasks(limit: int = 100) -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM tasks ORDER BY created_at DESC LIMIT ?",
            (min(200, max(1, limit)),),
        ).fetchall()
    out = []
    for r in rows:
        item = dict(r)
        for col, dst in (("steps_json", "steps"), ("files_modified_json", "files_modified")):
            try:
                item[dst] = json.loads(item.get(col) or "[]")
            except Exception:
                item[dst] = []
        out.append(item)
    return out


def get_task(task_id: str) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
    if not row:
        return None
    item = dict(row)
    item["steps"] = json.loads(item.get("steps_json") or "[]")
    item["files_modified"] = json.loads(item.get("files_modified_json") or "[]")
    return item


def enqueue_task(
    title: str,
    prompt: str,
    agent_role: str = "orchestrator",
    interval_sec: int = 0,
    working_hours: str = "24/7",
) -> dict[str, Any]:
    task_id = uuid.uuid4().hex[:12]
    sess = create_session(title or prompt[:40])
    now = time.time()
    next_run = now if interval_sec <= 0 else now
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO tasks (
                id, title, prompt, session_id, agent_role, status, progress,
                current_step, steps_json, files_modified_json, error,
                interval_sec, next_run_at, working_hours, paused, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, 'queued', 0, 'Queued', '[]', '[]', '', ?, ?, ?, 0, ?, ?)
            """,
            (
                task_id,
                title.strip() or prompt.strip()[:48],
                prompt.strip(),
                sess["id"],
                agent_role,
                max(0, int(interval_sec)),
                next_run,
                working_hours.strip() or "24/7",
                now,
                now,
            ),
        )
    return get_task(task_id) or {}


def update_task_fields(task_id: str, **fields: Any) -> None:
    if not fields:
        return
    fields["updated_at"] = time.time()
    cols = ", ".join(f"{k} = ?" for k in fields)
    vals = list(fields.values()) + [task_id]
    with get_conn() as conn:
        conn.execute(f"UPDATE tasks SET {cols} WHERE id = ?", vals)


def pause_task(task_id: str) -> dict[str, Any] | None:
    ctrl = TASK_CONTROLLERS.get(task_id)
    if ctrl:
        ctrl.pause()
    update_task_fields(task_id, paused=1, status="paused")
    return get_task(task_id)


def resume_task(task_id: str) -> dict[str, Any] | None:
    ctrl = TASK_CONTROLLERS.get(task_id)
    if ctrl:
        ctrl.resume()
        update_task_fields(task_id, paused=0, status="running")
    else:
        update_task_fields(task_id, paused=0, status="queued", next_run_at=time.time())
    return get_task(task_id)


def cancel_task(task_id: str) -> dict[str, Any] | None:
    ctrl = TASK_CONTROLLERS.get(task_id)
    if ctrl:
        ctrl.cancel()
    update_task_fields(task_id, status="cancelled", current_step="Cancelled by user")
    return get_task(task_id)


def delete_task(task_id: str) -> bool:
    ctrl = TASK_CONTROLLERS.get(task_id)
    if ctrl:
        ctrl.cancel()
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
    return cur.rowcount > 0


def _within_working_hours(spec: str) -> bool:
    if not spec or spec.strip().lower() == "24/7":
        return True
    try:
        start_s, end_s = spec.strip().split("-", 1)
        sh, sm = map(int, start_s.split(":"))
        eh, em = map(int, end_s.split(":"))
        now = dt.datetime.now().time()
        start_t = dt.time(sh, sm)
        end_t = dt.time(eh, em)
        if start_t <= end_t:
            return start_t <= now <= end_t
        return now >= start_t or now <= end_t
    except Exception:
        return True


_GPU_CACHE: dict[str, float] = {"ts": 0.0, "val": 0.0}


def _read_gpu_percent() -> float:
    now = time.time()
    if now - _GPU_CACHE["ts"] < 4.5:
        return _GPU_CACHE["val"]
    val = _GPU_CACHE["val"]
    try:
        proc = subprocess.run(
            ["nvidia-smi", "--query-gpu=utilization.gpu", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=1.2,
            creationflags=win_no_window_flags(),
        )
        if proc.returncode == 0 and proc.stdout.strip():
            first = proc.stdout.strip().splitlines()[0].strip()
            val = round(float(first), 1)
    except Exception:
        pass
    _GPU_CACHE["ts"] = now
    _GPU_CACHE["val"] = val
    return val


def get_system_telemetry() -> dict[str, Any]:
    """Return real CPU, GPU, RAM, storage, and background task metrics."""
    mem = psutil.virtual_memory()
    disk = psutil.disk_usage("C:\\")
    tasks = list_tasks(50)
    running = sum(1 for t in tasks if t["status"] == "running")
    queued = sum(1 for t in tasks if t["status"] == "queued")
    apps = tool_list_background_apps().get("processes", [])
    return {
        "cpu_pct": round(psutil.cpu_percent(interval=None), 1),
        "gpu_pct": _read_gpu_percent(),
        "ram_pct": round(mem.percent, 1),
        "ram_used_gb": round(mem.used / (1024**3), 2),
        "ram_total_gb": round(mem.total / (1024**3), 2),
        "disk_pct": round(disk.percent, 1),
        "storage_pct": round(disk.percent, 1),
        "running_tasks": running,
        "queued_tasks": queued,
        "running_apps": sum(1 for a in apps if a.get("running")),
    }


async def _execute_single_task(task: dict[str, Any]) -> None:
    task_id = task["id"]
    settings = load_settings()
    controller = RunController()
    TASK_CONTROLLERS[task_id] = controller
    steps_log: list[str] = list(task.get("steps") or [])
    files_mod: list[str] = list(task.get("files_modified") or [])

    update_task_fields(task_id, status="running", progress=10, current_step="Starting task...", error="")
    try:
        async for ev in run_with_agent(
            task["session_id"],
            task["prompt"],
            task.get("agent_role", "orchestrator"),
            settings,
            controller,
            team_mode=False,
        ):
            etype = ev.get("type")
            if etype == "step_update":
                step_msg = ev.get("status", "")
                steps_log.append(step_msg)
                prog = min(92, 15 + len(steps_log) * 10)
                update_task_fields(
                    task_id,
                    progress=prog,
                    current_step=step_msg,
                    steps_json=json.dumps(steps_log[-40:]),
                )
            elif etype == "files_modified":
                files_mod = ev.get("files", files_mod)
                update_task_fields(task_id, files_modified_json=json.dumps(files_mod))
            elif etype == "error":
                update_task_fields(task_id, status="failed", error=str(ev.get("message", "")), current_step="Failed")
                return
            elif etype == "cancelled":
                update_task_fields(task_id, status="cancelled", current_step="Cancelled")
                return

        interval = int(task.get("interval_sec") or 0)
        if interval > 0:
            update_task_fields(
                task_id,
                status="queued",
                progress=100,
                current_step=f"Scheduled next run in {interval}s",
                next_run_at=time.time() + interval,
            )
        else:
            update_task_fields(task_id, status="completed", progress=100, current_step="Completed")
    except Exception as exc:
        update_task_fields(task_id, status="failed", error=str(exc), current_step="Error")
    finally:
        TASK_CONTROLLERS.pop(task_id, None)


async def background_worker_loop() -> None:
    """Continuously poll queued/scheduled background tasks while server is alive."""
    recover_interrupted_tasks()
    while True:
        try:
            settings = load_settings()
            cpu_now = psutil.cpu_percent(interval=None)
            if cpu_now < settings.cpu_limit_pct:
                now = time.time()
                with get_conn() as conn:
                    row = conn.execute(
                        """
                        SELECT * FROM tasks
                        WHERE status = 'queued' AND paused = 0 AND next_run_at <= ?
                        ORDER BY created_at ASC LIMIT 1
                        """,
                        (now,),
                    ).fetchone()
                if row:
                    task = dict(row)
                    task["steps"] = json.loads(task.get("steps_json") or "[]")
                    task["files_modified"] = json.loads(task.get("files_modified_json") or "[]")
                    if _within_working_hours(task.get("working_hours", "24/7")):
                        await _execute_single_task(task)
        except asyncio.CancelledError:
            break
        except Exception:
            pass
        await asyncio.sleep(2.0)


def start_background_worker() -> None:
    global _WORKER_TASK
    if _WORKER_TASK is None or _WORKER_TASK.done():
        _WORKER_TASK = asyncio.create_task(background_worker_loop())
