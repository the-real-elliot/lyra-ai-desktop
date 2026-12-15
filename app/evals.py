"""Automated evaluation suite for LYRA 2.0 conversation, emotion, prosody, and voice responsiveness.

Note: Evaluates prompt engineering, skills selection, emotion classification, voice synthesis/stop
latency, and optional live gateway responses. Does NOT claim LLM weight fine-tuning.
"""

from __future__ import annotations

import asyncio
import re
import time
from typing import Any

from app.emotion import (
    EXPRESSION_ASSETS,
    SUPPORTED_EMOTIONS,
    VOICE_PROFILES,
    detect_emotion,
    resolve_voice_prosody,
    sanitize_text_for_speech,
)
from app.personality import build_personality_block, load_personality
from app.skills import select_skills_for_prompt
from app.voice_service import HAS_EDGE_TTS, stop_speaking, stream_neural_tts


FILLER_INTROS = (
    "i would be happy to assist",
    "as an ai language model",
    "certainly! here is",
    "thank you for your question",
    "i understand you want me to",
)

EMOTION_EVAL_CASES: list[tuple[str, str, set[str]]] = [
    ("Hey Lyra!", "Hai! Better now that you stopped by.", {"happy", "playful", "cute", "excited"}),
    ("Say something flirty", "Oh? You look like you're waiting for trouble tonight... ehehe~", {"flirty"}),
    ("You sound sleepy", "Mmm... just five more quiet minutes—it's late tonight.", {"sleepy"}),
    ("Respond in a sad tone", "I'm really sorry that happened... take your time.", {"sad", "comforting", "concerned"}),
    ("Be angry about this bug", "Mou—this NullPointer has zero manners, give me a second.", {"angry", "frustrated"}),
    ("Be shy for a sec", "Mou... don't look at me like that while I talk!", {"shy"}),
    ("Tell me a coding joke", "Girl, that CSS div is fighting for its life—ehehe, let me save it!", {"playful", "happy"}),
    ("I'm stressed today", "Daijoubu? Breathe—I've got you covered, step by step.", {"comforting", "concerned", "calm", "affectionate"}),
    ("Respond calmly", "Systems are steady and all background jobs are green.", {"calm"}),
    ("Say something romantic", "Okaeri... right here with you under quiet amber lights.", {"romantic", "affectionate"}),
    ("Be excited!", "Wait, it compiled cleanly?! Hai, let's build the next piece!", {"excited", "surprised"}),
    ("Can you check what's slow?", "Hmm, want me to profile the endpoint or check SQLite first?", {"curious"}),
]


def count_sentences(text: str) -> int:
    cleaned = re.sub(r"```[\s\S]*?```", "", text or "").strip()
    if not cleaned:
        return 0
    parts = [p.strip() for p in re.split(r"[.!?]+(?:\s|$)", cleaned) if p.strip()]
    return max(1, len(parts))


def check_verbosity_metrics(text: str, target_mode: str = "short") -> dict[str, Any]:
    sents = count_sentences(text)
    words = len(re.findall(r"\S+", text or ""))
    lower = (text or "").lower()
    filler_hits = [f for f in FILLER_INTROS if f in lower]
    max_sents = 2 if target_mode == "short" else (4 if target_mode == "balanced" else 20)
    passed = (sents <= max_sents or "```" in (text or "")) and not filler_hits
    return {
        "sentences": sents,
        "words": words,
        "filler_hits": filler_hits,
        "within_limit": passed,
    }


def evaluate_emotion_engine() -> dict[str, Any]:
    correct = 0
    details: list[dict[str, Any]] = []
    valid_expressions = set(EXPRESSION_ASSETS)
    for prompt, reply, expected_set in EMOTION_EVAL_CASES:
        spec = detect_emotion(reply, user_prompt=prompt)
        ok = spec.emotion in expected_set and spec.expression in valid_expressions
        if ok:
            correct += 1
        details.append(
            {
                "prompt": prompt,
                "detected": spec.emotion,
                "expression": spec.expression,
                "expected": sorted(expected_set),
                "ok": ok,
            }
        )
    accuracy = round((correct / len(EMOTION_EVAL_CASES)) * 100.0, 1)
    return {"passed": correct == len(EMOTION_EVAL_CASES), "accuracy_pct": accuracy, "cases": details}


def evaluate_voice_prosody_distinctness() -> dict[str, Any]:
    combos = set()
    el_combos = set()
    required_10 = ("happy", "cute", "shy", "flirty", "romantic", "sad", "angry", "sleepy", "excited", "comforting")
    for emo in required_10:
        p = resolve_voice_prosody("cute", emo)
        combos.add((p["edge_rate"], p["edge_pitch"], p["expression"]))
        el_vs = p["elevenlabs"]["voice_settings"]
        el_combos.add((el_vs["stability"], el_vs["style"], el_vs["speed"]))
    profiles_distinct = len({VOICE_PROFILES[k]["edge_voice"] for k in ("cute", "sweet", "playful", "calm", "confident")}) >= 4
    no_child_voice = all("AnaNeural" not in VOICE_PROFILES[k]["edge_voice"] for k in VOICE_PROFILES)
    return {
        "distinct_emotion_prosodies": len(combos),
        "distinct_elevenlabs_hizume_presets": len(el_combos),
        "distinct_profile_voices": profiles_distinct,
        "adult_fallback_register": no_child_voice,
        "supported_emotions_count": len(SUPPORTED_EMOTIONS),
        "passed": len(combos) >= 8 and len(el_combos) >= 9 and profiles_distinct and no_child_voice,
    }


def measure_stop_latency_ms() -> float:
    t0 = time.perf_counter()
    stop_speaking()
    return round((time.perf_counter() - t0) * 1000.0, 2)


async def measure_live_tts_first_byte_ms() -> dict[str, Any]:
    if not HAS_EDGE_TTS:
        return {"available": False, "first_chunk_ms": None, "note": "edge-tts not installed"}
    t0 = time.perf_counter()
    first_ms: float | None = None
    total_bytes = 0
    try:
        async for chunk in stream_neural_tts("On it!", profile="cute", emotion="happy"):
            if first_ms is None:
                first_ms = round((time.perf_counter() - t0) * 1000.0, 1)
            total_bytes += len(chunk)
        return {"available": True, "first_chunk_ms": first_ms, "audio_bytes": total_bytes}
    except Exception as exc:
        return {"available": False, "first_chunk_ms": None, "error": str(exc)}


def run_offline_eval_suite(include_tts_network: bool = False) -> dict[str, Any]:
    pers = load_personality()
    block = build_personality_block()
    short_sample = "Hehe, hiii! Better now that you're here."
    v_metrics = check_verbosity_metrics(short_sample, target_mode="short")
    emo_eval = evaluate_emotion_engine()
    prosody_eval = evaluate_voice_prosody_distinctness()
    stop_ms = measure_stop_latency_ms()
    skills_dev = select_skills_for_prompt("Build a futuristic React website", mode="developer")
    skills_biz = select_skills_for_prompt("Find client prospects and prepare Gmail outreach", mode="business")

    tts_eval: dict[str, Any] = {"skipped": not include_tts_network}
    if include_tts_network:
        try:
            tts_eval = asyncio.run(measure_live_tts_first_byte_ms())
        except Exception as exc:
            tts_eval = {"available": False, "error": str(exc)}

    summary = {
        "personality_version": pers.get("version"),
        "default_response_length": pers.get("response_length"),
        "default_voice_profile": pers.get("voice_profile"),
        "personality_prompt_chars": len(block),
        "short_verbosity_check": v_metrics,
        "emotion_eval": emo_eval,
        "prosody_eval": prosody_eval,
        "backend_stop_latency_ms": stop_ms,
        "tts_first_byte": tts_eval,
        "skill_routing": {
            "dev_skills": [s["id"] for s in skills_dev],
            "biz_skills": [s["id"] for s in skills_biz],
        },
        "speech_sanitizer_clean": "`" not in sanitize_text_for_speech("Use `npm run dev` now! ♡"),
        "all_offline_checks_passed": bool(
            v_metrics["within_limit"]
            and emo_eval["passed"]
            and prosody_eval["passed"]
            and stop_ms < 50.0
            and "website_development" in [s["id"] for s in skills_dev]
            and "business_development" in [s["id"] for s in skills_biz]
        ),
    }
    return summary
