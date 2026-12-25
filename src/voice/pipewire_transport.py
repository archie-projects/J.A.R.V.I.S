"""Thin PipeWire transport for Pipecat with single-mic local wake-word gating.

Uses ONLY `pw-record` and `pw-play` subprocesses (no system audio changes,
honors PipeWire defaults and hot-swapped Bluetooth headsets). Owns exactly ONE
microphone capture stream and fans frames to local `OpenWakeWordAdapter` before
ever forwarding audio into Pipecat's cloud ASR pipeline.
"""

from __future__ import annotations

import asyncio
import logging
import shutil
import subprocess
import threading
import time
from typing import Callable

from .audio_io import (
    StderrDrainer,
    make_parent_death_preexec,
    pcm_s16le_peak,
    read_exact_bytes,
    resolve_pipewire_input_target,
)
from .models import AudioDeviceError
from .vad import pcm_s16le_rms
from .wake_word import WakeWordEngine

logger = logging.getLogger(__name__)

# openWakeWord expects 80 ms frames at 16 kHz mono s16le (1280 samples = 2560 bytes).
PIPEWIRE_WAKE_SAMPLES = 1280
PIPEWIRE_WAKE_BYTES = PIPEWIRE_WAKE_SAMPLES * 2


class WakeGateController:
    """Thread-safe state machine gating whether mic audio flows to cloud ASR."""

    def __init__(
        self,
        *,
        idle_timeout_seconds: float = 45.0,
        cooldown_seconds: float = 2.0,
        on_gate_change: Callable[[bool, str], None] | None = None,
    ) -> None:
        self.idle_timeout_seconds = max(5.0, float(idle_timeout_seconds))
        self.cooldown_seconds = max(0.0, float(cooldown_seconds))
        self._on_gate_change = on_gate_change
        self._lock = threading.Lock()
        self._open = False
        self._last_activity_ts = 0.0
        self._last_close_ts = 0.0

    @property
    def is_open(self) -> bool:
        with self._lock:
            return self._open

    def touch(self) -> None:
        """Record conversational activity so follow-up turns stay open without re-waking."""
        with self._lock:
            if self._open:
                self._last_activity_ts = time.monotonic()

    def open_gate(self, reason: str = "wake_word", *, bypass_cooldown: bool = False) -> bool:
        now = time.monotonic()
        with self._lock:
            if self._open:
                self._last_activity_ts = now
                return False
            if not bypass_cooldown and self._last_close_ts and (now - self._last_close_ts) < self.cooldown_seconds:
                return False
            self._open = True
            self._last_activity_ts = now
        if self._on_gate_change is not None:
            self._on_gate_change(True, reason)
        return True

    def close_gate(self, reason: str = "idle") -> bool:
        with self._lock:
            if not self._open:
                return False
            self._open = False
            self._last_close_ts = time.monotonic()
        if self._on_gate_change is not None:
            self._on_gate_change(False, reason)
        return True

    def check_idle(self) -> bool:
        """Close the gate if idle beyond `idle_timeout_seconds`. Returns True if closed."""
        with self._lock:
            if not self._open:
                return False
            if time.monotonic() - self._last_activity_ts < self.idle_timeout_seconds:
                return False
            self._open = False
            self._last_close_ts = time.monotonic()
        if self._on_gate_change is not None:
            self._on_gate_change(False, "idle_timeout")
        return True


def build_pipewire_transport(
    *,
    wake_engine: WakeWordEngine | None,
    gate: WakeGateController,
    input_device: str = "",
    output_device: str = "",
    input_sample_rate: int = 16000,
    output_sample_rate: int = 22050,
    channels: int = 1,
    vad_analyzer=None,
    on_amplitude: Callable[[float], None] | None = None,
    on_mic_error: Callable[[str], None] | None = None,
):
    """Instantiate a Pipecat `BaseTransport` backed by PipeWire `pw-record`/`pw-play`."""
    from pipecat.frames.frames import (
        Frame,
        InputAudioRawFrame,
        InterruptionFrame,
        OutputAudioRawFrame,
        StartFrame,
    )
    from pipecat.processors.frame_processor import FrameDirection, FrameProcessorSetup
    from pipecat.transports.base_input import BaseInputTransport
    from pipecat.transports.base_output import BaseOutputTransport
    from pipecat.transports.base_transport import BaseTransport, TransportParams

    class PipeWireWakeInputTransport(BaseInputTransport):
        def __init__(self, params: TransportParams) -> None:
            super().__init__(params)
            self._mic_enabled = threading.Event()
            self._stop_event = threading.Event()
            self._proc_lock = threading.Lock()
            self._thread: threading.Thread | None = None
            self._proc: subprocess.Popen[bytes] | None = None
            self._stderr_drainer: StderrDrainer | None = None
            self._loop: asyncio.AbstractEventLoop | None = None
            self._last_amp_ts = 0.0
            self.startup_latency_ms: float | None = None
            self.selected_device: str = ""
            self.last_rms: float = 0.0
            self.last_peak: float = 0.0
            self.last_wake_score: float = 0.0
            self.last_error: str = ""
            self.frames_read: int = 0

        @property
        def mic_enabled(self) -> bool:
            return self._mic_enabled.is_set() and not self._stop_event.is_set()

        @property
        def capture_pid(self) -> int | None:
            proc = self._proc
            if proc is not None and proc.poll() is None:
                return proc.pid
            return None

        def diagnostics(self) -> dict[str, object]:
            return {
                "selected_device": self.selected_device or input_device or "<unset>",
                "capture_active": self.capture_pid is not None,
                "capture_pid": self.capture_pid,
                "conversation_open": gate.is_open,
                "last_rms": round(self.last_rms, 5),
                "last_peak": round(self.last_peak, 5),
                "last_wake_score": round(self.last_wake_score, 4),
                "frames_read": self.frames_read,
                "startup_latency_ms": round(self.startup_latency_ms, 1) if self.startup_latency_ms is not None else None,
                "last_error": self.last_error,
                "stderr_tail": self._stderr_drainer.tail(5) if self._stderr_drainer else [],
            }

        async def setup(self, setup: FrameProcessorSetup) -> None:
            await super().setup(setup)
            self._loop = asyncio.get_running_loop()

        async def start(self, frame: StartFrame) -> None:
            await super().start(frame)
            self._loop = asyncio.get_running_loop()
            self._stop_event.clear()
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(
                    target=self._capture_loop, name="jarvis-pw-single-mic", daemon=True
                )
                self._thread.start()
            await self.set_transport_ready(frame)

        async def cleanup(self) -> None:
            self._stop_event.set()
            self._mic_enabled.clear()
            self._terminate_proc()
            if self._thread is not None:
                self._thread.join(timeout=2.0)
                self._thread = None
            await super().cleanup()

        def request_stop(self) -> None:
            """Signal-safe immediate stop request to prevent reconnect races on shutdown."""
            self._stop_event.set()
            self._mic_enabled.clear()

        def set_mic_enabled(self, enabled: bool) -> None:
            if enabled:
                if self._stop_event.is_set():
                    return
                if wake_engine is not None:
                    wake_engine.reset()
                self._mic_enabled.set()
            else:
                self._mic_enabled.clear()
                self._terminate_proc()
                gate.close_gate("mic_disabled")
                self.last_rms = 0.0
                self.last_peak = 0.0
                if on_amplitude is not None:
                    on_amplitude(0.0)

        def _terminate_proc(self) -> None:
            with self._proc_lock:
                proc = self._proc
                drainer = self._stderr_drainer
                self._proc = None
                self._stderr_drainer = None
            if proc is None:
                return
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=1.0)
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

        def _emit_amp(self, rms: float) -> None:
            if on_amplitude is None:
                return
            now = time.monotonic()
            if now - self._last_amp_ts < 0.06:
                return
            self._last_amp_ts = now
            on_amplitude(max(0.0, min(1.0, rms * 4.5)))

        def _open_pw_record(self) -> subprocess.Popen[bytes]:
            if shutil.which("pw-record") is None:
                raise AudioDeviceError("pw-record not found (PipeWire tools required).")
            target = resolve_pipewire_input_target(input_device)
            self.selected_device = target
            cmd = [
                "pw-record",
                "--raw",
                "--format", "s16",
                "--rate", str(input_sample_rate),
                "--channels", str(channels),
                "--latency", "40ms",
            ]
            if target:
                cmd.extend(["--target", target])
            cmd.append("-")
            t0 = time.monotonic()
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                start_new_session=True,
                preexec_fn=make_parent_death_preexec(),
            )
            self.startup_latency_ms = (time.monotonic() - t0) * 1000.0
            with self._proc_lock:
                self._proc = proc
                self._stderr_drainer = StderrDrainer(proc.stderr, name="jarvis-pw-record-stderr")
            self.last_error = ""
            logger.info("PipeWire capture started (pid=%d, target=%s)", proc.pid, target or "<default>")
            return proc

        def _score_wake(self, frame_bytes: bytes) -> bool:
            if wake_engine is None:
                return False
            if hasattr(wake_engine, "score_frame"):
                score = float(wake_engine.score_frame(frame_bytes))
                self.last_wake_score = score
                threshold = float(getattr(wake_engine, "threshold", 0.5))
                return score >= threshold
            triggered = bool(wake_engine.detect_frame(frame_bytes))
            self.last_wake_score = 1.0 if triggered else 0.0
            return triggered

        def _capture_loop(self) -> None:
            reconnect_delay = 1.0
            while not self._stop_event.is_set():
                if not self._mic_enabled.is_set():
                    self._stop_event.wait(0.08)
                    continue

                # Ensure strictly one capture subprocess exists at any time.
                self._terminate_proc()
                try:
                    proc = self._open_pw_record()
                    reconnect_delay = 1.0
                except (AudioDeviceError, OSError) as exc:
                    self.last_error = str(exc)
                    if on_mic_error is not None:
                        on_mic_error(self.last_error)
                    self._stop_event.wait(reconnect_delay)
                    reconnect_delay = min(8.0, reconnect_delay * 1.5)
                    continue

                try:
                    while not self._stop_event.is_set() and self._mic_enabled.is_set():
                        assert proc.stdout is not None
                        frame_bytes = read_exact_bytes(proc.stdout, PIPEWIRE_WAKE_BYTES)
                        if not frame_bytes:
                            rc = proc.poll()
                            err_tail = self._stderr_drainer.last_line() if self._stderr_drainer else ""
                            raise AudioDeviceError(
                                f"PipeWire capture stream ended (rc={rc}){f': {err_tail}' if err_tail else ''}."
                            )

                        self.frames_read += 1
                        rms = pcm_s16le_rms(frame_bytes)
                        self.last_rms = rms
                        self.last_peak = pcm_s16le_peak(frame_bytes)
                        self._emit_amp(rms)

                        if gate.is_open:
                            # Conversation active: forward directly into Pipecat pipeline.
                            if gate.check_idle():
                                if wake_engine is not None:
                                    wake_engine.reset()
                                continue
                            loop = self._loop
                            if loop is not None and loop.is_running():
                                raw_frame = InputAudioRawFrame(
                                    audio=frame_bytes,
                                    sample_rate=input_sample_rate,
                                    num_channels=channels,
                                )
                                asyncio.run_coroutine_threadsafe(
                                    self.push_audio_frame(raw_frame), loop
                                )
                        elif wake_engine is not None:
                            # Wake-wait mode: local-only detection; zero audio leaves device.
                            if self._score_wake(frame_bytes):
                                wake_engine.reset()
                                gate.open_gate(f"wake:{wake_engine.wake_phrase}")
                except (AudioDeviceError, OSError) as exc:
                    if self._stop_event.is_set() or not self._mic_enabled.is_set():
                        continue
                    self.last_error = str(exc)
                    logger.warning("PipeWire mic error (%s); reconnecting in %.1fs", exc, reconnect_delay)
                    if on_mic_error is not None:
                        on_mic_error(self.last_error)
                    self._terminate_proc()
                    self._stop_event.wait(reconnect_delay)
                    reconnect_delay = min(8.0, reconnect_delay * 1.5)
                finally:
                    self._terminate_proc()

    class PipeWireStreamingOutputTransport(BaseOutputTransport):
        def __init__(self, params: TransportParams) -> None:
            super().__init__(params)
            self._proc: subprocess.Popen[bytes] | None = None
            self._lock = threading.Lock()
            self.last_interrupt_ms: float | None = None

        def _ensure_player(self) -> subprocess.Popen[bytes]:
            with self._lock:
                if self._proc is not None and self._proc.poll() is None:
                    return self._proc
                if shutil.which("pw-play") is None:
                    raise AudioDeviceError("pw-play not found (PipeWire tools required).")
                cmd = [
                    "pw-play",
                    "--raw",
                    "--format", "s16",
                    "--rate", str(output_sample_rate),
                    "--channels", str(channels),
                    "--latency", "50ms",
                ]
                if output_device:
                    cmd.extend(["--target", output_device])
                cmd.append("-")
                self._proc = subprocess.Popen(
                    cmd,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                    preexec_fn=make_parent_death_preexec(),
                )
                return self._proc

        def stop_playback_now(self) -> float:
            """Kill active pw-play stream immediately for snappy barge-in interruption."""
            t0 = time.monotonic()
            with self._lock:
                proc = self._proc
                self._proc = None
            if proc is not None:
                if proc.stdin is not None:
                    try:
                        proc.stdin.close()
                    except OSError:
                        pass
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=0.3)
                    except subprocess.TimeoutExpired:
                        proc.kill()
            elapsed = (time.monotonic() - t0) * 1000.0
            self.last_interrupt_ms = elapsed
            return elapsed

        async def start(self, frame: StartFrame) -> None:
            await super().start(frame)
            await self.set_transport_ready(frame)

        async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
            if isinstance(frame, InterruptionFrame):
                self.stop_playback_now()
            await super().process_frame(frame, direction)

        async def write_audio_frame(self, frame: OutputAudioRawFrame) -> bool:
            if not frame.audio:
                return True
            try:
                proc = self._ensure_player()
                if proc.stdin is None:
                    return False

                def _write() -> bool:
                    try:
                        proc.stdin.write(frame.audio)
                        proc.stdin.flush()
                        return True
                    except (BrokenPipeError, OSError, ValueError):
                        # Sink disappeared or changed; drop dead pw-play so next frame re-opens on new default sink.
                        with self._lock:
                            if self._proc is proc:
                                self._proc = None
                        try:
                            if proc.poll() is None:
                                proc.terminate()
                        except OSError:
                            pass
                        return False

                return await asyncio.to_thread(_write)
            except (AudioDeviceError, OSError) as exc:
                logger.warning("PipeWire output error: %s", exc)
                return False

        async def cleanup(self) -> None:
            self.stop_playback_now()
            await super().cleanup()

    class PipeWireWakeTransport(BaseTransport):
        def __init__(self) -> None:
            super().__init__()
            self._in_params = TransportParams(
                audio_in_enabled=True,
                audio_in_sample_rate=input_sample_rate,
                audio_in_channels=channels,
            )
            self._out_params = TransportParams(
                audio_out_enabled=True,
                audio_out_sample_rate=output_sample_rate,
                audio_out_channels=channels,
                audio_out_10ms_chunks=4,
            )
            self._input = PipeWireWakeInputTransport(self._in_params)
            self._output = PipeWireStreamingOutputTransport(self._out_params)

        def input(self) -> PipeWireWakeInputTransport:
            return self._input

        def output(self) -> PipeWireStreamingOutputTransport:
            return self._output

    return PipeWireWakeTransport()
