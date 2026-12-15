"""Native Windows Desktop Application Launcher (PyWebView + PyInstaller Safe)."""

from __future__ import annotations

import argparse
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

import uvicorn

from app.config import BASE_DIR, LOGS_DIR, load_settings, win_no_window_flags
from app.server import app


def _setup_windowed_stdio(mode: str = "desktop") -> None:
    """Prevent Uvicorn/Python crashes in PyInstaller --windowed mode where stdout/stderr are None."""
    log_name = "localhost_server.log" if mode == "server" else "desktop_app.log"
    log_file = LOGS_DIR / log_name
    if sys.stdout is None:
        sys.stdout = log_file.open("a", encoding="utf-8", errors="replace")
    if sys.stderr is None:
        sys.stderr = log_file.open("a", encoding="utf-8", errors="replace")


def _open_url_in_browser(url: str) -> None:
    """Open Localhost Server URL in Google Chrome when available, else system default browser."""
    chrome_candidates = [
        Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "Google" / "Chrome" / "Application" / "chrome.exe",
        Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")) / "Google" / "Chrome" / "Application" / "chrome.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Google" / "Chrome" / "Application" / "chrome.exe",
    ]
    for chrome in chrome_candidates:
        try:
            if chrome.exists():
                subprocess.Popen(
                    [str(chrome), url],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=win_no_window_flags(),
                )
                return
        except Exception:
            pass
    import webbrowser

    webbrowser.open(url)


def resolve_runtime_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse --desktop / --server flags with separate default ports (8765 vs 8766)."""
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--server", action="store_true", help="Run standalone Localhost Server (:8766) without desktop window")
    parser.add_argument("--desktop", action="store_true", help="Run native Frameless Desktop App (:8765)")
    parser.add_argument("--mode", choices=["desktop", "server"], default="")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--no-browser", action="store_true")
    args, _ = parser.parse_known_args(argv)
    mode = args.mode or ("server" if args.server else "desktop")
    default_port = int(os.getenv("AGENT_SERVER_PORT", "8766")) if mode == "server" else int(os.getenv("AGENT_PORT", "8765"))
    args.mode = mode
    args.port = args.port or default_port
    return args


def _port_in_use(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex((host, port)) == 0


def _ensure_freellmapi_running() -> None:
    """Start bundled FreeLLMAPI Desktop if neither port 31415 nor 3001 responds."""
    for url in ("http://127.0.0.1:31415/v1/models", "http://localhost:3001/v1/models"):
        try:
            urllib.request.urlopen(url, timeout=1)
            return
        except Exception:
            pass
    exe = BASE_DIR / "freellmapi-desktop" / "FreeLLMAPI.exe"
    if exe.exists():
        subprocess.Popen([str(exe)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=win_no_window_flags())


class DesktopBridge:
    """Native OS actions exposed to the PyWebView frontend via window.pywebview.api."""

    def __init__(self) -> None:
        self._window = None
        self._maximized = False
        self._fullscreen = False

    def attach(self, window) -> None:
        self._window = window

    def is_desktop(self) -> bool:
        return True

    def minimize(self) -> None:
        if self._window:
            self._window.minimize()

    def toggle_maximize(self) -> bool:
        if not self._window:
            return False
        if self._fullscreen:
            self._window.toggle_fullscreen()
            self._fullscreen = False
        if self._maximized:
            self._window.restore()
            self._maximized = False
        else:
            self._window.maximize()
            self._maximized = True
        return self._maximized

    def toggle_fullscreen(self) -> bool:
        if not self._window:
            return False
        self._window.toggle_fullscreen()
        self._fullscreen = not self._fullscreen
        return self._fullscreen

    def close(self) -> None:
        if self._window:
            self._window.destroy()

    def pick_folder(self) -> str | None:
        if not self._window:
            return None
        import webview

        result = self._window.create_file_dialog(webview.FOLDER_DIALOG)
        if result and len(result) > 0:
            return str(result[0])
        return None

    def pick_file(self) -> str | None:
        if not self._window:
            return None
        import webview

        result = self._window.create_file_dialog(webview.OPEN_DIALOG)
        if result and len(result) > 0:
            return str(result[0])
        return None


def _hook_webview_mic_permission(win) -> None:
    """Attach official Edge WebView2 PermissionRequested handler for local 127.0.0.1 microphone prompts."""
    try:
        from System import Action  # type: ignore
        from Microsoft.Web.WebView2.Core import CoreWebView2PermissionKind, CoreWebView2PermissionState  # type: ignore
        from app.lyra2_routes import load_ui_prefs

        native = getattr(win, "native", None)
        if not native:
            return
        for _ in range(40):
            wv = getattr(native, "webview", None)
            core = getattr(wv, "CoreWebView2", None) if wv else None
            if core is not None:
                def _attach() -> None:
                    def _on_perm(_sender, args) -> None:
                        try:
                            if args.PermissionKind == CoreWebView2PermissionKind.Microphone and str(args.Uri).startswith("http://127.0.0.1:"):
                                allow = bool(load_ui_prefs().get("mic_enabled", True))
                                args.State = CoreWebView2PermissionState.Allow if allow else CoreWebView2PermissionState.Deny
                        except Exception:
                            pass

                    core.PermissionRequested += _on_perm

                wv.Invoke(Action(_attach))
                return
            time.sleep(0.1)
    except Exception:
        pass


def main() -> None:
    runtime = resolve_runtime_args()
    mode = runtime.mode
    port = runtime.port
    os.environ["LYRA_RUNTIME_MODE"] = mode
    os.environ["LYRA_RUNTIME_PORT"] = str(port)
    _setup_windowed_stdio(mode)

    url = f"http://127.0.0.1:{port}"
    load_settings()

    threading.Thread(target=_ensure_freellmapi_running, daemon=True).start()

    if mode == "server":
        if _port_in_use("127.0.0.1", port):
            if not runtime.no_browser:
                _open_url_in_browser(url)
            return

        if not runtime.no_browser:
            def _open_when_ready() -> None:
                for _ in range(40):
                    try:
                        urllib.request.urlopen(f"{url}/api/health", timeout=1)
                        _open_url_in_browser(url)
                        return
                    except Exception:
                        time.sleep(0.25)

            threading.Thread(target=_open_when_ready, daemon=True).start()

        uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning", log_config=None)
        return

    if not _port_in_use("127.0.0.1", port):
        threading.Thread(
            target=uvicorn.run,
            args=(app,),
            kwargs={"host": "127.0.0.1", "port": port, "log_level": "warning", "log_config": None},
            daemon=True,
        ).start()

        for _ in range(40):
            try:
                urllib.request.urlopen(f"{url}/api/health", timeout=1)
                break
            except Exception:
                time.sleep(0.25)

    try:
        import webview

        webview.settings["DRAG_REGION_DIRECT_TARGET_ONLY"] = True
        webview.settings["ALLOW_DOWNLOADS"] = True

        bridge = DesktopBridge()
        win = webview.create_window(
            "LYRA — Autonomous Desktop OS",
            url=url,
            js_api=bridge,
            width=1480,
            height=920,
            min_size=(1040, 680),
            frameless=True,
            resizable=True,
            easy_drag=False,
            background_color="#060608",
        )
        bridge.attach(win)
        webview.start(_hook_webview_mic_permission, win, debug=False)
    except Exception as exc:
        print(f"Native WebView2 unavailable ({exc}), opening browser...")
        _open_url_in_browser(url)
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
