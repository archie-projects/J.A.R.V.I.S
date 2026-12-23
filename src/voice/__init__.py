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

__all__ = [
    "AudioDevice",
    "AudioDeviceError",
    "AudioInputStream",
    "AudioPlayer",
    "CANDIDATE_MODELS",
    "MockAudioInput",
    "MockAudioPlayer",
    "PipeWireAudioInput",
    "PipeWireAudioPlayer",
    "SynthesisResult",
    "Transcript",
    "VoiceConfig",
    "VoiceDependencyError",
    "VoiceError",
    "VoiceModelError",
    "VoiceState",
    "list_audio_devices",
    "parse_pactl_short",
    "resolve_device",
]
