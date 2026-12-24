# SPDX-FileCopyrightText: Copyright (c) 2026 J.A.R.V.I.S. Project
# SPDX-License-Identifier: Apache-2.0
#
# Service catalog function IDs and Magpie 22050 Hz sample-rate constraint
# referenced from NVIDIA-AI-Blueprints/nemotron-voice-agent v2.4.0 (services.yaml,
# Apache-2.0).

"""Configuration for the upstream Pipecat + NVIDIA Nemotron voice pipeline."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

PROJECT_ROOT = Path(__file__).resolve().parents[2]
MODELS_DIR = PROJECT_ROOT / "models"

# Verified NVIDIA Blueprint v2.4.0 NVCF catalog defaults
DEFAULT_NVCF_SERVER = "grpc.nvcf.nvidia.com:443"
DEFAULT_NVIDIA_BASE_URL = "https://integrate.api.nvidia.com/v1"
DEFAULT_NVIDIA_LLM_MODEL = "nvidia/nemotron-3.5-lightning-30b-a3b"
DEFAULT_NVIDIA_ASR_FUNCTION_ID = "bb0837de-8c7b-481f-9ec8-ef5663e9c1fa"
DEFAULT_NVIDIA_ASR_MODEL = "nemotron-asr-streaming"
DEFAULT_NVIDIA_TTS_FUNCTION_ID = "877104f7-e885-42b9-8de8-f6e4c6303969"
DEFAULT_NVIDIA_TTS_MODEL = "magpie-tts-multilingual"
DEFAULT_NVIDIA_TTS_VOICE = "Magpie-Multilingual.EN-US.Aria"

# Magpie TTS rejects 24 kHz; use 22050 Hz native max (Blueprint pipeline_utils.py).
PIPELINE_AUDIO_IN_SAMPLE_RATE = 16000
PIPELINE_AUDIO_OUT_SAMPLE_RATE = 22050

# Natural conversational voice prompt (no robotic greetings or spoken Markdown).
DEFAULT_VOICE_SYSTEM_PROMPT = (
    "You are Jarvis, a sharp, warm, natural-sounding personal desktop assistant "
    "running locally on Linux. Talk like a real person: use contractions, natural "
    "phrasing, brief pauses, and concise replies — usually one or two sentences "
    "unless the user asks for detail. Never give stiff robotic greetings, never "
    "read Markdown, asterisks, bullet points, raw JSON, or braces aloud, and "
    "never invent tool results. When opening apps, always use open_app (or find_app "
    "and list_apps first) instead of guessing binary names with desktop_launch. "
    "Never claim an app opened, a website loaded, or a task succeeded if a tool "
    "returned ok false or window_verified false, and never infer success from a "
    "workspace switch or typing alone. Report partial success and failures plainly, "
    "and use desktop_observe to verify real window state. For longer multi-step tasks, "
    "use task_start so work runs in the background while we keep talking, and use "
    "task_list, task_status, task_cancel, or task_continue when asked about progress, "
    "stopping, resuming, or summarizing. Remember earlier turns in the conversation naturally."
)


@dataclass(frozen=True)
class PipecatVoiceConfig:
    """Environment-backed config for Pipecat voice pipeline (cloud + local fallback)."""

    # Backend mode: "nvidia" | "local" | "auto" (cloud LLM + automatic local ASR/TTS fallback)
    backend: str = "auto"

    # NVIDIA Cloud
    nvidia_api_key: str = ""
    nvidia_base_url: str = DEFAULT_NVIDIA_BASE_URL
    nvidia_llm_model: str = DEFAULT_NVIDIA_LLM_MODEL
    enable_thinking: bool = False
    llm_temperature: float = 0.6
    llm_max_tokens: int = 240
    asr_server: str = DEFAULT_NVCF_SERVER
    asr_function_id: str = DEFAULT_NVIDIA_ASR_FUNCTION_ID
    asr_model: str = DEFAULT_NVIDIA_ASR_MODEL
    tts_server: str = DEFAULT_NVCF_SERVER
    tts_function_id: str = DEFAULT_NVIDIA_TTS_FUNCTION_ID
    tts_model: str = DEFAULT_NVIDIA_TTS_MODEL
    tts_voice: str = DEFAULT_NVIDIA_TTS_VOICE
    tts_language: str = "en-US"

    # Optional ElevenLabs WebSocket TTS (only if configured)
    elevenlabs_api_key: str = ""
    elevenlabs_voice_id: str = ""
    elevenlabs_model_id: str = "eleven_flash_v2_5"

    # Local fallback models (project-owned paths under models/)
    moonshine_model: str = "small-streaming"
    moonshine_cache_dir: str = str(MODELS_DIR / "moonshine")
    kokoro_model_path: str = str(MODELS_DIR / "kokoro" / "kokoro-v1.0.onnx")
    kokoro_voices_path: str = str(MODELS_DIR / "kokoro" / "voices-v1.0.bin")
    kokoro_voice: str = "bm_george"

    # Local wake word (openWakeWord hey_jarvis)
    wake_enabled: bool = True
    wake_phrase: str = "hey jarvis"
    wake_model_path: str = str(MODELS_DIR / "openwakeword" / "hey_jarvis_v0.1.onnx")
    wake_melspec_path: str = str(MODELS_DIR / "openwakeword" / "melspectrogram.onnx")
    wake_embedding_path: str = str(MODELS_DIR / "openwakeword" / "embedding_model.onnx")
    wake_threshold: float = 0.5
    wake_cooldown_seconds: float = 2.0
    conversation_idle_seconds: float = 45.0

    # Audio devices & rates
    input_device: str = ""
    output_device: str = ""
    audio_in_sample_rate: int = PIPELINE_AUDIO_IN_SAMPLE_RATE
    audio_out_sample_rate: int = PIPELINE_AUDIO_OUT_SAMPLE_RATE

    # System prompt
    system_prompt: str = DEFAULT_VOICE_SYSTEM_PROMPT

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "PipecatVoiceConfig":
        src = os.environ if env is None else env

        def _float(key: str, default: float, lo: float = 0.0) -> float:
            raw = src.get(key, "").strip()
            try:
                return max(lo, float(raw)) if raw else default
            except ValueError:
                return default

        def _int(key: str, default: int, lo: int = 1) -> int:
            raw = src.get(key, "").strip()
            try:
                return max(lo, int(raw)) if raw else default
            except ValueError:
                return default

        def _bool(key: str, default: bool) -> bool:
            raw = src.get(key, "").strip().lower()
            if not raw:
                return default
            return raw in ("1", "true", "yes", "on")

        return cls(
            backend=(src.get("JARVIS_PIPECAT_BACKEND") or "auto").strip().lower(),
            nvidia_api_key=(src.get("NVIDIA_API_KEY") or src.get("JARVIS_CLOUD_API_KEY") or "").strip(),
            nvidia_base_url=(src.get("JARVIS_CLOUD_BASE_URL") or DEFAULT_NVIDIA_BASE_URL).strip(),
            nvidia_llm_model=(src.get("JARVIS_CLOUD_MODEL") or DEFAULT_NVIDIA_LLM_MODEL).strip(),
            enable_thinking=_bool("JARVIS_VOICE_ENABLE_THINKING", False),
            llm_temperature=_float("JARVIS_VOICE_TEMPERATURE", 0.6, lo=0.0),
            llm_max_tokens=_int("JARVIS_VOICE_MAX_TOKENS", 240, lo=32),
            asr_server=(src.get("JARVIS_NVIDIA_ASR_SERVER") or DEFAULT_NVCF_SERVER).strip(),
            asr_function_id=(src.get("JARVIS_NVIDIA_ASR_FUNCTION_ID") or DEFAULT_NVIDIA_ASR_FUNCTION_ID).strip(),
            asr_model=(src.get("JARVIS_NVIDIA_ASR_MODEL") or DEFAULT_NVIDIA_ASR_MODEL).strip(),
            tts_server=(src.get("JARVIS_NVIDIA_TTS_SERVER") or DEFAULT_NVCF_SERVER).strip(),
            tts_function_id=(src.get("JARVIS_NVIDIA_TTS_FUNCTION_ID") or DEFAULT_NVIDIA_TTS_FUNCTION_ID).strip(),
            tts_model=(src.get("JARVIS_NVIDIA_TTS_MODEL") or DEFAULT_NVIDIA_TTS_MODEL).strip(),
            tts_voice=(src.get("JARVIS_NVIDIA_TTS_VOICE") or DEFAULT_NVIDIA_TTS_VOICE).strip(),
            tts_language=(src.get("JARVIS_NVIDIA_TTS_LANGUAGE") or "en-US").strip(),
            elevenlabs_api_key=src.get("ELEVENLABS_API_KEY", "").strip(),
            elevenlabs_voice_id=src.get("ELEVENLABS_VOICE_ID", "").strip(),
            elevenlabs_model_id=(src.get("ELEVENLABS_MODEL_ID") or "eleven_flash_v2_5").strip(),
            moonshine_model=(src.get("JARVIS_MOONSHINE_MODEL") or "small-streaming").strip(),
            moonshine_cache_dir=(src.get("JARVIS_MOONSHINE_CACHE_DIR") or str(MODELS_DIR / "moonshine")).strip(),
            kokoro_model_path=(src.get("JARVIS_KOKORO_MODEL_PATH") or str(MODELS_DIR / "kokoro" / "kokoro-v1.0.onnx")).strip(),
            kokoro_voices_path=(src.get("JARVIS_KOKORO_VOICES_PATH") or str(MODELS_DIR / "kokoro" / "voices-v1.0.bin")).strip(),
            kokoro_voice=(src.get("JARVIS_KOKORO_VOICE") or "bm_george").strip(),
            wake_enabled=_bool("JARVIS_WAKE_ENABLED", (src.get("JARVIS_WAKE_ENGINE") or "openwakeword").strip().lower() != "ptt"),
            wake_phrase=(src.get("JARVIS_WAKE_PHRASE") or "hey jarvis").strip().lower(),
            wake_model_path=(src.get("JARVIS_WAKE_MODEL_PATH") or str(MODELS_DIR / "openwakeword" / "hey_jarvis_v0.1.onnx")).strip(),
            wake_melspec_path=(src.get("JARVIS_WAKE_MELSPEC_PATH") or str(MODELS_DIR / "openwakeword" / "melspectrogram.onnx")).strip(),
            wake_embedding_path=(src.get("JARVIS_WAKE_EMBEDDING_PATH") or str(MODELS_DIR / "openwakeword" / "embedding_model.onnx")).strip(),
            wake_threshold=_float("JARVIS_WAKE_THRESHOLD", 0.5, lo=0.05),
            wake_cooldown_seconds=_float("JARVIS_WAKE_COOLDOWN_SECONDS", 2.0, lo=0.0),
            conversation_idle_seconds=_float("JARVIS_VOICE_IDLE_SECONDS", 45.0, lo=5.0),
            input_device=src.get("JARVIS_AUDIO_INPUT", "").strip(),
            output_device=src.get("JARVIS_AUDIO_OUTPUT", "").strip(),
            audio_in_sample_rate=_int("JARVIS_AUDIO_SAMPLE_RATE", PIPELINE_AUDIO_IN_SAMPLE_RATE, lo=8000),
            audio_out_sample_rate=_int("JARVIS_AUDIO_OUT_SAMPLE_RATE", PIPELINE_AUDIO_OUT_SAMPLE_RATE, lo=8000),
            system_prompt=(src.get("JARVIS_VOICE_SYSTEM_PROMPT") or DEFAULT_VOICE_SYSTEM_PROMPT).strip(),
        )

    def safe_dict(self) -> dict[str, object]:
        """Return redacted metadata safe for HUD snapshots and logs."""
        return {
            "backend": self.backend,
            "nvidia_api_key": "<set>" if self.nvidia_api_key else "<unset>",
            "nvidia_llm_model": self.nvidia_llm_model,
            "enable_thinking": self.enable_thinking,
            "asr_function_id": self.asr_function_id,
            "tts_function_id": self.tts_function_id,
            "tts_voice": self.tts_voice,
            "kokoro_voice": self.kokoro_voice,
            "moonshine_model": self.moonshine_model,
            "wake_enabled": self.wake_enabled,
            "wake_phrase": self.wake_phrase,
            "wake_threshold": self.wake_threshold,
            "conversation_idle_seconds": self.conversation_idle_seconds,
            "audio_in_sample_rate": self.audio_in_sample_rate,
            "audio_out_sample_rate": self.audio_out_sample_rate,
        }
