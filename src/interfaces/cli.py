"""Interactive terminal chat interface for the standalone J.A.R.V.I.S. runtime."""

from __future__ import annotations

import argparse
import json
import logging
import sqlite3
import sys
from pathlib import Path
from typing import Callable, Sequence

from src.agent import AgentLoop, AsyncTaskRunner, TaskStore, ToolSelector, register_task_tools
from src.audit import AuditStore
from src.brain import ConversationContext, ConversationTracker, ModelProvider, list_provider_presets, redact_secrets
from src.desktop import HypruseClient, PermissionPolicy
from src.mcp import McpClientHub, McpConfigError
from src.memory import MemorySecurityError, MemoryStore
from src.vision import (
    MultimodalPerceiver,
    OpenAICompatVisionAdapter,
    VisionConsentPolicy,
    register_vision_tools,
)
from src.monitors import (
    CliNotificationChannel,
    MonitorEngine,
    MonitorStore,
    NotificationRouter,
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
    always_deny_approval_handler,
    build_provider,
    make_terminal_approval_handler,
    register_app_tools,
    register_desktop_tools,
    register_environment_tools,
    register_memory_tools,
    register_web_tools,
)


class _RedactingFormatter(logging.Formatter):
    def __init__(self, fmt: str, secrets: tuple[str, ...] = ()) -> None:
        super().__init__(fmt)
        self._secrets = secrets

    def format(self, record: logging.LogRecord) -> str:
        return redact_secrets(super().format(record), self._secrets)


def _configure_logging(debug: bool, secrets: tuple[str, ...] = ()) -> None:
    level = logging.DEBUG if debug else logging.WARNING
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(
        _RedactingFormatter("[%(levelname)s] %(name)s: %(message)s", secrets=secrets)
    )
    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(level)


def _confirm_destructive(
    prompt: str,
    *,
    auto_yes: bool = False,
    input_fn: Callable[[str], str] = input,
    output_fn: Callable[[str], None] = print,
) -> bool:
    if auto_yes:
        return True
    try:
        reply = input_fn(f"{prompt} [y/N] ")
    except (EOFError, KeyboardInterrupt):
        output_fn("Cancelled.")
        return False
    if reply.strip().lower() in ("y", "yes"):
        return True
    output_fn("Cancelled.")
    return False


def _open_stores(
    config: RuntimeConfig,
    *,
    secrets: tuple[str, ...] = (),
) -> tuple[MemoryStore | None, AuditStore | None]:
    memory_store: MemoryStore | None = None
    audit_store: AuditStore | None = None
    if config.memory_enabled:
        try:
            memory_store = MemoryStore(config.memory_db_path, secrets=secrets)
        except (sqlite3.Error, OSError) as exc:
            logging.getLogger(__name__).warning("Memory DB unavailable: %s", exc)
    if config.audit_enabled:
        try:
            audit_store = AuditStore(config.audit_db_path, secrets=secrets)
        except (sqlite3.Error, OSError) as exc:
            logging.getLogger(__name__).warning("Audit DB unavailable: %s", exc)
    return memory_store, audit_store


def build_orchestrator(
    config: RuntimeConfig,
    *,
    provider: ModelProvider | None = None,
    register_desktop: bool = True,
    register_mcp: bool | None = None,
    interactive_approval: bool = True,
    memory_store: MemoryStore | None = None,
    audit_store: AuditStore | None = None,
    input_fn: Callable[[str], str] = input,
    output_fn: Callable[[str], None] = print,
) -> JarvisOrchestrator:
    """Wire together provider, context, registry, policy, memory, audit, MCP, and orchestrator."""
    secrets = (config.cloud_api_key,) if config.cloud_api_key else ()
    active_provider = provider or build_provider(config)
    registry = ToolRegistry()

    if memory_store is None and audit_store is None:
        auto_mem, auto_audit = _open_stores(config, secrets=secrets)
        memory_store = auto_mem
        audit_store = auto_audit

    approval_handler = (
        make_terminal_approval_handler(
            input_fn=input_fn,
            output_fn=output_fn,
            secrets=secrets,
            audit_store=audit_store,
        )
        if interactive_approval
        else always_deny_approval_handler(audit_store=audit_store)
    )
    policy = PermissionPolicy(approval_handler=approval_handler)

    desktop_obs = None
    if register_desktop:
        client = HypruseClient(binary=config.hypruse_bin)
        desktop_obs, act = register_desktop_tools(registry, client=client, policy=policy)
        register_app_tools(registry, observer=desktop_obs, actions=act)

    conversation_tracker = ConversationTracker()
    cloud_vision = (
        OpenAICompatVisionAdapter(
            base_url=config.cloud_base_url,
            model=config.cloud_model,
            api_key=config.cloud_api_key,
        )
        if config.cloud_api_key and config.cloud_base_url
        else None
    )
    perceiver = MultimodalPerceiver(
        observer=desktop_obs,
        consent=VisionConsentPolicy(cloud_vision_allowed=config.cloud_vision_consent),
        cloud_adapter=cloud_vision,
        conversation_tracker=conversation_tracker,
    )
    register_vision_tools(registry, perceiver)

    if memory_store is not None:
        register_memory_tools(
            registry,
            memory_store,
            default_project=config.memory_project,
        )

    register_web_tools(registry, secrets=secrets)
    register_environment_tools(registry, permission_policy=policy, secrets=secrets)

    mcp_hub: McpClientHub | None = None
    use_mcp = config.mcp_enabled if register_mcp is None else register_mcp
    if use_mcp and config.mcp_config_path.is_file():
        try:
            mcp_hub = McpClientHub.from_config_file(
                config.mcp_config_path,
                policy=policy,
                secrets=secrets,
            )
            mcp_hub.start_enabled()
            mcp_hub.register_into(registry)
        except McpConfigError as exc:
            logging.getLogger(__name__).warning("MCP config error: %s", exc)
            mcp_hub = None

    skill_dirs = list(DEFAULT_SKILL_DIRS)
    if config.skills_dir:
        skill_dirs.insert(0, (Path(config.skills_dir).expanduser(), "configured"))
    skill_registry = SkillRegistry(search_dirs=skill_dirs)
    register_skill_tools(registry, skill_registry)

    context = ConversationContext(max_messages=config.max_history_messages)
    dispatcher = ToolDispatcher(
        registry,
        timeout_seconds=config.tool_timeout_seconds,
        secrets=secrets,
        audit_store=audit_store,
    )
    task_store: TaskStore | None = None
    try:
        task_store = TaskStore(config.tasks_db_path, secrets=secrets)
    except (sqlite3.Error, OSError) as exc:
        logging.getLogger(__name__).warning("Task DB unavailable: %s", exc)
    agent_loop = AgentLoop(
        active_provider,
        registry,
        dispatcher,
        memory_store=memory_store,
        memory_project=config.memory_project,
        memory_max_items=config.memory_max_context_items,
        memory_max_chars=config.memory_max_context_chars,
        skill_registry=skill_registry,
        conversation_tracker=conversation_tracker,
        tool_selector=ToolSelector(registry, max_tools=config.max_tools_per_turn),
        max_steps=max(config.max_tool_steps, 12),
        secrets=secrets,
    )
    task_runner = AsyncTaskRunner(
        agent_loop,
        task_store=task_store,
        audit_store=audit_store,
        memory_store=memory_store,
        memory_project=config.memory_project,
        max_concurrent=config.max_concurrent_tasks,
        default_timeout_seconds=config.task_timeout_seconds,
    )
    register_task_tools(registry, task_runner)

    delegator = SpecialistDelegator(
        active_provider,
        registry,
        audit_store=audit_store,
        secrets=secrets,
    )
    register_specialist_tools(registry, delegator)

    scheduler: TaskScheduler | None = None
    if config.scheduler_enabled:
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
                config.schedules_db_path,
                dispatch_fn=_dispatch_scheduled,
                audit_store=audit_store,
            )
            register_scheduler_tools(registry, scheduler, default_timezone=config.timezone)
        except (sqlite3.Error, OSError) as exc:
            logging.getLogger(__name__).warning("Scheduler DB unavailable: %s", exc)
            scheduler = None

    monitor_engine: MonitorEngine | None = None
    if config.monitors_enabled:
        try:
            mon_store = MonitorStore(config.monitors_db_path, secrets=secrets)
            notifier = NotificationRouter(mon_store, [CliNotificationChannel(output_fn=output_fn)])
            monitor_engine = MonitorEngine(
                mon_store,
                adapters=default_adapters(task_store=task_store, scheduler=scheduler, delegator=delegator),
                notifier=notifier,
                audit_store=audit_store,
                dispatcher=dispatcher,
                poll_interval_seconds=config.monitor_poll_seconds,
            )
            register_monitor_tools(registry, monitor_engine)
        except (sqlite3.Error, OSError) as exc:
            logging.getLogger(__name__).warning("Monitor DB unavailable: %s", exc)
            monitor_engine = None

    orchestrator = JarvisOrchestrator(
        active_provider,
        registry,
        context=context,
        dispatcher=dispatcher,
        memory_store=memory_store,
        memory_project=config.memory_project,
        memory_max_items=config.memory_max_context_items,
        memory_max_chars=config.memory_max_context_chars,
        max_tool_steps=config.max_tool_steps,
        tool_timeout_seconds=config.tool_timeout_seconds,
    )
    orchestrator.mcp_hub = mcp_hub  # type: ignore[attr-defined]
    orchestrator.task_runner = task_runner  # type: ignore[attr-defined]
    orchestrator.task_store = task_store  # type: ignore[attr-defined]
    orchestrator.skill_registry = skill_registry  # type: ignore[attr-defined]
    orchestrator.delegator = delegator  # type: ignore[attr-defined]
    orchestrator.scheduler = scheduler  # type: ignore[attr-defined]
    orchestrator.monitor_engine = monitor_engine  # type: ignore[attr-defined]
    orchestrator.conversation_tracker = conversation_tracker  # type: ignore[attr-defined]
    orchestrator.perceiver = perceiver  # type: ignore[attr-defined]
    return orchestrator


def _help_text() -> str:
    return (
        "Commands:\n"
        "  /help       Show this help message\n"
        "  /tools      List registered observe and action tools\n"
        "  /skills     List discovered declarative SKILL.md playbooks\n"
        "  /schedules  List persistent scheduled/recurring tasks\n"
        "  /monitors   List proactive monitors and recent events\n"
        "  /tasks      List background tasks and status\n"
        "  /cancel     Cancel active background task (or /cancel <id>)\n"
        "  /config     Show active configuration (secrets redacted)\n"
        "  /clear      Clear conversation history\n"
        "  /exit       Quit J.A.R.V.I.S. (also /quit, exit, quit)"
    )


def run_repl(
    orchestrator: JarvisOrchestrator,
    config: RuntimeConfig,
    *,
    input_fn: Callable[[str], str] = input,
    output_fn: Callable[[str], None] = print,
) -> int:
    """Run the interactive terminal conversation loop."""
    output_fn(
        f"J.A.R.V.I.S. online (provider={orchestrator.provider.name}, "
        f"model={orchestrator.provider.model}, tools={len(orchestrator.registry)}). "
        "Type /help for commands or /exit to quit."
    )

    while True:
        try:
            user_input = input_fn("\nYou> ")
        except (EOFError, KeyboardInterrupt):
            output_fn("\nJ.A.R.V.I.S.> Goodbye.")
            return 0

        text = user_input.strip()
        if not text:
            continue

        cmd = text.lower()
        if cmd in ("/exit", "/quit", "exit", "quit"):
            output_fn("J.A.R.V.I.S.> Goodbye.")
            return 0
        if cmd == "/help":
            output_fn(_help_text())
            continue
        if cmd == "/clear":
            orchestrator.context.clear()
            output_fn("Session history cleared.")
            continue
        if cmd == "/config":
            output_fn(json.dumps(config.safe_dict(), indent=2))
            continue
        if cmd == "/tools":
            obs = orchestrator.registry.observe_names()
            act = orchestrator.registry.action_names()
            output_fn(f"Observe tools ({len(obs)}): {', '.join(obs) or 'none'}")
            output_fn(f"Action tools  ({len(act)}): {', '.join(act) or 'none'}")
            continue
        if cmd == "/skills":
            sk = getattr(orchestrator, "skill_registry", None)
            if sk is None:
                output_fn("Skill registry unavailable.")
            else:
                output_fn(json.dumps([m.to_dict() for m in sk.list_skills()], indent=2))
            continue
        if cmd == "/schedules":
            sch = getattr(orchestrator, "scheduler", None)
            if sch is None:
                output_fn("Scheduler unavailable.")
            else:
                output_fn(json.dumps([s.to_dict() for s in sch.list_schedules()], indent=2))
            continue
        if cmd == "/monitors":
            me = getattr(orchestrator, "monitor_engine", None)
            if me is None:
                output_fn("Monitor engine unavailable.")
            else:
                output_fn(json.dumps({"monitors": [m.to_dict() for m in me.list_monitors()], "events": [e.to_dict() for e in me.store.list_events(limit=10)]}, indent=2))
            continue
        if cmd == "/tasks":
            runner = getattr(orchestrator, "task_runner", None)
            if runner is None:
                output_fn("Task runner unavailable.")
            else:
                output_fn(json.dumps([t.brief() for t in runner.list_tasks(include_finished=True, limit=10)], indent=2))
            continue
        if cmd.startswith("/cancel"):
            runner = getattr(orchestrator, "task_runner", None)
            tid = text.split(None, 1)[1].strip() if len(text.split(None, 1)) > 1 else None
            cancelled = runner.cancel_task(tid) if runner is not None else None
            output_fn(
                f"Cancelled task {cancelled.task_id}."
                if cancelled is not None
                else "No matching active task to cancel."
            )
            continue

        result = orchestrator.handle_user_message(text)
        output_fn(f"\nJ.A.R.V.I.S.> {result.reply}")
        if config.debug:
            output_fn(
                f"[debug] provider={result.provider} model={result.model} "
                f"steps={result.steps_used} tools={len(result.tool_trace)} "
                f"status={result.stopped_reason}"
            )


def _handle_memory_cli(args: argparse.Namespace, config: RuntimeConfig, secrets: tuple[str, ...]) -> int | None:
    if not (args.memory_list or args.memory_search is not None or args.memory_add is not None or args.memory_delete is not None):
        return None
    try:
        store = MemoryStore(config.memory_db_path, secrets=secrets)
    except (sqlite3.Error, OSError) as exc:
        print(f"Memory database error: {exc}", file=sys.stderr)
        return 1

    if args.memory_add is not None:
        try:
            rec = store.add(
                args.memory_add,
                category=args.memory_category or "explicit",
                tags=args.memory_tags or "",
                project=args.memory_project if args.memory_project is not None else config.memory_project,
                importance=args.memory_importance or 3,
                source="cli_explicit",
            )
        except (MemorySecurityError, ValueError) as exc:
            print(f"Memory rejected: {exc}", file=sys.stderr)
            return 2
        print(json.dumps(rec.to_dict(), indent=2))
        return 0

    if args.memory_delete is not None:
        rec = store.get(args.memory_delete, include_expired=True)
        if rec is None:
            print(f"Memory id={args.memory_delete} not found.", file=sys.stderr)
            return 1
        if not _confirm_destructive(f"Delete memory #{rec.id} ({rec.category})?", auto_yes=args.yes):
            return 0
        deleted = store.delete(args.memory_delete)
        print(f"Deleted memory #{args.memory_delete}." if deleted else "Memory not found.")
        return 0

    if args.memory_search is not None:
        records = store.search(
            args.memory_search,
            category=args.memory_category,
            project=args.memory_project,
        )
    else:
        records = store.list_memories(
            category=args.memory_category,
            project=args.memory_project,
        )
    print(json.dumps([r.to_dict() for r in records], indent=2))
    return 0


def _handle_audit_cli(args: argparse.Namespace, config: RuntimeConfig, secrets: tuple[str, ...]) -> int | None:
    if not (
        args.audit_recent is not None
        or args.audit_get is not None
        or args.audit_export is not None
        or args.audit_clear
    ):
        return None
    try:
        store = AuditStore(config.audit_db_path, secrets=secrets)
    except (sqlite3.Error, OSError) as exc:
        print(f"Audit database error: {exc}", file=sys.stderr)
        return 1

    if args.audit_get is not None:
        entry = store.get(args.audit_get)
        if entry is None:
            print(f"Audit entry id={args.audit_get} not found.", file=sys.stderr)
            return 1
        print(json.dumps(entry.to_dict(), indent=2))
        return 0

    if args.audit_export is not None:
        count = store.export_json(
            args.audit_export,
            action=args.audit_action,
            status=args.audit_status,
        )
        print(f"Exported {count} sanitized audit entry(ies) to {args.audit_export}.")
        return 0

    if args.audit_clear:
        if not _confirm_destructive("Clear ALL audit log entries?", auto_yes=args.yes):
            return 0
        removed = store.clear(confirm=True)
        print(f"Cleared {removed} audit entry(ies).")
        return 0

    entries = store.recent(
        limit=args.audit_recent,
        action=args.audit_action,
        status=args.audit_status,
    )
    print(json.dumps([e.to_dict() for e in entries], indent=2))
    return 0


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="jarvis",
        description="Standalone J.A.R.V.I.S. voice-and-text desktop assistant runtime.",
    )
    parser.add_argument(
        "--provider",
        choices=(
            "mock",
            "nvidia",
            "nemotron",
            "openrouter",
            "openai",
            "openai_compat",
            "gemini_compat",
            "gemini",
            "anthropic",
            "claude",
            "ollama",
            "llamacpp",
        ),
        default=None,
        help="Override JARVIS_PROVIDER for this run.",
    )
    parser.add_argument("--model", default=None, help="Override JARVIS_CLOUD_MODEL for this run.")
    parser.add_argument("--list-providers", action="store_true", help="List built-in cloud provider presets and exit.")
    parser.add_argument("--env-file", default=None, help="Path to optional .env file.")
    parser.add_argument("--debug", action="store_true", default=None, help="Enable debug logging (secrets redacted).")
    parser.add_argument("--no-desktop-tools", action="store_true", help="Start without registering Hypruse tools.")
    parser.add_argument("--no-mcp", action="store_true", help="Disable external MCP servers from config/mcp.json.")
    parser.add_argument("--mcp-list", action="store_true", help="List configured MCP servers and exit.")
    parser.add_argument("--mcp-config", default=None, help="Override path to mcp.json.")
    parser.add_argument("--non-interactive-deny", action="store_true", help="Automatically decline gated actions.")
    parser.add_argument("--show-config", action="store_true", help="Print redacted configuration and exit.")
    parser.add_argument("--once", default=None, help="Process a single user message and exit.")
    parser.add_argument("--yes", action="store_true", help="Skip confirmation prompt for explicit destructive CLI ops.")

    # Memory CLI
    parser.add_argument("--memory-list", action="store_true", help="List saved persistent memories.")
    parser.add_argument("--memory-search", default=None, help="Search saved memories by keyword.")
    parser.add_argument("--memory-add", default=None, help="Explicitly save a non-sensitive memory.")
    parser.add_argument("--memory-delete", type=int, default=None, help="Delete a saved memory by id (confirmed).")
    parser.add_argument("--memory-category", default=None, help="Filter or assign memory category.")
    parser.add_argument("--memory-tags", default=None, help="Comma-separated tags for --memory-add.")
    parser.add_argument("--memory-project", default=None, help="Filter or assign memory project.")
    parser.add_argument("--memory-importance", type=int, default=None, help="Importance (1-5) for --memory-add.")

    # Audit CLI
    parser.add_argument("--audit-recent", nargs="?", const=20, type=int, default=None, help="Show recent audit entries.")
    parser.add_argument("--audit-get", type=int, default=None, help="Inspect a single audit entry by id.")
    parser.add_argument("--audit-export", default=None, help="Export sanitized audit report to JSON file.")
    parser.add_argument("--audit-clear", action="store_true", help="Clear audit log (requires confirmation).")
    parser.add_argument("--audit-action", default=None, help="Filter audit entries by action/tool name.")
    parser.add_argument("--audit-status", default=None, help="Filter audit entries by status.")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    if args.list_providers:
        print(json.dumps(list_provider_presets(), indent=2))
        return 0

    env_file = Path(args.env_file) if args.env_file else None
    config = RuntimeConfig.from_env(
        env_file=env_file if env_file is not None else Path(__file__).resolve().parents[2] / ".env",
        provider_override=args.provider,
        model_override=args.model,
        debug_override=args.debug,
    )
    secrets = (config.cloud_api_key,) if config.cloud_api_key else ()
    _configure_logging(config.debug, secrets=secrets)

    if args.mcp_config:
        from dataclasses import replace as _replace
        config = _replace(config, mcp_config_path=Path(args.mcp_config))

    if args.show_config:
        print(json.dumps(config.safe_dict(), indent=2))
        return 0

    if args.mcp_list:
        try:
            hub = McpClientHub.from_config_file(config.mcp_config_path, secrets=secrets)
        except McpConfigError as exc:
            print(f"MCP config error: {exc}", file=sys.stderr)
            return 2
        print(json.dumps({"config_path": str(config.mcp_config_path), "servers": hub.safe_status_list()}, indent=2))
        return 0

    mem_rc = _handle_memory_cli(args, config, secrets)
    if mem_rc is not None:
        return mem_rc

    audit_rc = _handle_audit_cli(args, config, secrets)
    if audit_rc is not None:
        return audit_rc

    try:
        orchestrator = build_orchestrator(
            config,
            register_desktop=not args.no_desktop_tools,
            register_mcp=False if args.no_mcp else None,
            interactive_approval=not args.non_interactive_deny,
        )
    except ValueError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 2

    mcp_hub = getattr(orchestrator, "mcp_hub", None)
    task_runner = getattr(orchestrator, "task_runner", None)
    task_store = getattr(orchestrator, "task_store", None)
    scheduler = getattr(orchestrator, "scheduler", None)
    monitor_engine = getattr(orchestrator, "monitor_engine", None)
    try:
        if args.once is not None:
            result = orchestrator.handle_user_message(args.once)
            print(result.reply)
            return 0 if result.stopped_reason != "provider_error" else 1

        return run_repl(orchestrator, config)
    finally:
        if monitor_engine is not None:
            monitor_engine.stop()
        if scheduler is not None:
            scheduler.stop()
        if mcp_hub is not None:
            mcp_hub.shutdown(registry=orchestrator.registry)
        if task_runner is not None:
            task_runner.shutdown(wait=False)
        if task_store is not None:
            task_store.close()


if __name__ == "__main__":
    raise SystemExit(main())
