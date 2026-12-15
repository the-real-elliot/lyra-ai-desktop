"""LYRA 2.0 API Router — ElevenLabs Hizume & Neural TTS streaming, Emotions, Skills, UI Prefs & Evals."""

from __future__ import annotations

import asyncio
import base64
import json
import threading
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app.config import BASE_DIR, load_settings
from app.emotion import (
    ELEVENLABS_VOICE_ID,
    EXPRESSION_ASSETS,
    SUPPORTED_EMOTIONS,
    VOICE_PROFILES,
    detect_emotion,
    resolve_voice_prosody,
    sanitize_text_for_speech,
)
from app.evals import check_verbosity_metrics, run_offline_eval_suite
from app.personality import load_personality
from app.browser_inspector import (
    browser_back,
    browser_click,
    browser_inspect,
    browser_navigate,
    browser_scroll,
    browser_state,
    browser_type,
)
from app.skills import load_skills, update_skill
from app.voice_service import (
    check_windows_mic_status,
    get_voice_catalog,
    listen_windows_once,
    load_voice_config,
    open_windows_mic_privacy,
    public_voice_config,
    save_voice_config,
    stop_windows_listening,
    stream_neural_tts,
    transcribe_audio_bytes,
)


router = APIRouter()

UI_PREFS_PATH = BASE_DIR / "data" / "ui_prefs.json"
_PREFS_LOCK = threading.Lock()

DEFAULT_UI_PREFS: dict[str, Any] = {
    "graphics_profile": "balanced",  # eco | balanced | high (also maps low->eco, ultra->high)
    "reduced_motion": False,
    "show_right_panel": True,
    "character_scale": 100,
    "wake_word_enabled": False,
    "wake_word": "hey lyra",
    "barge_in_enabled": True,
    "barge_in_sensitivity": 0.045,
    "mic_enabled": True,
    "mic_device_id": "",
    "stt_mode": "auto",  # auto | browser | windows
}


def _normalize_gfx(val: str | None) -> str:
    v = (val or "balanced").strip().lower()
    if v in ("eco", "low"):
        return "eco"
    if v in ("high", "high_quality", "ultra"):
        return "high"
    return "balanced"


def load_ui_prefs() -> dict[str, Any]:
    with _PREFS_LOCK:
        UI_PREFS_PATH.parent.mkdir(parents=True, exist_ok=True)
        if not UI_PREFS_PATH.exists():
            UI_PREFS_PATH.write_text(json.dumps(DEFAULT_UI_PREFS, indent=2), encoding="utf-8")
            return dict(DEFAULT_UI_PREFS)
        try:
            raw = json.loads(UI_PREFS_PATH.read_text(encoding="utf-8-sig"))
            merged = {**DEFAULT_UI_PREFS, **(raw if isinstance(raw, dict) else {})}
            merged["graphics_profile"] = _normalize_gfx(merged.get("graphics_profile"))
            return merged
        except Exception:
            return dict(DEFAULT_UI_PREFS)


def save_ui_prefs(patch: dict[str, Any]) -> dict[str, Any]:
    cur = load_ui_prefs()
    with _PREFS_LOCK:
        for k, v in (patch or {}).items():
            if k in DEFAULT_UI_PREFS:
                cur[k] = v
        cur["graphics_profile"] = _normalize_gfx(cur.get("graphics_profile"))
        if cur["graphics_profile"] == "eco" and "reduced_motion" not in (patch or {}):
            cur["reduced_motion"] = True
        UI_PREFS_PATH.parent.mkdir(parents=True, exist_ok=True)
        UI_PREFS_PATH.write_text(json.dumps(cur, indent=2), encoding="utf-8")
        return cur


class TTSRequest(BaseModel):
    text: str
    emotion: str = ""
    profile: str = ""
    voice: str = ""
    rate: float | None = None
    pitch: float | None = None
    user_prompt: str = ""


class VoiceConfigPatch(BaseModel):
    provider: str | None = None
    elevenlabs_api_key: str | None = None
    elevenlabs_base_url: str | None = None
    elevenlabs_voice_id: str | None = None
    elevenlabs_model_id: str | None = None
    stability: float | None = None
    similarity_boost: float | None = None
    style: float | None = None
    speed: float | None = None
    use_speaker_boost: bool | None = None


class SkillPatchRequest(BaseModel):
    enabled: bool | None = None
    instructions: str | None = None


class UIPrefsPatch(BaseModel):
    graphics_profile: str | None = None
    reduced_motion: bool | None = None
    show_right_panel: bool | None = None
    character_scale: int | None = None
    wake_word_enabled: bool | None = None
    wake_word: str | None = None
    barge_in_enabled: bool | None = None
    barge_in_sensitivity: float | None = None
    mic_enabled: bool | None = None
    mic_device_id: str | None = None
    stt_mode: str | None = None


class ListenOnceReq(BaseModel):
    timeout_sec: int = 8
    device_id: str = ""
    device_label: str = ""


class TranscribeB64Req(BaseModel):
    audio_b64: str
    mime_type: str = "audio/webm"
    filename: str = "speech.webm"


@router.get("/api/voice/catalog")
async def api_voice_catalog() -> dict[str, Any]:
    pers = load_personality()
    settings = load_settings()
    cat = get_voice_catalog()
    cat["active_profile"] = pers.get("voice_profile", "cute")
    cat["emotions"] = list(SUPPORTED_EMOTIONS)
    cat["rate"] = getattr(settings, "voice_rate", 1.0)
    cat["pitch"] = getattr(settings, "voice_pitch", 1.0)
    return cat


@router.get("/api/voice/config")
async def api_get_voice_config() -> dict[str, Any]:
    return public_voice_config()


@router.post("/api/voice/config")
async def api_save_voice_config(req: VoiceConfigPatch) -> dict[str, Any]:
    patch = {k: v for k, v in req.model_dump().items() if v is not None}
    saved = save_voice_config(patch)
    return {"ok": True, **saved}


@router.get("/api/voice/mic-status")
async def api_voice_mic_status(probe: bool = Query(default=False), device_id: str = "", device_label: str = "") -> dict[str, Any]:
    return await asyncio.to_thread(check_windows_mic_status, probe, device_id, device_label)


@router.post("/api/voice/listen")
async def api_voice_listen(req: ListenOnceReq | None = None) -> dict[str, Any]:
    sec = req.timeout_sec if req else 8
    did = req.device_id if req else ""
    dlbl = req.device_label if req else ""
    return await asyncio.to_thread(listen_windows_once, sec, did, dlbl)


@router.post("/api/voice/listen/stop")
async def api_voice_listen_stop() -> dict[str, Any]:
    return await asyncio.to_thread(stop_windows_listening)


@router.post("/api/voice/transcribe")
async def api_voice_transcribe(req: TranscribeB64Req) -> dict[str, Any]:
    raw_b64 = (req.audio_b64 or "").split(",")[-1].strip()
    if not raw_b64:
        raise HTTPException(status_code=400, detail="Missing audio_b64 payload.")
    try:
        raw_bytes = base64.b64decode(raw_b64)
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid base64 audio payload.")
    return await asyncio.to_thread(transcribe_audio_bytes, raw_bytes, req.filename or "speech.webm", req.mime_type or "audio/webm")


@router.post("/api/voice/open-mic-settings")
async def api_voice_open_mic_settings() -> dict[str, Any]:
    return await asyncio.to_thread(open_windows_mic_privacy)


@router.post("/api/voice/prosody")
async def api_voice_prosody(req: TTSRequest) -> dict[str, Any]:
    pers = load_personality()
    settings = load_settings()
    cfg = load_voice_config()
    profile = req.profile or pers.get("voice_profile", "cute")
    emo_spec = detect_emotion(req.text, user_prompt=req.user_prompt or (f"{req.emotion} tone" if req.emotion else ""))
    emo = req.emotion if req.emotion in SUPPORTED_EMOTIONS else emo_spec.emotion
    prosody = resolve_voice_prosody(
        profile_id=profile,
        emotion=emo,
        user_rate=req.rate if req.rate is not None else getattr(settings, "voice_rate", 1.0),
        user_pitch=req.pitch if req.pitch is not None else getattr(settings, "voice_pitch", 1.0),
        explicit_voice=req.voice or getattr(settings, "voice_name", ""),
        elevenlabs_overrides={
            "voice_id": cfg.get("elevenlabs_voice_id", ELEVENLABS_VOICE_ID),
            "model_id": cfg.get("elevenlabs_model_id"),
            "stability": cfg.get("stability"),
            "similarity_boost": cfg.get("similarity_boost"),
            "style": cfg.get("style"),
            "speed": cfg.get("speed"),
        },
    )
    prosody["spoken_text"] = sanitize_text_for_speech(req.text)
    prosody["provider_active"] = "elevenlabs" if (cfg.get("elevenlabs_api_key") and cfg.get("provider") != "edge-tts") else "edge-tts-fallback"
    return prosody


@router.post("/api/voice/tts")
async def api_voice_tts(req: TTSRequest) -> StreamingResponse:
    pers = load_personality()
    settings = load_settings()
    cfg = load_voice_config()
    profile = req.profile or pers.get("voice_profile", "cute")
    emo_spec = detect_emotion(req.text, user_prompt=req.user_prompt or (f"{req.emotion} tone" if req.emotion else ""))
    emo = req.emotion if req.emotion in SUPPORTED_EMOTIONS else emo_spec.emotion
    rate = req.rate if req.rate is not None else getattr(settings, "voice_rate", 1.0)
    pitch = req.pitch if req.pitch is not None else getattr(settings, "voice_pitch", 1.0)
    voice_name = req.voice or getattr(settings, "voice_name", "")

    clean = sanitize_text_for_speech(req.text)
    if not clean:
        raise HTTPException(status_code=400, detail="Nothing speakable in text.")

    prosody = resolve_voice_prosody(
        profile_id=profile,
        emotion=emo,
        user_rate=rate,
        user_pitch=pitch,
        explicit_voice=voice_name,
        elevenlabs_overrides={
            "voice_id": cfg.get("elevenlabs_voice_id", ELEVENLABS_VOICE_ID),
            "model_id": cfg.get("elevenlabs_model_id"),
            "stability": cfg.get("stability"),
            "similarity_boost": cfg.get("similarity_boost"),
            "style": cfg.get("style"),
            "speed": cfg.get("speed"),
        },
    )

    stream = stream_neural_tts(
        clean,
        profile=profile,
        emotion=emo,
        user_prompt=req.user_prompt,
        rate=rate,
        pitch=pitch,
        voice_name=voice_name,
    )
    try:
        first_chunk = await stream.__anext__()
    except StopAsyncIteration:
        raise HTTPException(status_code=503, detail="TTS returned empty audio stream.")
    except Exception as exc:
        raise HTTPException(status_code=503, detail=str(exc))

    live_status = public_voice_config().get("last_voice_status", {})
    actual_prov = live_status.get("provider") or "auto"
    actual_vid = live_status.get("voice_id") or prosody["elevenlabs"]["voice_id"]
    notice = live_status.get("notice") or ""

    async def audio_gen():
        if first_chunk:
            yield first_chunk
        async for chunk in stream:
            yield chunk

    headers = {
        "X-Lyra-Emotion": prosody["emotion"],
        "X-Lyra-Expression": prosody["expression"],
        "X-Lyra-Voice": actual_vid,
        "X-Lyra-Provider": f"{actual_prov}:{actual_vid}",
        "X-Lyra-Voice-Notice": notice[:220],
        "Cache-Control": "no-store",
    }
    return StreamingResponse(audio_gen(), media_type="audio/mpeg", headers=headers)


# --- In-Built Browser & Visual Inspection Routes ---

class BrowserNavReq(BaseModel):
    url: str
    mobile: bool = False


class BrowserInspectReq(BaseModel):
    url: str = ""
    check_mobile: bool = True


class BrowserClickReq(BaseModel):
    selector: str = ""
    x: float | None = None
    y: float | None = None


class BrowserTypeReq(BaseModel):
    text: str
    selector: str = ""
    press_enter: bool = True


class BrowserScrollReq(BaseModel):
    delta_y: int = 450


@router.get("/api/browser/state")
async def api_browser_state() -> dict[str, Any]:
    return await asyncio.to_thread(browser_state)


@router.post("/api/browser/navigate")
async def api_browser_navigate(req: BrowserNavReq) -> dict[str, Any]:
    return await asyncio.to_thread(browser_navigate, req.url, req.mobile)


@router.post("/api/browser/inspect")
async def api_browser_inspect(req: BrowserInspectReq) -> dict[str, Any]:
    return await asyncio.to_thread(browser_inspect, req.url, req.check_mobile)


@router.post("/api/browser/click")
async def api_browser_click(req: BrowserClickReq) -> dict[str, Any]:
    return await asyncio.to_thread(browser_click, req.selector, req.x, req.y)


@router.post("/api/browser/type")
async def api_browser_type(req: BrowserTypeReq) -> dict[str, Any]:
    return await asyncio.to_thread(browser_type, req.text, req.selector, req.press_enter)


@router.post("/api/browser/scroll")
async def api_browser_scroll(req: BrowserScrollReq) -> dict[str, Any]:
    return await asyncio.to_thread(browser_scroll, req.delta_y)


@router.post("/api/browser/back")
async def api_browser_back() -> dict[str, Any]:
    return await asyncio.to_thread(browser_back)


@router.get("/api/skills")
async def api_get_skills() -> dict[str, Any]:
    return {"skills": load_skills()}


@router.post("/api/skills/{skill_id}")
async def api_update_skill(skill_id: str, req: SkillPatchRequest) -> dict[str, Any]:
    patch: dict[str, Any] = {}
    if req.enabled is not None:
        patch["enabled"] = req.enabled
    if req.instructions is not None:
        patch["instructions"] = req.instructions
    updated = update_skill(skill_id, patch)
    if not updated:
        raise HTTPException(status_code=404, detail="Skill not found")
    return {"ok": True, "skill": updated}


@router.get("/api/ui-prefs")
async def api_get_ui_prefs() -> dict[str, Any]:
    prefs = load_ui_prefs()
    prefs["expressions"] = list(EXPRESSION_ASSETS)
    prefs["voice_profiles"] = list(VOICE_PROFILES.values())
    prefs["emotions"] = list(SUPPORTED_EMOTIONS)
    return prefs


@router.post("/api/ui-prefs")
async def api_save_ui_prefs(req: UIPrefsPatch) -> dict[str, Any]:
    patch = {k: v for k, v in req.model_dump().items() if v is not None}
    saved = save_ui_prefs(patch)
    return {"ok": True, **saved}


@router.get("/api/evals/run")
async def api_run_evals(include_tts: bool = Query(default=False)) -> dict[str, Any]:
    return run_offline_eval_suite(include_tts_network=include_tts)


@router.post("/api/evals/check-reply")
async def api_check_reply(req: TTSRequest) -> dict[str, Any]:
    pers = load_personality()
    rlen = pers.get("response_length", "short")
    emo = detect_emotion(req.text, user_prompt=req.user_prompt)
    return {
        "response_length_mode": rlen,
        "verbosity": check_verbosity_metrics(req.text, target_mode=rlen),
        "emotion": emo.to_dict(),
    }
