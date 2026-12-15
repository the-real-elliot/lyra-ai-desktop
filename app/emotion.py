"""Contextual emotion classifier and adult feminine ElevenLabs Hizume + fallback voice mapper.

Supports ElevenLabs permanent voice ID `PJVnSwEv2rcQhD2Eh8hi` (Hizume) using strictly
documented parameters (`model_id`, `stability`, `similarity_boost`, `style`,
`use_speaker_boost`, `speed`) tuned for soft, warm, adult feminine delivery without
childish squeaking. Falls back gracefully to adult Edge-TTS neural voices or Windows SAPI.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from typing import Any


ELEVENLABS_VOICE_ID = "FGY2WhTYpPnrIDTdsKH5"
ELEVENLABS_VOICE_NAME = "Laura"
ELEVENLABS_DEFAULT_MODEL = "eleven_flash_v2_5"
ELEVENLABS_SUPPORTED_MODELS: tuple[str, ...] = (
    "eleven_flash_v2_5",
    "eleven_multilingual_v2",
)

SUPPORTED_EMOTIONS: tuple[str, ...] = (
    "happy",
    "cute",
    "shy",
    "flirty",
    "romantic",
    "sad",
    "angry",
    "sleepy",
    "excited",
    "comforting",
    "playful",
    "curious",
    "surprised",
    "concerned",
    "frustrated",
    "calm",
    "affectionate",
)

EXPRESSION_ASSETS: tuple[str, ...] = (
    "calm",
    "happy",
    "smiling",
    "laughing",
    "shy",
    "curious",
    "surprised",
    "sad",
    "angry",
    "blushing",
    "speaking",
    "listening",
)

# Tuned exclusively with adult feminine fallback voices (never child-pitched voices)
VOICE_PROFILES: dict[str, dict[str, Any]] = {
    "cute": {
        "id": "cute",
        "label": "Soft Affectionate (Hizume Default)",
        "description": "Warm, gentle, slightly breathy adult feminine anime companion delivery.",
        "elevenlabs_voice_id": ELEVENLABS_VOICE_ID,
        "stability_offset": 0.0,
        "similarity_offset": 0.02,
        "style_offset": 0.02,
        "speed_offset": -0.02,
        "edge_voice": "en-US-AvaMultilingualNeural",
        "fallback_voice": "Microsoft Zira Desktop",
        "base_rate_pct": -2,
        "base_pitch_hz": 2,
        "web_rate": 0.98,
        "web_pitch": 1.03,
    },
    "sweet": {
        "id": "sweet",
        "label": "Sweet & Warm",
        "description": "Delicate, comforting, intimate evening conversational warmth.",
        "elevenlabs_voice_id": ELEVENLABS_VOICE_ID,
        "stability_offset": 0.04,
        "similarity_offset": 0.02,
        "style_offset": 0.0,
        "speed_offset": -0.04,
        "edge_voice": "en-US-JennyNeural",
        "fallback_voice": "Microsoft Zira Desktop",
        "base_rate_pct": -4,
        "base_pitch_hz": 1,
        "web_rate": 0.96,
        "web_pitch": 1.02,
    },
    "playful": {
        "id": "playful",
        "label": "Playful & Cheeky",
        "description": "Quick wit, light teasing, expressive adult charm.",
        "elevenlabs_voice_id": ELEVENLABS_VOICE_ID,
        "stability_offset": -0.04,
        "similarity_offset": 0.0,
        "style_offset": 0.08,
        "speed_offset": 0.02,
        "edge_voice": "en-US-AriaNeural",
        "fallback_voice": "Microsoft Zira Desktop",
        "base_rate_pct": 2,
        "base_pitch_hz": 2,
        "web_rate": 1.02,
        "web_pitch": 1.04,
    },
    "calm": {
        "id": "calm",
        "label": "Calm Late-Night",
        "description": "Poised, soothing, unhurried adult studio presence.",
        "elevenlabs_voice_id": ELEVENLABS_VOICE_ID,
        "stability_offset": 0.08,
        "similarity_offset": 0.0,
        "style_offset": -0.08,
        "speed_offset": -0.05,
        "edge_voice": "en-US-AvaMultilingualNeural",
        "fallback_voice": "Microsoft Zira Desktop",
        "base_rate_pct": -6,
        "base_pitch_hz": -2,
        "web_rate": 0.94,
        "web_pitch": 0.98,
    },
    "confident": {
        "id": "confident",
        "label": "Confident & Poised",
        "description": "Composed, crisp, capable partner for coding and planning.",
        "elevenlabs_voice_id": ELEVENLABS_VOICE_ID,
        "stability_offset": 0.05,
        "similarity_offset": 0.04,
        "style_offset": -0.04,
        "speed_offset": 0.0,
        "edge_voice": "en-US-EmmaMultilingualNeural",
        "fallback_voice": "Microsoft Zira Desktop",
        "base_rate_pct": 0,
        "base_pitch_hz": -3,
        "web_rate": 1.0,
        "web_pitch": 0.97,
    },
    "anime": {
        "id": "anime",
        "label": "Japanese-Inspired Companion",
        "description": "Soft breathy Hizume nuance with refined adult Japanese-influenced cadence.",
        "elevenlabs_voice_id": ELEVENLABS_VOICE_ID,
        "stability_offset": -0.03,
        "similarity_offset": 0.03,
        "style_offset": 0.06,
        "speed_offset": -0.03,
        "edge_voice": "en-US-AvaMultilingualNeural",
        "fallback_voice": "Microsoft Zira Desktop",
        "base_rate_pct": -3,
        "base_pitch_hz": 1,
        "web_rate": 0.97,
        "web_pitch": 1.02,
    },
}


@dataclass(frozen=True)
class EmotionSpec:
    emotion: str
    expression: str
    # Supported ElevenLabs voice_settings targets for Hizume
    el_stability: float
    el_similarity: float
    el_style: float
    el_speed: float
    el_speaker_boost: bool
    # Fallback Edge-TTS & Web Speech parameters (adult register)
    rate_delta_pct: int
    pitch_delta_hz: int
    volume_pct: int
    web_rate_mult: float
    web_pitch_mult: float
    energy: float
    style_hint: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


EMOTION_TABLE: dict[str, EmotionSpec] = {
    "happy": EmotionSpec("happy", "happy", 0.44, 0.80, 0.36, 1.01, True, 4, 2, 0, 1.04, 1.03, 0.80, "Bright, warm, bubbly smile"),
    "cute": EmotionSpec("cute", "smiling", 0.48, 0.80, 0.28, 0.96, True, -1, 2, -1, 0.99, 1.03, 0.70, "Soft, sweet, affectionate adult warmth"),
    "shy": EmotionSpec("shy", "shy", 0.41, 0.82, 0.22, 0.90, True, -7, 1, -6, 0.92, 1.01, 0.45, "Gentle hesitation and subtle bashfulness"),
    "flirty": EmotionSpec("flirty", "blushing", 0.38, 0.83, 0.40, 0.92, True, -6, -2, -3, 0.94, 0.98, 0.68, "Playful, teasing, subtly alluring low-breathiness"),
    "romantic": EmotionSpec("romantic", "blushing", 0.46, 0.84, 0.32, 0.89, True, -8, -2, -5, 0.91, 0.98, 0.56, "Warm, intimate, tender evening delivery"),
    "sad": EmotionSpec("sad", "sad", 0.52, 0.82, 0.24, 0.88, True, -11, -4, -6, 0.89, 0.95, 0.30, "Gentle, softly emotional empathy"),
    "angry": EmotionSpec("angry", "angry", 0.47, 0.84, 0.34, 1.00, True, 2, -5, 2, 1.02, 0.93, 0.82, "Slightly irritated, crisp but controlled"),
    "sleepy": EmotionSpec("sleepy", "calm", 0.60, 0.76, 0.08, 0.85, False, -14, -5, -9, 0.86, 0.94, 0.22, "Relaxed, soft, unhurried drowsy calm"),
    "excited": EmotionSpec("excited", "laughing", 0.40, 0.78, 0.45, 1.04, True, 7, 3, 2, 1.07, 1.04, 0.90, "Energetic, enthusiastic, confident spark"),
    "comforting": EmotionSpec("comforting", "smiling", 0.56, 0.82, 0.20, 0.90, True, -8, -1, -4, 0.92, 0.99, 0.46, "Reassuring, steady, tender care"),
    "playful": EmotionSpec("playful", "laughing", 0.42, 0.80, 0.36, 1.00, True, 3, 1, 0, 1.03, 1.02, 0.78, "Light, witty teasing with crisp comic timing"),
    "curious": EmotionSpec("curious", "curious", 0.49, 0.80, 0.24, 0.97, True, -1, 2, 0, 0.99, 1.02, 0.60, "Inquisitive lift, genuinely engaged"),
    "surprised": EmotionSpec("surprised", "surprised", 0.39, 0.79, 0.38, 1.03, True, 6, 3, 2, 1.05, 1.04, 0.84, "Lively reaction without shrill squeaking"),
    "concerned": EmotionSpec("concerned", "sad", 0.54, 0.82, 0.18, 0.92, True, -6, -2, -3, 0.94, 0.97, 0.42, "Grounded, attentive caring check-in"),
    "frustrated": EmotionSpec("frustrated", "angry", 0.50, 0.82, 0.26, 0.98, True, 0, -4, 0, 0.99, 0.95, 0.66, "Dry, crisp exasperation"),
    "calm": EmotionSpec("calm", "calm", 0.56, 0.80, 0.12, 0.95, True, -5, -2, -2, 0.95, 0.98, 0.44, "Balanced, poised, silky natural breathiness"),
    "affectionate": EmotionSpec("affectionate", "blushing", 0.47, 0.83, 0.30, 0.91, True, -6, 0, -4, 0.93, 1.00, 0.58, "Warm, fond, quietly supportive"),
}

_TAG_RE = re.compile(r"^\s*\[(?:emotion|mood)\s*:\s*([a-zA-Z_-]+)\]\s*", re.IGNORECASE)

_EXPLICIT_PROMPT_CUES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("flirty", ("flirty", "flirt", "tease me", "be cheeky", "seductive")),
    ("sleepy", ("sleepy", "tired", "drowsy", "half asleep", "bedtime", "goodnight")),
    ("romantic", ("romantic tone", "romantically", "romantic style", "be romantic")),
    ("shy", ("shy tone", "be shy", "shy style", "bashful")),
    ("angry", ("angry tone", "be angry", "sound angry", "mad tone", "scold me")),
    ("sad", ("sad tone", "sound sad", "be sad", "melancholy")),
    ("comforting", ("comfort me", "cheer me up", "rough day", "i feel bad", "feeling down", "stressed out")),
    ("calm", ("calm tone", "calmly", "be calm", "soothing", "whisper mode")),
    ("playful", ("playful tone", "be playful", "roast me", "joke around", "be funny")),
    ("cute", ("cute tone", "be cute", "affectionate tone")),
    ("excited", ("excited tone", "be excited", "hype me up")),
    ("happy", ("happy tone", "be happy", "cheerful")),
    ("curious", ("curious tone", "be curious")),
)

_REPLY_PATTERNS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("flirty", ("wouldn't you like to know", "behaving", "missed me", "keep staring", "dangerous idea", "just for you")),
    ("sleepy", ("sleepy", "yawn", "late tonight", "rest up", "oyasumi", "bedtime")),
    ("surprised", ("wait what", "excuse me??", "no way", "seriously?!")),
    ("shy", ("mou!", "m-mou", "don't look", "embarrassing", "um...", "uh...")),
    ("affectionate", ("okaeri", "daijoubu?", "got your back", "proud of you", "right here with you")),
    ("comforting", ("daijoubu", "breathe", "it's okay", "step by step", "got you covered", "don't stress")),
    ("playful", ("ehehe", "hehe", "fighting for its life", "suspiciously easy", "clever", "oh please")),
    ("excited", ("hai!", "let's go", "nailed it", "mission accomplished", "all live")),
    ("concerned", ("careful", "watch out", "failed", "blocked", "warning", "uh oh")),
    ("frustrated", ("still broken", "timed out", "rate-limited", "kept crashing")),
    ("sad", ("sorry about that", "couldn't finish", "unfortunately", "ran into an error")),
    ("curious", ("curious", "what if", "want me to", "which one", "idea")),
    ("happy", ("all done", "on it", "got you", "sounds good", "fixed it", "nice", "♡")),
    ("cute", ("~", "aww", "yay")),
)


def strip_emotion_tag(text: str) -> tuple[str, str]:
    """Strip an optional leading `[emotion:foo]` tag if emitted by the model."""
    m = _TAG_RE.match(text or "")
    if not m:
        return (text or "", "")
    tag = m.group(1).strip().lower()
    cleaned = _TAG_RE.sub("", text or "", count=1).strip()
    return cleaned, (tag if tag in EMOTION_TABLE else "")


def detect_emotion(text: str, user_prompt: str = "", default_emotion: str = "cute") -> EmotionSpec:
    """Deterministically infer contextually appropriate emotion/prosody (never random)."""
    cleaned, tagged = strip_emotion_tag(text)
    if tagged in EMOTION_TABLE:
        return EMOTION_TABLE[tagged]

    p_low = (user_prompt or "").lower()
    for emo, cues in _EXPLICIT_PROMPT_CUES:
        if any(cue in p_low for cue in cues):
            return EMOTION_TABLE[emo]

    t_low = cleaned.lower()
    if "```" in cleaned and len(cleaned) > 350:
        if any(w in t_low for w in ("traceback", "failed", "error:", "exception")):
            return EMOTION_TABLE["concerned"]
        return EMOTION_TABLE["calm"]

    for emo, markers in _REPLY_PATTERNS:
        if any(mk in t_low for mk in markers):
            return EMOTION_TABLE[emo]

    if "?" in cleaned and len(cleaned) < 200:
        return EMOTION_TABLE["curious"]
    if any(w in p_low for w in ("hello", "hey", "hi ", "hii", "morning", "evening", "sup", "how are you")):
        return EMOTION_TABLE["happy"]
    if any(w in t_low for w in ("sorry", "unable to", "error")):
        return EMOTION_TABLE["concerned"]
    return EMOTION_TABLE.get(default_emotion, EMOTION_TABLE["calm"])


def resolve_voice_prosody(
    profile_id: str = "cute",
    emotion: str = "cute",
    user_rate: float = 1.0,
    user_pitch: float = 1.0,
    explicit_voice: str = "",
    elevenlabs_overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute bounded ElevenLabs Hizume `voice_settings` plus adult fallback prosody."""
    prof = VOICE_PROFILES.get((profile_id or "cute").lower(), VOICE_PROFILES["cute"])
    spec = EMOTION_TABLE.get((emotion or "cute").lower(), EMOTION_TABLE["calm"])

    rate_mult = max(0.75, min(1.30, float(user_rate or 1.0)))
    pitch_mult = max(0.80, min(1.25, float(user_pitch or 1.0)))

    ov = elevenlabs_overrides or {}
    # Combine calibrated emotion settings + profile offset + user fine-tuning within ElevenLabs documented bounds
    base_stab = spec.el_stability + prof["stability_offset"]
    if ov.get("stability") is not None:
        # Blend user slider centered at 0.50 as gentle offset so emotion variations stay alive
        base_stab += (float(ov["stability"]) - 0.50) * 0.45
    stability = round(max(0.15, min(0.95, base_stab)), 3)

    base_sim = spec.el_similarity + prof["similarity_offset"]
    if ov.get("similarity_boost") is not None:
        base_sim = 0.5 * base_sim + 0.5 * float(ov["similarity_boost"])
    similarity_boost = round(max(0.25, min(0.98, base_sim)), 3)

    base_style = spec.el_style + prof["style_offset"]
    if ov.get("style") is not None:
        base_style += (float(ov["style"]) - 0.25) * 0.5
    style = round(max(0.0, min(0.75, base_style)), 3)

    base_speed = spec.el_speed + prof["speed_offset"] + (rate_mult - 1.0) * 0.65
    if ov.get("speed") is not None:
        base_speed += (float(ov["speed"]) - 0.96) * 0.5
    speed = round(max(0.75, min(1.16, base_speed)), 3)

    el_voice_id = (ov.get("voice_id") or ELEVENLABS_VOICE_ID).strip() or ELEVENLABS_VOICE_ID
    el_model_id = (ov.get("model_id") or ELEVENLABS_DEFAULT_MODEL).strip()
    if el_model_id not in ELEVENLABS_SUPPORTED_MODELS:
        el_model_id = ELEVENLABS_DEFAULT_MODEL

    user_rate_pct = round((rate_mult - 1.0) * 50)
    user_pitch_hz = round((pitch_mult - 1.0) * 20)
    total_rate_pct = max(-35, min(30, prof["base_rate_pct"] + spec.rate_delta_pct + user_rate_pct))
    total_pitch_hz = max(-12, min(8, prof["base_pitch_hz"] + spec.pitch_delta_hz + user_pitch_hz))
    volume_pct = max(-25, min(15, spec.volume_pct))

    web_rate = round(max(0.76, min(1.30, prof["web_rate"] * spec.web_rate_mult * rate_mult)), 3)
    web_pitch = round(max(0.84, min(1.15, prof["web_pitch"] * spec.web_pitch_mult * pitch_mult)), 3)

    edge_voice = explicit_voice.strip() if (explicit_voice and explicit_voice.strip().endswith("Neural")) else prof["edge_voice"]

    return {
        "profile": prof["id"],
        "emotion": spec.emotion,
        "expression": spec.expression,
        "elevenlabs": {
            "voice_id": el_voice_id,
            "voice_name": ELEVENLABS_VOICE_NAME,
            "model_id": el_model_id,
            "voice_settings": {
                "stability": stability,
                "similarity_boost": similarity_boost,
                "style": style,
                "use_speaker_boost": spec.el_speaker_boost,
                "speed": speed,
            },
        },
        "edge_voice": edge_voice,
        "fallback_voice": prof["fallback_voice"],
        "edge_rate": f"{total_rate_pct:+d}%",
        "edge_pitch": f"{total_pitch_hz:+d}Hz",
        "edge_volume": f"{volume_pct:+d}%",
        "web_rate": web_rate,
        "web_pitch": web_pitch,
        "energy": spec.energy,
        "style_hint": spec.style_hint,
    }


def sanitize_text_for_speech(text: str) -> str:
    """Preserve natural breath pauses ('...', '—') while cleaning markdown for spoken TTS."""
    cleaned, _ = strip_emotion_tag(text or "")
    cleaned = re.sub(r"```[\s\S]*?```", " I placed the code cleanly in chat for you. ", cleaned)
    cleaned = re.sub(r"`([^`]+)`", r"\1", cleaned)
    cleaned = re.sub(r"\[([^\]]+)\]\([^\)]+\)", r"\1", cleaned)
    cleaned = cleaned.replace("♡", "").replace("~", "... ")
    cleaned = re.sub(r"[*_>#]+", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned
