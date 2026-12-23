"""Voice Activity Detection (VAD) interfaces and zero-dependency PCM energy VAD."""

from __future__ import annotations

import math
import struct
from typing import Protocol, runtime_checkable

from .models import VoiceDependencyError


@runtime_checkable
class VadEngine(Protocol):
    """Classifies fixed-size 16-bit PCM frames as speech or silence."""

    def is_speech(self, pcm_frame: bytes, sample_rate: int = 16000) -> bool: ...
    def reset(self) -> None: ...


def pcm_s16le_rms(pcm_frame: bytes) -> float:
    """Compute normalized RMS amplitude (0.0..1.0) for signed 16-bit LE PCM."""
    sample_count = len(pcm_frame) // 2
    if sample_count == 0:
        return 0.0
    aligned = pcm_frame[: sample_count * 2]
    samples = struct.unpack(f"<{sample_count}h", aligned)
    total = sum(s * s for s in samples)
    return math.sqrt(total / sample_count) / 32768.0


class EnergyVad:
    """Lightweight stdlib RMS energy VAD for CPU-minimal speech endpointing."""

    def __init__(self, threshold: float = 0.015) -> None:
        self.threshold = max(0.0, float(threshold))

    def is_speech(self, pcm_frame: bytes, sample_rate: int = 16000) -> bool:  # noqa: ARG002
        return pcm_s16le_rms(pcm_frame) >= self.threshold

    def reset(self) -> None:
        pass


class SileroVadAdapter:
    """Optional adapter for Silero VAD (lazy import; never auto-downloads)."""

    def __init__(self, *, threshold: float = 0.5) -> None:
        self.threshold = threshold
        self._model = None

    def _ensure_loaded(self) -> None:
        if self._model is not None:
            return
        try:
            import silero_vad  # type: ignore[import-not-found]
        except ImportError as exc:
            raise VoiceDependencyError(
                "silero-vad is not installed. Use JARVIS_VAD_ENGINE=energy or install "
                "silero-vad into ~/Documents/J.A.R.V.I.S/tools/."
            ) from exc
        self._model = silero_vad.load_silero_vad()

    def is_speech(self, pcm_frame: bytes, sample_rate: int = 16000) -> bool:
        self._ensure_loaded()
        raise VoiceDependencyError(
            "Silero VAD runtime integration requires approved torch/onnx installation."
        )

    def reset(self) -> None:
        if self._model is not None and hasattr(self._model, "reset_states"):
            self._model.reset_states()
