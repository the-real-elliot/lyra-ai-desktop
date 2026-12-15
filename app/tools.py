"""PC, File, Terminal, Browser, and GUI Automation tools for the AI Agent."""

from __future__ import annotations

import base64
import fnmatch
import os
import subprocess
import threading
import time
import uuid
import webbrowser
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import pyautogui
import pygetwindow as gw
import pyperclip

from app.config import LOGS_DIR, SCREENSHOTS_DIR, win_no_window_flags
from app.crm import (
    analyze_public_website,
    create_lead,
    create_outreach_draft,
    list_leads,
    update_lead,
)
from app.gmail_service import create_gmail_draft, search_gmail, send_gmail_message
from app.memory import add_memory, delete_memory, list_memories
from app.workflows import create_workflow_from_nl

pyautogui.FAILSAFE = True
pyautogui.PAUSE = 0.05

SKIP_DIRS = {".git", "node_modules", ".venv", "__pycache__", "dist", "build", ".next"}


@dataclass
class ManagedProcess:
    id: str
    name: str
    command: str
    cwd: str
    pid: int
    started_at: float
    log_path: str
    proc: subprocess.Popen[str] = field(repr=False)


PROCESS_REGISTRY: dict[str, ManagedProcess] = {}
PROCESS_LOCK = threading.Lock()


def resolve_path(raw_path: str, workspace: str) -> Path:
    """Resolve a path relative to workspace unless already absolute."""
    expanded = os.path.expandvars(os.path.expanduser(raw_path.strip()))
    p = Path(expanded)
    if p.is_absolute():
        return p.resolve()
    return (Path(workspace) / p).resolve()


def is_risky_tool(name: str, args: dict[str, Any], workspace: str) -> bool:
    """Classify whether a tool call should ask approval when Full Auto is off."""
    if name in {"run_command", "start_background_app", "stop_background_app", "mouse_click", "type_text", "press_key", "scroll_screen"}:
        return True
    if name in {"write_file", "edit_file"}:
        try:
            target = resolve_path(str(args.get("path", "")), workspace)
            ws = Path(workspace).resolve()
            return ws not in target.parents and target != ws
        except Exception:
            return True
    return False


# --- Tool implementations ---

def tool_read_file(args: dict[str, Any], workspace: str, **_: Any) -> dict[str, Any]:
    path = resolve_path(str(args["path"]), workspace)
    if not path.exists() or not path.is_file():
        return {"ok": False, "error": f"File not found: {path}"}
    start_line = max(1, int(args.get("start_line", 1)))
    end_line = int(args.get("end_line", start_line + 799))
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
    total = len(lines)
    slice_lines = lines[start_line - 1 : end_line]
    numbered = [f"{i}: {line}" for i, line in enumerate(slice_lines, start=start_line)]
    return {
        "ok": True,
        "path": str(path),
        "total_lines": total,
        "showing": f"{start_line}-{min(end_line, total)}",
        "content": "\n".join(numbered),
    }


def tool_write_file(args: dict[str, Any], workspace: str, **_: Any) -> dict[str, Any]:
    path = resolve_path(str(args["path"]), workspace)
    content = str(args.get("content", ""))
    append = bool(args.get("append", False))
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        mode = "a" if append else "w"
        with path.open(mode, encoding="utf-8") as f:
            f.write(content)
        return {"ok": True, "path": str(path), "bytes": len(content.encode("utf-8")), "append": append}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def tool_edit_file(args: dict[str, Any], workspace: str, **_: Any) -> dict[str, Any]:
    path = resolve_path(str(args["path"]), workspace)
    if not path.exists():
        return {"ok": False, "error": f"File not found: {path}"}
    target = str(args["target"])
    replacement = str(args["replacement"])
    text = path.read_text(encoding="utf-8", errors="replace")
    count = text.count(target)
    if count == 0:
        return {"ok": False, "error": "Target text not found in file. Read the file to verify exact whitespace."}
    updated = text.replace(target, replacement, 1)
    path.write_text(updated, encoding="utf-8")
    return {"ok": True, "path": str(path), "replacements": 1, "occurrences_before": count}


def tool_list_dir(args: dict[str, Any], workspace: str, **_: Any) -> dict[str, Any]:
    path = resolve_path(str(args.get("path", ".")), workspace)
    if not path.exists() or not path.is_dir():
        return {"ok": False, "error": f"Directory not found: {path}"}
    entries = []
    for item in sorted(path.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))[:200]:
        kind = "dir" if item.is_dir() else "file"
        size = item.stat().st_size if item.is_file() else None
        entries.append({"name": item.name, "type": kind, "size": size})
    return {"ok": True, "path": str(path), "entries": entries}


def tool_search_files(args: dict[str, Any], workspace: str, **_: Any) -> dict[str, Any]:
    root = resolve_path(str(args.get("path", ".")), workspace)
    query = str(args.get("query", "")).strip()
    pattern = str(args.get("file_pattern", "*")).strip() or "*"
    if not root.exists():
        return {"ok": False, "error": f"Path not found: {root}"}
    matches: list[dict[str, Any]] = []
    q_lower = query.lower()
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for fname in filenames:
            if not fnmatch.fnmatch(fname, pattern):
                continue
            fpath = Path(dirpath) / fname
            if not query:
                matches.append({"path": str(fpath)})
                if len(matches) >= 80:
                    return {"ok": True, "matches": matches, "truncated": True}
                continue
            try:
                if fpath.stat().st_size > 1_000_000:
                    continue
                for idx, line in enumerate(fpath.read_text(encoding="utf-8", errors="ignore").splitlines(), start=1):
                    if q_lower in line.lower():
                        matches.append({"path": str(fpath), "line": idx, "text": line[:200]})
                        if len(matches) >= 80:
                            return {"ok": True, "matches": matches, "truncated": True}
            except Exception:
                continue
    return {"ok": True, "matches": matches, "truncated": False}


def tool_run_command(
    args: dict[str, Any],
    workspace: str,
    cancel_event: threading.Event | None = None,
    **_: Any,
) -> dict[str, Any]:
    command = str(args["command"])
    cwd = resolve_path(str(args.get("cwd", ".")), workspace)
    cwd.mkdir(parents=True, exist_ok=True)
    timeout = min(300, max(5, int(args.get("timeout", 60))))

    proc = subprocess.Popen(
        ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", command],
        cwd=str(cwd),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=win_no_window_flags(),
    )
    deadline = time.monotonic() + timeout
    while True:
        try:
            stdout, stderr = proc.communicate(timeout=0.2)
            break
        except subprocess.TimeoutExpired:
            if cancel_event and cancel_event.is_set():
                proc.kill()
                proc.communicate()
                return {"ok": False, "error": "Command cancelled by user.", "exit_code": -1}
            if time.monotonic() > deadline:
                proc.kill()
                proc.communicate()
                return {"ok": False, "error": f"Command timed out after {timeout}s.", "exit_code": -1}
    max_chars = 12000
    return {
        "ok": proc.returncode == 0,
        "exit_code": proc.returncode,
        "cwd": str(cwd),
        "stdout": stdout[-max_chars:] if stdout else "",
        "stderr": stderr[-max_chars:] if stderr else "",
    }


def tool_start_background_app(args: dict[str, Any], workspace: str, **_: Any) -> dict[str, Any]:
    command = str(args["command"])
    name = str(args.get("name", "app")).strip() or "app"
    cwd = resolve_path(str(args.get("cwd", ".")), workspace)
    cwd.mkdir(parents=True, exist_ok=True)
    proc_id = uuid.uuid4().hex[:8]
    log_path = LOGS_DIR / f"proc_{proc_id}.log"
    log_file = log_path.open("w", encoding="utf-8", errors="replace")
    proc = subprocess.Popen(
        ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", command],
        cwd=str(cwd),
        stdin=subprocess.DEVNULL,
        stdout=log_file,
        stderr=subprocess.STDOUT,
        text=True,
        creationflags=win_no_window_flags(),
    )
    time.sleep(1.0)
    alive = proc.poll() is None
    with PROCESS_LOCK:
        PROCESS_REGISTRY[proc_id] = ManagedProcess(
            id=proc_id,
            name=name,
            command=command,
            cwd=str(cwd),
            pid=proc.pid,
            started_at=time.time(),
            log_path=str(log_path),
            proc=proc,
        )
    preview = ""
    try:
        preview = log_path.read_text(encoding="utf-8", errors="replace")[-3000:]
    except Exception:
        pass
    return {
        "ok": True,
        "process_id": proc_id,
        "pid": proc.pid,
        "running": alive,
        "log_preview": preview,
    }


def tool_stop_background_app(args: dict[str, Any], **_: Any) -> dict[str, Any]:
    proc_id = str(args["process_id"])
    with PROCESS_LOCK:
        item = PROCESS_REGISTRY.get(proc_id)
        if not item:
            return {"ok": False, "error": f"Unknown process_id: {proc_id}"}
        if item.proc.poll() is None:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(item.pid)],
                capture_output=True,
                creationflags=win_no_window_flags(),
            )
        PROCESS_REGISTRY.pop(proc_id, None)
    return {"ok": True, "stopped": proc_id}


def tool_list_background_apps(**_: Any) -> dict[str, Any]:
    with PROCESS_LOCK:
        items = []
        for item in PROCESS_REGISTRY.values():
            items.append({
                "id": item.id,
                "name": item.name,
                "pid": item.pid,
                "cwd": item.cwd,
                "command": item.command,
                "running": item.proc.poll() is None,
                "log_path": item.log_path,
            })
    return {"ok": True, "processes": items}


def tool_open_in_browser(args: dict[str, Any], workspace: str, **_: Any) -> dict[str, Any]:
    target = str(args["target"]).strip()
    if not target.startswith(("http://", "https://", "file://")):
        resolved = resolve_path(target, workspace)
        target = resolved.as_uri() if resolved.exists() else target
    opened = webbrowser.open(target)
    return {"ok": bool(opened), "opened": target}


def tool_browser_navigate(args: dict[str, Any], workspace: str, **_: Any) -> dict[str, Any]:
    from app.browser_inspector import browser_navigate

    raw = str(args["url"]).strip()
    if not raw.startswith(("http://", "https://", "file://")) and not raw.startswith(("localhost", "127.0.0.1")):
        p = resolve_path(raw, workspace)
        if p.exists():
            raw = p.as_uri()
    return browser_navigate(raw, mobile=bool(args.get("mobile", False)))


def tool_browser_inspect(args: dict[str, Any], workspace: str, **_: Any) -> dict[str, Any]:
    from app.browser_inspector import browser_inspect

    raw = str(args.get("url", "")).strip()
    if raw and not raw.startswith(("http://", "https://", "file://")) and not raw.startswith(("localhost", "127.0.0.1")):
        p = resolve_path(raw, workspace)
        if p.exists():
            raw = p.as_uri()
    return browser_inspect(url=raw, check_mobile=bool(args.get("check_mobile", True)))


def tool_browser_click(args: dict[str, Any], **_: Any) -> dict[str, Any]:
    from app.browser_inspector import browser_click

    return browser_click(
        selector=str(args.get("selector", "")),
        x=args.get("x"),
        y=args.get("y"),
    )


def tool_browser_type(args: dict[str, Any], **_: Any) -> dict[str, Any]:
    from app.browser_inspector import browser_type

    return browser_type(
        text=str(args.get("text", "")),
        selector=str(args.get("selector", "")),
        press_enter=bool(args.get("press_enter", True)),
    )


def tool_browser_scroll(args: dict[str, Any], **_: Any) -> dict[str, Any]:
    from app.browser_inspector import browser_scroll

    return browser_scroll(delta_y=int(args.get("delta_y", 450)))


def tool_get_screen_info(**_: Any) -> dict[str, Any]:
    width, height = pyautogui.size()
    mx, my = pyautogui.position()
    active_title = ""
    titles: list[str] = []
    try:
        active = gw.getActiveWindow()
        active_title = active.title if active else ""
        titles = [w.title for w in gw.getAllWindows() if w.title.strip()][:30]
    except Exception:
        pass
    return {
        "ok": True,
        "screen_width": width,
        "screen_height": height,
        "mouse_x": mx,
        "mouse_y": my,
        "active_window": active_title,
        "open_windows": titles,
    }


def tool_take_screenshot(args: dict[str, Any], **_: Any) -> dict[str, Any]:
    name = "".join(c for c in str(args.get("name", "screen")) if c.isalnum() or c in "-_") or "screen"
    filename = f"{name}_{int(time.time())}.png"
    out_path = SCREENSHOTS_DIR / filename
    img = pyautogui.screenshot()
    img.save(out_path)
    # Create small JPEG thumbnail base64 for optional vision inspection
    thumb = img.copy()
    thumb.thumbnail((1280, 720))
    from io import BytesIO
    buf = BytesIO()
    thumb.save(buf, format="JPEG", quality=75)
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return {
        "ok": True,
        "path": str(out_path),
        "url": f"/screenshots/{filename}",
        "width": img.width,
        "height": img.height,
        "image_base64_jpeg": b64,
    }


def tool_mouse_click(args: dict[str, Any], **_: Any) -> dict[str, Any]:
    x = int(args["x"])
    y = int(args["y"])
    button = str(args.get("button", "left"))
    clicks = int(args.get("clicks", 1))
    pyautogui.click(x=x, y=y, clicks=clicks, button=button)
    return {"ok": True, "x": x, "y": y, "button": button, "clicks": clicks}


def tool_mouse_move(args: dict[str, Any], **_: Any) -> dict[str, Any]:
    x = int(args["x"])
    y = int(args["y"])
    pyautogui.moveTo(x, y, duration=0.2)
    return {"ok": True, "x": x, "y": y}


def tool_type_text(args: dict[str, Any], **_: Any) -> dict[str, Any]:
    text = str(args["text"])
    use_clipboard = bool(args.get("use_clipboard", False))
    if use_clipboard or any(ord(ch) > 127 for ch in text) or "\n" in text:
        pyperclip.copy(text)
        pyautogui.hotkey("ctrl", "v")
    else:
        pyautogui.write(text, interval=0.01)
    if args.get("press_enter", False):
        pyautogui.press("enter")
    return {"ok": True, "typed_chars": len(text)}


def tool_press_key(args: dict[str, Any], **_: Any) -> dict[str, Any]:
    keys = args["keys"]
    if isinstance(keys, str):
        parts = [k.strip().lower() for k in keys.split("+") if k.strip()]
    else:
        parts = [str(k).strip().lower() for k in keys]
    if len(parts) == 1:
        pyautogui.press(parts[0])
    else:
        pyautogui.hotkey(*parts)
    return {"ok": True, "keys": parts}


def tool_scroll_screen(args: dict[str, Any], **_: Any) -> dict[str, Any]:
    clicks = int(args["clicks"])
    x = args.get("x")
    y = args.get("y")
    if x is not None and y is not None:
        pyautogui.scroll(clicks, x=int(x), y=int(y))
    else:
        pyautogui.scroll(clicks)
    return {"ok": True, "clicks": clicks}


def tool_fetch_url(args: dict[str, Any], **_: Any) -> dict[str, Any]:
    url = str(args["url"])
    with httpx.Client(timeout=15.0, follow_redirects=True) as client:
        resp = client.get(url)
    return {
        "ok": resp.status_code < 400,
        "status_code": resp.status_code,
        "url": str(resp.url),
        "body": resp.text[:25000],
    }


def tool_verify_code(args: dict[str, Any], workspace: str, **_: Any) -> dict[str, Any]:
    """Run syntax and basic structural checks on Python, JSON, or HTML files."""
    import json as _json
    import py_compile

    target = resolve_path(str(args.get("path", ".")), workspace)
    if not target.exists():
        return {"ok": False, "error": f"Path not found: {target}"}

    files = [target] if target.is_file() else [
        p for p in target.rglob("*")
        if p.is_file() and not any(part in SKIP_DIRS for part in p.parts)
    ][:80]

    errors: list[dict[str, str]] = []
    checked = 0
    for f in files:
        ext = f.suffix.lower()
        if ext == ".py":
            checked += 1
            try:
                py_compile.compile(str(f), doraise=True)
            except py_compile.PyCompileError as exc:
                errors.append({"file": str(f), "error": str(exc)})
        elif ext == ".json":
            checked += 1
            try:
                _json.loads(f.read_text(encoding="utf-8"))
            except Exception as exc:
                errors.append({"file": str(f), "error": str(exc)})
        elif ext in {".html", ".htm"}:
            checked += 1
            txt = f.read_text(encoding="utf-8", errors="ignore")
            if "<html" not in txt.lower() and "<!doctype" not in txt.lower():
                errors.append({"file": str(f), "error": "HTML file lacks <!DOCTYPE> or <html> tag."})

    return {"ok": len(errors) == 0, "checked_files": checked, "errors": errors}


def tool_git_tool(args: dict[str, Any], workspace: str, **_: Any) -> dict[str, Any]:
    """Run Git commands (status, diff, log, init, add, commit, checkout_file) in workspace or path."""
    action = str(args.get("action", "status")).strip().lower()
    cwd = resolve_path(str(args.get("path", ".")), workspace)
    if not cwd.exists():
        return {"ok": False, "error": f"Directory not found: {cwd}"}

    cmd_map = {
        "status": ["git", "status", "--short", "-b"],
        "diff": ["git", "diff"],
        "log": ["git", "log", "-n", "12", "--oneline"],
        "init": ["git", "init"],
        "add": ["git", "add", str(args.get("files", "."))],
    }
    if action in cmd_map:
        cmd = cmd_map[action]
    elif action == "commit":
        msg = str(args.get("message", "Agent update")).strip() or "Agent update"
        cmd = ["git", "commit", "-m", msg]
    elif action == "checkout_file":
        target_file = str(args.get("files", "")).strip()
        if not target_file:
            return {"ok": False, "error": "Specify 'files' to rollback/checkout."}
        cmd = ["git", "checkout", "--", target_file]
    else:
        return {"ok": False, "error": f"Unsupported git action: {action}"}

    proc = subprocess.run(
        cmd,
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=win_no_window_flags(),
    )
    return {
        "ok": proc.returncode == 0,
        "exit_code": proc.returncode,
        "stdout": proc.stdout[-12000:],
        "stderr": proc.stderr[-4000:],
    }


def tool_memory_save(args: dict[str, Any], **_: Any) -> dict[str, Any]:
    item = add_memory(
        scope=str(args.get("scope", "project_context")),
        title=str(args.get("title", "Note")),
        content=str(args.get("content", "")),
        tags=str(args.get("tags", "")),
        project=str(args.get("project", "")),
    )
    return {"ok": True, "memory": item}


def tool_memory_search(args: dict[str, Any], **_: Any) -> dict[str, Any]:
    items = list_memories(
        scope=str(args.get("scope", "")),
        query=str(args.get("query", "")),
        project=str(args.get("project", "")),
    )
    return {"ok": True, "count": len(items), "memories": items[:30]}


def tool_memory_delete(args: dict[str, Any], **_: Any) -> dict[str, Any]:
    return {"ok": delete_memory(str(args["memory_id"]))}


def tool_analyze_website(args: dict[str, Any], **_: Any) -> dict[str, Any]:
    return analyze_public_website(str(args["url"]))


def tool_crm_add_lead(args: dict[str, Any], **_: Any) -> dict[str, Any]:
    return {"ok": True, "lead": create_lead(args)}


def tool_crm_update_lead(args: dict[str, Any], **_: Any) -> dict[str, Any]:
    lead_id = str(args["lead_id"])
    updated = update_lead(lead_id, args)
    if not updated:
        return {"ok": False, "error": f"Lead not found: {lead_id}"}
    return {"ok": True, "lead": updated}


def tool_crm_list_leads(args: dict[str, Any], **_: Any) -> dict[str, Any]:
    items = list_leads(stage=str(args.get("stage", "")), query=str(args.get("query", "")))
    return {"ok": True, "count": len(items), "leads": items[:50]}


def tool_crm_create_draft(args: dict[str, Any], **_: Any) -> dict[str, Any]:
    draft = create_outreach_draft(
        to_email=str(args["to_email"]),
        subject=str(args["subject"]),
        body=str(args["body"]),
        lead_id=str(args.get("lead_id", "")),
    )
    return {"ok": True, "draft": draft}


def tool_gmail_search(args: dict[str, Any], **_: Any) -> dict[str, Any]:
    return search_gmail(query=str(args.get("query", "in:inbox")), max_results=int(args.get("max_results", 15)))


def tool_gmail_create_draft(args: dict[str, Any], **_: Any) -> dict[str, Any]:
    return create_gmail_draft(
        to_email=str(args["to_email"]),
        subject=str(args["subject"]),
        body=str(args["body"]),
    )


def tool_gmail_send_email(args: dict[str, Any], **_: Any) -> dict[str, Any]:
    return send_gmail_message(
        to_email=str(args["to_email"]),
        subject=str(args["subject"]),
        body=str(args["body"]),
    )


def tool_notify_user(args: dict[str, Any], **_: Any) -> dict[str, Any]:
    title = str(args.get("title", "Lyra")).replace("'", "")
    message = str(args.get("message", "")).replace("'", "")
    ps = (
        "Add-Type -AssemblyName System.Windows.Forms; "
        "$n = New-Object System.Windows.Forms.NotifyIcon; "
        "$n.Icon = [System.Drawing.SystemIcons]::Information; "
        "$n.Visible = $true; "
        f"$n.ShowBalloonTip(4000, '{title}', '{message}', [System.Windows.Forms.ToolTipIcon]::Info); "
        "Start-Sleep -Seconds 1; $n.Dispose()"
    )
    subprocess.Popen(
        ["powershell.exe", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=win_no_window_flags(),
    )
    return {"ok": True, "notified": True}


_ORG_CATEGORIES = {
    "Images": {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".bmp", ".ico"},
    "Documents": {".pdf", ".doc", ".docx", ".txt", ".md", ".csv", ".xlsx", ".pptx"},
    "Archives": {".zip", ".rar", ".7z", ".tar", ".gz"},
    "Installers": {".exe", ".msi", ".msix"},
    "Code": {".py", ".js", ".ts", ".tsx", ".html", ".css", ".json", ".ps1", ".bat", ".sh"},
    "Media": {".mp3", ".wav", ".mp4", ".mov", ".mkv", ".avi"},
}


def tool_organize_folder(args: dict[str, Any], workspace: str, **_: Any) -> dict[str, Any]:
    """Analyze or organize a folder into category subfolders (defaults to dry_run=True preview)."""
    import shutil

    target = resolve_path(str(args.get("path", ".")), workspace)
    if not target.exists() or not target.is_dir():
        return {"ok": False, "error": f"Folder not found: {target}"}

    dry_run = bool(args.get("dry_run", True))
    plan: list[dict[str, str]] = []
    for item in sorted(target.iterdir(), key=lambda p: p.name.lower()):
        if not item.is_file() or item.suffix.lower() == ".lnk":
            continue
        ext = item.suffix.lower()
        cat = "Other"
        for cname, exts in _ORG_CATEGORIES.items():
            if ext in exts:
                cat = cname
                break
        dest = target / cat / item.name
        plan.append({"file": item.name, "category": cat, "dest": str(dest)})
        if not dry_run:
            dest.parent.mkdir(parents=True, exist_ok=True)
            if not dest.exists():
                shutil.move(str(item), str(dest))

    return {"ok": True, "path": str(target), "dry_run": dry_run, "planned_moves": len(plan), "plan": plan[:100]}


def tool_create_workflow(args: dict[str, Any], **_: Any) -> dict[str, Any]:
    """Create a visual automation workflow from natural-language description (disabled until approved)."""
    wf = create_workflow_from_nl(str(args["instruction"]))
    return {"ok": True, "workflow": wf}


def tool_media_control(args: dict[str, Any], **_: Any) -> dict[str, Any]:
    """Send Windows virtual media key (play_pause, next, prev)."""
    import ctypes

    vk_map = {"play_pause": 0xB3, "next": 0xB0, "prev": 0xB1}
    action = str(args.get("action", "play_pause")).lower()
    vk = vk_map.get(action)
    if not vk:
        return {"ok": False, "error": f"Unsupported media action: {action}"}
    ctypes.windll.user32.keybd_event(vk, 0, 0, 0)
    ctypes.windll.user32.keybd_event(vk, 0, 2, 0)
    return {"ok": True, "action": action}


TOOL_HANDLERS = {
    "read_file": tool_read_file,
    "write_file": tool_write_file,
    "edit_file": tool_edit_file,
    "list_dir": tool_list_dir,
    "search_files": tool_search_files,
    "run_command": tool_run_command,
    "start_background_app": tool_start_background_app,
    "stop_background_app": tool_stop_background_app,
    "list_background_apps": tool_list_background_apps,
    "open_in_browser": tool_open_in_browser,
    "browser_navigate": tool_browser_navigate,
    "browser_inspect": tool_browser_inspect,
    "browser_click": tool_browser_click,
    "browser_type": tool_browser_type,
    "browser_scroll": tool_browser_scroll,
    "get_screen_info": tool_get_screen_info,
    "take_screenshot": tool_take_screenshot,
    "mouse_click": tool_mouse_click,
    "mouse_move": tool_mouse_move,
    "type_text": tool_type_text,
    "press_key": tool_press_key,
    "scroll_screen": tool_scroll_screen,
    "fetch_url": tool_fetch_url,
    "verify_code": tool_verify_code,
    "git_tool": tool_git_tool,
    "memory_save": tool_memory_save,
    "memory_search": tool_memory_search,
    "memory_delete": tool_memory_delete,
    "analyze_website": tool_analyze_website,
    "crm_add_lead": tool_crm_add_lead,
    "crm_update_lead": tool_crm_update_lead,
    "crm_list_leads": tool_crm_list_leads,
    "crm_create_draft": tool_crm_create_draft,
    "gmail_search": tool_gmail_search,
    "gmail_create_draft": tool_gmail_create_draft,
    "gmail_send_email": tool_gmail_send_email,
    "notify_user": tool_notify_user,
    "organize_folder": tool_organize_folder,
    "create_workflow": tool_create_workflow,
    "media_control": tool_media_control,
}


OPENAI_TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read lines from a file on the PC.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "File path (relative to workspace or absolute)."},
                    "start_line": {"type": "integer", "description": "1-based start line."},
                    "end_line": {"type": "integer", "description": "1-based end line."},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": (
                "Create, overwrite, or append to a file on the PC with zero line limits. "
                "For huge files (>350 lines), write the opening section (append=false) and "
                "stream remaining sections seamlessly with append=true."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "content": {"type": "string"},
                    "append": {"type": "boolean"},
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "edit_file",
            "description": "Replace an exact string in an existing file.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "target": {"type": "string"},
                    "replacement": {"type": "string"},
                },
                "required": ["path", "target", "replacement"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_dir",
            "description": "List files and folders in a directory.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string"}},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_files",
            "description": "Search filenames or text across files in a directory.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "path": {"type": "string"},
                    "file_pattern": {"type": "string"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_command",
            "description": "Run a PowerShell command on the Windows PC and return stdout/stderr.",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string"},
                    "cwd": {"type": "string"},
                    "timeout": {"type": "integer"},
                },
                "required": ["command"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "start_background_app",
            "description": "Start a long-running server, website, or desktop app in the background.",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string"},
                    "name": {"type": "string"},
                    "cwd": {"type": "string"},
                },
                "required": ["command"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "stop_background_app",
            "description": "Stop a running background app by its process_id.",
            "parameters": {
                "type": "object",
                "properties": {"process_id": {"type": "string"}},
                "required": ["process_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_background_apps",
            "description": "List background apps started by the agent.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "open_in_browser",
            "description": "Open a URL or local HTML file in the user's browser.",
            "parameters": {
                "type": "object",
                "properties": {"target": {"type": "string"}},
                "required": ["target"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "browser_navigate",
            "description": "Open a URL or local HTML file in LYRA's in-built Chromium browser and capture a screenshot + console/HTTP status.",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string"},
                    "mobile": {"type": "boolean"},
                },
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "browser_inspect",
            "description": "Run a full visual, DOM, console-error, broken-image, and mobile responsiveness inspection in LYRA's in-built Chromium browser (like an AI frontend verifier).",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "Optional URL to navigate to before inspecting current page."},
                    "check_mobile": {"type": "boolean"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "browser_click",
            "description": "Click an element by CSS selector or viewport (x, y) in LYRA's in-built Chromium browser.",
            "parameters": {
                "type": "object",
                "properties": {
                    "selector": {"type": "string"},
                    "x": {"type": "number"},
                    "y": {"type": "number"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "browser_type",
            "description": "Type text into a selector or focused element inside LYRA's in-built Chromium browser.",
            "parameters": {
                "type": "object",
                "properties": {
                    "text": {"type": "string"},
                    "selector": {"type": "string"},
                    "press_enter": {"type": "boolean"},
                },
                "required": ["text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "browser_scroll",
            "description": "Scroll vertically inside LYRA's in-built Chromium browser and capture updated screenshot.",
            "parameters": {
                "type": "object",
                "properties": {"delta_y": {"type": "integer"}},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_screen_info",
            "description": "Get screen resolution, cursor coordinates, and open window titles.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "take_screenshot",
            "description": "Capture a screenshot of the current PC screen.",
            "parameters": {
                "type": "object",
                "properties": {"name": {"type": "string"}},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "mouse_click",
            "description": "Click the mouse at screen coordinates (x, y).",
            "parameters": {
                "type": "object",
                "properties": {
                    "x": {"type": "integer"},
                    "y": {"type": "integer"},
                    "button": {"type": "string", "enum": ["left", "right", "middle"]},
                    "clicks": {"type": "integer"},
                },
                "required": ["x", "y"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "mouse_move",
            "description": "Move the mouse cursor to (x, y).",
            "parameters": {
                "type": "object",
                "properties": {
                    "x": {"type": "integer"},
                    "y": {"type": "integer"},
                },
                "required": ["x", "y"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "type_text",
            "description": "Type text into the currently focused window.",
            "parameters": {
                "type": "object",
                "properties": {
                    "text": {"type": "string"},
                    "press_enter": {"type": "boolean"},
                    "use_clipboard": {"type": "boolean"},
                },
                "required": ["text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "press_key",
            "description": "Press a key or hotkey combo like 'enter' or 'ctrl+s' or ['win', 'r'].",
            "parameters": {
                "type": "object",
                "properties": {
                    "keys": {"type": "string"},
                },
                "required": ["keys"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "scroll_screen",
            "description": "Scroll vertically (positive=up, negative=down).",
            "parameters": {
                "type": "object",
                "properties": {
                    "clicks": {"type": "integer"},
                    "x": {"type": "integer"},
                    "y": {"type": "integer"},
                },
                "required": ["clicks"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "fetch_url",
            "description": "Fetch text or JSON from an HTTP/HTTPS URL.",
            "parameters": {
                "type": "object",
                "properties": {"url": {"type": "string"}},
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "verify_code",
            "description": "Verify syntax and structure of Python, JSON, and HTML files in a file or folder.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string"}},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "git_tool",
            "description": "Run Git operations (status, diff, log, init, add, commit, checkout_file) in workspace.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["status", "diff", "log", "init", "add", "commit", "checkout_file"]},
                    "path": {"type": "string"},
                    "files": {"type": "string"},
                    "message": {"type": "string"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "memory_save",
            "description": "Save persistent non-secret memory (preferences, project context, conventions, business info).",
            "parameters": {
                "type": "object",
                "properties": {
                    "scope": {"type": "string", "enum": ["user_preference", "project_context", "coding_convention", "workflow", "business_info"]},
                    "title": {"type": "string"},
                    "content": {"type": "string"},
                    "tags": {"type": "string"},
                    "project": {"type": "string"},
                },
                "required": ["scope", "title", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "memory_search",
            "description": "Search persistent memory entries.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "scope": {"type": "string"},
                    "project": {"type": "string"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "analyze_website",
            "description": "Fetch a live public website URL and extract real SEO, mobile, latency, and improvement opportunities.",
            "parameters": {
                "type": "object",
                "properties": {"url": {"type": "string"}},
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "crm_add_lead",
            "description": "Add a business prospect/lead to the CRM database.",
            "parameters": {
                "type": "object",
                "properties": {
                    "company": {"type": "string"},
                    "contact_name": {"type": "string"},
                    "email": {"type": "string"},
                    "website": {"type": "string"},
                    "industry": {"type": "string"},
                    "stage": {"type": "string"},
                    "score": {"type": "integer"},
                    "notes": {"type": "string"},
                },
                "required": ["company"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "crm_list_leads",
            "description": "List leads from the CRM database filtered by stage or query.",
            "parameters": {
                "type": "object",
                "properties": {"stage": {"type": "string"}, "query": {"type": "string"}},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "crm_create_draft",
            "description": "Save a personalized outreach email draft in the CRM (does not send externally).",
            "parameters": {
                "type": "object",
                "properties": {
                    "to_email": {"type": "string"},
                    "subject": {"type": "string"},
                    "body": {"type": "string"},
                    "lead_id": {"type": "string"},
                },
                "required": ["to_email", "subject", "body"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "gmail_search",
            "description": "Search authorized Gmail inbox messages.",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string"}, "max_results": {"type": "integer"}},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "gmail_create_draft",
            "description": "Create a Gmail draft (safe; requires approval only for sending).",
            "parameters": {
                "type": "object",
                "properties": {
                    "to_email": {"type": "string"},
                    "subject": {"type": "string"},
                    "body": {"type": "string"},
                },
                "required": ["to_email", "subject", "body"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "gmail_send_email",
            "description": "Send an external email via Gmail (always prompts user approval).",
            "parameters": {
                "type": "object",
                "properties": {
                    "to_email": {"type": "string"},
                    "subject": {"type": "string"},
                    "body": {"type": "string"},
                },
                "required": ["to_email", "subject", "body"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "notify_user",
            "description": "Display a Windows desktop notification.",
            "parameters": {
                "type": "object",
                "properties": {"title": {"type": "string"}, "message": {"type": "string"}},
                "required": ["title", "message"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "organize_folder",
            "description": "Inspect and organize files in a folder (Downloads, Desktop, etc.) into category subfolders. Use dry_run=true first to preview before moving.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string"}, "dry_run": {"type": "boolean"}},
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_workflow",
            "description": "Convert natural-language automation instructions into a persistent Trigger->Condition->Actions workflow in Automation Center.",
            "parameters": {
                "type": "object",
                "properties": {"instruction": {"type": "string"}},
                "required": ["instruction"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "media_control",
            "description": "Control PC media playback (play_pause, next, prev).",
            "parameters": {
                "type": "object",
                "properties": {"action": {"type": "string", "enum": ["play_pause", "next", "prev"]}},
                "required": ["action"],
            },
        },
    },
]
