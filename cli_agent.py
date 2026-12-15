"""Terminal-based PC AI Agent CLI (Claude Code / Antigravity style for Windows)."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from prompt_toolkit import PromptSession
from prompt_toolkit.history import FileHistory
from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel
from rich.table import Table

from app.agent import RunController, check_gateway_health, run_agent_turn
from app.config import BASE_DIR, DATA_DIR, PRESET_PROMPTS, AgentSettings, load_settings, save_settings
from app.sessions import create_session, list_sessions, load_session
from app.tools import tool_list_background_apps, tool_stop_background_app

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

console = Console()
HISTORY_FILE = DATA_DIR / "cli_history.txt"


def _find_freellmapi_exe() -> Path | None:
    candidates = list((BASE_DIR / "freellmapi-desktop").rglob("FreeLLMAPI.exe")) if (BASE_DIR / "freellmapi-desktop").exists() else []
    for p in [
        *candidates,
        Path(os.path.expandvars(r"%LOCALAPPDATA%\Programs\LYRA\freellmapi-desktop\FreeLLMAPI.exe")),
        Path(os.path.expandvars(r"%LOCALAPPDATA%\Programs\freellmapi\FreeLLMAPI.exe")),
        Path(os.path.expandvars(r"%LOCALAPPDATA%\Programs\FreeLLMAPI\FreeLLMAPI.exe")),
        Path(os.path.expandvars(r"%ProgramFiles%\FreeLLMAPI\FreeLLMAPI.exe")),
    ]:
        if p.exists():
            return p
    return None


async def _ensure_gateway_started(settings: AgentSettings) -> dict[str, Any]:
    gw = await check_gateway_health(settings)
    if gw.get("connected") or gw.get("status_code") in {401, 403}:
        return gw
    exe = _find_freellmapi_exe()
    if exe:
        console.print(f"[cyan]Starting local FreeLLMAPI ({exe.name})...[/]")
        subprocess.Popen([str(exe)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(12):
            await asyncio.sleep(1.0)
            gw = await check_gateway_health(settings)
            if gw.get("connected") or gw.get("status_code") in {401, 403}:
                return gw
    return gw


def _print_banner(settings: AgentSettings, gw: dict[str, Any], session_id: str) -> None:
    if gw.get("connected"):
        status_str = f"[bold green]CONNECTED[/] ({len(gw.get('models', []))} models)"
    elif gw.get("status_code") in {401, 403}:
        status_str = (
            "[bold yellow]GATEWAY RUNNING — KEY NOT AUTHORIZED (401)[/]\n"
            "              Add/copy your unified key in FreeLLMAPI window and run [cyan]/key freellmapi-...[/]"
        )
    else:
        status_str = "[bold yellow]OFFLINE[/] (type [cyan]/setup[/] to launch FreeLLMAPI or [cyan]/url <url>[/])"
    mode_str = "[bold green]FULL AUTO[/]" if settings.auto_approve else "[bold yellow]CONFIRM RISKY[/]"
    body = (
        f"[bold white]FreeLLMAPI:[/] {status_str}\n"
        f"[bold white]Endpoint:[/]   [cyan]{settings.base_url}[/]\n"
        f"[bold white]Model:[/]      [magenta]{settings.model}[/]  |  [bold white]Mode:[/] {mode_str}  |  [bold white]Preset:[/] {settings.preset}\n"
        f"[bold white]Workspace:[/]  [dim]{settings.workspace}[/]\n"
        f"[bold white]Session:[/]    [dim]{session_id}[/]\n\n"
        f"[dim]Commands: /help  /setup  /model  /url  /ws  /auto  /preset  /apps  /new  /exit[/]"
    )
    console.print(Panel(body, title="[bold cyan]⚡ PC AI Agent Terminal[/]", border_style="cyan"))


def _print_help() -> None:
    table = Table(title="Slash Commands", border_style="blue")
    table.add_column("Command", style="cyan", no_wrap=True)
    table.add_column("Description", style="white")
    rows = [
        ("/help", "Show this help message"),
        ("/setup", "Launch FreeLLMAPI local installer/starter (PowerShell)"),
        ("/status", "Re-check FreeLLMAPI connection and models"),
        ("/model [name]", "Switch model (e.g. auto, auto:smart, auto:fast) or list models"),
        ("/url <base_url>", "Set FreeLLMAPI base URL (default http://localhost:3001/v1)"),
        ("/key <api_key>", "Set FreeLLMAPI API key"),
        ("/ws <folder>", "Change active PC workspace folder"),
        ("/auto", "Toggle Full Auto execution vs confirmation on risky actions"),
        ("/preset <name>", f"Switch prompt preset ({', '.join(PRESET_PROMPTS.keys())})"),
        ("/apps", "List running background servers/apps started by the agent"),
        ("/stopapp <id>", "Stop a background app by ID"),
        ("/new", "Start a new conversation session"),
        ("/sessions", "List recent sessions"),
        ("/load <id>", "Load a previous session by ID"),
        ("/exit", "Exit the terminal agent"),
    ]
    for cmd, desc in rows:
        table.add_row(cmd, desc)
    console.print(table)


async def _run_turn(session_id: str, prompt: str, settings: AgentSettings) -> None:
    controller = RunController()
    routed_via = None

    with console.status("[cyan]Connecting to FreeLLMAPI...[/]", spinner="dots") as status:
        try:
            async for ev in run_agent_turn(session_id, prompt, settings, controller):
                etype = ev.get("type")
                if etype == "status":
                    msg = ev.get("message", "Working...")
                    suffix = f" [dim](via {routed_via})[/]" if routed_via else ""
                    status.update(f"[cyan]{msg}[/]{suffix}")
                elif etype == "routed_via":
                    routed_via = ev.get("provider")
                elif etype == "tool_call":
                    status.stop()
                    args_str = json.dumps(ev.get("arguments", {}), indent=2)
                    if len(args_str) > 500:
                        args_str = args_str[:500] + "\n..."
                    console.print(
                        Panel(
                            f"[dim]{args_str}[/]",
                            title=f"[bold yellow]🔧 {ev.get('name')}[/]",
                            border_style="yellow",
                        )
                    )
                    status.start()
                elif etype == "approval_required":
                    status.stop()
                    console.print(
                        Panel(
                            json.dumps(ev.get("arguments", {}), indent=2),
                            title=f"[bold red]⚠ Approval Required: {ev.get('name')}[/]",
                            border_style="red",
                        )
                    )
                    ans = console.input("[bold yellow]Approve action? [y/N]: [/]").strip().lower()
                    controller.resolve_approval(ev["approval_id"], ans in {"y", "yes"})
                    status.start()
                elif etype == "tool_result":
                    status.stop()
                    res = ev.get("result") or {}
                    ok = res.get("ok", True) is not False
                    preview = json.dumps(res, indent=2)
                    if len(preview) > 900:
                        preview = preview[:900] + "\n... [truncated]"
                    style = "green" if ok else "red"
                    tag = "✓" if ok else "✗"
                    console.print(
                        Panel(
                            f"[dim]{preview}[/]",
                            title=f"[{style}]{tag} {ev.get('name')} result[/]",
                            border_style=style,
                        )
                    )
                    status.start()
                elif etype == "assistant_message":
                    status.stop()
                    header = f"[dim]via {ev.get('routed_via')}[/]\n" if ev.get("routed_via") else ""
                    if header:
                        console.print(header, end="")
                    console.print(
                        Panel(
                            Markdown(ev.get("content") or ""),
                            title="[bold green]⚡ Agent[/]",
                            border_style="green",
                        )
                    )
                    status.start()
                elif etype in {"error", "cancelled"}:
                    status.stop()
                    console.print(Panel(str(ev.get("message")), title="[bold red]Error[/]", border_style="red"))
                    status.start()
        except KeyboardInterrupt:
            controller.cancel()
            console.print("\n[bold yellow]Stopped current task.[/]")


async def _handle_slash(raw: str, settings: AgentSettings, session_id: str) -> tuple[AgentSettings, str, bool]:
    parts = raw.strip().split(maxsplit=1)
    cmd = parts[0].lower()
    arg = parts[1].strip() if len(parts) > 1 else ""

    if cmd in {"/exit", "/quit", "/q"}:
        return settings, session_id, True

    if cmd == "/help":
        _print_help()
    elif cmd == "/setup":
        script = BASE_DIR / "setup_freellmapi.ps1"
        subprocess.Popen(
            ["powershell.exe", "-NoExit", "-ExecutionPolicy", "Bypass", "-File", str(script)],
            creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0),
        )
        console.print("[green]Launched setup_freellmapi.ps1 in a new PowerShell window.[/]")
    elif cmd == "/status":
        gw = await check_gateway_health(settings)
        _print_banner(settings, gw, session_id)
    elif cmd == "/model":
        if not arg:
            gw = await check_gateway_health(settings)
            models = gw.get("models", [])
            console.print(f"[bold]Current model:[/] {settings.model}")
            console.print("[bold]Smart routing:[/] auto, auto:smart, auto:fast, auto:balanced, auto:reliable")
            if models:
                console.print(f"[bold]Gateway models ({len(models)}):[/] {', '.join(models[:30])}")
        else:
            settings.model = arg
            save_settings(settings)
            console.print(f"[green]Model set to:[/] {settings.model}")
    elif cmd == "/url":
        if arg:
            settings.base_url = arg
            save_settings(settings)
            console.print(f"[green]Base URL updated to:[/] {settings.base_url}")
        else:
            console.print(f"Current Base URL: {settings.base_url}")
    elif cmd == "/key":
        if arg:
            settings.api_key = arg
            save_settings(settings)
            console.print("[green]API key updated and saved.[/]")
        else:
            console.print("Usage: /key freellmapi-...")
    elif cmd == "/ws":
        if arg:
            target = Path(os.path.expandvars(os.path.expanduser(arg))).resolve()
            target.mkdir(parents=True, exist_ok=True)
            settings.workspace = str(target)
            save_settings(settings)
            console.print(f"[green]Workspace changed to:[/] {settings.workspace}")
        else:
            console.print(f"Current Workspace: {settings.workspace}")
    elif cmd == "/auto":
        settings.auto_approve = not settings.auto_approve
        save_settings(settings)
        console.print(f"[green]Full Auto Mode:[/] {'ON' if settings.auto_approve else 'OFF (ask approval)'}")
    elif cmd == "/preset":
        if arg in PRESET_PROMPTS:
            settings.preset = arg
            settings.system_prompt = PRESET_PROMPTS[arg]
            save_settings(settings)
            console.print(f"[green]Preset switched to:[/] {arg}")
        else:
            console.print(f"Available presets: {', '.join(PRESET_PROMPTS.keys())}")
    elif cmd == "/apps":
        res = tool_list_background_apps()
        procs = res.get("processes", [])
        if not procs:
            console.print("[dim]No running background apps.[/]")
        else:
            for p in procs:
                console.print(f"• [cyan]{p['id']}[/] | {p['name']} | pid={p['pid']} | running={p['running']} | {p['command']}")
    elif cmd == "/stopapp":
        if arg:
            console.print(tool_stop_background_app({"process_id": arg}))
        else:
            console.print("Usage: /stopapp <process_id>")
    elif cmd == "/new":
        sess = create_session("Terminal Task")
        session_id = sess["id"]
        console.print(f"[green]Started new session:[/] {session_id}")
    elif cmd == "/sessions":
        for s in list_sessions()[:15]:
            console.print(f"• [cyan]{s['id']}[/] — {s['title']} ({s['message_count']} msgs)")
    elif cmd == "/load":
        if arg:
            sess = load_session(arg)
            session_id = sess["id"]
            console.print(f"[green]Loaded session:[/] {session_id} ({sess.get('title')})")
        else:
            console.print("Usage: /load <session_id>")
    else:
        console.print(f"[yellow]Unknown command: {cmd}. Type /help for options.[/]")

    return settings, session_id, False


async def main_async(one_shot_prompt: str | None = None, workspace_override: str | None = None) -> int:
    settings = load_settings()
    if workspace_override:
        ws = Path(workspace_override).resolve()
        ws.mkdir(parents=True, exist_ok=True)
        settings.workspace = str(ws)
        save_settings(settings)

    sessions = list_sessions()
    session_id = sessions[0]["id"] if sessions else create_session("Terminal Task")["id"]

    if one_shot_prompt:
        await _run_turn(session_id, one_shot_prompt, settings)
        return 0

    gw = await _ensure_gateway_started(settings)
    _print_banner(settings, gw, session_id)

    prompt_session: PromptSession[str] | None = None
    if sys.stdin.isatty():
        prompt_session = PromptSession(history=FileHistory(str(HISTORY_FILE)))

    while True:
        try:
            if prompt_session:
                user_text = await prompt_session.prompt_async("\nYou > ")
            else:
                user_text = input("\nYou > ")
        except (EOFError, KeyboardInterrupt):
            console.print("\n[dim]Bye![/]")
            break

        user_text = user_text.strip()
        if not user_text:
            continue

        if user_text.startswith("/"):
            settings, session_id, should_exit = await _handle_slash(user_text, settings, session_id)
            if should_exit:
                break
            continue

        await _run_turn(session_id, user_text, settings)

    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Terminal-based PC AI Agent powered by FreeLLMAPI")
    parser.add_argument("--prompt", "-p", help="Run a single prompt and exit")
    parser.add_argument("--workspace", "-w", help="Override workspace directory")
    args = parser.parse_args()
    raise SystemExit(asyncio.run(main_async(args.prompt, args.workspace)))


if __name__ == "__main__":
    main()
