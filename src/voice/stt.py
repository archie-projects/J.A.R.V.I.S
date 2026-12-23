"""Speech-to-text (STT) protocol, mock engine, and optional local adapters."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import time
import wave
from collections import deque
from pathlib import Path
from typing import Protocol, Sequence, runtime_checkable

from .models import Transcript, VoiceDependencyError, VoiceError, VoiceModelError


@runtime_checkable
class SttEngine(Protocol):
    """Transcribes raw 16-bit LE PCM audio into text."""

    name: str

    def transcribe(self, pcm_audio: bytes, sample_rate: int = 16000) -> Transcript: ...


def pcm_to_wav_bytes(pcm_audio: bytes, sample_rate: int = 16000, channels: int = 1) -> bytes:
    """Wrap raw signed 16-bit LE PCM bytes in a standard WAV container."""
    import io

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_audio)
    return buf.getvalue()


class MockSttEngine:
    """Deterministic STT engine for offline testing and scripted voice flows."""

    def __init__(self, transcripts: Sequence[str] | None = None, *, name: str = "mock_stt") -> None:
        self.name = name
        self._queue = deque(transcripts or ())
        self.calls: list[int] = []

    def transcribe(self, pcm_audio: bytes, sample_rate: int = 16000) -> Transcript:  # noqa: ARG002
        self.calls.append(len(pcm_audio))
        text = self._queue.popleft() if self._queue else ""
        return Transcript(text=text, engine=self.name)


class FasterWhisperAdapter:
    """Optional local faster-whisper adapter (never downloads models silently)."""

    def __init__(
        self,
        *,
        model_size: str = "base.en",
        model_path: str | Path = "",
        device: str = "cpu",
        compute_type: str = "int8",
    ) -> None:
        self.name = "faster_whisper"
        self.model_size = model_size
        self.model_path = Path(model_path) if model_path else None
        self.device = device
        self.compute_type = compute_type
        self._model = None

    def _ensure_loaded(self) -> None:
        if self._model is not None:
            return
        try:
            from faster_whisper import WhisperModel  # type: ignore[import-not-found]
        except ImportError as exc:
            raise VoiceDependencyError(
                "faster-whisper is not installed. Install it into an isolated uv environment "
                "under ~/Documents/J.A.R.V.I.S/tools/ only after confirming disk/VRAM budget."
            ) from exc

        if self.model_path is None or not self.model_path.exists():
            raise VoiceModelError(
                f"faster-whisper local model directory not found at "
                f"'{self.model_path or '<unset>'}' (requested size '{self.model_size}'). "
                "Automatic downloads are disabled; obtain approval before downloading models."
            )
        self._model = WhisperModel(
            str(self.model_path),
            device=self.device,
            compute_type=self.compute_type,
        )

    def transcribe(self, pcm_audio: bytes, sample_rate: int = 16000) -> Transcript:
        if not pcm_audio:
            return Transcript(text="", engine=self.name)
        self._ensure_loaded()
        start = time.monotonic()
        tmp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as fh:
                fh.write(pcm_to_wav_bytes(pcm_audio, sample_rate=sample_rate))
                tmp_path = Path(fh.name)
            segments, info = self._model.transcribe(str(tmp_path), beam_size=1)
            text = " ".join(seg.text.strip() for seg in segments).strip()
            return Transcript(
                text=text,
                language=getattr(info, "language", "en"),
                engine=self.name,
                duration_ms=(time.monotonic() - start) * 1000.0,
            )
        finally:
            if tmp_path is not None:
                tmp_path.unlink(missing_ok=True)


class WhisperCppAdapter:
    """Optional local whisper.cpp CLI adapter (requires explicit binary & model)."""

    def __init__(
        self,
        *,
        binary: str = "whisper-cli",
        model_path: str | Path = "",
        language: str = "en",
        timeout: float = 45.0,
    ) -> None:
        self.name = "whisper_cpp"
        self.binary = binary
        self.model_path = Path(model_path) if model_path else None
        self.language = language
        self.timeout = timeout

    def transcribe(self, pcm_audio: bytes, sample_rate: int = 16000) -> Transcript:
        if not pcm_audio:
            return Transcript(text="", engine=self.name)
        if shutil.which(self.binary) is None:
            raise VoiceDependencyError(
                f"whisper.cpp binary '{self.binary}' not found on PATH."
            )
        if self.model_path is None or not self.model_path.is_file():
            raise VoiceModelError(
                f"whisper.cpp GGML model not found at '{self.model_path or '<unset>'}'. "
                "Automatic downloads are disabled."
            )

        start = time.monotonic()
        tmp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as fh:
                fh.write(pcm_to_wav_bytes(pcm_audio, sample_rate=sample_rate))
                tmp_path = Path(fh.name)
            proc = subprocess.run(
                [
                    self.binary,
                    "-m", str(self.model_path),
                    "-f", str(tmp_path),
                    "-l", self.language,
                    "-nt",
                ],
                capture_output=True,
                text=True,
                timeout=self.timeout,
                check=False,
            )
            if proc.returncode != 0:
                raise VoiceError(
                    f"whisper.cpp failed (exit {proc.returncode}): {proc.stderr.strip()[:300]}"
                )
            return Transcript(
                text=proc.stdout.strip(),
                language=self.language,
                engine=self.name,
                duration_ms=(time.monotonic() - start) * 1000.0,
            )
        finally:
            if tmp_path is not None:
                tmp_path.unlink(missing_ok=True)
