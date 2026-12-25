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
    build_provider,
    load_dotenv,
    register_app_tools,
    register_desktop_tools,
    register_environment_tools,
    register_memory_tools,
    register_web_tools,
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
    secrets = tuple(
        s for s in (runtime_cfg.cloud_api_key, voice_cfg.elevenlabs_api_key) if s
    )

    memory_store = MemoryStore(runtime_cfg.memory_db_path, secrets=secrets) if runtime_cfg.memory_enabled else None
    audit_store = AuditStore(runtime_cfg.audit_db_path, secrets=secrets) if runtime_cfg.audit_enabled else None

    provider = build_provider(runtime_cfg)
    registry = ToolRegistry()
    if memory_store is not None:
        register_memory_tools(registry, memory_store, default_project=runtime_cfg.memory_project)
    register_web_tools(registry, secrets=secrets)

    context = ConversationContext(max_messages=runtime_cfg.max_history_messages)
    dispatcher = ToolDispatcher(
        registry,
        timeout_seconds=runtime_cfg.tool_timeout_seconds,
        secrets=secrets,
        audit_store=audit_store,
    )
    orchestrator = JarvisOrchestrator(
        provider,
        registry,
        context=context,
        dispatcher=dispatcher,
        memory_store=memory_store,
        memory_project=runtime_cfg.memory_project,
        memory_max_items=runtime_cfg.memory_max_context_items,
        memory_max_chars=runtime_cfg.memory_max_context_chars,
        max_tool_steps=runtime_cfg.max_tool_steps,
        tool_timeout_seconds=runtime_cfg.tool_timeout_seconds,
    )

    bridge = HudBridgeService(
        orchestrator,
        runtime_config=runtime_cfg,
        voice_config=voice_cfg,
        memory_store=memory_store,
        audit_store=audit_store,
    )

    policy = PermissionPolicy(approval_handler=bridge.make_approval_handler())
    desktop_obs = None
    if not args.no_desktop_tools:
        client = HypruseClient(binary=runtime_cfg.hypruse_bin)
        desktop_obs, act = register_desktop_tools(registry, client=client, policy=policy)
        register_app_tools(registry, observer=desktop_obs, actions=act)
    register_environment_tools(registry, permission_policy=policy, secrets=secrets)

    conversation_tracker = ConversationTracker()
    cloud_vision = (
        OpenAICompatVisionAdapter(
            base_url=runtime_cfg.cloud_base_url,
            model=runtime_cfg.cloud_model,
            api_key=runtime_cfg.cloud_api_key,
        )
        if runtime_cfg.cloud_api_key and runtime_cfg.cloud_base_url
        else None
    )
    perceiver = MultimodalPerceiver(
        observer=desktop_obs,
        consent=VisionConsentPolicy(cloud_vision_allowed=runtime_cfg.cloud_vision_consent),
        cloud_adapter=cloud_vision,
        conversation_tracker=conversation_tracker,
    )
    register_vision_tools(registry, perceiver)
    bridge.conversation_tracker = conversation_tracker

    skill_dirs = list(DEFAULT_SKILL_DIRS)
    if runtime_cfg.skills_dir:
        skill_dirs.insert(0, (Path(runtime_cfg.skills_dir).expanduser(), "configured"))
    skill_registry = SkillRegistry(search_dirs=skill_dirs)
    register_skill_tools(registry, skill_registry)

    task_store: TaskStore | None = None
    try:
        task_store = TaskStore(runtime_cfg.tasks_db_path, secrets=secrets)
    except Exception as exc:
        logger.warning("TaskStore unavailable (running tasks in memory only): %s", exc)

    agent_loop = AgentLoop(
        provider,
        registry,
        dispatcher,
        memory_store=memory_store,
        memory_project=runtime_cfg.memory_project,
        memory_max_items=runtime_cfg.memory_max_context_items,
        memory_max_chars=runtime_cfg.memory_max_context_chars,
        skill_registry=skill_registry,
        conversation_tracker=conversation_tracker,
        tool_selector=ToolSelector(registry, max_tools=runtime_cfg.max_tools_per_turn),
        max_steps=max(runtime_cfg.max_tool_steps, 12),
        secrets=secrets,
    )
    task_runner = AsyncTaskRunner(
        agent_loop,
        task_store=task_store,
        audit_store=audit_store,
        memory_store=memory_store,
        memory_project=runtime_cfg.memory_project,
        max_concurrent=runtime_cfg.max_concurrent_tasks,
        default_timeout_seconds=runtime_cfg.task_timeout_seconds,
    )
    register_task_tools(registry, task_runner)
    bridge.set_task_runner(task_runner)

    delegator = SpecialistDelegator(
        provider,
        registry,
        audit_store=audit_store,
        secrets=secrets,
        on_event=bridge.on_specialist_event,
    )
    register_specialist_tools(registry, delegator)
    bridge.set_skill_registry(skill_registry)
    bridge.set_delegator(delegator)

    scheduler: TaskScheduler | None = None
    if runtime_cfg.scheduler_enabled:
        def _dispatch_scheduled(rec) -> tuple[bool, str, str | None]:
            t = task_runner.submit(
                rec.goal,
                metadata={
                    "schedule_id": rec.schedule_id,
                    "schedule_name": rec.name,
                    "permission_scope": rec.permission_scope,
                },
            )
            return True, f"Submitted task {t.task_id}", t.task_id

        try:
            scheduler = TaskScheduler(
                runtime_cfg.schedules_db_path,
                dispatch_fn=_dispatch_scheduled,
                audit_store=audit_store,
                on_update=bridge.on_schedules_update,
            )
            register_scheduler_tools(registry, scheduler, default_timezone=runtime_cfg.timezone)
            bridge.set_scheduler(scheduler)
        except Exception as exc:
            logger.warning("Scheduler unavailable (continuing without scheduled jobs): %s", exc)
            scheduler = None

    monitor_engine: MonitorEngine | None = None
    cue_player: VoiceCuePlayer | None = None
    if runtime_cfg.monitors_enabled:
        try:
            mon_store = MonitorStore(runtime_cfg.monitors_db_path, secrets=secrets)
            cue_player = VoiceCuePlayer(
                output_device=voice_cfg.output_device,
                enabled=runtime_cfg.voice_notifications_enabled,
                is_conversation_active_fn=lambda: bridge._assistant_state in ("listening", "transcribing", "thinking", "speaking"),
            )
            hud_ch = HudNotificationChannel(emit_fn=bridge.on_notification)
            voice_ch = VoiceNotificationChannel(
                speak_fn=lambda txt: cue_player.play_alert(txt, critical=txt.lower().startswith("critical")),
                is_busy_fn=lambda: bridge._assistant_state in ("listening", "transcribing", "thinking", "speaking"),
            )
            notifier = NotificationRouter(
                mon_store,
                [hud_ch, CliNotificationChannel(), voice_ch],
                is_conversation_active_fn=lambda: bridge._assistant_state in ("listening", "transcribing", "thinking", "speaking"),
            )
            monitor_engine = MonitorEngine(
                mon_store,
                adapters=default_adapters(task_store=task_store, scheduler=scheduler, delegator=delegator),
                notifier=notifier,
                audit_store=audit_store,
                dispatcher=dispatcher,
                poll_interval_seconds=runtime_cfg.monitor_poll_seconds,
                on_update=bridge.on_monitor_update,
            )
            register_monitor_tools(registry, monitor_engine)
            bridge.set_monitor_engine(monitor_engine)
        except Exception as exc:
            logger.warning("Monitor engine unavailable (continuing without monitors): %s", exc)
            monitor_engine = None

    mcp_hub: McpClientHub | None = None
    if not args.no_mcp and runtime_cfg.mcp_enabled and runtime_cfg.mcp_config_path.is_file():
        try:
            mcp_hub = McpClientHub.from_config_file(
                runtime_cfg.mcp_config_path,
                policy=policy,
                secrets=secrets,
            )
            mcp_hub.start_enabled()
            registered_mcp = mcp_hub.register_into(registry)
            if registered_mcp:
                logger.info("Registered %d external MCP tool(s).", len(registered_mcp))
        except McpConfigError as exc:
            logger.warning("MCP config error (continuing without MCP servers): %s", exc)
            mcp_hub = None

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
        if monitor_engine is not None:
            try:
                monitor_engine.stop()
            except Exception as exc:
                logger.warning("Monitor engine shutdown warning: %s", exc)
        if scheduler is not None:
            try:
                scheduler.stop()
            except Exception as exc:
                logger.warning("Scheduler shutdown warning: %s", exc)
        if mcp_hub is not None:
            try:
                mcp_hub.shutdown(registry=registry)
            except Exception as exc:
                logger.warning("MCP hub shutdown warning: %s", exc)
        try:
            task_runner.shutdown(wait=False)
        except Exception as exc:
            logger.warning("Task runner shutdown warning: %s", exc)
        if task_store is not None:
            try:
                task_store.close()
            except Exception:
                pass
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
