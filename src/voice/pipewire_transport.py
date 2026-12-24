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
            self._thread: threading.Thread | None = None
            self._proc: subprocess.Popen[bytes] | None = None
            self._loop: asyncio.AbstractEventLoop | None = None
            self._last_amp_ts = 0.0
            self.startup_latency_ms: float | None = None

        @property
        def mic_enabled(self) -> bool:
            return self._mic_enabled.is_set() and not self._stop_event.is_set()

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

        def set_mic_enabled(self, enabled: bool) -> None:
            if enabled:
                if wake_engine is not None:
                    wake_engine.reset()
                self._mic_enabled.set()
            else:
                self._mic_enabled.clear()
                self._terminate_proc()
                gate.close_gate("mic_disabled")
                if on_amplitude is not None:
                    on_amplitude(0.0)

        def _terminate_proc(self) -> None:
            proc = self._proc
            self._proc = None
            if proc is None:
                return
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=1.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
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
            cmd = [
                "pw-record",
                "--format", "s16",
                "--rate", str(input_sample_rate),
                "--channels", str(channels),
                "--latency", "40ms",
            ]
            if input_device:
                cmd.extend(["--target", input_device])
            cmd.append("-")
            t0 = time.monotonic()
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            self.startup_latency_ms = (time.monotonic() - t0) * 1000.0
            return proc

        def _capture_loop(self) -> None:
            reconnect_delay = 1.0
            while not self._stop_event.is_set():
                if not self._mic_enabled.is_set():
                    self._stop_event.wait(0.08)
                    continue

                try:
                    proc = self._open_pw_record()
                    self._proc = proc
                    reconnect_delay = 1.0
                except (AudioDeviceError, OSError) as exc:
                    if on_mic_error is not None:
                        on_mic_error(str(exc))
                    self._stop_event.wait(reconnect_delay)
                    reconnect_delay = min(8.0, reconnect_delay * 1.5)
                    continue

                try:
                    while not self._stop_event.is_set() and self._mic_enabled.is_set():
                        assert proc.stdout is not None
                        frame_bytes = proc.stdout.read(PIPEWIRE_WAKE_BYTES)
                        if not frame_bytes:
                            raise AudioDeviceError("PipeWire capture stream ended.")

                        self._emit_amp(pcm_s16le_rms(frame_bytes))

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
                            if wake_engine.detect_frame(frame_bytes):
                                wake_engine.reset()
                                gate.open_gate(f"wake:{wake_engine.wake_phrase}")
                except (AudioDeviceError, OSError) as exc:
                    if self._stop_event.is_set() or not self._mic_enabled.is_set():
                        continue
                    logger.warning("PipeWire mic error (%s); reconnecting in %.1fs", exc, reconnect_delay)
                    if on_mic_error is not None:
                        on_mic_error(str(exc))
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
                vad_analyzer=vad_analyzer,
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
