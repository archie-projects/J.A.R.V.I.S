"""Standalone Unix-domain socket server hosting the J.A.R.V.I.S. HUD bridge."""

from __future__ import annotations

import argparse
import atexit
import logging
import os
import signal
import sys
import threading
from pathlib import Path
from typing import Sequence

from src.agent import AgentLoop, AsyncTaskRunner, TaskStore, ToolSelector, register_task_tools
from src.audit import AuditStore
from src.brain import ConversationContext, ConversationTracker
from src.desktop import HypruseClient, PermissionPolicy
from src.mcp import McpClientHub, McpConfigError
from src.memory import MemoryStore
from src.vision import (
    MultimodalPerceiver,
    OpenAICompatVisionAdapter,
    VisionConsentPolicy,
    register_vision_tools,
)
from src.monitors import (
    CliNotificationChannel,
    HudNotificationChannel,
    MonitorEngine,
    MonitorStore,
    NotificationRouter,
    VoiceNotificationChannel,
    default_adapters,
    register_monitor_tools,
)
from src.scheduler import TaskScheduler, register_scheduler_tools
from src.skills import DEFAULT_SKILL_DIRS, SkillRegistry, register_skill_tools
from src.specialists import SpecialistDelegator, register_specialist_tools
from src.runtime import (
    JarvisOrchestrator,
    RuntimeConfig,
    ToolDispatcher,
    ToolRegistry,
    assemble_jarvis_system,
    load_dotenv,
)
from src.ui import (
    AlreadyRunningError,
    HudBridgeService,
    HudInstanceLock,
    HudSocketServer,
    default_socket_path,
    probe_existing_server,
)
from src.voice import (
    ElevenLabsTtsAdapter,
    EnergyVad,
    FasterWhisperAdapter,
    OpenWakeWordAdapter,
    PipeWireAudioInput,
    PipeWireAudioPlayer,
    PipecatVoiceConfig,
    PiperTtsAdapter,
    PushToTalkTrigger,
    VoiceConfig,
    VoiceCuePlayer,
    VoiceSession,
    WakeWordListener,
)


def _build_pipecat_runtime(
    merged_env: dict[str, str],
    registry: ToolRegistry,
    dispatcher: ToolDispatcher,
    memory_store: MemoryStore | None,
    runtime_cfg: RuntimeConfig,
    bridge: HudBridgeService,
):
    """Build PipecatVoiceRuntime when pipecat is installed and not disabled."""
    mode = (merged_env.get("JARVIS_VOICE_RUNTIME") or "pipecat").strip().lower()
    if mode in ("legacy", "off", "none"):
        return None
    try:
        import pipecat  # noqa: F401
    except ImportError:
        return None

    from src.voice.pipecat_runtime import PipecatVoiceRuntime

    pc_cfg = PipecatVoiceConfig.from_env(merged_env)
    mem_ctx = ""
    if memory_store is not None:
        try:
            records = memory_store.list_memories(limit=runtime_cfg.memory_max_context_items)
            mem_ctx = "\n".join(f"- {r.content}" for r in records)[: runtime_cfg.memory_max_context_chars]
        except Exception:
            mem_ctx = ""

    def _on_tool_event(ev: str, payload: dict[str, object]) -> None:
        tool_name = str(payload.get("tool") or "")
        if ev == "tool_start":
            bridge._add_activity(f"Tool: {tool_name}", "info")
        elif ev == "tool_result":
            ok = bool(payload.get("ok"))
            bridge._add_activity(
                f"Tool {tool_name}: {'ok' if ok else 'refused/failed'}",
                "ok" if ok else "warn",
            )
            bridge._emit("audit_updated", {"audit": bridge._safe_list_audit(limit=25)})

    def _on_error(err: str) -> None:
        bridge._emit("error", {"error": err})
        bridge._add_activity("Voice pipeline error", "error")

    return PipecatVoiceRuntime(
        config=pc_cfg,
        registry=registry,
        dispatcher=dispatcher,
        memory_context=mem_ctx,
        on_state=bridge.on_pipecat_state,
        on_amplitude=bridge.on_amplitude,
        on_partial_transcript=bridge.on_partial_transcript,
        on_final_transcript=bridge.on_final_transcript,
        on_assistant_text=bridge.on_assistant_voice_text,
        on_tool_event=_on_tool_event,
        on_error=_on_error,
    )

logger = logging.getLogger(__name__)


def _build_live_voice(
    voice_cfg: VoiceConfig,
    orchestrator: JarvisOrchestrator,
    bridge: HudBridgeService,
) -> tuple[VoiceSession | None, WakeWordListener | None]:
    """Attach a real local/hybrid VoiceSession + WakeWordListener when configured."""
    if voice_cfg.stt_engine == "mock" and voice_cfg.tts_engine == "mock":
        return None, None

    if voice_cfg.stt_engine == "faster_whisper":
        stt = FasterWhisperAdapter(
            model_size=voice_cfg.stt_model_size,
            model_path=voice_cfg.stt_model_path,
            device=voice_cfg.stt_device,
            compute_type=voice_cfg.stt_compute_type,
        )
    else:
        return None, None

    if voice_cfg.tts_engine == "piper":
        tts = PiperTtsAdapter(binary=voice_cfg.piper_bin, model_path=voice_cfg.piper_model_path)
    elif voice_cfg.tts_engine == "elevenlabs":
        tts = ElevenLabsTtsAdapter(
            api_key=voice_cfg.elevenlabs_api_key,
            voice_id=voice_cfg.elevenlabs_voice_id,
            model_id=voice_cfg.elevenlabs_model_id,
        )
    else:
        return None, None

    if voice_cfg.wake_word_engine == "openwakeword":
        wake = OpenWakeWordAdapter(
            wake_phrase=voice_cfg.wake_phrase,
            model_path=voice_cfg.wake_model_path,
            melspec_model_path=voice_cfg.wake_melspec_path,
            embedding_model_path=voice_cfg.wake_embedding_path,
            threshold=voice_cfg.wake_threshold,
        )
    else:
        wake = PushToTalkTrigger(wake_phrase=voice_cfg.wake_phrase)

    def _make_input() -> PipeWireAudioInput:
        return PipeWireAudioInput(
            device=voice_cfg.input_device,
            sample_rate=voice_cfg.sample_rate,
            channels=voice_cfg.channels,
        )

    session = VoiceSession(
        orchestrator,
        audio_input=_make_input(),
        audio_player=PipeWireAudioPlayer(device=voice_cfg.output_device),
        vad=EnergyVad(threshold=voice_cfg.vad_threshold),
        stt=stt,
        tts=tts,
        wake_word=wake,
        config=voice_cfg,
        on_state=bridge.on_voice_state,
    )
    listener = WakeWordListener(
        session=session,
        audio_input_factory=_make_input,
        wake_engine=wake,
        cooldown_seconds=voice_cfg.wake_cooldown_seconds,
        on_amplitude=bridge.on_amplitude,
        on_state=bridge.on_voice_state,
        on_turn=bridge.on_voice_turn,
    )
    return session, listener


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="jarvis-hud-server",
        description="Owner-only Unix socket IPC server connecting Quickshell HUD to J.A.R.V.I.S.",
    )
    parser.add_argument("--socket", default=None, help="Unix socket path (default: $XDG_RUNTIME_DIR/jarvis-hud.sock).")
    parser.add_argument("--provider", default=None, help="Override JARVIS_PROVIDER.")
    parser.add_argument("--model", default=None, help="Override JARVIS_CLOUD_MODEL.")
    parser.add_argument("--env-file", default=None, help="Optional .env path.")
    parser.add_argument("--no-desktop-tools", action="store_true", help="Disable Hypruse desktop tools.")
    parser.add_argument("--no-mcp", action="store_true", help="Disable external MCP servers from config/mcp.json.")
    parser.add_argument("--enable-mic", action="store_true", help="Explicitly enable microphone/wake-word on launch.")
    parser.add_argument("--no-mic", action="store_true", help="Keep microphone disabled on launch (overrides --enable-mic).")
    parser.add_argument("--debug", action="store_true", help="Enable debug logging.")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.debug else logging.INFO,
        format="[%(levelname)s] %(name)s: %(message)s",
    )

    env_path = Path(args.env_file) if args.env_file else Path(__file__).resolve().parents[2] / ".env"
    merged_env = dict(load_dotenv(env_path))
    merged_env.update(os.environ)

    # Enforce single-instance ownership BEFORE loading models, opening DBs, or touching audio.
    sock_path = Path(args.socket) if args.socket else default_socket_path()
    instance_lock = HudInstanceLock(sock_path)
    try:
        instance_lock.acquire()
    except AlreadyRunningError as exc:
        print(f"Error: {exc}", file=sys.stderr, flush=True)
        return 1

    alive = probe_existing_server(sock_path, timeout=0.35)
    if alive is not None:
        instance_lock.release()
        pid = alive.get("server_pid", "unknown")
        print(
            f"Error: Another live J.A.R.V.I.S. HUD server (pid={pid}) already listens on {sock_path}.",
            file=sys.stderr,
            flush=True,
        )
        return 1

    runtime_cfg = RuntimeConfig.from_env(
        env=merged_env,
        env_file=None,
        provider_override=args.provider,
        model_override=args.model,
        debug_override=args.debug or None,
    )
    voice_cfg = VoiceConfig.from_env(merged_env)
    extra_secrets = (voice_cfg.elevenlabs_api_key,) if voice_cfg.elevenlabs_api_key else ()

    bridge_ref: dict[str, HudBridgeService] = {}

    def _is_busy() -> bool:
        b = bridge_ref.get("bridge")
        return bool(b is not None and b._assistant_state in ("listening", "transcribing", "thinking", "speaking"))

    cue_player = (
        VoiceCuePlayer(
            output_device=voice_cfg.output_device,
            enabled=runtime_cfg.voice_notifications_enabled,
            is_conversation_active_fn=_is_busy,
        )
        if runtime_cfg.monitors_enabled
        else None
    )
    hud_ch = HudNotificationChannel(
        emit_fn=lambda n: bridge_ref["bridge"].on_notification(n) if "bridge" in bridge_ref else None
    )
    voice_ch = VoiceNotificationChannel(
        speak_fn=(
            lambda txt: cue_player.play_alert(txt, critical=txt.lower().startswith("critical"))
            if cue_player is not None
            else False
        ),
        is_busy_fn=_is_busy,
    )

    system = assemble_jarvis_system(
        runtime_cfg,
        approval_handler=lambda req, out: (
            bridge_ref["bridge"].make_approval_handler()(req, out)
            if "bridge" in bridge_ref
            else False
        ),
        register_desktop=not args.no_desktop_tools,
        register_mcp=False if args.no_mcp else None,
        extra_secrets=extra_secrets,
        notification_channels=[hud_ch, CliNotificationChannel(), voice_ch],
        is_conversation_active_fn=_is_busy,
        on_monitor_update=lambda p: bridge_ref["bridge"].on_monitor_update(p) if "bridge" in bridge_ref else None,
        on_schedules_update=lambda s: bridge_ref["bridge"].on_schedules_update(s) if "bridge" in bridge_ref else None,
        on_specialist_event=lambda e: bridge_ref["bridge"].on_specialist_event(e) if "bridge" in bridge_ref else None,
    )
    registry = system.registry
    dispatcher = system.dispatcher
    orchestrator = system.orchestrator
    orchestrator.system = system  # type: ignore[attr-defined]
    memory_store = system.memory_store
    audit_store = system.audit_store
    task_runner = system.task_runner
    task_store = system.task_store
    skill_registry = system.skill_registry
    delegator = system.delegator
    scheduler = system.scheduler
    monitor_engine = system.monitor_engine
    mcp_hub = system.mcp_hub

    bridge = HudBridgeService(
        orchestrator,
        runtime_config=runtime_cfg,
        voice_config=voice_cfg,
        task_runner=task_runner,
        skill_registry=skill_registry,
        delegator=delegator,
        scheduler=scheduler,
        monitor_engine=monitor_engine,
        conversation_tracker=system.conversation_tracker,
        memory_store=memory_store,
        audit_store=audit_store,
    )
    bridge_ref["bridge"] = bridge
    bridge.set_task_runner(task_runner)
    bridge.set_skill_registry(skill_registry)
    bridge.set_delegator(delegator)
    if scheduler is not None:
        bridge.set_scheduler(scheduler)
    if monitor_engine is not None:
        bridge.set_monitor_engine(monitor_engine)

    server = HudSocketServer(bridge, socket_path=sock_path, instance_lock=instance_lock)
    cleaned_up = False

    def _cleanup() -> None:
        nonlocal cleaned_up
        if cleaned_up:
            return
        cleaned_up = True
        if cue_player is not None:
            try:
                cue_player.stop_now()
            except Exception:
                pass
        system.shutdown(wait_tasks=False)
        if bridge.pipecat_runtime is not None:
            try:
                bridge.pipecat_runtime.shutdown()
            except Exception as exc:
                logger.warning("Pipecat shutdown warning: %s", exc)
        if bridge.wake_listener is not None:
            try:
                bridge.wake_listener.shutdown()
            except Exception as exc:
                logger.warning("Wake listener shutdown warning: %s", exc)
        try:
            server.stop()
        finally:
            instance_lock.release()

    atexit.register(_cleanup)

    stop_event = threading.Event()

    def _on_signal(_signum: int, _frame: object) -> None:
        if bridge.pipecat_runtime is not None and hasattr(bridge.pipecat_runtime, "request_stop"):
            bridge.pipecat_runtime.request_stop()
        if bridge.wake_listener is not None:
            bridge.wake_listener._stop_event.set()
            bridge.wake_listener._enabled_event.clear()
        stop_event.set()

    signal.signal(signal.SIGINT, _on_signal)
    signal.signal(signal.SIGTERM, _on_signal)

    try:
        try:
            pc_runtime = _build_pipecat_runtime(
                merged_env, registry, dispatcher, memory_store, runtime_cfg, bridge
            )
            if pc_runtime is not None:
                bridge.pipecat_runtime = pc_runtime
                if args.enable_mic and not args.no_mic:
                    pc_runtime.start(enable_mic=True)
            else:
                v_session, v_listener = _build_live_voice(voice_cfg, orchestrator, bridge)
                if v_session is not None and v_listener is not None:
                    bridge.voice_session = v_session
                    bridge.wake_listener = v_listener
                    if args.enable_mic and not args.no_mic:
                        v_listener.start(enabled=True)
        except Exception as exc:
            logger.warning("Voice initialization deferred: %s", exc)

        if scheduler is not None:
            scheduler.start()
        if cue_player is not None:
            try:
                cue_player.stop_now()
            except Exception:
                pass
        if monitor_engine is not None:
            monitor_engine.start()

        bound_path = server.start()
        print(
            f"J.A.R.V.I.S. HUD IPC server (pid={os.getpid()}) listening on {bound_path} (mode 0600)",
            flush=True,
        )

        while not stop_event.is_set():
            stop_event.wait(0.25)
    except AlreadyRunningError as exc:
        print(f"Error: {exc}", file=sys.stderr, flush=True)
        return 1
    finally:
        _cleanup()
        print("J.A.R.V.I.S. HUD IPC server stopped.", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
