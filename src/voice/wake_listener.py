"""Continuous in-memory wake-word listener with reconnect, cooldown, and amplitude callback.

Never writes ambient audio to disk and never sends ambient audio to any cloud API.
Stops the wake microphone stream before handing control to VoiceSession to avoid
duplicate microphone loops.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Callable

from .audio_io import AudioInputStream
from .models import AudioDeviceError, VoiceError, VoiceState
from .session import VoiceSession
from .vad import pcm_s16le_rms
from .wake_word import WakeWordEngine

logger = logging.getLogger(__name__)

# openWakeWord expects 80 ms frames at 16 kHz mono s16le (1280 samples = 2560 bytes).
WAKE_FRAME_SAMPLES = 1280
WAKE_FRAME_BYTES = WAKE_FRAME_SAMPLES * 2

AmplitudeCallback = Callable[[float], None]
TurnCallback = Callable[[str, str], None]
StateCallback = Callable[[VoiceState, str], None]


class WakeWordListener:
    """Runs local wake-word detection on a background thread and triggers VoiceSession."""

    def __init__(
        self,
        *,
        session: VoiceSession,
        audio_input_factory: Callable[[], AudioInputStream],
        wake_engine: WakeWordEngine,
        cooldown_seconds: float = 2.5,
        reconnect_delay_seconds: float = 1.5,
        max_reconnect_delay_seconds: float = 10.0,
        on_amplitude: AmplitudeCallback | None = None,
        on_state: StateCallback | None = None,
        on_turn: TurnCallback | None = None,
    ) -> None:
        self.session = session
        self._audio_input_factory = audio_input_factory
        self.wake_engine = wake_engine
        self.cooldown_seconds = max(0.0, float(cooldown_seconds))
        self.reconnect_delay_seconds = max(0.1, float(reconnect_delay_seconds))
        self.max_reconnect_delay_seconds = max(self.reconnect_delay_seconds, float(max_reconnect_delay_seconds))
        self._on_amplitude = on_amplitude
        self._on_state = on_state
        self._on_turn = on_turn

        self._stop_event = threading.Event()
        self._enabled_event = threading.Event()
        self._ptt_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._active_input: AudioInputStream | None = None
        self._last_trigger_ts = 0.0
        self._last_amp_ts = 0.0
        self._last_rms = 0.0
        self._last_wake_score = 0.0
        self._last_error = ""

    def diagnostics(self) -> dict[str, object]:
        inp_diag = (
            self._active_input.diagnostics()
            if self._active_input is not None and hasattr(self._active_input, "diagnostics")
            else {}
        )
        return {
            "selected_device": inp_diag.get("selected_device", "<inactive>"),
            "capture_active": bool(inp_diag.get("capture_active", False)),
            "capture_pid": inp_diag.get("capture_pid"),
            "last_rms": round(self._last_rms, 5),
            "last_wake_score": round(self._last_wake_score, 4),
            "last_error": self._last_error or str(inp_diag.get("last_error", "")),
            "stderr_tail": inp_diag.get("stderr_tail", []),
        }

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    @property
    def mic_enabled(self) -> bool:
        return self._enabled_event.is_set() and not self._stop_event.is_set()

    def _emit_state(self, state: VoiceState, detail: str) -> None:
        if self._on_state is not None:
            self._on_state(state, detail)

    def _emit_amplitude(self, level: float) -> None:
        if self._on_amplitude is None:
            return
        now = time.monotonic()
        if now - self._last_amp_ts < 0.06:  # ~16 Hz throttle for low CPU/IPC load
            return
        self._last_amp_ts = now
        self._on_amplitude(max(0.0, min(1.0, level * 4.5)))

    def start(self, *, enabled: bool = True) -> None:
        if self.is_running:
            if enabled:
                self.resume()
            return
        self._stop_event.clear()
        if enabled:
            self._enabled_event.set()
        else:
            self._enabled_event.clear()
        self._thread = threading.Thread(target=self._loop, name="jarvis-wake-listener", daemon=True)
        self._thread.start()

    def pause(self) -> None:
        self._enabled_event.clear()
        self._close_active_input()
        self._emit_amplitude_force(0.0)
        self._emit_state(VoiceState.IDLE, "Microphone paused")

    def resume(self) -> None:
        if not self.is_running:
            self.start(enabled=True)
            return
        self.wake_engine.reset()
        self._enabled_event.set()
        self._emit_state(VoiceState.IDLE, f"Listening for '{self.wake_engine.wake_phrase}'")

    def trigger_ptt(self) -> None:
        """Manually trigger one command capture even when wake word is paused."""
        if not self.is_running:
            self.start(enabled=False)
        self._ptt_event.set()

    def shutdown(self) -> None:
        self._stop_event.set()
        self._enabled_event.clear()
        self._ptt_event.set()
        self._close_active_input()
        self.session.shutdown()
        if self._thread is not None:
            self._thread.join(timeout=2.5)
            self._thread = None
        self._emit_amplitude_force(0.0)

    def _emit_amplitude_force(self, level: float) -> None:
        if self._on_amplitude is not None:
            self._on_amplitude(max(0.0, min(1.0, level)))

    def _close_active_input(self) -> None:
        stream = self._active_input
        self._active_input = None
        if stream is not None:
            try:
                stream.stop()
            except Exception:
                pass

    def _run_session_turn(self, reason: str) -> None:
        self._close_active_input()
        self._emit_amplitude_force(0.0)
        self._emit_state(VoiceState.LISTENING, reason)
        outcome = self.session.run_turn()
        if self._on_turn is not None and (outcome.transcript or outcome.reply):
            self._on_turn(outcome.transcript, outcome.reply)
        self.wake_engine.reset()
        self._last_trigger_ts = time.monotonic()

    def _loop(self) -> None:
        reconnect_delay = self.reconnect_delay_seconds

        while not self._stop_event.is_set():
            if self._ptt_event.is_set():
                self._ptt_event.clear()
                self._run_session_turn("Push-to-talk activated")
                continue

            if not self._enabled_event.is_set():
                self._stop_event.wait(0.1)
                continue

            stream = self._audio_input_factory()
            try:
                stream.start()
                self._active_input = stream
                reconnect_delay = self.reconnect_delay_seconds
                self._emit_state(VoiceState.IDLE, f"Wake active ('{self.wake_engine.wake_phrase}')")
            except (AudioDeviceError, OSError) as exc:
                logger.warning("Mic open failed (%s); retrying in %.1fs", exc, reconnect_delay)
                self._emit_state(VoiceState.ERROR, f"Mic unavailable: {exc}")
                self._stop_event.wait(reconnect_delay)
                reconnect_delay = min(self.max_reconnect_delay_seconds, reconnect_delay * 1.5)
                continue

            try:
                while not self._stop_event.is_set() and self._enabled_event.is_set():
                    if self._ptt_event.is_set():
                        self._ptt_event.clear()
                        self._run_session_turn("Push-to-talk activated")
                        break

                    frame = stream.read_frame(WAKE_FRAME_BYTES)
                    if not frame:
                        raise AudioDeviceError("Audio stream ended (device disconnected?).")

                    rms = pcm_s16le_rms(frame)
                    self._last_rms = rms
                    self._emit_amplitude(rms)

                    now = time.monotonic()
                    if now - self._last_trigger_ts < self.cooldown_seconds:
                        continue

                    if hasattr(self.wake_engine, "score_frame"):
                        score = float(self.wake_engine.score_frame(frame))
                        self._last_wake_score = score
                        triggered = score >= float(getattr(self.wake_engine, "threshold", 0.5))
                    else:
                        triggered = bool(self.wake_engine.detect_frame(frame))
                        self._last_wake_score = 1.0 if triggered else 0.0
                    if triggered:
                        self._run_session_turn(f"Wake word '{self.wake_engine.wake_phrase}' detected")
                        break
            except (AudioDeviceError, VoiceError, OSError) as exc:
                if self._stop_event.is_set() or not self._enabled_event.is_set():
                    continue
                logger.warning("Wake listener stream error (%s); reconnecting in %.1fs", exc, reconnect_delay)
                self._emit_state(VoiceState.ERROR, f"Audio stream interrupted: {exc}")
                self._close_active_input()
                self._stop_event.wait(reconnect_delay)
                reconnect_delay = min(self.max_reconnect_delay_seconds, reconnect_delay * 1.5)
            finally:
                self._close_active_input()
