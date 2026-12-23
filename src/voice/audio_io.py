"""Audio input/output protocols, PipeWire subprocess adapters, and mock helpers."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import Protocol, Sequence, runtime_checkable

from .models import AudioDeviceError, SynthesisResult


@runtime_checkable
class AudioInputStream(Protocol):
    """Streaming 16-bit signed little-endian PCM microphone input."""

    sample_rate: int
    channels: int

    def start(self) -> None: ...
    def read_frame(self, num_bytes: int) -> bytes: ...
    def stop(self) -> None: ...


@runtime_checkable
class AudioPlayer(Protocol):
    """Interruptible audio playback interface."""

    def play(self, result: SynthesisResult) -> bool:
        """Play synthesized audio. Return True if completed, False if interrupted."""
        ...

    def stop(self) -> None:
        """Interrupt active playback immediately."""
        ...


class PipeWireAudioInput:
    """Captures raw PCM s16le audio using `pw-record` (no system config changes)."""

    def __init__(
        self,
        *,
        device: str = "",
        sample_rate: int = 16000,
        channels: int = 1,
    ) -> None:
        self.device = device
        self.sample_rate = sample_rate
        self.channels = channels
        self._proc: subprocess.Popen[bytes] | None = None

    def start(self) -> None:
        if shutil.which("pw-record") is None:
            raise AudioDeviceError("pw-record is not installed (PipeWire tools required).")
        cmd = [
            "pw-record",
            "--format", "s16",
            "--rate", str(self.sample_rate),
            "--channels", str(self.channels),
        ]
        if self.device:
            cmd.extend(["--target", self.device])
        cmd.append("-")
        try:
            self._proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
        except OSError as exc:
            raise AudioDeviceError(f"Failed to start pw-record: {exc}") from exc

    def read_frame(self, num_bytes: int) -> bytes:
        if self._proc is None or self._proc.stdout is None:
            raise AudioDeviceError("Audio input stream is not started.")
        chunk = self._proc.stdout.read(num_bytes)
        if not chunk:
            rc = self._proc.poll()
            if rc is not None and rc != 0:
                err = ""
                if self._proc.stderr:
                    err = self._proc.stderr.read().decode("utf-8", errors="replace").strip()
                raise AudioDeviceError(f"pw-record exited with code {rc}: {err}")
        return chunk

    def stop(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=1.5)
            except subprocess.TimeoutExpired:
                proc.kill()
        for stream in (proc.stdout, proc.stderr):
            if stream is not None:
                try:
                    stream.close()
                except OSError:
                    pass


class PipeWireAudioPlayer:
    """Interruptible audio playback using `pw-play` and a temporary file."""

    def __init__(self, *, device: str = "") -> None:
        self.device = device
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[bytes] | None = None
        self._interrupted = False

    def play(self, result: SynthesisResult) -> bool:
        if shutil.which("pw-play") is None:
            raise AudioDeviceError("pw-play is not installed (PipeWire tools required).")
        if not result.audio_bytes:
            return True

        suffix = f".{result.audio_format or 'wav'}"
        tmp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as fh:
                fh.write(result.audio_bytes)
                tmp_path = Path(fh.name)

            cmd = ["pw-play"]
            if self.device:
                cmd.extend(["--target", self.device])
            cmd.append(str(tmp_path))

            with self._lock:
                self._interrupted = False
                self._proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
                proc = self._proc

            rc = proc.wait()
            with self._lock:
                was_interrupted = self._interrupted
                self._proc = None

            if was_interrupted:
                return False
            if rc != 0:
                err = ""
                if proc.stderr:
                    err = proc.stderr.read().decode("utf-8", errors="replace").strip()
                raise AudioDeviceError(f"pw-play failed with exit {rc}: {err}")
            return True
        except OSError as exc:
            raise AudioDeviceError(f"Failed to play audio: {exc}") from exc
        finally:
            if tmp_path is not None:
                tmp_path.unlink(missing_ok=True)

    def stop(self) -> None:
        with self._lock:
            self._interrupted = True
            proc = self._proc
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=1.0)
            except subprocess.TimeoutExpired:
                proc.kill()


class MockAudioInput:
    """In-memory PCM frame feeder for deterministic tests."""

    def __init__(
        self,
        frames: Sequence[bytes],
        *,
        sample_rate: int = 16000,
        channels: int = 1,
        fail_on_start: bool = False,
    ) -> None:
        self._frames = list(frames)
        self._index = 0
        self.sample_rate = sample_rate
        self.channels = channels
        self.fail_on_start = fail_on_start
        self.started = False
        self.stopped = False

    def start(self) -> None:
        if self.fail_on_start:
            raise AudioDeviceError("Mock microphone unavailable.")
        self.started = True
        self._index = 0

    def read_frame(self, _num_bytes: int) -> bytes:
        if not self.started:
            raise AudioDeviceError("Mock audio input not started.")
        if self._index >= len(self._frames):
            return b""
        frame = self._frames[self._index]
        self._index += 1
        return frame

    def stop(self) -> None:
        self.stopped = True


class MockAudioPlayer:
    """Records played SynthesisResult objects and supports simulated interruption."""

    def __init__(self, *, interrupt_next: bool = False) -> None:
        self.played: list[SynthesisResult] = []
        self.stop_calls = 0
        self.interrupt_next = interrupt_next

    def play(self, result: SynthesisResult) -> bool:
        self.played.append(result)
        if self.interrupt_next:
            self.interrupt_next = False
            return False
        return True

    def stop(self) -> None:
        self.stop_calls += 1
