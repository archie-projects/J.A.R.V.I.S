"""Modular voice subsystem for the standalone J.A.R.V.I.S. runtime."""

from .audio_io import (
    AudioInputStream,
    AudioPlayer,
    MockAudioInput,
    MockAudioPlayer,
    PipeWireAudioInput,
    PipeWireAudioPlayer,
)
from .devices import list_audio_devices, parse_pactl_short, resolve_device
from .models import (
    CANDIDATE_MODELS,
    AudioDevice,
    AudioDeviceError,
    SynthesisResult,
    Transcript,
    VoiceConfig,
    VoiceDependencyError,
    VoiceError,
    VoiceModelError,
    VoiceState,
)
from .pipecat_config import (
    DEFAULT_NVIDIA_ASR_FUNCTION_ID,
    DEFAULT_NVIDIA_LLM_MODEL,
    DEFAULT_NVIDIA_TTS_FUNCTION_ID,
    DEFAULT_NVIDIA_TTS_VOICE,
    PIPELINE_AUDIO_IN_SAMPLE_RATE,
    PIPELINE_AUDIO_OUT_SAMPLE_RATE,
    PipecatVoiceConfig,
)
from .pipewire_transport import WakeGateController
from .session import VoiceSession, VoiceTurnOutcome
from .stt import FasterWhisperAdapter, MockSttEngine, SttEngine, WhisperCppAdapter, pcm_to_wav_bytes
from .tts import (
    ElevenLabsTtsAdapter,
    KokoroTtsAdapter,
    MockTtsEngine,
    PiperTtsAdapter,
    TtsEngine,
)
from .vad import EnergyVad, SileroVadAdapter, VadEngine, pcm_s16le_rms
from .wake_listener import WAKE_FRAME_BYTES, WAKE_FRAME_SAMPLES, WakeWordListener
from .wake_word import (
    OpenWakeWordAdapter,
    PushToTalkTrigger,
    TranscriptWakeWord,
    WakeWordEngine,
)

__all__ = [
    "AudioDevice",
    "AudioDeviceError",
    "AudioInputStream",
    "AudioPlayer",
    "CANDIDATE_MODELS",
    "DEFAULT_NVIDIA_ASR_FUNCTION_ID",
    "DEFAULT_NVIDIA_LLM_MODEL",
    "DEFAULT_NVIDIA_TTS_FUNCTION_ID",
    "DEFAULT_NVIDIA_TTS_VOICE",
    "ElevenLabsTtsAdapter",
    "EnergyVad",
    "FasterWhisperAdapter",
    "KokoroTtsAdapter",
    "MockAudioInput",
    "MockAudioPlayer",
    "MockSttEngine",
    "MockTtsEngine",
    "OpenWakeWordAdapter",
    "PIPELINE_AUDIO_IN_SAMPLE_RATE",
    "PIPELINE_AUDIO_OUT_SAMPLE_RATE",
    "PipeWireAudioInput",
    "PipeWireAudioPlayer",
    "PipecatVoiceConfig",
    "PiperTtsAdapter",
    "PushToTalkTrigger",
    "SileroVadAdapter",
    "SttEngine",
    "SynthesisResult",
    "Transcript",
    "TranscriptWakeWord",
    "TtsEngine",
    "VadEngine",
    "VoiceConfig",
    "VoiceDependencyError",
    "VoiceError",
    "VoiceModelError",
    "VoiceSession",
    "VoiceState",
    "VoiceTurnOutcome",
    "WAKE_FRAME_BYTES",
    "WAKE_FRAME_SAMPLES",
    "WakeGateController",
    "WakeWordEngine",
    "WakeWordListener",
    "WhisperCppAdapter",
    "list_audio_devices",
    "parse_pactl_short",
    "pcm_s16le_rms",
    "pcm_to_wav_bytes",
    "resolve_device",
]
