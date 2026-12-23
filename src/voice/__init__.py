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
    "ElevenLabsTtsAdapter",
    "EnergyVad",
    "FasterWhisperAdapter",
    "KokoroTtsAdapter",
    "MockAudioInput",
    "MockAudioPlayer",
    "MockSttEngine",
    "MockTtsEngine",
    "OpenWakeWordAdapter",
    "PipeWireAudioInput",
    "PipeWireAudioPlayer",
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
    "WakeWordEngine",
    "WakeWordListener",
    "WhisperCppAdapter",
    "list_audio_devices",
    "parse_pactl_short",
    "pcm_s16le_rms",
    "pcm_to_wav_bytes",
    "resolve_device",
]
