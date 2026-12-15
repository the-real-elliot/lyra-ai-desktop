"""Comprehensive integration & resilience tests for JARVIS Desktop AI Platform."""

from __future__ import annotations

import asyncio
import http.server
import json
import sys
import tempfile
import threading
import time
from pathlib import Path

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.agent import (
    RunController,
    _compact_history,
    _extract_prompt_tool_calls,
    _salvage_truncated_write_file,
    run_agent_turn,
)
from app.config import AgentSettings
from app.crm import create_lead, delete_lead
from app.memory import add_memory, delete_memory, list_memories
from app.permissions import classify_action_policy
from app.server import app
from app.sessions import create_session, delete_session
from app.tasks import delete_task, enqueue_task, get_task, recover_interrupted_tasks, update_task_fields
from app.tools import (
    tool_edit_file,
    tool_list_dir,
    tool_organize_folder,
    tool_read_file,
    tool_run_command,
    tool_search_files,
    tool_verify_code,
    tool_write_file,
)


def test_http_endpoints_and_key_masking() -> None:
    with TestClient(app) as client:
        r_home = client.get("/")
        assert r_home.status_code == 200
        assert "LYRA" in r_home.text

        assert client.get("/static/vendor/three.min.js").status_code == 200
        assert client.get("/static/lyra_scene.js").status_code == 200
        assert client.get("/static/voice_engine.js").status_code == 200
        assert client.get("/static/lofi_player.js").status_code == 200
        r_voices = client.get("/api/voice/voices")
        assert r_voices.status_code == 200
        assert any(v.get("gender", "").lower() == "female" for v in r_voices.json()["voices"])
        assert client.post("/api/voice/stop").status_code == 200

        # Personality & Mode API
        r_pers = client.get("/api/personality")
        assert r_pers.status_code == 200 and r_pers.json()["name"] == "LYRA"

        # NL Automation Workflow Builder (Test 5)
        r_wf = client.post(
            "/api/workflows/from-nl",
            json={"instruction": "Every morning, check important client emails, summarize them, and prepare replies"},
        )
        assert r_wf.status_code == 200
        wf = r_wf.json()["workflow"]
        assert wf["trigger_type"] == "schedule"
        assert wf["requires_approval"] == 1 and wf["enabled"] == 0
        assert client.delete(f"/api/workflows/{wf['id']}").json()["ok"] is True

        r_settings = client.get("/api/settings")
        assert r_settings.status_code == 200
        s = r_settings.json()
        # Raw API key must NEVER be exposed to frontend
        assert "api_key" not in s
        assert s.get("has_api_key") is True
        assert "..." in s.get("api_key_masked", "")

        assert client.get("/api/agents").status_code == 200
        assert len(client.get("/api/agents").json()["agents"]) >= 10
        r_tel = client.get("/api/telemetry")
        assert r_tel.status_code == 200
        tel = r_tel.json()
        assert "gpu_pct" in tel and "storage_pct" in tel
        assert client.get("/api/gmail/status").status_code == 200
        assert client.get("/api/audit").status_code == 200
        assert client.get("/api/workspace/tree").status_code == 200
        assert client.get("/api/crm/analytics").status_code == 200

        # Memory CRUD via API
        r_mem = client.post(
            "/api/memory",
            json={"scope": "coding_convention", "title": "TestMem", "content": "Prefer strict types"},
        )
        assert r_mem.status_code == 200
        mid = r_mem.json()["memory"]["id"]
        assert any(m["id"] == mid for m in client.get("/api/memory?query=TestMem").json()["memories"])
        assert client.delete(f"/api/memory/{mid}").json()["ok"] is True

        # CRM CRUD via API
        r_lead = client.post("/api/crm/leads", json={"company": "Acme AI Test", "email": "hi@acme.test"})
        assert r_lead.status_code == 200
        lid = r_lead.json()["lead"]["id"]
        assert client.delete(f"/api/crm/leads/{lid}").json()["ok"] is True


def test_memory_secret_redaction_and_permissions() -> None:
    m = add_memory("user_preference", "KeyTest", "My key is freellmapi-1234567890abcdef1234567890")
    try:
        assert "freellmapi-1234567890" not in m["content"]
        assert "[REDACTED_SECRET]" in m["content"]
        assert any(x["id"] == m["id"] for x in list_memories(query="KeyTest"))
    finally:
        delete_memory(m["id"])

    # Destructive commands & email sending ALWAYS require approval even in auto_approve=True
    req_rm, _ = classify_action_policy("run_command", {"command": "rm -rf C:\\temp"}, str(ROOT), [], True)
    req_mail, _ = classify_action_policy("gmail_send_email", {"to_email": "x@y.com"}, str(ROOT), [], True)
    req_org, _ = classify_action_policy("organize_folder", {"path": "C:\\temp", "dry_run": False}, str(ROOT), [], True)
    req_safe, _ = classify_action_policy("write_file", {"path": "demo.txt"}, str(ROOT), [], True)
    assert req_rm is True
    assert req_mail is True
    assert req_org is True
    assert req_safe is False


def test_file_verify_and_shell_tools() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        assert tool_write_file({"path": "demo/ok.py", "content": "x = 1\nprint(x)\n"}, tmp)["ok"] is True
        assert tool_edit_file({"path": "demo/ok.py", "target": "x = 1", "replacement": "x = 42"}, tmp)["ok"] is True
        r_read = tool_read_file({"path": "demo/ok.py"}, tmp)
        assert r_read["ok"] is True and "x = 42" in r_read["content"]
        assert tool_verify_code({"path": "demo"}, tmp)["ok"] is True
        names = [e["name"] for e in tool_list_dir({"path": "demo"}, tmp)["entries"]]
        assert "ok.py" in names
        assert len(tool_search_files({"query": "42", "path": "."}, tmp)["matches"]) == 1
        assert "jarvis-ok" in tool_run_command({"command": "Write-Output 'jarvis-ok'"}, tmp)["stdout"]
        r_org = tool_organize_folder({"path": "demo", "dry_run": True}, tmp)
        assert r_org["ok"] is True and r_org["planned_moves"] >= 1


def test_502_failover_length_continuation_and_unlimited_steps() -> None:
    state = {"req": 0, "cont_calls": 0}

    class MockGateway(http.server.BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length).decode("utf-8", errors="ignore")
            req_json = json.loads(raw)
            state["req"] += 1

            # Request 1 simulates upstream 502; retry should succeed seamlessly!
            if state["req"] == 1:
                self.send_response(502)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"error": {"message": "upstream_failed"}}).encode("utf-8"))
                return

            # Requests 2..29 simulate 28 consecutive tool turns (> legacy 25-step limit!)
            if state["req"] <= 29:
                turn_num = state["req"] - 1
                body = {
                    "choices": [
                        {
                            "finish_reason": "tool_calls",
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": f"call_{turn_num}",
                                        "type": "function",
                                        "function": {
                                            "name": "write_file",
                                            "arguments": json.dumps(
                                                {"path": "multi.txt", "content": f"line-{turn_num}\n", "append": True}
                                            ),
                                        },
                                    }
                                ],
                            },
                        }
                    ]
                }
            elif "Continue seamlessly" not in raw:
                # Truncated output triggers automatic continuation!
                body = {
                    "choices": [
                        {
                            "finish_reason": "length",
                            "message": {"role": "assistant", "content": "PART_ONE_"},
                        }
                    ]
                }
            else:
                state["cont_calls"] += 1
                body = {
                    "choices": [
                        {
                            "finish_reason": "stop",
                            "message": {"role": "assistant", "content": "PART_TWO_COMPLETE"},
                        }
                    ]
                }

            payload = json.dumps(body).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("x-routed-via", "mock/auto:fast")
            self.end_headers()
            self.wfile.write(payload)

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), MockGateway)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    try:
        with tempfile.TemporaryDirectory() as tmp:
            sess = create_session("Unlimited & Continuation Test")
            settings = AgentSettings(
                base_url=f"http://127.0.0.1:{port}/v1",
                api_key="freellmapi-test",
                model="auto:reliable",
                workspace=tmp,
                auto_approve=True,
                max_steps=0,  # Unlimited!
            )
            ctrl = RunController()

            async def _collect():
                evs = []
                async for ev in run_agent_turn(sess["id"], "Write 28 lines and finish", settings, ctrl):
                    evs.append(ev)
                return evs

            events = asyncio.run(_collect())
            delete_session(sess["id"])

            final_msgs = [e["content"] for e in events if e["type"] == "assistant_message"]
            assert any("PART_ONE_PART_TWO_COMPLETE" in m for m in final_msgs), final_msgs
            assert state["cont_calls"] == 1
            lines = (Path(tmp) / "multi.txt").read_text(encoding="utf-8").splitlines()
            assert len(lines) == 28
    finally:
        srv.shutdown()
        srv.server_close()


def test_task_crash_recovery() -> None:
    t = enqueue_task("CrashTest", "noop prompt")
    try:
        update_task_fields(t["id"], status="running")
        recovered = recover_interrupted_tasks()
        assert recovered >= 1
        after = get_task(t["id"])
        assert after is not None and after["status"] == "interrupted"
    finally:
        delete_session(t["session_id"])
        delete_task(t["id"])


def test_lyra2_personality_voice_assets_and_evals() -> None:
    from app.emotion import EXPRESSION_ASSETS, SUPPORTED_EMOTIONS, VOICE_PROFILES
    from app.evals import run_offline_eval_suite
    from app.personality import load_personality, save_personality

    # Test A: Short-default personality & eval benchmarks
    orig_pers = load_personality()
    try:
        assert orig_pers.get("version") == "2.0"
        assert orig_pers.get("response_length") in {"short", "balanced", "detailed", "technical"}
        eval_res = run_offline_eval_suite(include_tts_network=False)
        assert eval_res["all_offline_checks_passed"] is True, eval_res
        assert eval_res["backend_stop_latency_ms"] < 50.0

        with TestClient(app) as client:
            # Test E & F: Pre-rendered layered WebP 3D Core (hi-res & eco) + adaptive UI quality API
            for asset in ("core_outer", "core_mid", "core_inner", "core_studio_light"):
                assert client.get(f"/static/assets/core/{asset}.webp").status_code == 200
                assert client.get(f"/static/assets/core/eco/{asset}.webp").status_code == 200

            r_home = client.get("/")
            assert r_home.status_code == 200
            assert "lyraCore" in r_home.text and "coreLayerOuter" in r_home.text
            assert "three.min.js" not in r_home.text
            assert "lyraPortraitA" not in r_home.text

            r_prefs = client.post("/api/ui-prefs", json={"graphics_profile": "eco"})
            assert r_prefs.status_code == 200 and r_prefs.json()["graphics_profile"] == "eco"
            assert r_prefs.json()["reduced_motion"] is True
            assert client.post("/api/ui-prefs", json={"graphics_profile": "balanced"}).status_code == 200

            # Test C: Voice catalog, profiles, and emotional prosody distinctness
            cat = client.get("/api/voice/catalog")
            assert cat.status_code == 200
            assert len(cat.json()["profiles"]) == len(VOICE_PROFILES) == 6
            assert set(cat.json()["emotions"]) == set(SUPPORTED_EMOTIONS)

            r_sad = client.post("/api/voice/prosody", json={"text": "Take it easy.", "emotion": "sad", "profile": "cute"})
            r_happy = client.post("/api/voice/prosody", json={"text": "Hiii!", "emotion": "happy", "profile": "cute"})
            assert r_sad.status_code == 200 and r_happy.status_code == 200
            assert r_sad.json()["edge_rate"] != r_happy.json()["edge_rate"]
            assert r_sad.json()["expression"] == "sad"
            assert r_happy.json()["expression"] == "happy"

            # Test B: Clean voice engine stop & fallback markers + eval endpoint
            r_ve = client.get("/static/voice_engine.js")
            assert r_ve.status_code == 200
            assert "interruptNow" in r_ve.text and "stopListening()" in r_ve.text

            r_eval = client.get("/api/evals/run")
            assert r_eval.status_code == 200 and r_eval.json()["all_offline_checks_passed"] is True

            # Test D: Modular skills API
            r_skills = client.get("/api/skills")
            assert r_skills.status_code == 200
            ids = {s["id"] for s in r_skills.json()["skills"]}
            assert {"conversation", "software_engineering", "website_development", "business_development"}.issubset(ids)
    finally:
        save_personality(orig_pers)


def test_elevenlabs_hizume_voice_refinement() -> None:
    from app.emotion import ELEVENLABS_VOICE_ID, resolve_voice_prosody
    from app.personality import DEFAULT_PERSONALITY, load_personality
    from app.voice_service import VOICE_CONFIG_PATH, build_elevenlabs_payload, load_voice_config, save_voice_config

    assert ELEVENLABS_VOICE_ID == "FGY2WhTYpPnrIDTdsKH5"
    pers = load_personality()
    assert pers["voice"]["voice_id"] == "FGY2WhTYpPnrIDTdsKH5"
    assert any("baby talk" in b.lower() for b in DEFAULT_PERSONALITY["forbidden_behaviors"])

    # Verify all 10 refined adult emotional states produce valid, strictly documented parameters
    req_emotions = ("happy", "cute", "shy", "flirty", "romantic", "sad", "angry", "sleepy", "excited", "comforting")
    seen_settings = set()
    for emo in req_emotions:
        pr = resolve_voice_prosody("cute", emo)
        payload = build_elevenlabs_payload("Okaeri... everything is clean.", pr)
        assert set(payload.keys()) == {"text", "model_id", "voice_settings"}
        vs = payload["voice_settings"]
        assert set(vs.keys()) == {"stability", "similarity_boost", "style", "use_speaker_boost", "speed"}
        assert 0.15 <= vs["stability"] <= 0.95
        assert 0.75 <= vs["speed"] <= 1.16
        assert "AnaNeural" not in pr["edge_voice"]
        seen_settings.add((vs["stability"], vs["style"], vs["speed"]))
    assert len(seen_settings) >= 9

    # Mock ElevenLabs streaming REST API endpoint end-to-end
    captured: dict[str, object] = {}

    class MockElevenLabsHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length).decode("utf-8")
            captured["path"] = self.path
            captured["api_key"] = self.headers.get("xi-api-key")
            captured["body"] = json.loads(raw)
            self.send_response(200)
            self.send_header("Content-Type", "audio/mpeg")
            self.end_headers()
            self.wfile.write(b"ID3MOCK_HIZUME_MP3_STREAM")

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), MockElevenLabsHandler)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    orig_raw = VOICE_CONFIG_PATH.read_text(encoding="utf-8") if VOICE_CONFIG_PATH.exists() else None
    try:
        saved_pub = save_voice_config({
            "provider": "elevenlabs",
            "elevenlabs_api_key": "sk_test_hizume_secret_1234",
            "elevenlabs_base_url": f"http://127.0.0.1:{port}/v1",
            "elevenlabs_voice_id": ELEVENLABS_VOICE_ID,
            "elevenlabs_model_id": "eleven_multilingual_v2",
        })
        assert saved_pub["has_elevenlabs_key"] is True
        assert "sk_test_hizume_secret_1234" not in json.dumps(saved_pub)
        assert "..." in saved_pub["elevenlabs_key_masked"]

        with TestClient(app) as client:
            r_cfg = client.get("/api/voice/config")
            assert r_cfg.status_code == 200
            assert "elevenlabs_api_key" not in r_cfg.json()
            assert r_cfg.json()["elevenlabs_voice_id"] == ELEVENLABS_VOICE_ID

            r_tts = client.post(
                "/api/voice/tts",
                json={"text": "Okaeri... rough day?", "emotion": "flirty", "profile": "cute"},
            )
            assert r_tts.status_code == 200
            assert r_tts.content == b"ID3MOCK_HIZUME_MP3_STREAM"
            assert r_tts.headers.get("x-lyra-provider") == f"elevenlabs:{ELEVENLABS_VOICE_ID}"
            assert captured["api_key"] == "sk_test_hizume_secret_1234"
            assert f"/text-to-speech/{ELEVENLABS_VOICE_ID}/stream" in str(captured["path"])
            assert captured["body"]["model_id"] == "eleven_multilingual_v2"
    finally:
        srv.shutdown()
        srv.server_close()
        if orig_raw is not None:
            VOICE_CONFIG_PATH.write_text(orig_raw, encoding="utf-8")
        else:
            save_voice_config({"provider": "auto", "elevenlabs_api_key": "", "elevenlabs_base_url": "https://api.elevenlabs.io/v1"})
            if VOICE_CONFIG_PATH.exists():
                VOICE_CONFIG_PATH.write_text(
                    json.dumps({**load_voice_config(), "elevenlabs_api_key": "", "elevenlabs_base_url": "https://api.elevenlabs.io/v1"}, indent=2),
                    encoding="utf-8",
                )


def test_inbuilt_browser_and_inspector() -> None:
    from app.tools import TOOL_HANDLERS

    assert {"browser_navigate", "browser_inspect", "browser_click", "browser_type", "browser_scroll"}.issubset(TOOL_HANDLERS.keys())

    class TestPageHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def do_GET(self) -> None:
            if self.path == "/missing.png":
                self.send_response(404)
                self.end_headers()
                return
            html = (
                "<!doctype html><html><head><title>LYRA Browser Audit Test</title></head><body>"
                "<h1>Audit Page</h1>"
                "<button id='btnTest' onclick=\"document.getElementById('out').innerText='CLICKED_OK'\">Click Me</button>"
                "<div id='out'>READY</div>"
                "<img src='/missing.png' alt='broken'>"
                "<script>console.error('INTENTIONAL_TEST_CONSOLE_ERR');</script>"
                "</body></html>"
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(html)

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), TestPageHandler)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    try:
        with TestClient(app) as client:
            r_inspect = client.post("/api/browser/inspect", json={"url": f"http://127.0.0.1:{port}/", "check_mobile": True})
            assert r_inspect.status_code == 200
            rep = r_inspect.json()
            assert rep.get("ok") is True, rep
            assert rep["title"] == "LYRA Browser Audit Test"
            assert any("INTENTIONAL_TEST_CONSOLE_ERR" in e for e in rep.get("console_errors", []))
            assert len(rep.get("broken_images", [])) >= 1
            assert rep.get("audit_passed") is False
            assert rep.get("screenshot_url") and rep.get("mobile") is not None

            r_click = client.post("/api/browser/click", json={"selector": "#btnTest"})
            assert r_click.status_code == 200 and "CLICKED_OK" in r_click.json().get("visible_text_preview", "")

            r_shot = client.get(rep["screenshot_url"].split("?")[0])
            assert r_shot.status_code == 200 and len(r_shot.content) > 1000
    finally:
        srv.shutdown()
        srv.server_close()


def test_unlimited_1000_plus_lines_salvage_continuation_and_compaction() -> None:
    # 1) History compaction must never create an orphan role='tool' message at split boundary
    history: list[dict[str, object]] = [
        {"role": "user", "content": "Build huge app"},
        {"role": "assistant", "content": "Starting build"},
    ]
    for i in range(30):
        tid = f"c_{i}"
        history.append({"role": "assistant", "content": None, "tool_calls": [{"id": tid, "type": "function", "function": {"name": "write_file", "arguments": "{}"}}]})
        history.append({"role": "tool", "tool_call_id": tid, "content": '{"ok": true}'})
    compacted = _compact_history(history, files_modified=["huge_1050.py"])
    first_tail_after_summary = compacted[3]
    assert first_tail_after_summary.get("role") != "tool", "Orphan tool message leaked past compaction boundary!"

    # 2) Truncated JSON salvager handles escapes and incomplete trailing \u sequence cleanly
    salvaged, ok = _salvage_truncated_write_file('{"path": "big.py", "content": "a = 1\\nprint(\\"hi\\")\\u12')
    assert ok and salvaged is not None
    assert salvaged["path"] == "big.py" and 'print("hi")' in salvaged["content"]

    # 3) End-to-end 1,050-line write across truncated native tool_call salvage + append=True + 12-part prose continuation
    part1 = "\n".join(f"line_{i} = {i}" for i in range(1, 301)) + "\n"
    part2 = "\n".join(f"line_{i} = {i}" for i in range(301, 1051)) + "\n"
    truncated_raw_args = '{"path": "huge_1050.py", "content": ' + json.dumps(part1)[:-1]  # Cut closing quote & brace

    state = {"req": 0}

    class MassiveMockGateway(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length).decode("utf-8", errors="ignore")
            req_json = json.loads(raw)
            state["req"] += 1
            n = state["req"]

            if n == 1:
                body = {
                    "choices": [{
                        "finish_reason": "length",
                        "message": {
                            "role": "assistant",
                            "content": "",
                            "tool_calls": [{
                                "id": "call_trunc_1",
                                "type": "function",
                                "function": {"name": "write_file", "arguments": truncated_raw_args},
                            }],
                        },
                    }]
                }
            elif n == 2:
                # Verify LLM received partial_salvaged signal
                assert "partial_salvaged" in raw
                body = {
                    "choices": [{
                        "finish_reason": "tool_calls",
                        "message": {
                            "role": "assistant",
                            "content": "",
                            "tool_calls": [{
                                "id": "call_append_2",
                                "type": "function",
                                "function": {
                                    "name": "write_file",
                                    "arguments": json.dumps({"path": "huge_1050.py", "content": part2, "append": True}),
                                },
                            }],
                        },
                    }]
                }
            elif n <= 13:
                # 11 length-capped prose parts (past legacy cap of 8!)
                chunk_idx = n - 2
                body = {
                    "choices": [{
                        "finish_reason": "length",
                        "message": {"role": "assistant", "content": f"[C{chunk_idx}]"},
                    }]
                }
            else:
                body = {
                    "choices": [{
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": "[DONE_12]"},
                    }]
                }

            payload = json.dumps(body).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("x-routed-via", "mock/unlimited")
            self.end_headers()
            self.wfile.write(payload)

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), MassiveMockGateway)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        with tempfile.TemporaryDirectory() as tmp:
            sess = create_session("1050 Line Salvage & 12-Part Continuation Test")
            settings = AgentSettings(
                base_url=f"http://127.0.0.1:{port}/v1",
                api_key="freellmapi-test",
                model="auto:reliable",
                workspace=tmp,
                auto_approve=True,
                max_steps=0,
                max_tokens=16384,
            )
            ctrl = RunController()

            async def _run() -> list[dict[str, object]]:
                out = []
                async for ev in run_agent_turn(sess["id"], "Write 1050 lines", settings, ctrl):
                    out.append(ev)
                return out

            events = asyncio.run(_run())
            delete_session(sess["id"])
            out_file = Path(tmp) / "huge_1050.py"
            assert out_file.exists()
            written_lines = out_file.read_text(encoding="utf-8").splitlines()
            assert len(written_lines) == 1050, f"Expected 1050 lines, got {len(written_lines)}"
            assert written_lines[0] == "line_1 = 1" and written_lines[-1] == "line_1050 = 1050"
            final_msgs = [e.get("content", "") for e in events if e.get("type") == "assistant_message"]
            assert any("[C11]" in str(m) and "[DONE_12]" in str(m) for m in final_msgs)
    finally:
        srv.shutdown()
        srv.server_close()


def test_pc_installer_and_single_file_bundle() -> None:
    from app.installer import install_on_windows, sync_installer_file, uninstall_from_windows

    bat = sync_installer_file()
    assert bat.exists()
    text = bat.read_text(encoding="utf-8")
    assert "#__LYRA_PS_START__" in text and "https://github.com/the-real-elliot/lyra-ai-desktop" in text

    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        res = install_on_windows(
            run_at_startup=True,
            install_dir_override=t / "install",
            desktop_dir_override=t / "desktop",
            programs_dir_override=t / "programs",
            startup_dir_override=t / "startup",
            register_arp=False,
        )
        assert res["ok"] is True, res
        assert (t / "desktop" / "LYRA.lnk").exists()
        assert (t / "desktop" / "LYRA Localhost Server.lnk").exists()
        assert (t / "programs" / "LYRA" / "LYRA.lnk").exists()
        assert (t / "programs" / "LYRA" / "LYRA Localhost Server.lnk").exists()
        assert (t / "programs" / "LYRA" / "Uninstall LYRA.lnk").exists()
        assert (t / "startup" / "LYRA.lnk").exists()
        assert (t / "install" / "Uninstall_LYRA.bat").exists()

        uninstall_from_windows(
            install_dir_override=t / "install",
            desktop_dir_override=t / "desktop",
            programs_dir_override=t / "programs",
            startup_dir_override=t / "startup",
            remove_arp=False,
        )
        assert not (t / "desktop" / "LYRA.lnk").exists()
        assert not (t / "desktop" / "LYRA Localhost Server.lnk").exists()
        assert not (t / "programs" / "LYRA").exists()

    with TestClient(app) as client:
        st = client.get("/api/install/status")
        assert st.status_code == 200 and st.json().get("installer_file_exists") is True
        dl = client.get("/api/install/download")
        assert dl.status_code == 200 and "#__LYRA_PS_START__" in dl.text


def test_portable_user_paths_connections_and_window_controls() -> None:
    from app.config import APP_VERSION, sanitize_workspace_path
    from app.installer import _ver_tuple
    from app.skills import load_skills, select_skills_for_prompt
    from launch_desktop import DesktopBridge

    assert _ver_tuple("v2.1.0") > _ver_tuple("v2.0.0") and APP_VERSION == "2.1.0"

    # Foreign user profile directories must be remapped dynamically to current user's workspace
    remapped = sanitize_workspace_path("C:\\Users\\some_other_person\\AppData\\Local\\Programs\\LYRA\\workspace")
    assert "some_other_person" not in remapped.lower()
    assert remapped.endswith("workspace")

    # Zero hardcoded 'vishu' references in tracked repo scripts or Python modules
    for rel in (
        "Launch Terminal Agent.bat",
        "Toggle Desktop App.bat",
        "Toggle Localhost Server.bat",
        "Toggle PC Agent.bat",
        "Launch PC Agent.bat",
        "install.ps1",
        "build_setup_exe.ps1",
        "setup_env.ps1",
        "setup_freellmapi.ps1",
        "start.bat",
        "build_desktop_exe.bat",
        "Install_LYRA_AI.bat",
        "app/config.py",
        "app/installer.py",
        "data/settings.example.json",
    ):
        txt = (ROOT / rel).read_text(encoding="utf-8", errors="ignore").lower()
        assert "vishu" not in txt, f"Hardcoded user directory leaked in {rel}"

    # Desktop bridge drag + fullscreen methods and web UI controls present
    bridge = DesktopBridge()
    assert hasattr(bridge, "toggle_fullscreen") and hasattr(bridge, "toggle_maximize") and hasattr(bridge, "minimize")
    html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    assert "pywebview-drag-region" in html and "btnWinFullscreen" in html and "btnWinClose" in html
    assert "senior_engineer" in html and "website_architect" not in html
    vjs = (ROOT / "web" / "voice_engine.js").read_text(encoding="utf-8")
    assert "unlockAudio" in vjs and "playsinline" in vjs
    css = (ROOT / "web" / "styles.css").read_text(encoding="utf-8")
    assert "@media (max-width: 920px)" in css and "minmax(0, 1fr)" in css

    # Expanded skills & connections API live verification
    skills = load_skills()
    ids = {s["id"] for s in skills}
    assert {"debugging_and_qa", "connections_and_apis"}.issubset(ids)
    matched = select_skills_for_prompt("Fix gmail oauth connection error glitch on website", mode="developer")
    assert any(s["id"] in ("connections_and_apis", "debugging_and_qa") for s in matched)

    with TestClient(app) as client:
        r_conn = client.get("/api/connections")
        assert r_conn.status_code == 200
        conns = r_conn.json().get("connections", {})
        assert {"freellmapi", "elevenlabs", "gmail", "browser", "windows_desktop"}.issubset(conns.keys())
        assert "btnUpdateGithub" in html
        setup_ps_txt = (ROOT / "build_setup_exe.ps1").read_text(encoding="utf-8")
        assert "taskkill /f /im Lyra.exe" in setup_ps_txt and "Migrate older installed settings" in setup_ps_txt
        assert "UTF8Encoding($false)" in setup_ps_txt

        # UTF-8 BOM resilience in settings.json loader
        import app.config as cfg_mod
        orig_sf = cfg_mod.SETTINGS_FILE
        bom_file = ROOT / "workspace" / "_bom_settings_test.json"
        try:
            bom_file.write_bytes(b"\xef\xbb\xbf" + json.dumps({"api_key": "freellmapi-bomtest1234567890", "workspace": "./workspace"}).encode("utf-8"))
            cfg_mod.SETTINGS_FILE = bom_file
            bom_loaded = cfg_mod.load_settings()
            assert bom_loaded.api_key == "freellmapi-bomtest1234567890"
        finally:
            cfg_mod.SETTINGS_FILE = orig_sf
            bom_file.unlink(missing_ok=True)

        # Microphone controls, permissions, & Windows fallback verification
        assert all(eid in html for eid in ("chkUseMic", "btnToggleMicQuick", "btnCheckMic", "micDeviceSelect", "sttModeSelect"))
        assert all(fn in vjs for fn in ("checkMicrophone", "setMicEnabled", "_listenViaWindowsBackend"))
        ajs = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
        assert all(tok in ajs for tok in ("btnToggleMicQuick", "refreshMicDevicesList", "saveMicPrefs"))

        r_mic = client.get("/api/voice/mic-status?probe=1")
        assert r_mic.status_code == 200
        mic_data = r_mic.json()
        assert mic_data.get("ok") is True and "os_mic_allowed" in mic_data and not mic_data.get("error")
        assert isinstance(mic_data.get("capture_devices"), list)

        r_stop_listen = client.post("/api/voice/listen/stop")
        assert r_stop_listen.status_code == 200 and r_stop_listen.json().get("ok") is True

        import base64 as _b64
        r_tr = client.post("/api/voice/transcribe", json={"audio_b64": _b64.b64encode(b"too_short").decode(), "mime_type": "audio/wav", "filename": "t.wav"})
        assert r_tr.status_code == 200 and r_tr.json().get("ok") is False

        r_old_prefs = client.get("/api/ui-prefs").json()
        r_save = client.post(
            "/api/ui-prefs",
            json={"mic_enabled": False, "mic_device_id": "test-mic-1", "stt_mode": "windows"},
        )
        assert r_save.status_code == 200 and r_save.json()["mic_enabled"] is False
        r_get = client.get("/api/ui-prefs").json()
        assert r_get["mic_enabled"] is False and r_get["mic_device_id"] == "test-mic-1" and r_get["stt_mode"] == "windows"
        client.post(
            "/api/ui-prefs",
            json={
                "mic_enabled": r_old_prefs.get("mic_enabled", True),
                "mic_device_id": r_old_prefs.get("mic_device_id", ""),
                "stt_mode": r_old_prefs.get("stt_mode", "auto"),
            },
        )

        # Dual Variant Architecture: Desktop App (:8765) vs Localhost Server (:8766)
        from launch_desktop import resolve_runtime_args

        desk_args = resolve_runtime_args(["--desktop"])
        srv_args = resolve_runtime_args(["--server"])
        assert desk_args.mode == "desktop" and desk_args.port == 8765
        assert srv_args.mode == "server" and srv_args.port == 8766
        assert desk_args.port != srv_args.port

        desk_bat = (ROOT / "Toggle Desktop App.bat").read_text(encoding="utf-8")
        srv_bat = (ROOT / "Toggle Localhost Server.bat").read_text(encoding="utf-8")
        assert "8765" in desk_bat and "--desktop" in desk_bat and "8766" in srv_bat and "--server" in srv_bat
        assert all(eid in html for eid in ("btnVariantDesktop", "btnVariantServer", "btnToggleDesktopVariant", "btnToggleServerVariant"))
        assert all(tok in ajs for tok in ("loadRuntimeStatus", "handleRuntimeToggle"))

        r_rt = client.get("/api/runtime/status")
        assert r_rt.status_code == 200
        rt_json = r_rt.json()
        assert rt_json["desktop"]["port"] == 8765 and rt_json["server"]["port"] == 8766
        r_bad = client.post("/api/runtime/toggle", json={"variant": "unknown", "action": "toggle"})
        assert r_bad.status_code == 400

        # Silent background execution (no flashing console windows on telemetry or tools)
        import subprocess as _sub

        assert cfg_mod.win_no_window_flags() == _sub.CREATE_NO_WINDOW
        tasks_src = (ROOT / "app" / "tasks.py").read_text(encoding="utf-8")
        tools_src = (ROOT / "app" / "tools.py").read_text(encoding="utf-8")
        srv_src = (ROOT / "app" / "server.py").read_text(encoding="utf-8")
        desk_src = (ROOT / "launch_desktop.py").read_text(encoding="utf-8")
        assert "creationflags=win_no_window_flags()" in tasks_src
        assert tools_src.count("creationflags=win_no_window_flags()") >= 5
        assert "creationflags=win_no_window_flags()" in srv_src and "creationflags=win_no_window_flags()" in desk_src

        # Clear 401 key guidance, Laura girl free-tier fallback & non-deadlocking TTS guards
        agent_src = (ROOT / "app" / "agent.py").read_text(encoding="utf-8")
        vs_src = (ROOT / "app" / "voice_service.py").read_text(encoding="utf-8")
        assert "Settings -> Update API Key" in agent_src
        assert 'ELEVENLABS_PREMADE_FEMALE_FALLBACK = "FGY2WhTYpPnrIDTdsKH5"' in vs_src
        assert "safetyMs" in vjs and "SpeechSynthesisUtterance" in vjs

        # Configurable User Name in Settings & Personality Identity Prompt
        assert "setUserName" in html and "setUserName" in ajs
        assert 'if not exist "%INST%\\data\\settings.json"' in setup_ps_txt
        from app.personality import build_personality_block, load_personality, save_personality
        orig_p = load_personality()
        try:
            save_personality({"user_name": "TestUser"})
            blk = build_personality_block()
            assert "TestUser" in blk and "NEVER invent" in blk
            save_personality({"user_name": ""})
            blk_empty = build_personality_block()
            assert "No user name is configured yet" in blk_empty and "Armaan" not in blk_empty
        finally:
            save_personality({"user_name": orig_p.get("user_name", "")})


if __name__ == "__main__":
    print("1/11 Testing HTTP endpoints & API key masking...", flush=True)
    test_http_endpoints_and_key_masking()
    print("2/11 Testing memory secret redaction & security policies...", flush=True)
    test_memory_secret_redaction_and_permissions()
    print("3/11 Testing file, verification, & shell tools...", flush=True)
    test_file_verify_and_shell_tools()
    print("4/11 Testing 502 failover, >25 unlimited steps, & length continuation...", flush=True)
    test_502_failover_length_continuation_and_unlimited_steps()
    print("5/11 Testing 24/7 task crash recovery...", flush=True)
    test_task_crash_recovery()
    print("6/11 Testing LYRA 2.0 personality, emotion voice, WebP assets, LOW mode & evals...", flush=True)
    test_lyra2_personality_voice_assets_and_evals()
    print("7/11 Testing ElevenLabs Hizume (PJVnSwEv2rcQhD2Eh8hi) refinement & streaming...", flush=True)
    test_elevenlabs_hizume_voice_refinement()
    print("8/11 Testing In-Built Chromium Browser & AI Visual Inspection...", flush=True)
    test_inbuilt_browser_and_inspector()
    print("9/11 Testing 1,050+ line write_file salvage, 12-part continuation & compaction...", flush=True)
    test_unlimited_1000_plus_lines_salvage_continuation_and_compaction()
    print("10/11 Testing Windows PC installer, shortcuts & Antigravity single-file bundle...", flush=True)
    test_pc_installer_and_single_file_bundle()
    print("11/11 Testing portable user paths, connections API & window controls...", flush=True)
    test_portable_user_paths_connections_and_window_controls()
    print("ALL TESTS PASSED", flush=True)
