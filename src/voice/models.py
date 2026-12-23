"""Data models, states, configuration, and errors for the J.A.R.V.I.S. voice layer."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Mapping
import os

PROJECT_ROOT = Path(__file__).resolve().parents[2]
MODELS_DIR = PROJECT_ROOT / "models"


class VoiceState(str, Enum):
    """Lifecycle states emitted by VoiceSession (ready for CLI, Orb, and HUD)."""

    IDLE = "idle"
    LISTENING = "listening"
    TRANSCRIBING = "transcribing"
    THINKING = "thinking"
    SPEAKING = "speaking"
    INTERRUPTED = "interrupted"
    ERROR = "error"
    STOPPED = "stopped"


class VoiceError(RuntimeError):
    """Base error for voice subsystem failures."""


class VoiceDependencyError(VoiceError):
    """Raised when an optional local/cloud voice dependency or binary is missing."""


class VoiceModelError(VoiceError):
    """Raised when a required speech model file is missing or invalid."""


class AudioDeviceError(VoiceError):
    """Raised when audio capture, playback, or device discovery fails."""


@dataclass(frozen=True)
class AudioDevice:
    """Discovered PipeWire/PulseAudio or ALSA audio endpoint."""

    id: str
    name: str
    kind: str  # "input" or "output"
    backend: str = "pipewire"
    description: str = ""
    sample_spec: str = ""
    state: str = ""
    is_default: bool = False
    is_monitor: bool = False


@dataclass(frozen=True)
class Transcript:
    """Result returned by any SttEngine."""

    text: str
    language: str = "en"
    confidence: float | None = None
    engine: str = "unknown"
    duration_ms: float = 0.0


@dataclass(frozen=True)
class SynthesisResult:
    """Audio output returned by any TtsEngine."""

    audio_bytes: bytes
    sample_rate: int = 22050
    channels: int = 1
    audio_format: str = "wav"  # "wav", "pcm_s16le", or "mp3"
    engine: str = "unknown"
    voice: str = ""


@dataclass(frozen=True)
class VoiceConfig:
    """Environment-configurable settings for J.A.R.V.I.S. voice mode."""

    # Devices (empty string = system default)
    input_device: str = ""
    output_device: str = ""
    sample_rate: int = 16000
    channels: int = 1
    frame_duration_ms: int = 30

    # Wake word & trigger
    wake_word_engine: str = "ptt"  # "ptt" | "transcript" | "openwakeword"
    wake_phrase: str = "hey jarvis"
    wake_model_path: str = ""
    wake_threshold: float = 0.5
    wake_cooldown_seconds: float = 2.5
    wake_melspec_path: str = ""
    wake_embedding_path: str = ""

    # VAD endpointing
    vad_engine: str = "energy"  # "energy" | "silero"
    vad_threshold: float = 0.015
    silence_timeout_ms: int = 900
    max_utterance_seconds: float = 15.0
    min_speech_ms: int = 180

    # STT
    stt_engine: str = "mock"  # "mock" | "faster_whisper" | "whisper_cpp"
    stt_model_size: str = "base.en"  # tiny.en | base.en | small.en | medium.en
    stt_device: str = "cpu"  # "cpu" | "cuda" | "auto"
    stt_compute_type: str = "int8"
    stt_model_path: str = ""
    whisper_cpp_bin: str = "whisper-cli"

    # TTS
    tts_engine: str = "mock"  # "mock" | "piper" | "kokoro" | "elevenlabs"
    tts_voice: str = ""
    piper_bin: str = "piper"
    piper_model_path: str = ""
    kokoro_model_path: str = ""
    elevenlabs_api_key: str = ""
    elevenlabs_voice_id: str = ""
    elevenlabs_model_id: str = "eleven_flash_v2_5"

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "VoiceConfig":
        src = os.environ if env is None else env

        def _int(key: str, default: int, minimum: int = 1) -> int:
            raw = src.get(key, "").strip()
            try:
                return max(minimum, int(raw)) if raw else default
            except ValueError:
                return default

        def _float(key: str, default: float, minimum: float = 0.0001) -> float:
            raw = src.get(key, "").strip()
            try:
                return max(minimum, float(raw)) if raw else default
            except ValueError:
                return default

        default_whisper = MODELS_DIR / "whisper" / "base.en"
        default_piper = MODELS_DIR / "piper" / "en_US-lessac-medium.onnx"
        default_wake = MODELS_DIR / "openwakeword" / "hey_jarvis_v0.1.onnx"
        default_melspec = MODELS_DIR / "openwakeword" / "melspectrogram.onnx"
        default_embed = MODELS_DIR / "openwakeword" / "embedding_model.onnx"

        return cls(
            input_device=src.get("JARVIS_AUDIO_INPUT", "").strip(),
            output_device=src.get("JARVIS_AUDIO_OUTPUT", "").strip(),
            sample_rate=_int("JARVIS_AUDIO_SAMPLE_RATE", 16000, minimum=8000),
            channels=_int("JARVIS_AUDIO_CHANNELS", 1, minimum=1),
            frame_duration_ms=_int("JARVIS_VAD_FRAME_MS", 30, minimum=10),
            wake_word_engine=(src.get("JARVIS_WAKE_ENGINE") or "ptt").strip().lower(),
            wake_phrase=(src.get("JARVIS_WAKE_PHRASE") or "hey jarvis").strip().lower(),
            wake_model_path=(src.get("JARVIS_WAKE_MODEL_PATH") or (str(default_wake) if default_wake.is_file() else "")).strip(),
            wake_threshold=_float("JARVIS_WAKE_THRESHOLD", 0.5, minimum=0.05),
            wake_cooldown_seconds=_float("JARVIS_WAKE_COOLDOWN_SECONDS", 2.5, minimum=0.0),
            wake_melspec_path=(src.get("JARVIS_WAKE_MELSPEC_PATH") or (str(default_melspec) if default_melspec.is_file() else "")).strip(),
            wake_embedding_path=(src.get("JARVIS_WAKE_EMBEDDING_PATH") or (str(default_embed) if default_embed.is_file() else "")).strip(),
            vad_engine=(src.get("JARVIS_VAD_ENGINE") or "energy").strip().lower(),
            vad_threshold=_float("JARVIS_VAD_THRESHOLD", 0.015),
            silence_timeout_ms=_int("JARVIS_VAD_SILENCE_MS", 900, minimum=200),
            max_utterance_seconds=_float("JARVIS_MAX_UTTERANCE_SECONDS", 15.0, minimum=1.0),
            min_speech_ms=_int("JARVIS_MIN_SPEECH_MS", 180, minimum=30),
            stt_engine=(src.get("JARVIS_STT_ENGINE") or "mock").strip().lower(),
            stt_model_size=(src.get("JARVIS_STT_MODEL_SIZE") or "base.en").strip(),
            stt_device=(src.get("JARVIS_STT_DEVICE") or "cpu").strip().lower(),
            stt_compute_type=(src.get("JARVIS_STT_COMPUTE_TYPE") or "int8").strip(),
            stt_model_path=(src.get("JARVIS_STT_MODEL_PATH") or (str(default_whisper) if default_whisper.is_dir() else "")).strip(),
            whisper_cpp_bin=(src.get("JARVIS_WHISPER_CPP_BIN") or "whisper-cli").strip(),
            tts_engine=(src.get("JARVIS_TTS_ENGINE") or "mock").strip().lower(),
            tts_voice=src.get("JARVIS_TTS_VOICE", "").strip(),
            piper_bin=(src.get("JARVIS_PIPER_BIN") or "piper").strip(),
            piper_model_path=(src.get("JARVIS_PIPER_MODEL_PATH") or (str(default_piper) if default_piper.is_file() else "")).strip(),
            kokoro_model_path=src.get("JARVIS_KOKORO_MODEL_PATH", "").strip(),
            elevenlabs_api_key=src.get("ELEVENLABS_API_KEY", "").strip(),
            elevenlabs_voice_id=src.get("ELEVENLABS_VOICE_ID", "").strip(),
            elevenlabs_model_id=(src.get("ELEVENLABS_MODEL_ID") or "eleven_flash_v2_5").strip(),
        )

    def safe_dict(self) -> dict[str, object]:
        """Return a redacted representation safe for CLI output and logs."""
        return {
            "input_device": self.input_device or "<default>",
            "output_device": self.output_device or "<default>",
            "sample_rate": self.sample_rate,
            "channels": self.channels,
            "wake_word_engine": self.wake_word_engine,
            "wake_phrase": self.wake_phrase,
            "vad_engine": self.vad_engine,
            "stt_engine": self.stt_engine,
            "stt_model_size": self.stt_model_size,
            "stt_device": self.stt_device,
            "tts_engine": self.tts_engine,
            "tts_voice": self.tts_voice or "<default>",
            "elevenlabs_api_key": "<set>" if self.elevenlabs_api_key else "<unset>",
            "elevenlabs_voice_id": self.elevenlabs_voice_id or "<unset>",
        }


# Reference metadata for future approved model downloads (nothing is downloaded automatically).
CANDIDATE_MODELS: dict[str, dict[str, str]] = {
    "faster-whisper-tiny.en": {
        "purpose": "STT (English, fastest)",
        "download_size": "~75 MB",
        "ram_cpu": "~400 MB RAM",
        "vram_cuda": "~1 GB VRAM",
        "notes": "Good for quick CPU tests; lower accuracy than base/small.",
    },
    "faster-whisper-base.en": {
        "purpose": "STT (English, balanced)",
        "download_size": "~145 MB",
        "ram_cpu": "~500-700 MB RAM",
        "vram_cuda": "~1 GB VRAM",
        "notes": "Recommended starting point on CPU or 8 GB VRAM GPU.",
    },
    "faster-whisper-small.en": {
        "purpose": "STT (English, higher accuracy)",
        "download_size": "~465 MB",
        "ram_cpu": "~1.2 GB RAM",
        "vram_cuda": "~2 GB VRAM (int8/fp16)",
        "notes": "Fits comfortably on RTX 5050 8 GB VRAM alongside light tasks.",
    },
    "faster-whisper-medium.en": {
        "purpose": "STT (English, high accuracy)",
        "download_size": "~1.5 GB",
        "ram_cpu": "~3 GB RAM",
        "vram_cuda": "~3.5-5 GB VRAM",
        "notes": "Do not run concurrently with a large local LLM on 8 GB VRAM.",
    },
    "piper-en_US-lessac-medium": {
        "purpose": "Local TTS (fast neural voice)",
        "download_size": "~63 MB",
        "ram_cpu": "~150-300 MB RAM (CPU real-time)",
        "vram_cuda": "0 MB (CPU ONNX)",
        "notes": "Very lightweight; leaves full 8 GB VRAM free.",
    },
    "kokoro-82m": {
        "purpose": "Local TTS (natural 82M voice)",
        "download_size": "~320 MB",
        "ram_cpu": "~1 GB RAM",
        "vram_cuda": "~1-1.5 GB VRAM (optional GPU)",
        "notes": "Higher naturalness than Piper; slightly heavier dependencies.",
    },
    "openwakeword-hey_jarvis": {
        "purpose": "Local wake word",
        "download_size": "~2-5 MB per wake model (~25 MB feature extractors)",
        "ram_cpu": "~100-200 MB RAM (low CPU)",
        "vram_cuda": "0 MB (CPU ONNX)",
        "notes": "Always-on friendly with minimal overhead.",
    },
}
