"""FastAPI backend server for Lyra Autonomous Desktop OS."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.agent import RunController, check_gateway_health
from app.config import (
    BASE_DIR,
    PRESET_PROMPTS,
    RESOURCE_DIR,
    SCREENSHOTS_DIR,
    AgentSettings,
    load_settings,
    save_settings,
    win_no_window_flags,
)
from app.crm import (
    analyze_public_website,
    create_lead,
    create_outreach_draft,
    crm_analytics,
    delete_lead,
    list_drafts,
    list_leads,
    mark_draft_sent,
    update_lead,
)
from app.db import init_db
from app.gmail_service import (
    create_gmail_draft,
    disconnect_gmail,
    gmail_status,
    save_client_secret_json,
    search_gmail,
    send_gmail_message,
    start_oauth_connect,
)
from app.installer import (
    check_github_update,
    export_installer_to_desktop,
    get_install_status,
    get_runtime_status,
    install_on_windows,
    launch_github_updater,
    sync_installer_file,
    toggle_runtime_variant,
    uninstall_from_windows,
)
from app.memory import add_memory, delete_memory, list_memories, update_memory
from app.orchestrator import list_agent_roles, run_with_agent
from app.permissions import is_path_authorized, list_audit_logs, log_audit
from app.personality import load_personality, save_personality
from app.sessions import create_session, delete_session, list_sessions, load_session
from app.tasks import (
    cancel_task,
    get_system_telemetry,
    list_tasks,
    pause_task,
    resume_task,
    start_background_worker,
    enqueue_task,
)
from app.tools import (
    SKIP_DIRS,
    resolve_path,
    tool_git_tool,
    tool_list_background_apps,
    tool_media_control,
    tool_organize_folder,
    tool_run_command,
    tool_search_files,
    tool_stop_background_app,
)
from app.voice_service import list_system_voices, speak_female, stop_speaking
from app.workflows import (
    create_workflow_from_nl,
    delete_workflow,
    get_workflow,
    list_workflows,
    record_workflow_run,
    set_workflow_enabled,
)

WEB_DIR = RESOURCE_DIR / "web"
ACTIVE_RUNS: dict[str, RunController] = {}


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    start_background_worker()
    yield


app = FastAPI(title="Lyra Autonomous Desktop OS", version="3.0.0", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")
app.mount("/screenshots", StaticFiles(directory=str(SCREENSHOTS_DIR)), name="screenshots")

from app.lyra2_routes import router as lyra2_router  # noqa: E402
app.include_router(lyra2_router)


class ChatRequest(BaseModel):
    session_id: str
    message: str
    agent_role: str = "orchestrator"
    team_mode: bool = False


class SessionActionRequest(BaseModel):
    session_id: str


class ApprovalRequest(BaseModel):
    session_id: str
    approval_id: str
    approved: bool


class CreateSessionRequest(BaseModel):
    title: str = "New Mission"


class TerminalRunRequest(BaseModel):
    command: str
    cwd: str | None = None


class SettingsUpdateRequest(BaseModel):
    base_url: str | None = None
    api_key: str | None = None
    model: str | None = None
    workspace: str | None = None
    authorized_dirs: list[str] | None = None
    auto_approve: bool | None = None
    tool_mode: str | None = None
    max_steps: int | None = None
    max_tokens: int | None = None
    temperature: float | None = None
    working_hours: str | None = None
    cpu_limit_pct: int | None = None
    voice_output: bool | None = None
    voice_always_listen: bool | None = None
    voice_name: str | None = None
    voice_rate: float | None = None
    voice_pitch: float | None = None
    preset: str | None = None
    system_prompt: str | None = None


class VoiceSpeakRequest(BaseModel):
    text: str
    rate: int = 1
    voice_name: str = ""


class WorkflowNlRequest(BaseModel):
    instruction: str


class WorkflowToggleRequest(BaseModel):
    enabled: bool


class MediaControlRequest(BaseModel):
    action: str


class LaunchAppRequest(BaseModel):
    target: str


class PcInstallRequest(BaseModel):
    run_at_startup: bool = False


class RuntimeToggleRequest(BaseModel):
    variant: str  # "desktop" | "server"
    action: str = "toggle"  # "toggle" | "start" | "stop" | "open"


class SaveFileRequest(BaseModel):
    path: str
    content: str


class SearchFilesRequest(BaseModel):
    query: str = ""
    path: str = "."
    file_pattern: str = "*"


class GitActionRequest(BaseModel):
    action: str
    path: str = "."
    files: str = "."
    message: str = ""


class TaskCreateRequest(BaseModel):
    title: str = ""
    prompt: str
    agent_role: str = "orchestrator"
    interval_sec: int = 0
    working_hours: str = "24/7"


class MemoryCreateRequest(BaseModel):
    scope: str = "project_context"
    title: str
    content: str
    tags: str = ""
    project: str = ""


class LeadCreateRequest(BaseModel):
    company: str
    contact_name: str = ""
    email: str = ""
    phone: str = ""
    website: str = ""
    industry: str = ""
    stage: str = "new"
    score: int = 50
    notes: str = ""
    follow_up_at: str = ""


class AnalyzeUrlRequest(BaseModel):
    url: str
    lead_id: str = ""


class DraftRequest(BaseModel):
    lead_id: str = ""
    draft_id: str = ""
    to_email: str
    subject: str
    body: str


class ClientSecretRequest(BaseModel):
    raw_json: str


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(WEB_DIR / "index.html")


@app.get("/api/health")
async def api_health() -> dict[str, Any]:
    settings = load_settings()
    gw_status = await check_gateway_health(settings)
    return {
        "app": "ok",
        "base_url": settings.base_url,
        "model": settings.model,
        "workspace": settings.workspace,
        "gateway": gw_status,
    }


@app.post("/api/gateway/setup")
async def api_gateway_setup() -> dict[str, Any]:
    script = BASE_DIR / "setup_freellmapi.ps1"
    if not script.exists():
        script = RESOURCE_DIR / "setup_freellmapi.ps1"
    if not script.exists():
        raise HTTPException(status_code=404, detail="setup_freellmapi.ps1 not found")
    subprocess.Popen(
        ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=win_no_window_flags(),
    )
    return {"ok": True, "message": "FreeLLMAPI background setup started."}


@app.get("/api/settings")
async def api_get_settings() -> dict[str, Any]:
    return load_settings().public_dict()


@app.post("/api/settings")
async def api_save_settings(payload: SettingsUpdateRequest) -> dict[str, Any]:
    current = load_settings()
    data = current.model_dump()
    incoming = payload.model_dump(exclude_none=True)
    # Keep existing key if incoming api_key is blank or masked preview
    new_key = incoming.get("api_key")
    if new_key is not None:
        if not new_key.strip() or "..." in new_key:
            incoming.pop("api_key")
    data.update(incoming)
    saved = save_settings(AgentSettings(**data))
    log_audit("user", "update_settings", "settings.json", "ok")
    return {"ok": True, "settings": saved.public_dict()}


@app.get("/api/presets")
async def api_presets() -> dict[str, str]:
    return PRESET_PROMPTS


@app.get("/api/agents")
async def api_agents() -> dict[str, Any]:
    return {"agents": list_agent_roles()}


# --- Sessions ---
@app.get("/api/sessions")
async def api_list_sessions() -> dict[str, Any]:
    return {"sessions": list_sessions()}


@app.post("/api/sessions")
async def api_create_session(req: CreateSessionRequest) -> dict[str, Any]:
    return {"session": create_session(req.title)}


@app.get("/api/sessions/{session_id}")
async def api_get_session(session_id: str) -> dict[str, Any]:
    return {"session": load_session(session_id)}


@app.delete("/api/sessions/{session_id}")
async def api_delete_session(session_id: str) -> dict[str, Any]:
    return {"ok": delete_session(session_id)}


# --- Chat / Execution ---
@app.post("/api/chat/stream")
async def api_chat_stream(req: ChatRequest) -> StreamingResponse:
    settings = load_settings()
    prev = ACTIVE_RUNS.get(req.session_id)
    if prev:
        prev.cancel()

    controller = RunController()
    ACTIVE_RUNS[req.session_id] = controller

    async def event_stream():
        try:
            async for event in run_with_agent(
                req.session_id,
                req.message,
                req.agent_role,
                settings,
                controller,
                team_mode=req.team_mode,
            ):
                yield f"data: {json.dumps(event)}\n\n"
        finally:
            if ACTIVE_RUNS.get(req.session_id) is controller:
                ACTIVE_RUNS.pop(req.session_id, None)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.post("/api/chat/stop")
async def api_chat_stop(req: SessionActionRequest) -> dict[str, Any]:
    controller = ACTIVE_RUNS.get(req.session_id)
    if controller:
        controller.cancel()
        return {"ok": True, "stopped": True}
    return {"ok": True, "stopped": False}


@app.post("/api/chat/pause")
async def api_chat_pause(req: SessionActionRequest) -> dict[str, Any]:
    controller = ACTIVE_RUNS.get(req.session_id)
    if controller:
        controller.pause()
        return {"ok": True, "paused": True}
    return {"ok": False, "paused": False}


@app.post("/api/chat/resume")
async def api_chat_resume(req: SessionActionRequest) -> dict[str, Any]:
    controller = ACTIVE_RUNS.get(req.session_id)
    if controller:
        controller.resume()
        return {"ok": True, "resumed": True}
    return {"ok": False, "resumed": False}


@app.post("/api/chat/approve")
async def api_chat_approve(req: ApprovalRequest) -> dict[str, Any]:
    controller = ACTIVE_RUNS.get(req.session_id)
    if not controller:
        return {"ok": False, "error": "No active run for session."}
    return {"ok": controller.resolve_approval(req.approval_id, req.approved)}


# --- Background Processes & Telemetry & 24/7 Task Queue ---
@app.get("/api/processes")
async def api_processes() -> dict[str, Any]:
    return tool_list_background_apps()


@app.post("/api/processes/{process_id}/stop")
async def api_stop_process(process_id: str) -> dict[str, Any]:
    return tool_stop_background_app({"process_id": process_id})


@app.get("/api/telemetry")
async def api_telemetry() -> dict[str, Any]:
    return get_system_telemetry()


@app.get("/api/tasks")
async def api_list_tasks() -> dict[str, Any]:
    return {"tasks": list_tasks()}


@app.post("/api/tasks")
async def api_create_task(req: TaskCreateRequest) -> dict[str, Any]:
    task = enqueue_task(req.title, req.prompt, req.agent_role, req.interval_sec, req.working_hours)
    log_audit("user", "enqueue_task", task["id"], "ok", {"title": task["title"]})
    return {"ok": True, "task": task}


@app.post("/api/tasks/{task_id}/pause")
async def api_pause_task(task_id: str) -> dict[str, Any]:
    return {"ok": True, "task": pause_task(task_id)}


@app.post("/api/tasks/{task_id}/resume")
async def api_resume_task(task_id: str) -> dict[str, Any]:
    return {"ok": True, "task": resume_task(task_id)}


@app.post("/api/tasks/{task_id}/cancel")
async def api_cancel_task(task_id: str) -> dict[str, Any]:
    return {"ok": True, "task": cancel_task(task_id)}


# --- Workspace & Developer IDE ---
def _build_tree(root: Path, base: Path, depth: int = 0) -> list[dict[str, Any]]:
    if depth > 4:
        return []
    nodes: list[dict[str, Any]] = []
    try:
        entries = sorted(root.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
    except Exception:
        return []
    for entry in entries[:150]:
        if entry.name in SKIP_DIRS:
            continue
        rel = str(entry.relative_to(base)).replace("\\", "/")
        if entry.is_dir():
            nodes.append({
                "name": entry.name,
                "type": "dir",
                "path": rel,
                "children": _build_tree(entry, base, depth + 1),
            })
        else:
            nodes.append({
                "name": entry.name,
                "type": "file",
                "path": rel,
                "size": entry.stat().st_size,
            })
    return nodes


@app.get("/api/workspace/files")
async def api_workspace_files() -> dict[str, Any]:
    settings = load_settings()
    ws = Path(settings.workspace)
    ws.mkdir(parents=True, exist_ok=True)
    items = []
    for entry in sorted(ws.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))[:100]:
        items.append({"name": entry.name, "type": "dir" if entry.is_dir() else "file", "path": str(entry)})
    return {"workspace": str(ws), "items": items}


@app.get("/api/workspace/tree")
async def api_workspace_tree() -> dict[str, Any]:
    settings = load_settings()
    ws = Path(settings.workspace).resolve()
    ws.mkdir(parents=True, exist_ok=True)
    return {"workspace": str(ws), "tree": _build_tree(ws, ws)}


@app.get("/api/workspace/file")
async def api_read_workspace_file(path: str = Query(...)) -> dict[str, Any]:
    settings = load_settings()
    if not is_path_authorized(path, settings.workspace, settings.authorized_dirs):
        raise HTTPException(status_code=403, detail="Path outside authorized directories")
    target = resolve_path(path, settings.workspace)
    if not target.exists() or not target.is_file():
        raise HTTPException(status_code=404, detail="File not found")
    if target.stat().st_size > 2_000_000:
        raise HTTPException(status_code=413, detail="File exceeds 2MB editor limit")
    return {
        "ok": True,
        "path": str(target),
        "content": target.read_text(encoding="utf-8", errors="replace"),
    }


@app.post("/api/workspace/file")
async def api_save_workspace_file(req: SaveFileRequest) -> dict[str, Any]:
    settings = load_settings()
    if not is_path_authorized(req.path, settings.workspace, settings.authorized_dirs):
        raise HTTPException(status_code=403, detail="Path outside authorized directories")
    target = resolve_path(req.path, settings.workspace)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(req.content, encoding="utf-8")
    log_audit("user", "ide_save_file", str(target), "ok")
    return {"ok": True, "path": str(target)}


@app.post("/api/workspace/search")
async def api_search_workspace(req: SearchFilesRequest) -> dict[str, Any]:
    settings = load_settings()
    return await asyncio.to_thread(
        tool_search_files,
        args={"query": req.query, "path": req.path, "file_pattern": req.file_pattern},
        workspace=settings.workspace,
    )


@app.post("/api/workspace/git")
async def api_workspace_git(req: GitActionRequest) -> dict[str, Any]:
    settings = load_settings()
    return await asyncio.to_thread(
        tool_git_tool,
        args=req.model_dump(),
        workspace=settings.workspace,
    )


@app.post("/api/workspace/open")
async def api_open_workspace() -> dict[str, Any]:
    settings = load_settings()
    ws = Path(settings.workspace)
    ws.mkdir(parents=True, exist_ok=True)
    os.startfile(str(ws))
    return {"ok": True}


@app.get("/preview/{project}/{file_path:path}")
async def preview_workspace_site(project: str, file_path: str = "index.html") -> FileResponse:
    settings = load_settings()
    ws = Path(settings.workspace).resolve()
    target = (ws / project / (file_path or "index.html")).resolve()
    if ws not in target.parents or not target.exists() or not target.is_file():
        raise HTTPException(status_code=404, detail="Preview file not found")
    return FileResponse(target)


# --- Terminal ---
@app.post("/api/terminal/run")
async def api_terminal_run(req: TerminalRunRequest) -> dict[str, Any]:
    settings = load_settings()
    cmd = req.command.strip()
    if not cmd:
        return {"ok": False, "error": "Empty command"}
    log_audit("user", "terminal_run", cmd[:200], "ok")
    return await asyncio.to_thread(
        tool_run_command,
        args={"command": cmd, "cwd": req.cwd or settings.workspace, "timeout": 120},
        workspace=settings.workspace,
    )


@app.post("/api/terminal/launch")
async def api_terminal_launch() -> dict[str, Any]:
    bat = BASE_DIR / "Launch Terminal Agent.bat"
    if not bat.exists():
        raise HTTPException(status_code=404, detail="Launch Terminal Agent.bat not found")
    subprocess.Popen(
        ["cmd.exe", "/c", "start", "", str(bat)],
        cwd=str(BASE_DIR),
        creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0),
    )
    return {"ok": True, "launched": str(bat)}


# --- Memory ---
@app.get("/api/memory")
async def api_list_memory(scope: str = "", query: str = "", project: str = "") -> dict[str, Any]:
    return {"memories": list_memories(scope=scope, query=query, project=project)}


@app.post("/api/memory")
async def api_add_memory(req: MemoryCreateRequest) -> dict[str, Any]:
    return {"ok": True, "memory": add_memory(req.scope, req.title, req.content, req.tags, req.project)}


@app.put("/api/memory/{mem_id}")
async def api_update_memory(mem_id: str, req: MemoryCreateRequest) -> dict[str, Any]:
    updated = update_memory(mem_id, **req.model_dump())
    if not updated:
        raise HTTPException(status_code=404, detail="Memory not found")
    return {"ok": True, "memory": updated}


@app.delete("/api/memory/{mem_id}")
async def api_delete_memory(mem_id: str) -> dict[str, Any]:
    return {"ok": delete_memory(mem_id)}


# --- CRM & Business Development ---
@app.get("/api/crm/analytics")
async def api_crm_analytics() -> dict[str, Any]:
    return crm_analytics()


@app.get("/api/crm/leads")
async def api_crm_leads(stage: str = "", query: str = "") -> dict[str, Any]:
    return {"leads": list_leads(stage=stage, query=query)}


@app.post("/api/crm/leads")
async def api_crm_add_lead(req: LeadCreateRequest) -> dict[str, Any]:
    return {"ok": True, "lead": create_lead(req.model_dump())}


@app.put("/api/crm/leads/{lead_id}")
async def api_crm_update_lead(lead_id: str, req: dict[str, Any]) -> dict[str, Any]:
    updated = update_lead(lead_id, req)
    if not updated:
        raise HTTPException(status_code=404, detail="Lead not found")
    return {"ok": True, "lead": updated}


@app.delete("/api/crm/leads/{lead_id}")
async def api_crm_delete_lead(lead_id: str) -> dict[str, Any]:
    return {"ok": delete_lead(lead_id)}


@app.post("/api/crm/analyze-website")
async def api_crm_analyze(req: AnalyzeUrlRequest) -> dict[str, Any]:
    analysis = await asyncio.to_thread(analyze_public_website, req.url)
    if req.lead_id and analysis.get("ok"):
        update_lead(req.lead_id, {"analysis": analysis, "stage": "researched"})
    return analysis


@app.get("/api/crm/drafts")
async def api_crm_drafts() -> dict[str, Any]:
    return {"drafts": list_drafts()}


@app.post("/api/crm/drafts")
async def api_crm_create_draft(req: DraftRequest) -> dict[str, Any]:
    draft = create_outreach_draft(req.to_email, req.subject, req.body, req.lead_id)
    return {"ok": True, "draft": draft}


# --- Gmail OAuth Integration ---
@app.get("/api/gmail/status")
async def api_gmail_status() -> dict[str, Any]:
    return await asyncio.to_thread(gmail_status)


@app.post("/api/gmail/client-secret")
async def api_gmail_secret(req: ClientSecretRequest) -> dict[str, Any]:
    try:
        return save_client_secret_json(req.raw_json)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/gmail/connect")
async def api_gmail_connect() -> dict[str, Any]:
    return await asyncio.to_thread(start_oauth_connect)


@app.post("/api/gmail/disconnect")
async def api_gmail_disconnect() -> dict[str, Any]:
    return disconnect_gmail()


@app.get("/api/gmail/messages")
async def api_gmail_messages(query: str = "in:inbox", max_results: int = 15) -> dict[str, Any]:
    return await asyncio.to_thread(search_gmail, query, max_results)


@app.post("/api/gmail/draft")
async def api_gmail_draft(req: DraftRequest) -> dict[str, Any]:
    res = await asyncio.to_thread(create_gmail_draft, req.to_email, req.subject, req.body)
    if res.get("ok") and req.draft_id:
        mark_draft_sent(req.draft_id, status="gmail_draft", gmail_id=res.get("gmail_draft_id", ""))
    return res


@app.post("/api/gmail/send")
async def api_gmail_send(req: DraftRequest) -> dict[str, Any]:
    log_audit("user", "gmail_send", req.to_email, "approved", {"subject": req.subject})
    res = await asyncio.to_thread(send_gmail_message, req.to_email, req.subject, req.body)
    if res.get("ok") and req.draft_id:
        mark_draft_sent(req.draft_id, status="sent", gmail_id=res.get("gmail_message_id", ""))
    return res


# --- Security & Audit ---
@app.get("/api/audit")
async def api_audit_logs(limit: int = 120) -> dict[str, Any]:
    return {"logs": list_audit_logs(limit)}


# --- Real-Time Female Voice (Windows SAPI Fallback) ---
@app.get("/api/voice/voices")
async def api_voice_list() -> dict[str, Any]:
    return {"voices": await asyncio.to_thread(list_system_voices)}


@app.post("/api/voice/speak")
async def api_voice_speak(req: VoiceSpeakRequest) -> dict[str, Any]:
    return await asyncio.to_thread(speak_female, req.text, req.rate, req.voice_name)


@app.post("/api/voice/stop")
async def api_voice_stop() -> dict[str, Any]:
    return stop_speaking()


# --- Lyra Personality & Modes ---
@app.get("/api/personality")
async def api_get_personality() -> dict[str, Any]:
    return load_personality()


@app.post("/api/personality")
async def api_save_personality(payload: dict[str, Any]) -> dict[str, Any]:
    saved = save_personality(payload)
    log_audit("user", "update_personality", str(saved.get("mode", "general")), "ok")
    return {"ok": True, "personality": saved}


# --- Visual Automation Workflows ---
@app.get("/api/workflows")
async def api_list_workflows() -> dict[str, Any]:
    return {"workflows": list_workflows()}


@app.post("/api/workflows/from-nl")
async def api_create_workflow_nl(req: WorkflowNlRequest) -> dict[str, Any]:
    wf = create_workflow_from_nl(req.instruction)
    log_audit("user", "create_workflow", wf.get("name", ""), "ok")
    return {"ok": True, "workflow": wf}


@app.post("/api/workflows/{wf_id}/toggle")
async def api_toggle_workflow(wf_id: str, req: WorkflowToggleRequest) -> dict[str, Any]:
    wf = set_workflow_enabled(wf_id, req.enabled)
    if not wf:
        raise HTTPException(status_code=404, detail="Workflow not found")
    log_audit("user", "toggle_workflow", wf["name"], "enabled" if req.enabled else "disabled")
    return {"ok": True, "workflow": wf}


@app.post("/api/workflows/{wf_id}/run")
async def api_run_workflow_now(wf_id: str) -> dict[str, Any]:
    wf = get_workflow(wf_id)
    if not wf:
        raise HTTPException(status_code=404, detail="Workflow not found")
    task = enqueue_task(
        title=f"Workflow: {wf['name']}",
        prompt=wf["description"],
        agent_role="orchestrator",
    )
    record_workflow_run(wf_id, "queued", f"Queued background task {task['id']}")
    return {"ok": True, "task": task, "workflow": get_workflow(wf_id)}


@app.delete("/api/workflows/{wf_id}")
async def api_delete_workflow(wf_id: str) -> dict[str, Any]:
    return {"ok": delete_workflow(wf_id)}


# --- Media & Quick Desktop App Launching ---
@app.post("/api/media/control")
async def api_media_control(req: MediaControlRequest) -> dict[str, Any]:
    return await asyncio.to_thread(tool_media_control, args={"action": req.action})


@app.post("/api/apps/open")
async def api_open_desktop_app(req: LaunchAppRequest) -> dict[str, Any]:
    allowed = {
        "code": "code",
        "vscode": "code",
        "explorer": "explorer.exe",
        "notepad": "notepad.exe",
        "terminal": "wt.exe",
        "powershell": "powershell.exe",
        "cmd": "cmd.exe",
        "chrome": "chrome",
        "browser": "https://www.google.com",
    }
    target = allowed.get(req.target.lower().strip())
    if not target:
        raise HTTPException(status_code=400, detail="Unknown app preset")
    if target.startswith("http"):
        import webbrowser

        webbrowser.open(target)
    else:
        is_shell = req.target.lower().strip() in ("terminal", "powershell", "cmd")
        flags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0) if is_shell else win_no_window_flags()
        subprocess.Popen(["cmd.exe", "/c", "start", "", target], shell=False, creationflags=flags)
    log_audit("user", "open_app", req.target, "ok")
    return {"ok": True, "opened": req.target}


# --- One-Click Windows PC Installer & Single-File Bundle ---
@app.get("/api/install/status")
async def api_install_status() -> dict[str, Any]:
    return await asyncio.to_thread(get_install_status)


@app.post("/api/install/pc")
async def api_install_pc(req: PcInstallRequest | None = None) -> dict[str, Any]:
    startup = bool(req.run_at_startup) if req else False
    res = await asyncio.to_thread(install_on_windows, run_at_startup=startup)
    log_audit("user", "install_pc", res.get("install_dir", ""), "ok" if res.get("ok") else "failed")
    return res


@app.post("/api/install/export-bat")
async def api_export_installer_bat() -> dict[str, Any]:
    res = await asyncio.to_thread(export_installer_to_desktop)
    log_audit("user", "export_installer_bat", res.get("path", ""), "ok")
    return res


@app.get("/api/install/download")
async def api_download_installer_bat():
    bat_path = await asyncio.to_thread(sync_installer_file)
    return FileResponse(
        bat_path,
        filename=bat_path.name,
        media_type="application/octet-stream",
    )


@app.post("/api/install/uninstall")
async def api_uninstall_pc() -> dict[str, Any]:
    res = await asyncio.to_thread(uninstall_from_windows)
    log_audit("user", "uninstall_pc", "LYRA.lnk", "ok")
    return res


@app.get("/api/install/check-update")
async def api_check_update() -> dict[str, Any]:
    return await asyncio.to_thread(check_github_update)


@app.post("/api/install/update")
async def api_run_github_update() -> dict[str, Any]:
    res = await asyncio.to_thread(launch_github_updater)
    log_audit("user", "github_update", str(res.get("target_tag", "latest")), "ok" if res.get("ok") else "failed")
    return res


@app.get("/api/runtime/status")
async def api_runtime_status(request: Request) -> dict[str, Any]:
    req_port = request.url.port
    return await asyncio.to_thread(get_runtime_status, req_port)


@app.post("/api/runtime/toggle")
async def api_runtime_toggle(req: RuntimeToggleRequest, request: Request) -> dict[str, Any]:
    req_port = request.url.port
    res = await asyncio.to_thread(toggle_runtime_variant, req.variant, req.action, req_port)
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("error", "Toggle failed"))
    log_audit("user", f"runtime_{req.action}", req.variant, "ok")
    if res.get("self_shutdown"):
        import threading as _th

        _th.Timer(0.45, os._exit, args=(0,)).start()
    return res


# --- Unified Connections Hub & AI Readiness ---
@app.get("/api/connections")
async def api_connections_status() -> dict[str, Any]:
    from app.browser_inspector import browser_state
    from app.voice_service import public_voice_config

    settings = load_settings()
    gw, gmail, bstate, inst = await asyncio.gather(
        check_gateway_health(settings),
        asyncio.to_thread(gmail_status),
        asyncio.to_thread(browser_state),
        asyncio.to_thread(get_install_status),
    )
    vcfg = public_voice_config()
    return {
        "ok": True,
        "connections": {
            "freellmapi": {
                "name": "FreeLLMAPI Gateway",
                "connected": bool(gw.get("connected")),
                "base_url": settings.base_url,
                "model": settings.model,
                "models_count": len(gw.get("models") or []),
                "has_key": bool(settings.api_key),
            },
            "elevenlabs": {
                "name": "ElevenLabs Voice",
                "connected": bool(vcfg.get("has_elevenlabs_key")),
                "voice_id": vcfg.get("elevenlabs_voice_id", ""),
                "voice_name": vcfg.get("elevenlabs_voice_name", ""),
                "model_id": vcfg.get("elevenlabs_model_id", ""),
                "last_status": vcfg.get("last_voice_status") or {},
            },
            "gmail": {
                "name": "Gmail OAuth",
                "connected": bool(gmail.get("connected")),
                "has_client_secret": bool(gmail.get("has_client_secret")),
                "email": gmail.get("email", ""),
            },
            "browser": {
                "name": "Chromium Inspector",
                "connected": bool(bstate.get("chromium_path") or bstate.get("active")),
                "chromium_path": bstate.get("chromium_path", ""),
                "active": bool(bstate.get("active")),
            },
            "windows_desktop": {
                "name": "Windows Desktop & Workspace",
                "connected": bool(inst.get("installed") or inst.get("desktop_shortcut_exists")),
                "workspace": settings.workspace,
                "install_dir": inst.get("install_dir", ""),
                "desktop_shortcut_exists": bool(inst.get("desktop_shortcut_exists")),
            },
        },
    }


@app.post("/api/connections/freellmapi/launch")
async def api_launch_freellmapi() -> dict[str, Any]:
    script = BASE_DIR / "setup_freellmapi.ps1"
    if not script.exists():
        script = RESOURCE_DIR / "setup_freellmapi.ps1"
    if not script.exists():
        raise HTTPException(status_code=404, detail="setup_freellmapi.ps1 not found")
    subprocess.Popen(
        ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=win_no_window_flags(),
    )
    log_audit("user", "launch_freellmapi", str(script), "ok")
    return {"ok": True, "message": "Launching / installing FreeLLMAPI Desktop gateway..."}
