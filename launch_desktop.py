"""Native Windows Desktop Application Launcher (PyWebView + PyInstaller Safe)."""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import threading
import time
import urllib.request

import uvicorn

from app.config import BASE_DIR, LOGS_DIR, load_settings
from app.server import app


def _setup_windowed_stdio() -> None:
    """Prevent Uvicorn/Python crashes in PyInstaller --windowed mode where stdout/stderr are None."""
    log_file = LOGS_DIR / "desktop_app.log"
    if sys.stdout is None:
        sys.stdout = log_file.open("a", encoding="utf-8", errors="replace")
    if sys.stderr is None:
        sys.stderr = log_file.open("a", encoding="utf-8", errors="replace")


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
        subprocess.Popen([str(exe)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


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


def main() -> None:
    _setup_windowed_stdio()
    port = int(os.getenv("AGENT_PORT", "8765"))
    url = f"http://127.0.0.1:{port}"
    load_settings()

    threading.Thread(target=_ensure_freellmapi_running, daemon=True).start()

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
        webview.start(debug=False)
    except Exception as exc:
        print(f"Native WebView2 unavailable ({exc}), opening browser...")
        import webbrowser

        webbrowser.open(url)
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
