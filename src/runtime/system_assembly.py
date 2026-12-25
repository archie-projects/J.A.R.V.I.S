"""Unified assembly layer composing the entire J.A.R.V.I.S. operating layer once.

Shared by CLI, HUD server, voice runtime, TaskScheduler, and MonitorEngine so
every interface operates over the exact same ToolRegistry, AgentLoop, MemoryStore,
ConversationTracker, AuditStore, MCP Hub, SpecialistDelegator, and policies.
"""

from __future__ import annotations

import logging
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from src.audit import AuditStore
from src.brain import ConversationContext, ConversationTracker, ModelProvider
from src.desktop import HypruseClient, PermissionPolicy
from src.desktop.policy import ApprovalHandler

from .app_tools import register_app_tools
from .config import RuntimeConfig, build_provider
from .desktop_tools import register_desktop_tools
from .dispatcher import ToolDispatcher
from .env_tools import register_environment_tools
from .memory_tools import register_memory_tools
from .orchestrator import JarvisOrchestrator
from .tools import ToolRegistry
from .web_tools import register_web_tools

logger = logging.getLogger(__name__)


@dataclass
class JarvisSystem:
    """Single coherent handle owning all J.A.R.V.I.S. runtime subsystems."""

    config: RuntimeConfig
    provider: ModelProvider
    registry: ToolRegistry
    dispatcher: ToolDispatcher
    policy: PermissionPolicy
    orchestrator: JarvisOrchestrator
    agent_loop: Any
    tool_selector: Any
    conversation_tracker: ConversationTracker
    skill_registry: Any
    perceiver: Any
    task_runner: Any
    task_store: Any
    delegator: Any
    scheduler: Any
    monitor_engine: Any
    memory_store: Any
    audit_store: AuditStore | None
    mcp_hub: Any

    def capability_manifest(self) -> dict[str, Any]:
        """Dynamic, zero-hardcoding summary of all live capabilities."""
        observe = self.registry.observe_names()
        action = self.registry.action_names()
        mcp_servers = self.mcp_hub.safe_status_list() if self.mcp_hub is not None else []
        prov_health = (
            self.provider.health()
            if hasattr(self.provider, "health")
            else {"active_provider": self.provider.name, "active_model": self.provider.model}
        )
        return {
            "provider_health": prov_health,
            "tools_total": len(self.registry),
            "tools_observe": len(observe),
            "tools_action": len(action),
            "selector_summary": self.tool_selector.capability_summary(),
            "skills": [s.name for s in self.skill_registry.list_skills()],
            "specialists": [p["name"] for p in self.delegator.list_profiles()],
            "mcp_servers": mcp_servers,
            "vision_mode": "cloud+local" if self.config.cloud_vision_consent else "local_only",
            "scheduler_active": self.scheduler is not None,
            "monitors_count": len(self.monitor_engine.list_monitors()) if self.monitor_engine is not None else 0,
            "active_tasks": len(self.task_runner.active_tasks()),
        }

    def start_background(self) -> None:
        if self.scheduler is not None:
            self.scheduler.start()
        if self.monitor_engine is not None:
            self.monitor_engine.start()

    def shutdown(self, *, wait_tasks: bool = False) -> None:
        if self.monitor_engine is not None:
            try:
                self.monitor_engine.stop()
            except Exception as exc:
                logger.warning("Monitor shutdown warning: %s", exc)
        if self.scheduler is not None:
            try:
                self.scheduler.stop()
            except Exception as exc:
                logger.warning("Scheduler shutdown warning: %s", exc)
        if self.mcp_hub is not None:
            try:
                self.mcp_hub.shutdown(registry=self.registry)
            except Exception as exc:
                logger.warning("MCP hub shutdown warning: %s", exc)
        try:
            self.task_runner.shutdown(wait=wait_tasks)
        except Exception as exc:
            logger.warning("Task runner shutdown warning: %s", exc)
        if self.task_store is not None:
            try:
                self.task_store.close()
            except Exception:
                pass


def assemble_jarvis_system(
    config: RuntimeConfig,
    *,
    provider: ModelProvider | None = None,
    approval_handler: ApprovalHandler | None = None,
    memory_store: MemoryStore | None = None,
    audit_store: AuditStore | None = None,
    register_desktop: bool = True,
    register_mcp: bool | None = None,
    extra_secrets: tuple[str, ...] = (),
    notification_channels: list[NotificationChannel] | None = None,
    is_conversation_active_fn: Callable[[], bool] | None = None,
    on_monitor_update: Callable[[dict[str, Any]], None] | None = None,
    on_schedules_update: Callable[[list[dict[str, Any]]], None] | None = None,
    on_specialist_event: Callable[[dict[str, Any]], None] | None = None,
) -> JarvisSystem:
    """Single canonical builder shared across CLI, HUD, voice, scheduler, and monitors."""
    from src.agent import AgentLoop, AsyncTaskRunner, TaskStore, ToolSelector, register_task_tools
    from src.mcp import McpClientHub, McpConfigError
    from src.memory import MemoryStore
    from src.monitors import (
        MonitorEngine,
        MonitorStore,
        NotificationRouter,
        default_adapters,
        register_monitor_tools,
    )
    from src.scheduler import TaskScheduler, register_scheduler_tools
    from src.skills import DEFAULT_SKILL_DIRS, SkillRegistry, register_skill_tools
    from src.specialists import SpecialistDelegator, register_specialist_tools
    from src.vision import (
        MultimodalPerceiver,
        OpenAICompatVisionAdapter,
        VisionConsentPolicy,
        register_vision_tools,
    )

    secrets = tuple(s for s in (config.cloud_api_key, *extra_secrets) if s)
    active_provider = provider or build_provider(config)
    registry = ToolRegistry()

    if memory_store is None and config.memory_enabled:
        try:
            memory_store = MemoryStore(config.memory_db_path, secrets=secrets)
        except (sqlite3.Error, OSError) as exc:
            logger.warning("Memory DB unavailable: %s", exc)
    if audit_store is None and config.audit_enabled:
        try:
            audit_store = AuditStore(config.audit_db_path, secrets=secrets)
        except (sqlite3.Error, OSError) as exc:
            logger.warning("Audit DB unavailable: %s", exc)

    policy = PermissionPolicy(approval_handler=approval_handler)

    desktop_obs = None
    if register_desktop:
        client = HypruseClient(binary=config.hypruse_bin)
        desktop_obs, act = register_desktop_tools(registry, client=client, policy=policy)
        register_app_tools(registry, observer=desktop_obs, actions=act)

    if memory_store is not None:
        register_memory_tools(registry, memory_store, default_project=config.memory_project)

    register_web_tools(registry, secrets=secrets)
    register_environment_tools(registry, permission_policy=policy, secrets=secrets)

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
            logger.warning("MCP config error: %s", exc)
            mcp_hub = None

    skill_dirs = list(DEFAULT_SKILL_DIRS)
    if config.skills_dir:
        skill_dirs.insert(0, (Path(config.skills_dir).expanduser(), "configured"))
    skill_registry = SkillRegistry(search_dirs=skill_dirs)
    register_skill_tools(registry, skill_registry)

    dispatcher = ToolDispatcher(
        registry,
        timeout_seconds=config.tool_timeout_seconds,
        secrets=secrets,
        audit_store=audit_store,
    )
    tool_selector = ToolSelector(registry, max_tools=config.max_tools_per_turn)

    task_store: TaskStore | None = None
    try:
        task_store = TaskStore(config.tasks_db_path, secrets=secrets)
    except (sqlite3.Error, OSError) as exc:
        logger.warning("Task DB unavailable: %s", exc)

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
        tool_selector=tool_selector,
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
        on_event=on_specialist_event,
    )
    register_specialist_tools(registry, delegator)

    scheduler: TaskScheduler | None = None
    if config.scheduler_enabled:
        def _dispatch_scheduled(rec: Any) -> tuple[bool, str, str | None]:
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
                on_update=on_schedules_update,
            )
            register_scheduler_tools(registry, scheduler, default_timezone=config.timezone)
        except (sqlite3.Error, OSError) as exc:
            logger.warning("Scheduler DB unavailable: %s", exc)
            scheduler = None

    monitor_engine: MonitorEngine | None = None
    if config.monitors_enabled:
        try:
            mon_store = MonitorStore(config.monitors_db_path, secrets=secrets)
            notifier = NotificationRouter(
                mon_store,
                list(notification_channels or []),
                is_conversation_active_fn=is_conversation_active_fn,
            )
            monitor_engine = MonitorEngine(
                mon_store,
                adapters=default_adapters(task_store=task_store, scheduler=scheduler, delegator=delegator),
                notifier=notifier,
                audit_store=audit_store,
                dispatcher=dispatcher,
                poll_interval_seconds=config.monitor_poll_seconds,
                on_update=on_monitor_update,
            )
            register_monitor_tools(registry, monitor_engine)
        except (sqlite3.Error, OSError) as exc:
            logger.warning("Monitor DB unavailable: %s", exc)
            monitor_engine = None

    context = ConversationContext(max_messages=config.max_history_messages)
    orchestrator = JarvisOrchestrator(
        active_provider,
        registry,
        context=context,
        dispatcher=dispatcher,
        memory_store=memory_store,
        memory_project=config.memory_project,
        memory_max_items=config.memory_max_context_items,
        memory_max_chars=config.memory_max_context_chars,
        tool_selector=tool_selector,
        skill_registry=skill_registry,
        conversation_tracker=conversation_tracker,
        max_tool_steps=config.max_tool_steps,
        tool_timeout_seconds=config.tool_timeout_seconds,
    )

    return JarvisSystem(
        config=config,
        provider=active_provider,
        registry=registry,
        dispatcher=dispatcher,
        policy=policy,
        orchestrator=orchestrator,
        agent_loop=agent_loop,
        tool_selector=tool_selector,
        conversation_tracker=conversation_tracker,
        skill_registry=skill_registry,
        perceiver=perceiver,
        task_runner=task_runner,
        task_store=task_store,
        delegator=delegator,
        scheduler=scheduler,
        monitor_engine=monitor_engine,
        memory_store=memory_store,
        audit_store=audit_store,
        mcp_hub=mcp_hub,
    )
