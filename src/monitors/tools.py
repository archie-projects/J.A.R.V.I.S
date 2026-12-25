"""Generic natural-language monitor management tools registered into ToolRegistry."""

from __future__ import annotations

from typing import Any

from src.brain.models import ToolSpec
from src.runtime.tools import ToolExecutionResult, ToolRegistry

from .engine import MonitorEngine
from .models import EventSeverity, MonitorType

_VALID_TYPES = [t.value for t in MonitorType]
_VALID_SEVS = [s.value for s in EventSeverity]


def register_monitor_tools(registry: ToolRegistry, engine: MonitorEngine) -> None:
    """Expose general-purpose monitor & notification tools for dynamic AgentLoop selection."""

    def _create(args: dict[str, Any]) -> ToolExecutionResult:
        try:
            rec = engine.create_monitor(
                name=str(args["name"]),
                resource=str(args["resource"]),
                monitor_type=str(args["monitor_type"]),
                description=str(args.get("description") or ""),
                purpose=str(args.get("purpose") or "observe"),
                config=dict(args.get("config") or {}),
                interval_seconds=int(args.get("interval_seconds", 300)),
                permission_scope=str(args.get("permission_scope") or "read_only"),
                notification_policy=dict(args.get("notification_policy") or {}),
                allow_duplicate=bool(args.get("allow_duplicate", False)),
            )
        except (ValueError, KeyError) as exc:
            return ToolExecutionResult(ok=False, tool="monitor_create", error=str(exc))
        return ToolExecutionResult(ok=True, tool="monitor_create", data=rec.to_dict())

    def _list(args: dict[str, Any]) -> ToolExecutionResult:
        items = engine.list_monitors(status=args.get("status"), monitor_type=args.get("monitor_type"))
        return ToolExecutionResult(ok=True, tool="monitor_list", data={"count": len(items), "monitors": [m.to_dict() for m in items]})

    def _inspect(args: dict[str, Any]) -> ToolExecutionResult:
        info = engine.inspect_monitor(str(args["monitor_id"]))
        if info is None:
            return ToolExecutionResult(ok=False, tool="monitor_inspect", error="Monitor not found.")
        return ToolExecutionResult(ok=True, tool="monitor_inspect", data=info)

    def _pause(args: dict[str, Any]) -> ToolExecutionResult:
        rec = engine.pause_monitor(str(args["monitor_id"]))
        if rec is None:
            return ToolExecutionResult(ok=False, tool="monitor_pause", error="Monitor not found.")
        return ToolExecutionResult(ok=True, tool="monitor_pause", data=rec.to_dict())

    def _resume(args: dict[str, Any]) -> ToolExecutionResult:
        rec = engine.resume_monitor(str(args["monitor_id"]))
        if rec is None:
            return ToolExecutionResult(ok=False, tool="monitor_resume", error="Monitor not found.")
        return ToolExecutionResult(ok=True, tool="monitor_resume", data=rec.to_dict())

    def _update(args: dict[str, Any]) -> ToolExecutionResult:
        mid = str(args["monitor_id"])
        kwargs = {k: args[k] for k in ("name", "description", "config", "interval_seconds", "notification_policy") if k in args}
        try:
            rec = engine.update_monitor(mid, **kwargs)
        except ValueError as exc:
            return ToolExecutionResult(ok=False, tool="monitor_update", error=str(exc))
        if rec is None:
            return ToolExecutionResult(ok=False, tool="monitor_update", error="Monitor not found.")
        return ToolExecutionResult(ok=True, tool="monitor_update", data=rec.to_dict())

    def _delete(args: dict[str, Any]) -> ToolExecutionResult:
        mid = str(args["monitor_id"])
        ok = engine.delete_monitor(mid)
        return ToolExecutionResult(ok=ok, tool="monitor_delete", data={"deleted": ok, "monitor_id": mid}, error=None if ok else "Monitor not found.")

    def _run(args: dict[str, Any]) -> ToolExecutionResult:
        out = engine.run_now(str(args["monitor_id"]))
        return ToolExecutionResult(ok=bool(out.get("ok")), tool="monitor_run_now", data=out, error=out.get("error"))

    def _events(args: dict[str, Any]) -> ToolExecutionResult:
        evs = engine.store.list_events(
            monitor_id=args.get("monitor_id"),
            severity=args.get("severity"),
            event_type=args.get("event_type"),
            limit=int(args.get("limit", 25)),
        )
        return ToolExecutionResult(ok=True, tool="monitor_events", data={"count": len(evs), "events": [e.to_dict() for e in evs]})

    def _history(args: dict[str, Any]) -> ToolExecutionResult:
        runs = engine.store.history(args.get("monitor_id"), limit=int(args.get("limit", 20)))
        return ToolExecutionResult(ok=True, tool="monitor_history", data={"count": len(runs), "runs": runs})

    def _prefs_get(_args: dict[str, Any]) -> ToolExecutionResult:
        return ToolExecutionResult(ok=True, tool="notification_prefs_get", data=engine.store.get_notification_prefs())

    def _prefs_set(args: dict[str, Any]) -> ToolExecutionResult:
        try:
            updated = engine.store.update_notification_prefs(args)
        except ValueError as exc:
            return ToolExecutionResult(ok=False, tool="notification_prefs_set", error=str(exc))
        return ToolExecutionResult(ok=True, tool="notification_prefs_set", data=updated)

    def _notif_list(args: dict[str, Any]) -> ToolExecutionResult:
        items = engine.store.list_notifications(
            limit=int(args.get("limit", 25)),
            delivered_only=bool(args.get("delivered_only", False)),
        )
        return ToolExecutionResult(ok=True, tool="notification_list", data={"count": len(items), "notifications": [n.to_dict() for n in items]})

    registry.register(ToolSpec(name="monitor_create", description="Create a persistent read-only proactive monitor (filesystem, git_repo, web_page, github_release, system_health, task_health). Ask the user if resource, threshold, or interval is ambiguous.", parameters={"type": "object", "required": ["name", "resource", "monitor_type"], "properties": {"name": {"type": "string"}, "resource": {"type": "string"}, "monitor_type": {"type": "string", "enum": _VALID_TYPES}, "description": {"type": "string"}, "purpose": {"type": "string"}, "config": {"type": "object"}, "interval_seconds": {"type": "integer", "minimum": 10}, "notification_policy": {"type": "object"}, "allow_duplicate": {"type": "boolean"}}}, category="action"), _create, is_action=True)
    registry.register(ToolSpec(name="monitor_list", description="List all active, paused, and errored proactive monitors.", parameters={"type": "object", "properties": {"status": {"type": "string"}, "monitor_type": {"type": "string", "enum": _VALID_TYPES}}}, category="observe"), _list, is_action=False)
    registry.register(ToolSpec(name="monitor_inspect", description="Inspect one monitor including last state, recent runs, and recent events.", parameters={"type": "object", "required": ["monitor_id"], "properties": {"monitor_id": {"type": "string"}}}, category="observe"), _inspect, is_action=False)
    registry.register(ToolSpec(name="monitor_pause", description="Pause a proactive monitor without deleting its state.", parameters={"type": "object", "required": ["monitor_id"], "properties": {"monitor_id": {"type": "string"}}}, category="action"), _pause, is_action=True)
    registry.register(ToolSpec(name="monitor_resume", description="Resume a paused proactive monitor.", parameters={"type": "object", "required": ["monitor_id"], "properties": {"monitor_id": {"type": "string"}}}, category="action"), _resume, is_action=True)
    registry.register(ToolSpec(name="monitor_update", description="Modify a monitor's name, description, config/thresholds, interval, or notification policy.", parameters={"type": "object", "required": ["monitor_id"], "properties": {"monitor_id": {"type": "string"}, "name": {"type": "string"}, "description": {"type": "string"}, "config": {"type": "object"}, "interval_seconds": {"type": "integer"}, "notification_policy": {"type": "object"}}}, category="action"), _update, is_action=True)
    registry.register(ToolSpec(name="monitor_delete", description="Delete a proactive monitor.", parameters={"type": "object", "required": ["monitor_id"], "properties": {"monitor_id": {"type": "string"}}}, category="action"), _delete, is_action=True)
    registry.register(ToolSpec(name="monitor_run_now", description="Execute one immediate poll for a monitor and return detected events.", parameters={"type": "object", "required": ["monitor_id"], "properties": {"monitor_id": {"type": "string"}}}, category="action"), _run, is_action=True)
    registry.register(ToolSpec(name="monitor_events", description="List persisted change/threshold events emitted by monitors.", parameters={"type": "object", "properties": {"monitor_id": {"type": "string"}, "severity": {"type": "string", "enum": _VALID_SEVS}, "event_type": {"type": "string"}, "limit": {"type": "integer"}}}, category="observe"), _events, is_action=False)
    registry.register(ToolSpec(name="monitor_history", description="Inspect monitor execution history and error backoff records.", parameters={"type": "object", "properties": {"monitor_id": {"type": "string"}, "limit": {"type": "integer"}}}, category="observe"), _history, is_action=False)
    registry.register(ToolSpec(name="notification_prefs_get", description="Get quiet hours, severity filter, cooldown, and enabled notification channels.", parameters={"type": "object", "properties": {}}, category="observe"), _prefs_get, is_action=False)
    registry.register(ToolSpec(name="notification_prefs_set", description="Configure notification quiet hours, min_severity, cooldown_seconds, group_window_seconds, and enabled_channels.", parameters={"type": "object", "properties": {"enabled_channels": {"type": "array", "items": {"type": "string"}}, "min_severity": {"type": "string", "enum": _VALID_SEVS}, "quiet_hours_start": {"type": "string"}, "quiet_hours_end": {"type": "string"}, "allow_critical_in_quiet": {"type": "boolean"}, "cooldown_seconds": {"type": "integer"}, "group_window_seconds": {"type": "integer"}}}, category="action"), _prefs_set, is_action=True)
    registry.register(ToolSpec(name="notification_list", description="List recent delivered and suppressed notifications.", parameters={"type": "object", "properties": {"limit": {"type": "integer"}, "delivered_only": {"type": "boolean"}}}, category="observe"), _notif_list, is_action=False)
