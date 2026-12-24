"""Audio input/output protocols, PipeWire subprocess adapters, and mock helpers."""

from __future__ import annotations

from collections import deque
import ctypes
import logging
import os
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import Callable, Protocol, Sequence, runtime_checkable

from .devices import list_audio_devices, select_physical_input_device
from .models import AudioDeviceError, SynthesisResult

logger = logging.getLogger(__name__)

_PR_SET_PDEATHSIG = 1


def make_parent_death_preexec(sig: int = signal.SIGTERM) -> Callable[[], None] | None:
    """Return a Linux `preexec_fn` asking the kernel to signal child when parent dies.

    Guarantees microphone/playback subprocesses cannot outlive their owning
    server even on abrupt parent termination (`SIGKILL`).
    """
    if sys.platform != "linux":
        return None
    try:
        libc = ctypes.CDLL("libc.so.6")
        prctl = libc.prctl
    except OSError:
        return None

    parent_pid = os.getpid()

    def _set_pdeathsig() -> None:
        prctl(_PR_SET_PDEATHSIG, sig, 0, 0, 0)
        # Guard against the tiny race where parent already exited before prctl ran.
        if os.getppid() != parent_pid:
            os.kill(os.getpid(), sig)

    return _set_pdeathsig


class StderrDrainer:
    """Continuously drains a subprocess stderr pipe into a bounded ring buffer.

    Prevents the classic 64 KiB pipe deadlock when `pw-record` / `pw-play` emits
    warnings over long-running sessions.
    """

    def __init__(self, stream, *, max_lines: int = 40, name: str = "jarvis-stderr-drain") -> None:
        self._stream = stream
        self._lines: deque[str] = deque(maxlen=max_lines)
        self._lock = threading.Lock()
        self._thread = threading.Thread(target=self._run, name=name, daemon=True)
        self._thread.start()

    def _run(self) -> None:
        stream = self._stream
        if stream is None:
            return
        try:
            for raw in iter(stream.readline, b""):
                text = raw.decode("utf-8", errors="replace").strip()
                if text:
                    with self._lock:
                        self._lines.append(text)
        except (OSError, ValueError):
            pass

    def tail(self, n: int = 10) -> list[str]:
        with self._lock:
            items = list(self._lines)
        return items[-n:]

    def last_line(self) -> str:
        with self._lock:
            return self._lines[-1] if self._lines else ""

    def join(self, timeout: float = 0.5) -> None:
        if self._thread.is_alive():
            self._thread.join(timeout=timeout)


def read_exact_bytes(stream, num_bytes: int) -> bytes:
    """Read up to `num_bytes` from a pipe, looping across short reads until full or EOF."""
    if num_bytes <= 0:
        return b""
    buf = bytearray()
    while len(buf) < num_bytes:
        chunk = stream.read(num_bytes - len(buf))
        if not chunk:
            break
        buf.extend(chunk)
    return bytes(buf)


def pcm_s16le_peak(pcm_bytes: bytes) -> float:
    """Return normalized peak amplitude (0.0..1.0) for signed 16-bit LE mono PCM."""
    count = len(pcm_bytes) // 2
    if count == 0:
        return 0.0
    samples = struct.unpack(f"<{count}h", pcm_bytes[: count * 2])
    return max(abs(s) for s in samples) / 32768.0


def resolve_pipewire_input_target(selector: str = "") -> str:
    """Resolve a stable PipeWire input source name (strongly preferring physical mics).

    Never returns a fragile numeric PipeWire ID. When `selector` is explicitly
    configured and not found, raises `AudioDeviceError`.
    """
    try:
        inputs, _ = list_audio_devices(include_monitors=False)
    except AudioDeviceError as exc:
        if selector.strip():
            raise AudioDeviceError(
                f"Cannot verify explicit input device '{selector}': {exc}"
            ) from exc
        logger.warning("Device discovery unavailable (%s); falling back to PipeWire default.", exc)
        return ""

    chosen = select_physical_input_device(inputs, selector)
    if chosen is None:
        if selector.strip():
            available = ", ".join(d.name for d in inputs) or "<none>"
            raise AudioDeviceError(
                f"Configured input device '{selector}' not found. Available: {available}"
            )
        return ""
    return chosen.name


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
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[bytes] | None = None
        self._stderr_drainer: StderrDrainer | None = None
        self.selected_device: str = ""
        self.last_error: str = ""

    @property
    def capture_pid(self) -> int | None:
        proc = self._proc
        if proc is not None and proc.poll() is None:
            return proc.pid
        return None

    def diagnostics(self) -> dict[str, object]:
        return {
            "selected_device": self.selected_device or self.device or "<default>",
            "capture_active": self.capture_pid is not None,
            "capture_pid": self.capture_pid,
            "last_error": self.last_error,
            "stderr_tail": self._stderr_drainer.tail(5) if self._stderr_drainer else [],
        }

    def start(self) -> None:
        if shutil.which("pw-record") is None:
            self.last_error = "pw-record is not installed (PipeWire tools required)."
            raise AudioDeviceError(self.last_error)

        with self._lock:
            self._stop_locked()
            target = resolve_pipewire_input_target(self.device)
            self.selected_device = target
            cmd = [
                "pw-record",
                "--raw",
                "--format", "s16",
                "--rate", str(self.sample_rate),
                "--channels", str(self.channels),
                "--latency", "40ms",
            ]
            if target:
                cmd.extend(["--target", target])
            cmd.append("-")
            try:
                proc = subprocess.Popen(
                    cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    start_new_session=True,
                    preexec_fn=make_parent_death_preexec(),
                )
            except OSError as exc:
                self.last_error = f"Failed to start pw-record: {exc}"
                raise AudioDeviceError(self.last_error) from exc
            self._proc = proc
            self._stderr_drainer = StderrDrainer(proc.stderr, name="jarvis-pw-record-stderr")
            self.last_error = ""

    def read_frame(self, num_bytes: int) -> bytes:
        proc = self._proc
        if proc is None or proc.stdout is None:
            raise AudioDeviceError("Audio input stream is not started.")
        chunk = read_exact_bytes(proc.stdout, num_bytes)
        if not chunk:
            rc = proc.poll()
            err = self._stderr_drainer.last_line() if self._stderr_drainer else ""
            if rc is not None and rc != 0:
                self.last_error = f"pw-record exited with code {rc}: {err}".strip()
                raise AudioDeviceError(self.last_error)
            self.last_error = f"pw-record reached EOF unexpectedly{f': {err}' if err else ''}."
        return chunk

    def _stop_locked(self) -> None:
        proc = self._proc
        drainer = self._stderr_drainer
        self._proc = None
        self._stderr_drainer = None
        if proc is None:
            return
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=1.5)
            except subprocess.TimeoutExpired:
                proc.kill()
                try:
                    proc.wait(timeout=0.5)
                except subprocess.TimeoutExpired:
                    pass
        if drainer is not None:
            drainer.join(timeout=0.4)
        for stream in (proc.stdout, proc.stderr):
            if stream is not None:
                try:
                    stream.close()
                except OSError:
                    pass

    def stop(self) -> None:
        with self._lock:
            self._stop_locked()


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
        drainer: StderrDrainer | None = None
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
                self._proc = subprocess.Popen(
                    cmd,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                    preexec_fn=make_parent_death_preexec(),
                )
                proc = self._proc
            drainer = StderrDrainer(proc.stderr, name="jarvis-pw-play-stderr")

            rc = proc.wait()
            drainer.join(timeout=0.4)
            with self._lock:
                was_interrupted = self._interrupted
                self._proc = None

            if was_interrupted:
                return False
            if rc != 0:
                err = drainer.last_line() if drainer else ""
                raise AudioDeviceError(f"pw-play failed with exit {rc}: {err}")
            return True
        except OSError as exc:
            raise AudioDeviceError(f"Failed to play audio: {exc}") from exc
        finally:
            if drainer is not None:
                drainer.join(timeout=0.2)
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
