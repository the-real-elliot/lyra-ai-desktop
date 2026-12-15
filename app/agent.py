"""Resilient streaming + unlimited-continuation autonomous agent engine."""

from __future__ import annotations

import asyncio
import json
import re
import threading
import uuid
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any

import httpx

from app.config import AgentSettings, save_settings
from app.memory import build_memory_context
from app.permissions import classify_action_policy, log_audit
from app.personality import build_personality_block
from app.sessions import load_session, save_session
from app.tools import OPENAI_TOOLS, TOOL_HANDLERS

TOOL_CALL_RE = re.compile(r"<tool_call>\s*(\{.*?\})\s*</tool_call>", re.DOTALL)
JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(\{\s*\"name\"\s*:.*?\})\s*```", re.DOTALL)
FALLBACK_STRATEGIES = ["auto:fast", "auto:reliable", "auto:balanced"]
RETRYABLE_STATUSES = {429, 500, 502, 503, 504}


def _compact_tool_guide() -> str:
    lines = [
        "You have access to tools on the user's Windows PC.",
        "If native function calling is unavailable, call a tool by outputting ONLY:",
        '<tool_call>{"name": "tool_name", "arguments": {...}}</tool_call>',
        "Available tools:",
    ]
    for item in OPENAI_TOOLS:
        fn = item["function"]
        props = list(fn["parameters"].get("properties", {}).keys())
        lines.append(f"- {fn['name']}({', '.join(props)}): {fn['description']}")
    return "\n".join(lines)


def _extract_prompt_tool_calls(text: str) -> tuple[list[dict[str, Any]], str]:
    """Parse <tool_call>{...}</tool_call> or fenced tool JSON from assistant text."""
    calls: list[dict[str, Any]] = []
    cleaned = text

    for pattern in (TOOL_CALL_RE, JSON_FENCE_RE):
        matches = list(pattern.finditer(cleaned))
        if not matches:
            continue
        for m in matches:
            raw = m.group(1)
            try:
                parsed = json.loads(raw)
                name = parsed.get("name")
                args = parsed.get("arguments", {})
                if isinstance(args, str):
                    args = json.loads(args)
                if name in TOOL_HANDLERS and isinstance(args, dict):
                    calls.append({
                        "id": f"call_{uuid.uuid4().hex[:10]}",
                        "name": name,
                        "arguments": args,
                    })
            except Exception:
                continue
        if calls:
            cleaned = pattern.sub("", cleaned).strip()
            break

    return calls, cleaned


def _clean_and_classify(content: str, user_message: str) -> tuple[str, str, str]:
    from app.emotion import detect_emotion, strip_emotion_tag

    clean_text, _ = strip_emotion_tag(content)
    emo_spec = detect_emotion(content, user_prompt=user_message)
    return (clean_text or content), emo_spec.emotion, emo_spec.expression


def _build_system_message(
    settings: AgentSettings,
    use_prompt_tools: bool,
    user_prompt: str = "",
    extra_role_prompt: str = "",
) -> str:
    from app.personality import load_personality
    from app.skills import build_skills_block

    pers = load_personality()
    mem_block = build_memory_context(user_prompt, project=Path(settings.workspace).name)
    skills_block = build_skills_block(user_prompt, mode=pers.get("mode", "companion"))
    parts = [build_personality_block(), settings.system_prompt.strip()]
    if skills_block:
        parts.append(skills_block)
    if extra_role_prompt:
        parts.append(f"Active Specialist Role:\n{extra_role_prompt.strip()}")
    parts.append(
        f"Environment:\n"
        f"- OS: Windows\n"
        f"- Active Workspace Directory: {settings.workspace}\n"
        f"- Authorized Extra Directories: {', '.join(settings.authorized_dirs) or 'None'}\n"
        f"- Write complete production files without arbitrary 25-line limits or placeholders; "
        f"for giant files (>350 lines), write part 1 (append=false) and continue seamlessly with write_file(..., append=true)."
    )
    if mem_block:
        parts.append(mem_block)
    if use_prompt_tools:
        parts.append(_compact_tool_guide())
    return "\n\n".join(parts)


def _compact_history(
    llm_messages: list[dict[str, Any]],
    files_modified: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Keep initial user goal + compact older turns when long tasks exceed 40 messages."""
    if len(llm_messages) <= 40:
        return llm_messages
    head = llm_messages[:2]
    split_idx = max(2, len(llm_messages) - 24)
    # Never start tail on a role='tool' message without its preceding assistant tool_calls
    while split_idx > 2 and llm_messages[split_idx].get("role") == "tool":
        split_idx -= 1
    middle = llm_messages[2:split_idx]
    tail = llm_messages[split_idx:]
    summary_items = []
    for m in middle:
        role = m.get("role", "")
        txt = str(m.get("content") or "").strip().replace("\n", " ")
        if txt:
            summary_items.append(f"{role}: {txt[:140]}")
    files_note = (
        f"\nFiles created/updated so far: {', '.join(files_modified)}"
        if files_modified
        else ""
    )
    compacted_note = {
        "role": "system",
        "content": "Earlier task execution summary:\n" + "\n".join(summary_items[-20:]) + files_note,
    }
    return head + [compacted_note] + tail


async def _probe_v1(base: str, api_key: str) -> dict[str, Any]:
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    try:
        async with httpx.AsyncClient(timeout=1.5) as client:
            resp = await client.get(f"{base}/models", headers=headers)
        if resp.status_code == 200:
            data = resp.json()
            raw_models = data.get("data", []) if isinstance(data, dict) else []
            models = [m.get("id") for m in raw_models if isinstance(m, dict) and m.get("id")]
            return {
                "connected": True,
                "status_code": 200,
                "base_url": base,
                "models": models,
                "error": None,
            }
        return {
            "connected": False,
            "status_code": resp.status_code,
            "base_url": base,
            "models": [],
            "error": resp.text[:300],
        }
    except Exception as exc:
        return {
            "connected": False,
            "status_code": None,
            "base_url": base,
            "models": [],
            "error": str(exc),
        }


async def check_gateway_health(settings: AgentSettings) -> dict[str, Any]:
    """Check configured FreeLLMAPI endpoint, auto-detecting 31415 and 3001 if reachable."""
    primary = settings.base_url.rstrip("/")
    res = await _probe_v1(primary, settings.api_key)
    if res["connected"] or res["status_code"] in {401, 403}:
        return res

    for alt in ("http://127.0.0.1:31415/v1", "http://localhost:3001/v1"):
        if alt.rstrip("/") == primary:
            continue
        alt_res = await _probe_v1(alt, settings.api_key)
        if alt_res["connected"] or alt_res["status_code"] in {401, 403}:
            settings.base_url = alt
            save_settings(settings)
            return alt_res

    return res


class RunController:
    """Manages pause, cancellation, and interactive approvals for active runs."""

    def __init__(self) -> None:
        self.cancel_event = threading.Event()
        self.pause_event = threading.Event()
        self.approvals: dict[str, asyncio.Future[bool]] = {}

    def cancel(self) -> None:
        self.cancel_event.set()
        self.pause_event.clear()
        for fut in list(self.approvals.values()):
            if not fut.done():
                fut.set_result(False)

    def pause(self) -> None:
        self.pause_event.set()

    def resume(self) -> None:
        self.pause_event.clear()

    async def wait_if_paused(self) -> None:
        while self.pause_event.is_set() and not self.cancel_event.is_set():
            await asyncio.sleep(0.25)

    async def request_approval(self, approval_id: str, loop: asyncio.AbstractEventLoop) -> bool:
        fut: asyncio.Future[bool] = loop.create_future()
        self.approvals[approval_id] = fut
        try:
            return await fut
        finally:
            self.approvals.pop(approval_id, None)

    def resolve_approval(self, approval_id: str, approved: bool) -> bool:
        fut = self.approvals.get(approval_id)
        if fut and not fut.done():
            fut.set_result(approved)
            return True
        return False


def _sanitize_result_for_storage(result: dict[str, Any]) -> dict[str, Any]:
    copy = dict(result)
    if "image_base64_jpeg" in copy:
        copy["image_base64_jpeg"] = "<omitted>"
    return copy


async def _post_completion_once(
    base: str,
    headers: dict[str, str],
    payload: dict[str, Any],
    stream_enabled: bool,
    cancel_event: threading.Event,
    on_delta=None,
) -> tuple[int, dict[str, Any], str | None, str]:
    """Perform a single chat/completions call (streaming with clean fallback)."""
    req_payload = dict(payload)
    if stream_enabled:
        req_payload["stream"] = True

    async with httpx.AsyncClient(timeout=httpx.Timeout(120.0, connect=10.0)) as client:
        if not stream_enabled:
            resp = await client.post(f"{base}/chat/completions", headers=headers, json=req_payload)
            routed = resp.headers.get("x-routed-via")
            if resp.status_code >= 400:
                return resp.status_code, {}, routed, resp.text[:600]
            return resp.status_code, resp.json(), routed, ""

        async with client.stream("POST", f"{base}/chat/completions", headers=headers, json=req_payload) as resp:
            routed = resp.headers.get("x-routed-via")
            if resp.status_code >= 400:
                raw_err = (await resp.aread()).decode("utf-8", errors="replace")
                return resp.status_code, {}, routed, raw_err[:600]

            ctype = (resp.headers.get("content-type") or "").lower()
            if "application/json" in ctype:
                raw_json = (await resp.aread()).decode("utf-8", errors="replace")
                return resp.status_code, json.loads(raw_json), routed, ""

            content_parts: list[str] = []
            finish_reason = "stop"
            tool_calls_acc: dict[int, dict[str, Any]] = {}

            async for line in resp.aiter_lines():
                if cancel_event.is_set():
                    return 499, {}, routed, "Cancelled"
                if not line or not line.startswith("data:"):
                    continue
                chunk_str = line[5:].strip()
                if chunk_str == "[DONE]":
                    break
                try:
                    chunk = json.loads(chunk_str)
                except Exception:
                    continue
                choice = (chunk.get("choices") or [{}])[0]
                if choice.get("finish_reason"):
                    finish_reason = choice["finish_reason"]
                delta = choice.get("delta") or {}
                if delta.get("content"):
                    piece = delta["content"]
                    content_parts.append(piece)
                    if on_delta:
                        await on_delta(piece)
                for tc in delta.get("tool_calls") or []:
                    idx = int(tc.get("index", 0))
                    entry = tool_calls_acc.setdefault(
                        idx,
                        {"id": tc.get("id") or f"call_{uuid.uuid4().hex[:10]}", "type": "function", "function": {"name": "", "arguments": ""}},
                    )
                    if tc.get("id"):
                        entry["id"] = tc["id"]
                    fn = tc.get("function") or {}
                    if fn.get("name"):
                        entry["function"]["name"] += fn["name"]
                    if fn.get("arguments"):
                        entry["function"]["arguments"] += fn["arguments"]

            rebuilt = {
                "choices": [
                    {
                        "finish_reason": finish_reason,
                        "message": {
                            "role": "assistant",
                            "content": "".join(content_parts),
                            "tool_calls": [tool_calls_acc[k] for k in sorted(tool_calls_acc)] if tool_calls_acc else [],
                        },
                    }
                ]
            }
            return 200, rebuilt, routed, ""


async def _call_llm_resilient(
    settings: AgentSettings,
    messages: list[dict[str, Any]],
    use_prompt_tools: bool,
    controller: RunController,
    emit_event,
) -> tuple[bool, dict[str, Any], str | None, bool, str]:
    """
    Call FreeLLMAPI with streaming, backoff retries, and model/tool-mode failover.
    Returns (ok, data, routed_via, final_use_prompt_tools, error_msg).
    """
    base = settings.base_url.rstrip("/")
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {settings.api_key}",
    }

    candidates = [settings.model] + [m for m in FALLBACK_STRATEGIES if m != settings.model]
    last_err = "Unknown API error"
    prompt_mode = use_prompt_tools

    for attempt_idx, model_name in enumerate(candidates):
        if controller.cancel_event.is_set():
            return False, {}, None, prompt_mode, "Stopped by user."

        # After initial failure with native tools, switch to prompt tools on retry
        if attempt_idx >= 2 and not prompt_mode and settings.tool_mode == "auto":
            prompt_mode = True
            await emit_event({"type": "status", "message": f"Retrying with {model_name} (prompt-tool mode)..."})
        elif attempt_idx > 0:
            await emit_event({"type": "status", "message": f"Upstream busy; failing over to {model_name}..."})

        payload: dict[str, Any] = {
            "model": model_name,
            "messages": messages,
            "temperature": settings.temperature,
            "max_tokens": settings.max_tokens,
        }
        if not prompt_mode:
            payload["tools"] = OPENAI_TOOLS
            payload["tool_choice"] = "auto"

        async def _on_delta(piece: str) -> None:
            await emit_event({"type": "assistant_delta", "delta": piece})

        for stream_try in (True, False):
            max_tok_retries = 3
            while max_tok_retries > 0:
                max_tok_retries -= 1
                try:
                    code, data, routed, err = await _post_completion_once(
                        base, headers, payload, stream_try, controller.cancel_event, _on_delta
                    )
                except Exception as exc:
                    code, data, routed, err = 599, {}, None, f"Connection error: {exc}"

                if code == 200:
                    return True, data, routed, prompt_mode, ""

                if code in {400, 422} and (
                    "max_tokens" in err.lower()
                    or "max_completion_tokens" in err.lower()
                    or "maximum" in err.lower()
                ):
                    cur_max = int(payload.get("max_tokens") or 8192)
                    if cur_max > 8192:
                        payload["max_tokens"] = 8192
                        continue
                    if cur_max > 4096:
                        payload["max_tokens"] = 4096
                        continue

                if code == 400 and not prompt_mode and ("tool" in err.lower() or "function" in err.lower()):
                    prompt_mode = True
                    payload.pop("tools", None)
                    payload.pop("tool_choice", None)
                    continue
                break

            # If streaming itself failed with 400/422/502, try non-streaming once on same model
            if stream_try and code in {400, 422, 502}:
                last_err = f"API error {code}: {err}"
                continue

            if code in {401, 403}:
                last_err = (
                    f"FreeLLMAPI rejected the saved API key (HTTP {code}). "
                    "Open FreeLLMAPI Desktop, copy your active key, then go to LYRA Settings -> Update API Key -> Save."
                )
            else:
                last_err = f"API error {code}: {err}"
            break

        if code not in RETRYABLE_STATUSES and code != 599:
            break

        await asyncio.sleep(min(4.0, 1.0 * (2 ** attempt_idx)))

    return False, {}, None, prompt_mode, last_err


def _needs_continuation(content: str, finish_reason: str | None) -> bool:
    """Detect whether output hit token limits or stopped inside an unclosed code/tool fence."""
    if finish_reason == "length":
        return True
    if content and content.count("```") % 2 == 1:
        return True
    if content and content.count("<tool_call>") > content.count("</tool_call>"):
        return True
    return False


_SIMPLE_ESCAPES = {
    '"': '"',
    "\\": "\\",
    "/": "/",
    "b": "\b",
    "f": "\f",
    "n": "\n",
    "r": "\r",
    "t": "\t",
}


def _extract_partial_json_string(raw: str, key: str) -> str | None:
    """Safely decode complete characters of a string field from truncated JSON."""
    m = re.search(rf'"{re.escape(key)}"\s*:\s*"', raw)
    if not m:
        return None
    i = m.end()
    n = len(raw)
    out: list[str] = []
    while i < n:
        ch = raw[i]
        if ch == '"':
            return "".join(out)
        if ch == "\\":
            if i + 1 >= n:
                break
            nxt = raw[i + 1]
            if nxt in _SIMPLE_ESCAPES:
                out.append(_SIMPLE_ESCAPES[nxt])
                i += 2
                continue
            if nxt == "u":
                if i + 5 >= n:
                    break
                try:
                    out.append(chr(int(raw[i + 2 : i + 6], 16)))
                    i += 6
                    continue
                except ValueError:
                    break
            out.append(nxt)
            i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _salvage_truncated_write_file(raw_args: str) -> tuple[dict[str, Any] | None, bool]:
    """Recover partial write_file arguments when an upstream call hits max_tokens."""
    path = _extract_partial_json_string(raw_args, "path")
    content = _extract_partial_json_string(raw_args, "content")
    if not path or content is None or content == "":
        return None, False
    append = bool(re.search(r'"append"\s*:\s*true\b', raw_args, re.IGNORECASE))
    return {"path": path, "content": content, "append": append}, True


async def run_agent_turn(
    session_id: str,
    user_prompt: str,
    settings: AgentSettings,
    controller: RunController,
    extra_role_prompt: str = "",
    agent_name: str = "Lyra",
) -> AsyncGenerator[dict[str, Any], None]:
    """Execute a continuous, resilient multi-step agent run with auto-continuation."""
    session = load_session(session_id)
    if not session["ui_messages"] and user_prompt.strip():
        session["title"] = user_prompt.strip()[:52]

    session["ui_messages"].append({"role": "user", "content": user_prompt})
    session["llm_messages"].append({"role": "user", "content": user_prompt})
    save_session(session)

    use_prompt_tools = settings.tool_mode == "prompt"
    loop = asyncio.get_running_loop()
    files_modified: list[str] = []
    step = 0
    max_steps = settings.max_steps  # 0 = Unlimited

    while max_steps == 0 or step < max_steps:
        step += 1
        await controller.wait_if_paused()
        if controller.cancel_event.is_set():
            yield {"type": "cancelled", "message": "Stopped by user."}
            return

        yield {
            "type": "step_update",
            "step": step,
            "max_steps": max_steps,
            "agent": agent_name,
            "status": f"Step {step}: Planning & executing ({settings.model})",
        }
        yield {"type": "status", "message": f"[{agent_name}] Step {step}: Thinking ({settings.model})..."}

        sys_msg = _build_system_message(
            settings,
            use_prompt_tools or settings.tool_mode == "auto",
            user_prompt=user_prompt,
            extra_role_prompt=extra_role_prompt,
        )
        compacted = _compact_history(session["llm_messages"], files_modified=files_modified)
        messages_payload = [{"role": "system", "content": sys_msg}] + compacted

        ev_queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()

        async def _emit(ev: dict[str, Any]) -> None:
            await ev_queue.put(ev)

        async def _invoke_llm():
            try:
                return await _call_llm_resilient(
                    settings, messages_payload, use_prompt_tools, controller, _emit
                )
            finally:
                await ev_queue.put(None)

        llm_task = asyncio.create_task(_invoke_llm())
        while True:
            item = await ev_queue.get()
            if item is None:
                break
            yield item

        ok, data, routed_via, use_prompt_tools, err_msg = await llm_task

        if not ok:
            log_audit(agent_name, "llm_call", settings.model, "error", {"error": err_msg})
            yield {"type": "error", "message": err_msg}
            return

        if routed_via:
            yield {"type": "routed_via", "provider": routed_via}

        choice = (data.get("choices") or [{}])[0]
        finish_reason = choice.get("finish_reason")
        msg = choice.get("message") or {}
        content = msg.get("content") or ""
        native_calls = msg.get("tool_calls") or []

        # Automatic length/code-fence continuation when no tool call is present (up to 256 chunks + repeat guard)
        cont_count = 0
        prev_cont_chunk = ""
        dup_streak = 0
        while not native_calls and _needs_continuation(content, finish_reason) and cont_count < 256:
            if controller.cancel_event.is_set():
                yield {"type": "cancelled", "message": "Stopped by user."}
                return
            cont_count += 1
            yield {"type": "status", "message": f"[{agent_name}] Continuing long output (part {cont_count + 1})..."}
            cont_msgs = messages_payload + [
                {"role": "assistant", "content": content[-16000:]},
                {
                    "role": "user",
                    "content": (
                        "Continue seamlessly from the exact character where you stopped. "
                        "Do not repeat earlier lines or add commentary."
                    ),
                },
            ]
            c_ok, c_data, c_routed, use_prompt_tools, _ = await _call_llm_resilient(
                settings, cont_msgs, True, controller, _emit
            )
            if not c_ok:
                break
            if c_routed:
                routed_via = c_routed
            c_choice = (c_data.get("choices") or [{}])[0]
            finish_reason = c_choice.get("finish_reason")
            more = (c_choice.get("message") or {}).get("content") or ""
            if not more:
                break
            if more == prev_cont_chunk:
                dup_streak += 1
                if dup_streak >= 2:
                    break
            else:
                dup_streak = 0
            prev_cont_chunk = more
            content += more

        parsed_calls: list[dict[str, Any]] = []
        sanitized_native_calls: list[dict[str, Any]] = []
        if native_calls:
            for tc in native_calls:
                fn = tc.get("function") or {}
                name = fn.get("name")
                raw_args = fn.get("arguments") or "{}"
                salvaged = False
                try:
                    args = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
                except Exception:
                    args = {}
                    if name == "write_file" and isinstance(raw_args, str):
                        recovered, ok_rec = _salvage_truncated_write_file(raw_args)
                        if ok_rec and recovered:
                            args = recovered
                            salvaged = True
                tid = tc.get("id") or f"call_{uuid.uuid4().hex[:10]}"
                parsed_calls.append({
                    "id": tid,
                    "name": name,
                    "arguments": args if isinstance(args, dict) else {},
                    "_salvaged": salvaged,
                })
                sanitized_native_calls.append({
                    "id": tid,
                    "type": "function",
                    "function": {
                        "name": name,
                        "arguments": json.dumps(args) if isinstance(args, dict) else "{}",
                    },
                })
            native_calls = sanitized_native_calls
        elif content:
            extracted, cleaned = _extract_prompt_tool_calls(content)
            if extracted:
                parsed_calls = extracted
                content = cleaned
            elif '"name"' in content and '"write_file"' in content:
                recovered, ok_rec = _salvage_truncated_write_file(content)
                if ok_rec and recovered:
                    parsed_calls = [{
                        "id": f"call_{uuid.uuid4().hex[:10]}",
                        "name": "write_file",
                        "arguments": recovered,
                        "_salvaged": True,
                    }]
                    content = ""

        if not parsed_calls:
            content, _emo, _expr = _clean_and_classify(content, user_prompt)
            session["llm_messages"].append({"role": "assistant", "content": content})
            session["ui_messages"].append({"role": "assistant", "content": content, "routed_via": routed_via, "emotion": _emo})
            save_session(session)
            yield {
                "type": "assistant_message",
                "content": content,
                "routed_via": routed_via,
                "agent": agent_name,
                "emotion": _emo,
                "expression": _expr,
            }
            yield {"type": "done", "files_modified": files_modified}
            return

        if native_calls and not use_prompt_tools:
            session["llm_messages"].append({
                "role": "assistant",
                "content": content or None,
                "tool_calls": native_calls,
            })
        else:
            session["llm_messages"].append({
                "role": "assistant",
                "content": content or f"Calling tools: {[c['name'] for c in parsed_calls]}",
            })

        if content:
            content, _emo, _expr = _clean_and_classify(content, user_prompt)
            session["ui_messages"].append({"role": "assistant", "content": content, "routed_via": routed_via, "emotion": _emo})
            yield {
                "type": "assistant_message",
                "content": content,
                "routed_via": routed_via,
                "agent": agent_name,
                "emotion": _emo,
                "expression": _expr,
            }

        for tc in parsed_calls:
            await controller.wait_if_paused()
            if controller.cancel_event.is_set():
                yield {"type": "cancelled", "message": "Stopped by user."}
                return

            tname = tc["name"]
            targs = tc["arguments"]
            tid = tc["id"]

            yield {"type": "tool_call", "id": tid, "name": tname, "arguments": targs, "agent": agent_name}

            needs_approval, reason = classify_action_policy(
                tname, targs, settings.workspace, settings.authorized_dirs, settings.auto_approve
            )
            if needs_approval:
                approval_id = uuid.uuid4().hex[:10]
                yield {
                    "type": "approval_required",
                    "approval_id": approval_id,
                    "name": tname,
                    "arguments": targs,
                    "reason": reason,
                }
                approved = await controller.request_approval(approval_id, loop)
                if not approved:
                    log_audit(agent_name, tname, json.dumps(targs)[:200], "denied", {"reason": reason})
                    denied_res = {"ok": False, "error": f"Action denied by user ({reason})."}
                    yield {"type": "tool_result", "id": tid, "name": tname, "result": denied_res}
                    if native_calls and not use_prompt_tools:
                        session["llm_messages"].append({
                            "role": "tool",
                            "tool_call_id": tid,
                            "content": json.dumps(denied_res),
                        })
                    else:
                        session["llm_messages"].append({
                            "role": "user",
                            "content": f"Tool `{tname}` result:\n{json.dumps(denied_res)}",
                        })
                    continue

            yield {"type": "status", "message": f"[{agent_name}] Running {tname}..."}
            handler = TOOL_HANDLERS.get(tname)
            if not handler:
                result = {"ok": False, "error": f"Unknown tool: {tname}"}
            else:
                try:
                    result = await asyncio.to_thread(
                        handler,
                        args=targs,
                        workspace=settings.workspace,
                        cancel_event=controller.cancel_event,
                    )
                except Exception as exc:
                    result = {"ok": False, "error": str(exc)}

            clean_res = _sanitize_result_for_storage(result)
            if tc.get("_salvaged") and clean_res.get("ok"):
                clean_res["partial_salvaged"] = True
                clean_res["continuation_required"] = True
                clean_res["note"] = (
                    f"Output hit max_tokens; {clean_res.get('bytes', 0)} bytes written cleanly to "
                    f"{clean_res.get('path')}. Call write_file(path={clean_res.get('path')!r}, "
                    "append=true, content=...) immediately starting from the next character until complete."
                )
            log_audit(
                agent_name,
                tname,
                str(targs.get("path") or targs.get("command") or targs.get("url") or "")[:200],
                "ok" if clean_res.get("ok", True) is not False else "failed",
            )
            if tname in {"write_file", "edit_file"} and clean_res.get("ok") and clean_res.get("path"):
                p = str(clean_res["path"])
                if p not in files_modified:
                    files_modified.append(p)
                    yield {"type": "files_modified", "files": list(files_modified)}

            session["ui_messages"].append({
                "role": "tool",
                "name": tname,
                "arguments": targs,
                "result": clean_res,
            })

            tool_json = json.dumps(clean_res)
            if len(tool_json) > 28000:
                tool_json = tool_json[:28000] + '... [truncated for context]"'

            if native_calls and not use_prompt_tools:
                session["llm_messages"].append({
                    "role": "tool",
                    "tool_call_id": tid,
                    "content": tool_json,
                })
            else:
                session["llm_messages"].append({
                    "role": "user",
                    "content": f"Tool `{tname}` result:\n{tool_json}",
                })

            save_session(session)
            yield {"type": "tool_result", "id": tid, "name": tname, "result": clean_res}

    yield {
        "type": "assistant_message",
        "content": f"Paused at configured step cap ({max_steps}). Set Max Steps to `0` in Settings for unlimited continuous execution.",
        "agent": agent_name,
    }
    yield {"type": "done", "files_modified": files_modified}
