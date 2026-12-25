"""Persistent async runtime host wrapping the upstream Pipecat voice pipeline.

Runs Pipecat's asyncio loop on a dedicated background thread so the existing
threaded `HudBridgeService` (and CLI) can:
  - Toggle microphone ON / OFF (single `pw-record` stream, OFF by default)
  - Trigger push-to-talk (opens wake gate for immediate conversation)
  - Interrupt / stop speaking immediately (`InterruptionFrame` + `pw-play` kill)
  - Keep models warm across turns (never reloads between turns)
  - Emit real partial/final transcripts, streamed replies, amplitude, latency,
    and errors to the Quickshell HUD without blocking the UI socket.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from typing import Any, Callable

from .pipecat_config import PipecatVoiceConfig
from .pipecat_pipeline import (
    build_event_observer,
    build_pipeline_bundle,
    resolve_service_modes,
)
from .pipewire_transport import WakeGateController, build_pipewire_transport
from .wake_word import OpenWakeWordAdapter, WakeWordEngine

logger = logging.getLogger(__name__)


def probe_nvidia_nvcf_tts(config: PipecatVoiceConfig, *, timeout_seconds: float = 8.0) -> bool:
    """Quick live reachability check against NVIDIA Cloud Magpie TTS gRPC."""
    if not config.nvidia_api_key:
        return False
    try:
        import riva.client

        auth = riva.client.Auth(
            uri=config.tts_server,
            use_ssl=config.tts_server.endswith(":443"),
            metadata_args=[
                ["function-id", config.tts_function_id],
                ["authorization", f"Bearer {config.nvidia_api_key}"],
            ],
        )
        svc = riva.client.SpeechSynthesisService(auth)
        it = svc.synthesize_online(
            "ok",
            voice_name=config.tts_voice,
            language_code=config.tts_language,
            sample_rate_hz=config.audio_out_sample_rate,
            encoding=riva.client.AudioEncoding.LINEAR_PCM,
            future=False,
        )
        for resp in it:
            if resp.audio:
                return True
        return False
    except Exception as exc:
        logger.warning("NVIDIA Cloud TTS probe unavailable (%s); falling back.", type(exc).__name__)
        return False


class PipecatVoiceRuntime:
    """Host managing the persistent Pipecat pipeline and single wake-gated mic."""

    def __init__(
        self,
        *,
        config: PipecatVoiceConfig,
        registry: Any,
        dispatcher: Any,
        memory_context: str = "",
        wake_engine: WakeWordEngine | None = None,
        on_state: Callable[[str, str], None] | None = None,
        on_amplitude: Callable[[float], None] | None = None,
        on_partial_transcript: Callable[[str], None] | None = None,
        on_final_transcript: Callable[[str], None] | None = None,
        on_assistant_text: Callable[[str], None] | None = None,
        on_tool_event: Callable[[str, dict[str, Any]], None] | None = None,
        on_latency: Callable[[dict[str, Any]], None] | None = None,
        on_error: Callable[[str], None] | None = None,
        nvidia_speech_ok: bool | None = None,
    ) -> None:
        self.config = config
        self.registry = registry
        self.dispatcher = dispatcher
        self.memory_context = memory_context
        self._on_state = on_state
        self._on_amplitude = on_amplitude
        self._on_partial = on_partial_transcript
        self._on_final = on_final_transcript
        self._on_assistant_text = on_assistant_text
        self._on_tool_event = on_tool_event
        self._on_latency = on_latency
        self._on_error = on_error
        self._nvidia_speech_ok = nvidia_speech_ok

        self._wake_engine: WakeWordEngine | None = wake_engine
        if self._wake_engine is None and config.wake_enabled:
            self._wake_engine = OpenWakeWordAdapter(
                wake_phrase=config.wake_phrase,
                model_path=config.wake_model_path,
                melspec_model_path=config.wake_melspec_path,
                embedding_model_path=config.wake_embedding_path,
                threshold=config.wake_threshold,
            )

        self.gate = WakeGateController(
            idle_timeout_seconds=config.conversation_idle_seconds,
            cooldown_seconds=config.wake_cooldown_seconds,
            on_gate_change=self._handle_gate_change,
        )

        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._ready = threading.Event()
        self._stopping = threading.Event()
        self._start_error: str | None = None
        self._transport: Any = None
        self._bundle: dict[str, Any] | None = None
        self._mic_enabled = False
        self._modes: dict[str, str] = {}
        self._last_latency_ms: float | None = None
        self._last_interrupt_ms: float | None = None
        self._last_wake_ts: float | None = None
        self._wake_to_listen_ms: float | None = None

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive() and self._ready.is_set()

    @property
    def mic_enabled(self) -> bool:
        return self._mic_enabled and self.is_running

    @property
    def wake_active(self) -> bool:
        return bool(self.mic_enabled and self._wake_engine is not None and not self.gate.is_open)

    @property
    def modes(self) -> dict[str, str]:
        return dict(self._modes)

    def _emit_state(self, state: str, detail: str = "") -> None:
        if self._on_state is not None:
            self._on_state(state, detail)

    def _handle_gate_change(self, is_open: bool, reason: str) -> None:
        if is_open:
            self._last_wake_ts = time.monotonic()
            self._emit_state("listening", f"Listening ({reason})")
        elif self._mic_enabled:
            self._emit_state("idle", f"Say '{self.config.wake_phrase}' or click PTT")
        else:
            self._emit_state("idle", "Microphone off")

    def start(self, *, enable_mic: bool = False, timeout: float = 30.0) -> bool:
        """Start the persistent Pipecat pipeline thread (mic stays OFF unless requested)."""
        if self.is_running:
            if enable_mic:
                self.set_mic_enabled(True)
            return True

        self._ready.clear()
        self._start_error = None
        self._thread = threading.Thread(
            target=self._run_loop, args=(enable_mic,), name="jarvis-pipecat-runtime", daemon=True
        )
        self._thread.start()
        if not self._ready.wait(timeout=timeout):
            self._start_error = "Pipecat pipeline startup timed out."
            if self._on_error:
                self._on_error(self._start_error)
            return False
        return self._start_error is None

    def request_stop(self) -> None:
        """Signal-safe immediate shutdown hint preventing capture reconnects."""
        self._stopping.set()
        self._mic_enabled = False
        transport = self._transport
        if transport is not None:
            inp = transport.input()
            if hasattr(inp, "request_stop"):
                inp.request_stop()

    def set_mic_enabled(self, enabled: bool) -> None:
        """Turn the single PipeWire mic stream ON or OFF."""
        if enabled and self._stopping.is_set():
            return
        self._mic_enabled = bool(enabled)
        if self._transport is not None:
            self._transport.input().set_mic_enabled(bool(enabled))
        if enabled:
            self._emit_state("idle", f"Say '{self.config.wake_phrase}' or click PTT")
        else:
            self._emit_state("idle", "Microphone off")

    def trigger_ptt(self) -> None:
        """Open conversation gate immediately (push-to-talk fallback)."""
        if not self.is_running:
            self.start(enable_mic=True)
        if not self._mic_enabled:
            self.set_mic_enabled(True)
        self.gate.open_gate("push_to_talk", bypass_cooldown=True)

    def interrupt(self) -> float:
        """Stop playback immediately and cancel in-flight Pipecat generation.

        Leaves unrelated background AsyncTaskRunner tasks untouched.
        """
        elapsed_ms = 0.0
        if self._transport is not None:
            elapsed_ms = self._transport.output().stop_playback_now()
        self._last_interrupt_ms = round(elapsed_ms, 2)
        loop = self._loop
        bundle = self._bundle
        if loop is not None and loop.is_running() and bundle is not None:
            from pipecat.frames.frames import InterruptionFrame

            asyncio.run_coroutine_threadsafe(
                bundle["worker"].queue_frame(InterruptionFrame()), loop
            )
        self._emit_state("interrupted", "Interrupted — ready for new request")
        return elapsed_ms

    def restart_pipeline(self, *, enable_mic: bool = True, timeout: float = 30.0) -> bool:
        """Gracefully shut down and restart the audio pipeline (e.g. after device change)."""
        self.shutdown()
        self._stopping.clear()
        return self.start(enable_mic=enable_mic, timeout=timeout)

    def close_conversation(self) -> None:
        """Return to local wake-word standby without stopping the pipeline."""
        self.interrupt()
        self.gate.close_gate("user_closed")

    def shutdown(self) -> None:
        """Cleanly cancel Pipecat worker, close mic/speaker, and join thread."""
        self.request_stop()
        if self._transport is not None:
            self._transport.input().set_mic_enabled(False)
            self._transport.output().stop_playback_now()
        loop = self._loop
        bundle = self._bundle
        if loop is not None and loop.is_running() and bundle is not None:
            try:
                fut = asyncio.run_coroutine_threadsafe(bundle["worker"].cancel(), loop)
                fut.result(timeout=3.0)
            except Exception:
                pass
        if self._thread is not None:
            self._thread.join(timeout=3.0)
            self._thread = None
        self._emit_state("idle", "Stopped")

    def diagnostics(self) -> dict[str, Any]:
        if self._transport is not None and hasattr(self._transport.input(), "diagnostics"):
            return dict(self._transport.input().diagnostics())
        return {
            "selected_device": self.config.input_device or "<unstarted>",
            "capture_active": False,
            "capture_pid": None,
            "conversation_open": self.gate.is_open,
            "last_rms": 0.0,
            "last_peak": 0.0,
            "last_wake_score": 0.0,
            "frames_read": 0,
            "startup_latency_ms": None,
            "last_error": self._start_error or "",
            "stderr_tail": [],
        }

    def status_dict(self) -> dict[str, Any]:
        return {
            "engine": "pipecat",
            "running": self.is_running,
            "mic_enabled": self.mic_enabled,
            "wake_active": self.wake_active,
            "conversation_open": self.gate.is_open,
            "modes": dict(self._modes),
            "last_latency_ms": self._last_latency_ms,
            "last_interrupt_ms": self._last_interrupt_ms,
            "wake_to_listen_ms": self._wake_to_listen_ms,
            "error": self._start_error,
            "diagnostics": self.diagnostics(),
        }

    def _run_loop(self, enable_mic: bool) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        try:
            loop.run_until_complete(self._async_main(enable_mic))
        except Exception as exc:
            self._start_error = f"{type(exc).__name__}: {exc}"
            logger.exception("Pipecat runtime failed: %s", self._start_error)
            if self._on_error:
                self._on_error(self._start_error)
            self._emit_state("error", self._start_error)
            self._ready.set()
        finally:
            loop.close()
            self._loop = None

    async def _async_main(self, enable_mic: bool) -> None:
        from pipecat.workers.runner import WorkerRunner

        stt_mode, llm_mode, tts_mode = resolve_service_modes(
            self.config, nvidia_speech_ok=self._nvidia_speech_ok
        )
        self._modes = {"stt": stt_mode, "llm": llm_mode, "tts": tts_mode}
        out_rate = self.config.audio_out_sample_rate if tts_mode == "nvidia" else 24000

        hud_observer = build_event_observer(
            on_partial_transcript=self._on_partial,
            on_final_transcript=self._on_final,
            on_assistant_text=self._on_assistant_text,
            on_state=self._emit_state,
            on_activity=self.gate.touch,
        )

        self._transport = build_pipewire_transport(
            wake_engine=self._wake_engine,
            gate=self.gate,
            input_device=self.config.input_device,
            output_device=self.config.output_device,
            input_sample_rate=self.config.audio_in_sample_rate,
            output_sample_rate=out_rate,
            channels=1,
            on_amplitude=self._on_amplitude,
            on_mic_error=lambda err: self._emit_state("error", f"Mic error: {err}"),
        )

        bundle = build_pipeline_bundle(
            config=self.config,
            transport=self._transport,
            registry=self.registry,
            dispatcher=self.dispatcher,
            stt_mode=stt_mode,
            llm_mode=llm_mode,
            tts_mode=tts_mode,
            memory_context=self.memory_context,
            observers=[hud_observer],
            on_tool_event=self._on_tool_event,
        )
        self._bundle = bundle

        # Attach latency metrics from Pipecat's upstream UserBotLatencyObserver.
        lat_obs = bundle["latency_observer"]

        @lat_obs.event_handler("on_latency_measured")
        async def _on_lat(_obs: Any, latency_secs: float) -> None:
            ms = round(latency_secs * 1000.0, 1)
            self._last_latency_ms = ms
            if self._on_latency:
                self._on_latency({"user_bot_latency_ms": ms})

        worker = bundle["worker"]

        @worker.event_handler("on_pipeline_started")
        async def _on_started(_worker: Any, _frame: Any) -> None:
            self._ready.set()
            if enable_mic:
                self.set_mic_enabled(True)
            else:
                self._emit_state("idle", f"Ready ({stt_mode}/{llm_mode}/{tts_mode})")

        runner = WorkerRunner(handle_sigint=False)
        await runner.add_workers(worker)
        await runner.run()
