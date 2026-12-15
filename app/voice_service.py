"""Hybrid Female Voice Synthesis Service for LYRA 2.0.

Primary Engine (when configured): ElevenLabs REST Streaming TTS (`/v1/text-to-speech/{voice_id}/stream`)
pinned by default to Hizume (`PJVnSwEv2rcQhD2Eh8hi`) using strictly documented parameters:
`model_id`, `stability`, `similarity_boost`, `style`, `use_speaker_boost`, `speed`.
Automatic Offline/Keyless Fallback: Adult female Edge Neural TTS (`en-US-AvaMultilingualNeural`,
`en-US-JennyNeural`, `en-US-AriaNeural`, `en-US-EmmaMultilingualNeural`) and Windows SAPI.
"""

from __future__ import annotations

import json
import os
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, AsyncIterator

import httpx

from app.config import BASE_DIR
from app.emotion import (
    ELEVENLABS_DEFAULT_MODEL,
    ELEVENLABS_SUPPORTED_MODELS,
    ELEVENLABS_VOICE_ID,
    ELEVENLABS_VOICE_NAME,
    VOICE_PROFILES,
    detect_emotion,
    resolve_voice_prosody,
    sanitize_text_for_speech,
)

try:
    import edge_tts  # type: ignore

    HAS_EDGE_TTS = True
except Exception:
    edge_tts = None
    HAS_EDGE_TTS = False


ELEVENLABS_PREMADE_FEMALE_FALLBACK = "EXAVITQu4vr4xnSDxMaL"  # Sarah (mature, warm, soft)
_LAST_VOICE_STATUS: dict[str, Any] = {
    "provider": "",
    "voice_id": "",
    "notice": "",
}
_BLOCKED_VOICE_IDS: set[str] = set()
_PROC_LOCK = threading.Lock()
_CFG_LOCK = threading.Lock()
_ACTIVE_PROC: subprocess.Popen[str] | None = None
_ACTIVE_STREAM_EPOCH = 0
_VOICES_CACHE: list[dict[str, Any]] = []
_VOICES_CACHE_TS = 0.0

VOICE_CONFIG_PATH = BASE_DIR / "data" / "voice_config.json"
DEFAULT_VOICE_CONFIG: dict[str, Any] = {
    "provider": "auto",  # auto (elevenlabs if key exists -> edge-tts fallback) | elevenlabs | edge-tts
    "elevenlabs_api_key": "",
    "elevenlabs_base_url": "https://api.elevenlabs.io/v1",
    "elevenlabs_voice_id": ELEVENLABS_VOICE_ID,
    "elevenlabs_voice_name": ELEVENLABS_VOICE_NAME,
    "elevenlabs_model_id": ELEVENLABS_DEFAULT_MODEL,
    "stability": 0.48,
    "similarity_boost": 0.81,
    "style": 0.26,
    "speed": 0.95,
    "use_speaker_boost": True,
}

CURATED_VOICES: list[dict[str, Any]] = [
    {
        "name": "o6qTxWUeRyzRYZyUNDVJ",
        "label": "ElevenLabs — Irina (Energetic Girl Feminine · Paid Library)",
        "gender": "Female",
        "culture": "en-US",
        "provider": "elevenlabs",
        "recommended_profile": "playful",
    },
    {
        "name": "FGY2WhTYpPnrIDTdsKH5",
        "label": "ElevenLabs — Laura (Bright Girl Feminine · Free Tier)",
        "gender": "Female",
        "culture": "en-US",
        "provider": "elevenlabs",
        "recommended_profile": "cute",
    },
    {
        "name": "EXAVITQu4vr4xnSDxMaL",
        "label": "ElevenLabs — Sarah (Soft Warm Feminine)",
        "gender": "Female",
        "culture": "en-US",
        "provider": "elevenlabs",
        "recommended_profile": "sweet",
    },
    {
        "name": "Xb7hH8MSUJpSbSDYk0k2",
        "label": "ElevenLabs — Alice (Clear Friendly Feminine)",
        "gender": "Female",
        "culture": "en-GB",
        "provider": "elevenlabs",
        "recommended_profile": "confident",
    },
    {
        "name": "en-US-AvaMultilingualNeural",
        "label": "LYRA Adult Soft Fallback (en-US-AvaMultilingualNeural)",
        "gender": "Female",
        "culture": "en-US",
        "provider": "edge-tts",
        "recommended_profile": "cute",
    },
    {
        "name": "en-US-JennyNeural",
        "label": "LYRA Warm Sweet Fallback (en-US-JennyNeural)",
        "gender": "Female",
        "culture": "en-US",
        "provider": "edge-tts",
        "recommended_profile": "sweet",
    },
    {
        "name": "en-US-AriaNeural",
        "label": "LYRA Cheeky Playful Fallback (en-US-AriaNeural)",
        "gender": "Female",
        "culture": "en-US",
        "provider": "edge-tts",
        "recommended_profile": "playful",
    },
    {
        "name": "en-US-EmmaMultilingualNeural",
        "label": "LYRA Confident Poised Fallback (en-US-EmmaMultilingualNeural)",
        "gender": "Female",
        "culture": "en-US",
        "provider": "edge-tts",
        "recommended_profile": "confident",
    },
    {
        "name": "ja-JP-NanamiNeural",
        "label": "LYRA Japanese Neural Fallback (ja-JP-NanamiNeural)",
        "gender": "Female",
        "culture": "ja-JP",
        "provider": "edge-tts",
        "recommended_profile": "anime",
    },
]


def _win_no_window_flags() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _mask_secret(raw: str) -> str:
    val = (raw or "").strip()
    if not val:
        return ""
    if len(val) <= 8:
        return "*" * len(val)
    return f"{val[:4]}...{val[-4:]}"


def load_voice_config() -> dict[str, Any]:
    with _CFG_LOCK:
        VOICE_CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
        raw: dict[str, Any] = {}
        if VOICE_CONFIG_PATH.exists():
            try:
                loaded = json.loads(VOICE_CONFIG_PATH.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    raw = loaded
            except Exception:
                raw = {}
        cfg = {**DEFAULT_VOICE_CONFIG, **raw}
        if not (cfg.get("elevenlabs_api_key") or "").strip():
            env_key = os.environ.get("ELEVENLABS_API_KEY") or os.environ.get("ELEVEN_API_KEY") or ""
            if env_key.strip():
                cfg["elevenlabs_api_key"] = env_key.strip()
        if not (cfg.get("elevenlabs_voice_id") or "").strip():
            cfg["elevenlabs_voice_id"] = ELEVENLABS_VOICE_ID
        if cfg.get("elevenlabs_model_id") not in ELEVENLABS_SUPPORTED_MODELS:
            cfg["elevenlabs_model_id"] = ELEVENLABS_DEFAULT_MODEL
        if not VOICE_CONFIG_PATH.exists():
            to_save = {k: v for k, v in cfg.items() if k != "elevenlabs_api_key" or raw.get("elevenlabs_api_key")}
            to_save.setdefault("elevenlabs_api_key", "")
            VOICE_CONFIG_PATH.write_text(json.dumps(to_save, indent=2), encoding="utf-8")
        return cfg


def public_voice_config() -> dict[str, Any]:
    """Return frontend-safe voice config without ever exposing raw ElevenLabs API keys."""
    cfg = load_voice_config()
    raw_key = (cfg.get("elevenlabs_api_key") or "").strip()
    out = {k: v for k, v in cfg.items() if k != "elevenlabs_api_key"}
    out["has_elevenlabs_key"] = bool(raw_key)
    out["elevenlabs_key_masked"] = _mask_secret(raw_key)
    out["supported_models"] = list(ELEVENLABS_SUPPORTED_MODELS)
    out["last_voice_status"] = dict(_LAST_VOICE_STATUS)
    return out


def save_voice_config(patch: dict[str, Any]) -> dict[str, Any]:
    with _CFG_LOCK:
        VOICE_CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
        existing: dict[str, Any] = dict(DEFAULT_VOICE_CONFIG)
        if VOICE_CONFIG_PATH.exists():
            try:
                loaded = json.loads(VOICE_CONFIG_PATH.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    existing.update(loaded)
            except Exception:
                pass

        for k, v in (patch or {}).items():
            if k not in DEFAULT_VOICE_CONFIG:
                continue
            if k == "elevenlabs_api_key":
                if isinstance(v, str) and v.strip():
                    existing[k] = v.strip()
                continue
            if v is not None:
                existing[k] = v

        if not (existing.get("elevenlabs_voice_id") or "").strip():
            existing["elevenlabs_voice_id"] = ELEVENLABS_VOICE_ID
        if existing.get("elevenlabs_model_id") not in ELEVENLABS_SUPPORTED_MODELS:
            existing["elevenlabs_model_id"] = ELEVENLABS_DEFAULT_MODEL

        existing["stability"] = round(max(0.0, min(1.0, float(existing.get("stability", 0.48)))), 3)
        existing["similarity_boost"] = round(max(0.0, min(1.0, float(existing.get("similarity_boost", 0.81)))), 3)
        existing["style"] = round(max(0.0, min(1.0, float(existing.get("style", 0.26)))), 3)
        existing["speed"] = round(max(0.7, min(1.2, float(existing.get("speed", 0.95)))), 3)
        existing["use_speaker_boost"] = bool(existing.get("use_speaker_boost", True))

        VOICE_CONFIG_PATH.write_text(json.dumps(existing, indent=2), encoding="utf-8")
    _BLOCKED_VOICE_IDS.clear()
    return public_voice_config()


def list_system_voices() -> list[dict[str, Any]]:
    """Return Hizume (ElevenLabs), adult Edge-TTS voices, and local Windows SAPI voices."""
    global _VOICES_CACHE, _VOICES_CACHE_TS
    now = time.time()
    if _VOICES_CACHE and (now - _VOICES_CACHE_TS) < 120:
        return _VOICES_CACHE

    voices: list[dict[str, Any]] = [dict(CURATED_VOICES[0])]
    if HAS_EDGE_TTS:
        voices.extend(dict(v) for v in CURATED_VOICES[1:])

    ps = (
        "Add-Type -AssemblyName System.Speech; "
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
        "$s.GetInstalledVoices() | ForEach-Object { $v = $_.VoiceInfo; "
        "[PSCustomObject]@{ name=$v.Name; gender=$v.Gender.ToString(); culture=$v.Culture.Name; provider='windows-sapi' } "
        "} | ConvertTo-Json -Compress"
    )
    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps],
            capture_output=True,
            text=True,
            timeout=6,
            creationflags=_win_no_window_flags(),
        )
        raw = (res.stdout or "").strip()
        if raw:
            data = json.loads(raw)
            items = [data] if isinstance(data, dict) else list(data)
            for item in items:
                voices.append(
                    {
                        "name": item.get("name", ""),
                        "label": f"{item.get('name', 'System')} (Offline SAPI)",
                        "gender": item.get("gender", ""),
                        "culture": item.get("culture", ""),
                        "provider": "windows-sapi",
                    }
                )
    except Exception:
        pass

    if len(voices) == 1:
        voices.append(
            {
                "name": "Microsoft Zira Desktop",
                "label": "Microsoft Zira Desktop (Offline SAPI)",
                "gender": "Female",
                "culture": "en-US",
                "provider": "windows-sapi",
            }
        )

    _VOICES_CACHE = voices
    _VOICES_CACHE_TS = now
    return voices


def get_voice_catalog() -> dict[str, Any]:
    return {
        "has_edge_tts": HAS_EDGE_TTS,
        "elevenlabs_config": public_voice_config(),
        "profiles": list(VOICE_PROFILES.values()),
        "voices": list_system_voices(),
    }


def stop_speaking() -> dict[str, Any]:
    """Immediately stop any active TTS stream or Windows SAPI speech process."""
    global _ACTIVE_PROC, _ACTIVE_STREAM_EPOCH
    stopped = False
    with _PROC_LOCK:
        _ACTIVE_STREAM_EPOCH += 1
        if _ACTIVE_PROC and _ACTIVE_PROC.poll() is None:
            try:
                _ACTIVE_PROC.kill()
                stopped = True
            except Exception:
                pass
        _ACTIVE_PROC = None
    return {"ok": True, "stopped": stopped, "epoch": _ACTIVE_STREAM_EPOCH}


def _sapi_rate_from_float(rate: float) -> int:
    val = round((float(rate or 1.0) - 1.0) * 10)
    return max(-6, min(6, val))


def speak_female(
    text: str,
    voice_name: str = "Microsoft Zira Desktop",
    rate: float = 0.96,
    blocking: bool = False,
) -> dict[str, Any]:
    """Speak clean text via Windows System.Speech offline fallback."""
    global _ACTIVE_PROC
    clean = sanitize_text_for_speech(text)[:1500]
    if not clean:
        return {"ok": True, "spoken": False, "reason": "empty"}

    stop_speaking()
    sapi_voice = voice_name if ("Desktop" in (voice_name or "") or "SAPI" in (voice_name or "")) else "Microsoft Zira Desktop"
    escaped = clean.replace("'", "''")
    v_esc = sapi_voice.replace("'", "''")
    sapi_rate = _sapi_rate_from_float(rate)

    ps = (
        "Add-Type -AssemblyName System.Speech; "
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
        f"try {{ $s.SelectVoice('{v_esc}') }} catch {{ try {{ $s.SelectVoiceByHints('Female') }} catch {{}} }}; "
        f"$s.Rate = {sapi_rate}; "
        f"$s.Speak('{escaped}');"
    )
    try:
        proc = subprocess.Popen(
            ["powershell", "-NoProfile", "-Command", ps],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            text=True,
            creationflags=_win_no_window_flags(),
        )
        with _PROC_LOCK:
            _ACTIVE_PROC = proc
        if blocking:
            proc.wait(timeout=35)
        return {"ok": True, "spoken": True, "provider": "windows-sapi", "voice": sapi_voice}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def build_elevenlabs_payload(text: str, prosody: dict[str, Any]) -> dict[str, Any]:
    """Build strictly documented ElevenLabs TTS request JSON with no invented parameters."""
    el = prosody.get("elevenlabs", {})
    vs = el.get("voice_settings", {})
    return {
        "text": text,
        "model_id": el.get("model_id", ELEVENLABS_DEFAULT_MODEL),
        "voice_settings": {
            "stability": float(vs.get("stability", 0.48)),
            "similarity_boost": float(vs.get("similarity_boost", 0.81)),
            "style": float(vs.get("style", 0.26)),
            "use_speaker_boost": bool(vs.get("use_speaker_boost", True)),
            "speed": float(vs.get("speed", 0.95)),
        },
    }


async def stream_elevenlabs_tts(
    text: str,
    *,
    prosody: dict[str, Any],
    api_key: str,
    base_url: str = "https://api.elevenlabs.io/v1",
    voice_id_override: str = "",
) -> AsyncIterator[bytes]:
    """Stream MP3 audio from ElevenLabs `/text-to-speech/{voice_id}/stream`."""
    voice_id = (voice_id_override or prosody["elevenlabs"]["voice_id"]).strip()
    payload = build_elevenlabs_payload(text, prosody)
    url = f"{base_url.rstrip('/')}/text-to-speech/{voice_id}/stream?output_format=mp3_44100_128"
    headers = {
        "xi-api-key": api_key.strip(),
        "Content-Type": "application/json",
        "Accept": "audio/mpeg",
    }

    with _PROC_LOCK:
        my_epoch = _ACTIVE_STREAM_EPOCH

    async with httpx.AsyncClient(timeout=httpx.Timeout(25.0, connect=8.0)) as client:
        async with client.stream("POST", url, headers=headers, json=payload) as resp:
            if resp.status_code != 200:
                detail = (await resp.aread()).decode("utf-8", errors="replace")[:300]
                raise RuntimeError(f"ElevenLabs HTTP {resp.status_code}: {detail}")
            async for chunk in resp.aiter_bytes(chunk_size=4096):
                with _PROC_LOCK:
                    if _ACTIVE_STREAM_EPOCH != my_epoch:
                        break
                if chunk:
                    yield chunk


async def stream_neural_tts(
    text: str,
    *,
    profile: str = "cute",
    emotion: str = "",
    user_prompt: str = "",
    rate: float = 1.0,
    pitch: float = 1.0,
    voice_name: str = "",
) -> AsyncIterator[bytes]:
    """Stream MP3 audio cleanly: Hizume -> premade ElevenLabs adult fallback (on 402) -> Edge-TTS."""
    clean = sanitize_text_for_speech(text)[:2200]
    if not clean:
        return

    cfg = load_voice_config()
    emo_spec = detect_emotion(text, user_prompt=user_prompt or (f"{emotion} tone" if emotion else ""))
    target_emo = emotion or emo_spec.emotion
    prosody = resolve_voice_prosody(
        profile_id=profile,
        emotion=target_emo,
        user_rate=rate,
        user_pitch=pitch,
        explicit_voice=voice_name,
        elevenlabs_overrides={
            "voice_id": cfg.get("elevenlabs_voice_id"),
            "model_id": cfg.get("elevenlabs_model_id"),
            "stability": cfg.get("stability"),
            "similarity_boost": cfg.get("similarity_boost"),
            "style": cfg.get("style"),
            "speed": cfg.get("speed"),
        },
    )

    api_key = (cfg.get("elevenlabs_api_key") or "").strip()
    provider_pref = (cfg.get("provider") or "auto").lower()
    base_url = cfg.get("elevenlabs_base_url", "https://api.elevenlabs.io/v1")
    explicit_non_el = bool(voice_name and ("neural" in voice_name.lower() or "desktop" in voice_name.lower()))

    if api_key and provider_pref in ("auto", "elevenlabs") and not explicit_non_el:
        primary_id = prosody["elevenlabs"]["voice_id"]
        if primary_id in _BLOCKED_VOICE_IDS and provider_pref == "auto":
            primary_id = ELEVENLABS_PREMADE_FEMALE_FALLBACK
        try:
            yielded = False
            async for chunk in stream_elevenlabs_tts(clean, prosody=prosody, api_key=api_key, base_url=base_url, voice_id_override=primary_id):
                if not yielded:
                    _LAST_VOICE_STATUS.update({"provider": "elevenlabs", "voice_id": primary_id, "notice": ""})
                yielded = True
                yield chunk
            if yielded:
                return
        except Exception as primary_exc:
            msg = str(primary_exc)
            if "402" in msg or "paid_plan_required" in msg:
                _BLOCKED_VOICE_IDS.add(primary_id)
                _LAST_VOICE_STATUS.update({
                    "provider": "elevenlabs-premade",
                    "voice_id": ELEVENLABS_PREMADE_FEMALE_FALLBACK,
                    "notice": f"Voice {primary_id} requires paid plan; using ElevenLabs Sarah.",
                })
                try:
                    yielded_fb = False
                    async for chunk in stream_elevenlabs_tts(
                        clean,
                        prosody=prosody,
                        api_key=api_key,
                        base_url=base_url,
                        voice_id_override=ELEVENLABS_PREMADE_FEMALE_FALLBACK,
                    ):
                        yielded_fb = True
                        yield chunk
                    if yielded_fb:
                        return
                except Exception as fb_exc:
                    _LAST_VOICE_STATUS["notice"] = f"ElevenLabs fallback error: {fb_exc}"
            else:
                _LAST_VOICE_STATUS.update({"provider": "edge-tts", "voice_id": prosody["edge_voice"], "notice": msg[:180]})
            if provider_pref == "elevenlabs" and "402" not in msg:
                raise

    if not HAS_EDGE_TTS:
        raise RuntimeError("Neither ElevenLabs API key nor edge-tts fallback is available.")

    with _PROC_LOCK:
        my_epoch = _ACTIVE_STREAM_EPOCH

    _LAST_VOICE_STATUS.update({"provider": "edge-tts", "voice_id": prosody["edge_voice"], "notice": _LAST_VOICE_STATUS.get("notice", "")})
    comm = edge_tts.Communicate(
        clean,
        prosody["edge_voice"],
        rate=prosody["edge_rate"],
        pitch=prosody["edge_pitch"],
        volume=prosody["edge_volume"],
    )
    async for chunk in comm.stream():
        with _PROC_LOCK:
            if _ACTIVE_STREAM_EPOCH != my_epoch:
                break
        if chunk.get("type") == "audio" and chunk.get("data"):
            yield bytes(chunk["data"])


def _win_no_window() -> int:
    """Return CREATE_NO_WINDOW on Windows so subprocesses stay hidden."""
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


def check_windows_mic_status() -> dict[str, Any]:
    """Inspect Windows microphone privacy consent, sound devices, and native recognizer readiness."""
    if os.name != "nt":
        return {"ok": True, "os_mic_allowed": True, "native_stt_ready": False, "devices": []}

    ps = (
        "$out = @{ os_mic_allowed = $true; privacy_value = 'Allow'; native_stt_ready = $false; "
        "recognizer = ''; devices = @(); error = '' }; "
        "try { "
        "  $hkcu = 'HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\CapabilityAccessManager\\ConsentStore\\microphone'; "
        "  if (Test-Path $hkcu) { "
        "    $v = (Get-ItemProperty -Path $hkcu -Name Value -ErrorAction SilentlyContinue).Value; "
        "    if ($v) { $out.privacy_value = $v; if ($v -ne 'Allow') { $out.os_mic_allowed = $false } } "
        "  } "
        "} catch {} "
        "try { "
        "  $devs = Get-CimInstance Win32_SoundDevice -ErrorAction SilentlyContinue | Where-Object { $_.Status -eq 'OK' } | Select-Object -ExpandProperty Name; "
        "  if ($devs) { $out.devices = @($devs) } "
        "} catch {} "
        "try { "
        "  Add-Type -AssemblyName System.Speech; "
        "  $rec = New-Object System.Speech.Recognition.SpeechRecognitionEngine; "
        "  $out.recognizer = $rec.RecognizerInfo.Name; "
        "  $rec.LoadGrammar((New-Object System.Speech.Recognition.DictationGrammar)); "
        "  $rec.SetInputToDefaultAudioDevice(); "
        "  $out.native_stt_ready = $true; "
        "  $rec.Dispose(); "
        "} catch { $out.error = $_.Exception.Message } "
        "$out | ConvertTo-Json -Compress -Depth 3"
    )
    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps],
            capture_output=True,
            text=True,
            timeout=8,
            creationflags=_win_no_window(),
        )
        raw = (res.stdout or "").strip()
        if raw:
            parsed = json.loads(raw)
            parsed["ok"] = True
            return parsed
    except Exception as exc:
        return {"ok": False, "os_mic_allowed": True, "native_stt_ready": False, "error": str(exc)}
    return {"ok": True, "os_mic_allowed": True, "native_stt_ready": False}


def listen_windows_once(timeout_sec: int = 8) -> dict[str, Any]:
    """Recognize one spoken utterance using Windows native System.Speech.Recognition."""
    if os.name != "nt":
        return {"ok": False, "error": "Windows native speech recognition is only available on Windows."}
    sec = max(3, min(20, int(timeout_sec or 8)))
    ps = (
        "Add-Type -AssemblyName System.Speech; "
        "$out = @{ ok = $false; text = ''; confidence = 0; provider = 'windows-speech'; error = '' }; "
        "try { "
        "  $rec = New-Object System.Speech.Recognition.SpeechRecognitionEngine; "
        "  $rec.LoadGrammar((New-Object System.Speech.Recognition.DictationGrammar)); "
        "  $rec.SetInputToDefaultAudioDevice(); "
        f"  $rec.InitialSilenceTimeout = [TimeSpan]::FromSeconds({sec}); "
        "  $rec.EndSilenceTimeout = [TimeSpan]::FromSeconds(1.1); "
        f"  $res = $rec.Recognize([TimeSpan]::FromSeconds({sec + 2})); "
        "  $rec.Dispose(); "
        "  if ($res -and $res.Text) { "
        "    $out.ok = $true; $out.text = $res.Text; $out.confidence = [math]::Round($res.Confidence, 3); "
        "  } else { "
        "    $out.error = 'No speech heard from default Windows microphone.'; "
        "  } "
        "} catch { $out.error = $_.Exception.Message } "
        "$out | ConvertTo-Json -Compress"
    )
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps],
            capture_output=True,
            text=True,
            timeout=sec + 8,
            creationflags=_win_no_window(),
        )
        raw = (proc.stdout or "").strip()
        if raw:
            return json.loads(raw)
        return {"ok": False, "error": (proc.stderr or "Speech recognition returned no output.").strip()[:220]}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def open_windows_mic_privacy() -> dict[str, Any]:
    """Open Windows Microphone privacy settings cleanly."""
    if os.name != "nt":
        return {"ok": False, "error": "Windows only"}
    try:
        os.startfile("ms-settings:privacy-microphone")  # type: ignore[attr-defined]
        return {"ok": True}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
