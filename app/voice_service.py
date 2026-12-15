"""Hybrid Female Voice Synthesis Service for LYRA 2.0.

Primary Engine (when configured): ElevenLabs REST Streaming TTS (`/v1/text-to-speech/{voice_id}/stream`)
pinned by default to Hizume (`PJVnSwEv2rcQhD2Eh8hi`) using strictly documented parameters:
`model_id`, `stability`, `similarity_boost`, `style`, `use_speaker_boost`, `speed`.
Automatic Offline/Keyless Fallback: Adult female Edge Neural TTS (`en-US-AvaMultilingualNeural`,
`en-US-JennyNeural`, `en-US-AriaNeural`, `en-US-EmmaMultilingualNeural`) and Windows SAPI.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import io
import json
import math
import os
import re
import struct
import subprocess
import tempfile
import threading
import time
import wave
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


ELEVENLABS_PREMADE_FEMALE_FALLBACK = "FGY2WhTYpPnrIDTdsKH5"  # Laura (bright, clear, feminine free tier)
ELEVENLABS_PREMADE_SECONDARY_FALLBACK = "EXAVITQu4vr4xnSDxMaL"  # Sarah (soft, warm free tier)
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
                loaded = json.loads(VOICE_CONFIG_PATH.read_text(encoding="utf-8-sig"))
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
                loaded = json.loads(VOICE_CONFIG_PATH.read_text(encoding="utf-8-sig"))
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
                    "notice": f"Voice {primary_id} requires paid plan; using ElevenLabs Laura (Free Tier).",
                })
                for fb_id in (ELEVENLABS_PREMADE_FEMALE_FALLBACK, ELEVENLABS_PREMADE_SECONDARY_FALLBACK):
                    if fb_id == primary_id:
                        continue
                    try:
                        yielded_fb = False
                        async for chunk in stream_elevenlabs_tts(
                            clean,
                            prosody=prosody,
                            api_key=api_key,
                            base_url=base_url,
                            voice_id_override=fb_id,
                        ):
                            if not yielded_fb:
                                _LAST_VOICE_STATUS["voice_id"] = fb_id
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


_CAPTURE_STOP_EVENT = threading.Event()
_CAPTURE_LOCK = threading.Lock()
_LAST_CAPTURE_RMS = 0.0
_LAST_MIC_LOCK = threading.Lock()


class _WAVEINCAPSW(ctypes.Structure):
    _fields_ = [
        ("wMid", wt.WORD),
        ("wPid", wt.WORD),
        ("vDriverVersion", wt.DWORD),
        ("szPname", wt.WCHAR * 32),
        ("dwFormats", wt.DWORD),
        ("wChannels", wt.WORD),
        ("wReserved1", wt.WORD),
    ]


class _WAVEFORMATEX(ctypes.Structure):
    _fields_ = [
        ("wFormatTag", wt.WORD),
        ("nChannels", wt.WORD),
        ("nSamplesPerSec", wt.DWORD),
        ("nAvgBytesPerSec", wt.DWORD),
        ("nBlockAlign", wt.WORD),
        ("wBitsPerSample", wt.WORD),
        ("cbSize", wt.WORD),
    ]


class _WAVEHDR(ctypes.Structure):
    _fields_ = [
        ("lpData", ctypes.c_char_p),
        ("dwBufferLength", wt.DWORD),
        ("dwBytesRecorded", wt.DWORD),
        ("dwUser", ctypes.POINTER(wt.DWORD)),
        ("dwFlags", wt.DWORD),
        ("dwLoops", wt.DWORD),
        ("lpNext", ctypes.c_void_p),
        ("reserved", ctypes.c_void_p),
    ]


def list_winmm_capture_devices() -> list[dict[str, Any]]:
    """Enumerate Windows hardware/virtual microphone recording endpoints via winmm."""
    if os.name != "nt":
        return []
    devices: list[dict[str, Any]] = []
    try:
        winmm = ctypes.windll.winmm
        count = int(winmm.waveInGetNumDevs())
        for idx in range(count):
            caps = _WAVEINCAPSW()
            if winmm.waveInGetDevCapsW(idx, ctypes.byref(caps), ctypes.sizeof(caps)) == 0:
                devices.append(
                    {
                        "id": f"winmm:{idx}",
                        "index": idx,
                        "name": caps.szPname.strip(),
                        "channels": int(caps.wChannels or 1),
                    }
                )
    except Exception:
        pass
    return devices


def resolve_winmm_device_index(device_id: str = "", device_label: str = "") -> tuple[int, str]:
    """Match selected browser/UI microphone ID or label to the Windows WinMM device index."""
    devs = list_winmm_capture_devices()
    did = (device_id or "").strip()
    if did.startswith("winmm:"):
        try:
            idx = int(did.split(":", 1)[1])
            for d in devs:
                if d["index"] == idx:
                    return idx, d["name"]
        except ValueError:
            pass
    lbl = (device_label or "").strip().lower()
    if lbl and devs:
        for d in devs:
            dn = d["name"].lower()
            if dn == lbl or dn in lbl or lbl in dn:
                return d["index"], d["name"]
        # Partial hardware keyword match (e.g. "fifine", "realtek", "broadcast")
        tokens = [tok for tok in re.split(r"[\s()\-_:]+", lbl) if len(tok) >= 4 and tok not in ("microphone", "default", "audio", "device", "input")]
        for tok in tokens:
            for d in devs:
                if tok in d["name"].lower():
                    return d["index"], d["name"]
    default_name = devs[0]["name"] if devs else "System Default Microphone"
    return -1, default_name


def _pcm_rms(raw_pcm: bytes) -> float:
    if len(raw_pcm) < 4:
        return 0.0
    n = len(raw_pcm) // 2
    samples = struct.unpack(f"<{n}h", raw_pcm[: n * 2])
    return math.sqrt(sum(s * s for s in samples) / max(1, n)) / 32768.0


def _pcm_to_wav_bytes(pcm: bytes, sample_rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm)
    return buf.getvalue()


def _downmix_stereo_to_mono(raw_pcm: bytes) -> bytes:
    n = len(raw_pcm) // 4
    if n <= 0:
        return raw_pcm
    frames = struct.unpack(f"<{n * 2}h", raw_pcm[: n * 4])
    mono = [(frames[i] + frames[i + 1]) // 2 for i in range(0, n * 2, 2)]
    return struct.pack(f"<{n}h", *mono)


def _boost_low_gain_pcm(raw_pcm: bytes) -> bytes:
    """Normalize quiet laptop/headset microphone audio safely before speech recognition."""
    n = len(raw_pcm) // 2
    if n < 2:
        return raw_pcm
    samples = struct.unpack(f"<{n}h", raw_pcm[: n * 2])
    peak = max(abs(s) for s in samples)
    if 65 <= peak < 7200:
        gain = min(12.0, 21000.0 / float(peak))
        boosted = [max(-32768, min(32767, int(s * gain))) for s in samples]
        return struct.pack(f"<{n}h", *boosted)
    return raw_pcm


def _open_winmm_stream(winmm: Any, device_index: int) -> tuple[ctypes.c_void_p, int, int]:
    """Try common sample-rate/channel combinations across headsets, USB mics, and Realtek codecs."""
    candidates_idx = [device_index] + ([-1] if device_index != -1 else [])
    formats = ((16000, 1), (44100, 1), (48000, 2), (48000, 1), (16000, 2))
    last_rc = -1
    for idx in candidates_idx:
        for sr, ch in formats:
            wfx = _WAVEFORMATEX(1, ch, sr, sr * ch * 2, ch * 2, 16, 0)
            hwi = ctypes.c_void_p()
            rc = winmm.waveInOpen(ctypes.byref(hwi), idx & 0xFFFFFFFF, ctypes.byref(wfx), 0, 0, 0)
            if rc == 0:
                return hwi, sr, ch
            last_rc = rc
    raise RuntimeError(f"Could not open Windows microphone across standard audio formats (winmm error {last_rc})")


def _capture_pcm_chunks(device_index: int = -1, duration_sec: float = 0.45, vad: bool = False, timeout_sec: float = 8.5, max_sec: float = 13.5) -> tuple[bytes, int, float, bool]:
    """Zero-startup-delay mono PCM capture using double-buffered Windows winmm."""
    global _LAST_CAPTURE_RMS
    if os.name != "nt":
        return b"", 16000, 0.0, False

    winmm = ctypes.windll.winmm
    hwi, sample_rate, channels = _open_winmm_stream(winmm, device_index)
    chunk_samples = max(400, int(sample_rate * 0.1))  # 100ms chunks
    chunk_bytes = chunk_samples * channels * 2

    buffers = [(ctypes.c_char * chunk_bytes)(), (ctypes.c_char * chunk_bytes)()]
    headers = [_WAVEHDR(), _WAVEHDR()]
    for i in range(2):
        headers[i].lpData = ctypes.cast(buffers[i], ctypes.c_char_p)
        headers[i].dwBufferLength = chunk_bytes
        winmm.waveInPrepareHeader(hwi, ctypes.byref(headers[i]), ctypes.sizeof(_WAVEHDR))
        winmm.waveInAddBuffer(hwi, ctypes.byref(headers[i]), ctypes.sizeof(_WAVEHDR))

    winmm.waveInStart(hwi)
    collected: list[bytes] = []
    pre_roll: list[bytes] = []
    soft_frames: list[tuple[float, bytes]] = []
    noise_samples: list[float] = []
    speech_started = False
    silent_after = 0
    max_rms = 0.0
    cancelled = False
    started_at = time.monotonic()

    try:
        cur = 0
        while True:
            if _CAPTURE_STOP_EVENT.is_set():
                cancelled = True
                break
            hdr = headers[cur]
            wait_start = time.monotonic()
            while (hdr.dwFlags & 0x01) == 0:  # WHDR_DONE
                if _CAPTURE_STOP_EVENT.is_set():
                    cancelled = True
                    break
                if time.monotonic() - wait_start > 1.2:
                    break
                time.sleep(0.015)
            if cancelled:
                break

            recorded = int(hdr.dwBytesRecorded or 0)
            chunk = bytes(buffers[cur][:recorded]) if recorded > 0 else b""
            if chunk and channels == 2:
                chunk = _downmix_stereo_to_mono(chunk)
            hdr.dwFlags &= ~0x01
            hdr.dwBytesRecorded = 0
            winmm.waveInAddBuffer(hwi, ctypes.byref(hdr), ctypes.sizeof(_WAVEHDR))
            cur = 1 - cur

            elapsed = time.monotonic() - started_at
            if chunk:
                rms = _pcm_rms(chunk)
                max_rms = max(max_rms, rms)
                with _LAST_MIC_LOCK:
                    _LAST_CAPTURE_RMS = rms

                if not vad:
                    collected.append(chunk)
                    if elapsed >= duration_sec:
                        break
                else:
                    if len(noise_samples) < 2:
                        noise_samples.append(rms)
                    noise_floor = sum(noise_samples) / max(1, len(noise_samples))
                    thresh = max(0.0095, min(0.048, noise_floor * 2.15))
                    if not speech_started:
                        pre_roll.append(chunk)
                        if len(pre_roll) > 4:
                            pre_roll.pop(0)
                        soft_frames.append((rms, chunk))
                        if len(soft_frames) > 120:
                            soft_frames.pop(0)
                        if rms >= thresh:
                            speech_started = True
                            collected.extend(pre_roll)
                            soft_frames.clear()
                            silent_after = 0
                        elif elapsed >= timeout_sec:
                            # Soft speech fallback: keep captured audio span around any subtle voice
                            active_idxs = [i for i, (r_val, _) in enumerate(soft_frames) if r_val >= 0.0055]
                            if active_idxs:
                                lo = max(0, active_idxs[0] - 3)
                                hi = min(len(soft_frames), active_idxs[-1] + 4)
                                collected.extend(c for _, c in soft_frames[lo:hi])
                            break
                    else:
                        collected.append(chunk)
                        if rms < max(0.006, thresh * 0.72):
                            silent_after += 1
                            if silent_after >= 10:  # ~1.0s silence after speech
                                break
                        else:
                            silent_after = 0
                        if elapsed >= max_sec:
                            break
            elif elapsed >= (duration_sec if not vad else timeout_sec):
                break
    finally:
        try:
            winmm.waveInReset(hwi)
        except Exception:
            pass
        for i in range(2):
            try:
                winmm.waveInUnprepareHeader(hwi, ctypes.byref(headers[i]), ctypes.sizeof(_WAVEHDR))
            except Exception:
                pass
        try:
            winmm.waveInClose(hwi)
        except Exception:
            pass
        with _LAST_MIC_LOCK:
            _LAST_CAPTURE_RMS = 0.0

    return b"".join(collected), sample_rate, max_rms, cancelled


def probe_winmm_mic_rms(device_id: str = "", device_label: str = "") -> dict[str, Any]:
    """Quick 0.4s live hardware signal test on the selected microphone (scans non-virtual devices if default is silent)."""
    if os.name != "nt":
        return {"ok": True, "peak_rms": 0.0, "peak_pct": 0, "device_name": "System Default"}
    idx, name = resolve_winmm_device_index(device_id, device_label)
    if _CAPTURE_LOCK.locked():
        return {"ok": True, "peak_rms": round(_LAST_CAPTURE_RMS, 4), "peak_pct": min(100, round(_LAST_CAPTURE_RMS * 320)), "device_name": name}
    with _CAPTURE_LOCK:
        _CAPTURE_STOP_EVENT.clear()
        try:
            pcm, _sr, peak, _ = _capture_pcm_chunks(device_index=idx, duration_sec=0.4, vad=False)
            suggested = ""
            if idx == -1 and peak < 0.0005:
                virtual_skip = ("iriun", "virtual", "stereo mix", "vb-audio", "cable")
                for d in list_winmm_capture_devices():
                    if any(v in d["name"].lower() for v in virtual_skip):
                        continue
                    try:
                        p2, _, pk2, _ = _capture_pcm_chunks(device_index=d["index"], duration_sec=0.25, vad=False)
                        if p2 and pk2 > peak:
                            peak = pk2
                            suggested = d["name"]
                            if pk2 >= 0.001:
                                break
                    except Exception:
                        continue
            return {
                "ok": len(pcm) > 0,
                "peak_rms": round(peak, 4),
                "peak_pct": min(100, round(peak * 320)),
                "device_name": suggested or name,
                "device_index": idx,
            }
        except Exception as exc:
            return {"ok": False, "peak_rms": 0.0, "peak_pct": 0, "device_name": name, "error": str(exc)}


def _clean_stt_transcript(raw_text: str) -> str:
    txt = (raw_text or "").strip()
    if not txt:
        return ""
    # Strip pure sound descriptors like "(ambient noise)" or "[silence]" from STT
    cleaned = re.sub(r"\s*[\(\[][^\)\]]{1,40}[\)\]]\s*", " ", txt).strip()
    if len(cleaned) < 1:
        return ""
    return cleaned


def transcribe_audio_bytes(audio_bytes: bytes, filename: str = "speech.wav", content_type: str = "audio/wav") -> dict[str, Any]:
    """Transcribe captured microphone audio using ElevenLabs Scribe, FreeLLMAPI Whisper, or Windows SAPI WaveFile."""
    if not audio_bytes or len(audio_bytes) < 400:
        return {"ok": False, "text": "", "error": "Recorded audio too short."}

    cfg = load_voice_config()
    el_key = str(cfg.get("elevenlabs_api_key") or "").strip()
    el_base = str(cfg.get("elevenlabs_base_url") or "https://api.elevenlabs.io/v1").rstrip("/")
    errors: list[str] = []

    # Tier 1: ElevenLabs Scribe v1 (fast, highly accurate across accents and casual speech)
    if el_key:
        try:
            resp = httpx.post(
                f"{el_base}/speech-to-text",
                headers={"xi-api-key": el_key},
                data={"model_id": "scribe_v1", "tag_audio_events": "false"},
                files={"file": (filename, audio_bytes, content_type)},
                timeout=httpx.Timeout(22.0, connect=8.0),
            )
            if resp.status_code == 200:
                payload = resp.json()
                txt = _clean_stt_transcript(str(payload.get("text") or ""))
                if txt:
                    return {"ok": True, "text": txt, "provider": "elevenlabs-scribe"}
                return {"ok": False, "text": "", "provider": "elevenlabs-scribe", "error": "No clear speech detected in audio."}
            errors.append(f"elevenlabs:{resp.status_code}")
        except Exception as exc:
            errors.append(f"elevenlabs:{exc}")

    # Tier 2: FreeLLMAPI OpenAI-compatible audio transcriptions
    try:
        from app.config import load_settings

        settings = load_settings()
        if settings.api_key:
            fbase = str(settings.base_url or "http://127.0.0.1:31415/v1").rstrip("/")
            resp2 = httpx.post(
                f"{fbase}/audio/transcriptions",
                headers={"Authorization": f"Bearer {settings.api_key}"},
                data={"model": "whisper-1"},
                files={"file": (filename, audio_bytes, content_type)},
                timeout=httpx.Timeout(18.0, connect=6.0),
            )
            if resp2.status_code == 200:
                txt2 = _clean_stt_transcript(str(resp2.json().get("text") or ""))
                if txt2:
                    return {"ok": True, "text": txt2, "provider": "whisper"}
    except Exception as exc:
        errors.append(f"whisper:{exc}")

    # Tier 3: Offline Windows System.Speech WaveFile fallback (zero cloud requirement)
    if os.name == "nt" and filename.lower().endswith(".wav"):
        tmp_path = None
        try:
            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
                tf.write(audio_bytes)
                tmp_path = tf.name
            ps_path = tmp_path.replace("'", "''")
            ps = (
                "Add-Type -AssemblyName System.Speech; "
                "$out = @{ ok = $false; text = ''; error = '' }; "
                "try { "
                "  $rec = New-Object System.Speech.Recognition.SpeechRecognitionEngine; "
                "  $rec.LoadGrammar((New-Object System.Speech.Recognition.DictationGrammar)); "
                f"  $rec.SetInputToWaveFile('{ps_path}'); "
                "  $res = $rec.Recognize(); "
                "  $rec.Dispose(); "
                "  if ($res -and $res.Text) { $out.ok = $true; $out.text = $res.Text } "
                "} catch { $out.error = $_.Exception.Message } "
                "$out | ConvertTo-Json -Compress"
            )
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-Command", ps],
                capture_output=True,
                text=True,
                timeout=14,
                creationflags=_win_no_window_flags(),
            )
            raw = (proc.stdout or "").strip()
            if raw:
                parsed = json.loads(raw)
                txt3 = _clean_stt_transcript(str(parsed.get("text") or ""))
                if parsed.get("ok") and txt3:
                    return {"ok": True, "text": txt3, "provider": "windows-speech"}
        except Exception as exc:
            errors.append(f"sapi:{exc}")
        finally:
            if tmp_path:
                try:
                    os.unlink(tmp_path)
                except Exception:
                    pass

    return {"ok": False, "text": "", "error": "No speech recognized (" + (", ".join(errors) or "silence") + ")."}


def stop_windows_listening() -> dict[str, Any]:
    """Immediately stop active Windows WinMM microphone capture."""
    _CAPTURE_STOP_EVENT.set()
    return {"ok": True}


def check_windows_mic_status(probe: bool = False, device_id: str = "", device_label: str = "") -> dict[str, Any]:
    """Inspect Windows microphone privacy consent, WinMM recording devices, STT readiness & optional live RMS probe."""
    cfg = load_voice_config()
    has_scribe = bool((cfg.get("elevenlabs_api_key") or "").strip())
    capture_devs = list_winmm_capture_devices()
    out: dict[str, Any] = {
        "ok": True,
        "os_mic_allowed": os.name != "nt",
        "privacy_value": "Allow",
        "native_stt_ready": has_scribe or (os.name == "nt"),
        "scribe_ready": has_scribe,
        "recognizer": "ElevenLabs Scribe + WinMM" if has_scribe else "MS-1033-80-DESK",
        "devices": [d["name"] for d in capture_devs],
        "capture_devices": capture_devs,
        "error": "",
    }
    if os.name != "nt":
        return out

    ps = (
        "$val = 'Allow'; "
        "try { "
        "  $hkcu = 'HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\CapabilityAccessManager\\ConsentStore\\microphone'; "
        "  if (Test-Path $hkcu) { "
        "    $v = (Get-ItemProperty -Path $hkcu -Name Value -ErrorAction SilentlyContinue).Value; "
        "    if ($v) { $val = $v } "
        "  } "
        "} catch {} "
        "$val"
    )
    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps],
            capture_output=True,
            text=True,
            timeout=5,
            creationflags=_win_no_window_flags(),
        )
        pv = (res.stdout or "").strip() or "Allow"
        out["privacy_value"] = pv
        out["os_mic_allowed"] = pv.lower() == "allow"
    except Exception as exc:
        out["os_mic_allowed"] = True
        out["error"] = str(exc)

    if probe:
        p_res = probe_winmm_mic_rms(device_id=device_id, device_label=device_label)
        out["probe"] = p_res
        out["peak_rms"] = p_res.get("peak_rms", 0.0)
        out["peak_pct"] = p_res.get("peak_pct", 0)
        out["active_device"] = p_res.get("device_name", "")
    return out


def listen_windows_once(timeout_sec: int = 8, device_id: str = "", device_label: str = "") -> dict[str, Any]:
    """Capture one natural spoken utterance from the selected Windows mic and transcribe accurately."""
    if os.name != "nt":
        return {"ok": False, "error": "Direct Windows capture is only available on Windows."}
    sec = max(3, min(18, int(timeout_sec or 8)))
    idx, dev_name = resolve_winmm_device_index(device_id, device_label)

    with _CAPTURE_LOCK:
        _CAPTURE_STOP_EVENT.clear()
        try:
            pcm, used_sr, max_rms, cancelled = _capture_pcm_chunks(device_index=idx, vad=True, timeout_sec=float(sec), max_sec=13.5)
        except Exception as exc:
            return {"ok": False, "error": str(exc), "device_name": dev_name}

    if cancelled:
        return {"ok": False, "cancelled": True, "text": "", "error": "Stopped listening.", "device_name": dev_name}

    if not pcm or max_rms < 0.0020:
        pct = min(100, round(max_rms * 320))
        return {
            "ok": False,
            "text": "",
            "peak_rms": round(max_rms, 4),
            "peak_pct": pct,
            "device_name": dev_name,
            "error": f"No speech heard on {dev_name} (peak {pct}%). Speak closer or switch Microphone Input Device.",
        }

    wav_bytes = _pcm_to_wav_bytes(_boost_low_gain_pcm(pcm), sample_rate=used_sr)
    res = transcribe_audio_bytes(wav_bytes, filename="mic_capture.wav", content_type="audio/wav")
    res["peak_rms"] = round(max_rms, 4)
    res["peak_pct"] = min(100, round(max_rms * 320))
    res["device_name"] = dev_name
    return res


def open_windows_mic_privacy() -> dict[str, Any]:
    """Open Windows Microphone privacy settings cleanly."""
    if os.name != "nt":
        return {"ok": False, "error": "Windows only"}
    try:
        os.startfile("ms-settings:privacy-microphone")  # type: ignore[attr-defined]
        return {"ok": True}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
