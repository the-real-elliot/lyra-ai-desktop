"""In-Built Playwright Chromium Browser & Visual/DOM Inspection Engine for LYRA."""

from __future__ import annotations

import queue
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from app.config import BASE_DIR


SCREENSHOTS_DIR = BASE_DIR / "data" / "screenshots"

CHROME_PATHS = (
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
)


def _find_chromium_executable() -> str | None:
    for p in CHROME_PATHS:
        if Path(p).exists():
            return p
    return None


class _BrowserWorker:
    """Single-thread Playwright session actor (sync API pinned cleanly to one worker thread)."""

    def __init__(self) -> None:
        self._q: queue.Queue[tuple[Any, queue.Queue[Any]]] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._pw = None
        self._browser = None
        self._context = None
        self._page = None
        self._console_errors: list[str] = []
        self._console_warnings: list[str] = []
        self._page_errors: list[str] = []
        self._failed_requests: list[dict[str, Any]] = []
        self._viewport_mode = "desktop"

    def _ensure_thread(self) -> None:
        with self._lock:
            if self._thread and self._thread.is_alive():
                return
            self._thread = threading.Thread(target=self._run_loop, daemon=True, name="lyra-browser-actor")
            self._thread.start()

    def _run_loop(self) -> None:
        while True:
            fn, reply_q = self._q.get()
            try:
                res = fn()
                reply_q.put((True, res))
            except Exception as exc:
                reply_q.put((False, str(exc)))

    def call(self, fn: Any, timeout: float = 35.0) -> dict[str, Any]:
        self._ensure_thread()
        reply_q: queue.Queue[Any] = queue.Queue(maxsize=1)
        self._q.put((fn, reply_q))
        ok, val = reply_q.get(timeout=timeout)
        if not ok:
            return {"ok": False, "error": str(val)}
        return val if isinstance(val, dict) else {"ok": True, "result": val}

    def _reset_page_logs(self) -> None:
        self._console_errors.clear()
        self._console_warnings.clear()
        self._page_errors.clear()
        self._failed_requests.clear()

    def _ensure_page(self) -> Any:
        if self._page is not None:
            return self._page
        from playwright.sync_api import sync_playwright

        self._pw = sync_playwright().start()
        exe = _find_chromium_executable()
        launch_kwargs: dict[str, Any] = {
            "headless": True,
            "args": ["--disable-gpu-sandbox", "--no-first-run"],
        }
        if exe:
            launch_kwargs["executable_path"] = exe
        self._browser = self._pw.chromium.launch(**launch_kwargs)
        self._context = self._browser.new_context(viewport={"width": 1440, "height": 900})
        self._page = self._context.new_page()

        def on_console(msg: Any) -> None:
            if msg.type == "error":
                self._console_errors.append(msg.text[:300])
            elif msg.type == "warning":
                self._console_warnings.append(msg.text[:250])

        def on_pageerror(err: Any) -> None:
            self._page_errors.append(str(err)[:300])

        def on_response(resp: Any) -> None:
            if resp.status >= 400:
                self._failed_requests.append({"url": resp.url[:240], "status": resp.status})

        self._page.on("console", on_console)
        self._page.on("pageerror", on_pageerror)
        self._page.on("response", on_response)
        return self._page

    def _capture_shot(self, prefix: str = "browser") -> dict[str, str]:
        SCREENSHOTS_DIR.mkdir(parents=True, exist_ok=True)
        latest_name = "browser_latest.png"
        hist_name = f"{prefix}_{uuid.uuid4().hex[:8]}.png"
        latest_path = SCREENSHOTS_DIR / latest_name
        hist_path = SCREENSHOTS_DIR / hist_name
        self._page.screenshot(path=str(hist_path), full_page=False)
        latest_path.write_bytes(hist_path.read_bytes())
        return {
            "screenshot_path": str(hist_path),
            "screenshot_url": f"/screenshots/{hist_name}?t={int(time.time()*1000)}",
            "latest_url": f"/screenshots/{latest_name}?t={int(time.time()*1000)}",
        }

    def _collect_dom_audit(self) -> dict[str, Any]:
        return self._page.evaluate(
            """() => {
              const imgs = Array.from(document.querySelectorAll('img')).filter(i => {
                const src = (i.getAttribute('src') || '').trim();
                return src.length > 0;
              });
              const brokenImages = imgs
                .filter(i => i.complete && i.naturalWidth === 0)
                .map(i => i.getAttribute('src') || i.alt || '(unnamed)');
              const missingAlt = imgs.filter(i => !i.hasAttribute('alt')).length;
              const overflowPx = Math.max(0, Math.round(document.documentElement.scrollWidth - window.innerWidth));
              const interactives = document.querySelectorAll('a, button, input, select, textarea').length;
              const headings = Array.from(document.querySelectorAll('h1, h2, h3')).map(h => h.innerText.trim()).filter(Boolean).slice(0, 12);
              const zeroButtons = Array.from(document.querySelectorAll('button, a'))
                .filter(el => {
                  const r = el.getBoundingClientRect();
                  const st = getComputedStyle(el);
                  const hiddenAncestor = el.closest('[hidden], .view-pane:not(.active), .subtab:not(.active)');
                  return !hiddenAncestor && el.offsetParent !== null && st.display !== 'none' && st.visibility !== 'hidden' && (r.width === 0 || r.height === 0) && (el.innerText || '').trim().length > 0;
                })
                .map(el => (el.innerText || el.tagName).trim().slice(0, 50));
              const bodyTextLen = (document.body?.innerText || '').trim().length;
              const hasCaptcha = Boolean(
                document.querySelector('iframe[src*="recaptcha"], iframe[src*="hcaptcha"], iframe[src*="turnstile"], .g-recaptcha, .h-captcha')
              );
              return {
                title: document.title || '',
                url: location.href,
                viewport: { width: window.innerWidth, height: window.innerHeight },
                image_count: imgs.length,
                broken_images: brokenImages,
                missing_alt_images: missingAlt,
                horizontal_overflow_px: overflowPx,
                interactive_count: interactives,
                zero_size_controls: zeroButtons,
                headings,
                body_text_chars: bodyTextLen,
                visible_text_preview: (document.body?.innerText || '').trim().slice(0, 1800),
                anti_bot_detected: hasCaptcha,
              };
            }"""
        )

    def navigate(self, url: str, mobile: bool = False) -> dict[str, Any]:
        page = self._ensure_page()
        target = (url or "").strip()
        if not target:
            return {"ok": False, "error": "URL is required."}
        if not target.startswith(("http://", "https://", "file://", "about:")):
            if target.startswith(("localhost", "127.0.0.1")):
                target = "http://" + target
            else:
                target = "https://" + target

        target_vp = {"width": 390, "height": 844} if mobile else {"width": 1440, "height": 900}
        self._viewport_mode = "mobile" if mobile else "desktop"
        page.set_viewport_size(target_vp)
        self._reset_page_logs()

        resp = page.goto(target, wait_until="domcontentloaded", timeout=22000)
        page.wait_for_timeout(450)
        status = resp.status if resp else 0
        shot = self._capture_shot("nav")
        audit = self._collect_dom_audit()
        return {
            "ok": True,
            "http_status": status,
            "viewport_mode": self._viewport_mode,
            "console_errors": list(self._console_errors),
            "console_warnings": list(self._console_warnings[:10]),
            "page_errors": list(self._page_errors),
            "failed_requests": list(self._failed_requests[:15]),
            **audit,
            **shot,
        }

    def inspect(self, url: str = "", check_mobile: bool = True) -> dict[str, Any]:
        page = self._ensure_page()
        if url.strip():
            desktop_res = self.navigate(url.strip(), mobile=False)
            if not desktop_res.get("ok"):
                return desktop_res
        else:
            page.set_viewport_size({"width": 1440, "height": 900})
            self._viewport_mode = "desktop"
            page.wait_for_timeout(200)
            shot = self._capture_shot("inspect")
            audit = self._collect_dom_audit()
            desktop_res = {
                "ok": True,
                "viewport_mode": "desktop",
                "console_errors": list(self._console_errors),
                "console_warnings": list(self._console_warnings[:10]),
                "page_errors": list(self._page_errors),
                "failed_requests": list(self._failed_requests[:15]),
                **audit,
                **shot,
            }

        issues: list[dict[str, str]] = []
        for err in desktop_res.get("console_errors", []):
            issues.append({"severity": "high", "kind": "console_error", "detail": err})
        for perr in desktop_res.get("page_errors", []):
            issues.append({"severity": "high", "kind": "page_error", "detail": perr})
        for req in desktop_res.get("failed_requests", []):
            issues.append({"severity": "medium", "kind": "http_error", "detail": f"{req['status']} {req['url']}"})
        for src in desktop_res.get("broken_images", []):
            issues.append({"severity": "high", "kind": "broken_image", "detail": f"Image failed to load: {src}"})
        if desktop_res.get("horizontal_overflow_px", 0) > 2:
            issues.append({"severity": "medium", "kind": "desktop_overflow", "detail": f"Horizontal overflow: {desktop_res['horizontal_overflow_px']}px"})
        if desktop_res.get("zero_size_controls"):
            issues.append({"severity": "medium", "kind": "zero_size_controls", "detail": ", ".join(desktop_res["zero_size_controls"][:5])})
        if desktop_res.get("anti_bot_detected"):
            issues.append({"severity": "blocked", "kind": "captcha_gate", "detail": "Anti-bot / CAPTCHA gate detected; stopping inspection rather than bypassing."})

        mobile_summary: dict[str, Any] | None = None
        if check_mobile and page.url and not page.url.startswith("about:"):
            page.set_viewport_size({"width": 390, "height": 844})
            page.wait_for_timeout(300)
            mob_audit = self._collect_dom_audit()
            mob_shot = self._capture_shot("inspect_mobile")
            if mob_audit.get("horizontal_overflow_px", 0) > 2:
                issues.append({"severity": "medium", "kind": "mobile_overflow", "detail": f"Mobile (390px) overflow: {mob_audit['horizontal_overflow_px']}px"})
            mobile_summary = {
                "horizontal_overflow_px": mob_audit.get("horizontal_overflow_px", 0),
                "screenshot_url": mob_shot["screenshot_url"],
                "screenshot_path": mob_shot["screenshot_path"],
            }
            page.set_viewport_size({"width": 1440, "height": 900})
            self._capture_shot("inspect_restore")

        desktop_res["mobile"] = mobile_summary
        desktop_res["issues"] = issues
        desktop_res["audit_passed"] = len([i for i in issues if i["severity"] in ("high", "blocked")]) == 0
        return desktop_res

    def click(self, selector: str = "", x: float | None = None, y: float | None = None) -> dict[str, Any]:
        page = self._ensure_page()
        if x is not None and y is not None:
            page.mouse.click(float(x), float(y))
        elif selector.strip():
            page.locator(selector.strip()).first.click(timeout=6000)
        else:
            return {"ok": False, "error": "Provide either CSS selector or (x, y) coordinates."}
        page.wait_for_timeout(350)
        shot = self._capture_shot("click")
        audit = self._collect_dom_audit()
        return {
            "ok": True,
            "console_errors": list(self._console_errors),
            "page_errors": list(self._page_errors),
            **audit,
            **shot,
        }

    def type_text(self, text: str, selector: str = "", press_enter: bool = True) -> dict[str, Any]:
        page = self._ensure_page()
        if selector.strip():
            loc = page.locator(selector.strip()).first
            loc.click(timeout=6000)
            loc.fill(text)
            if press_enter:
                loc.press("Enter")
        else:
            page.keyboard.type(text)
            if press_enter:
                page.keyboard.press("Enter")
        page.wait_for_timeout(350)
        shot = self._capture_shot("type")
        audit = self._collect_dom_audit()
        return {
            "ok": True,
            "console_errors": list(self._console_errors),
            "page_errors": list(self._page_errors),
            **audit,
            **shot,
        }

    def scroll(self, delta_y: int = 450) -> dict[str, Any]:
        page = self._ensure_page()
        page.mouse.wheel(0, int(delta_y))
        page.wait_for_timeout(250)
        shot = self._capture_shot("scroll")
        audit = self._collect_dom_audit()
        return {"ok": True, **audit, **shot}

    def back(self) -> dict[str, Any]:
        page = self._ensure_page()
        page.go_back(timeout=10000)
        page.wait_for_timeout(300)
        shot = self._capture_shot("back")
        audit = self._collect_dom_audit()
        return {"ok": True, **audit, **shot}

    def state(self) -> dict[str, Any]:
        if self._page is None:
            return {
                "ok": True,
                "active": False,
                "url": "",
                "title": "",
                "chromium_path": _find_chromium_executable() or "",
                "issues": [],
            }
        audit = self._collect_dom_audit()
        shot = self._capture_shot("state")
        return {
            "ok": True,
            "active": True,
            "chromium_path": _find_chromium_executable() or "",
            "console_errors": list(self._console_errors),
            "page_errors": list(self._page_errors),
            "failed_requests": list(self._failed_requests[:15]),
            **audit,
            **shot,
        }


_WORKER = _BrowserWorker()


def browser_navigate(url: str, mobile: bool = False) -> dict[str, Any]:
    return _WORKER.call(lambda: _WORKER.navigate(url, mobile=mobile))


def browser_inspect(url: str = "", check_mobile: bool = True) -> dict[str, Any]:
    return _WORKER.call(lambda: _WORKER.inspect(url=url, check_mobile=check_mobile), timeout=40.0)


def browser_click(selector: str = "", x: float | None = None, y: float | None = None) -> dict[str, Any]:
    return _WORKER.call(lambda: _WORKER.click(selector=selector, x=x, y=y))


def browser_type(text: str, selector: str = "", press_enter: bool = True) -> dict[str, Any]:
    return _WORKER.call(lambda: _WORKER.type_text(text=text, selector=selector, press_enter=press_enter))


def browser_scroll(delta_y: int = 450) -> dict[str, Any]:
    return _WORKER.call(lambda: _WORKER.scroll(delta_y=delta_y))


def browser_back() -> dict[str, Any]:
    return _WORKER.call(_WORKER.back)


def browser_state() -> dict[str, Any]:
    return _WORKER.call(_WORKER.state)
