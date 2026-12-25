"""Event-driven MonitorEngine coordinating adapters, retries, backoff, and safe policy."""

from __future__ import annotations

import concurrent.futures
import logging
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from src.audit import AuditStatus, AuditStore
from src.brain.models import ToolCall

from .adapters import MonitorAdapter, default_adapters
from .models import AdapterResult, MonitorDefinition, MonitorEvent, MonitorStatus, utc_now_iso
from .notifications import NotificationRouter
from .store import MonitorStore

logger = logging.getLogger(__name__)


class MonitorEngine:
    """Runs persisted proactive monitors with timeouts, retries, backoff, and policy gating."""

    def __init__(
        self,
        store: MonitorStore,
        *,
        adapters: dict[str, MonitorAdapter] | None = None,
        notifier: NotificationRouter | None = None,
        audit_store: AuditStore | None = None,
        dispatcher: Any = None,
        poll_interval_seconds: float = 5.0,
        default_timeout_seconds: float = 20.0,
        max_retries: int = 2,
        max_backoff_seconds: float = 3600.0,
        on_update: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.store = store
        self.adapters: dict[str, MonitorAdapter] = dict(adapters) if adapters is not None else default_adapters()
        self.notifier = notifier or NotificationRouter(store)
        self.audit_store = audit_store
        self.dispatcher = dispatcher
        self.poll_interval_seconds = max(0.1, float(poll_interval_seconds))
        self.default_timeout_seconds = max(0.5, float(default_timeout_seconds))
        self.max_retries = max(0, int(max_retries))
        self.max_backoff_seconds = max(10.0, float(max_backoff_seconds))
        self._on_update = on_update

        self._lock = threading.Lock()
        self._in_flight: set[str] = set()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._executor = concurrent.futures.ThreadPoolExecutor(max_workers=4, thread_name_prefix="jarvis-mon")

    def set_update_callback(self, cb: Callable[[dict[str, Any]], None] | None) -> None:
        self._on_update = cb

    def _emit_update(self, kind: str = "updated", payload: dict[str, Any] | None = None) -> None:
        if self._on_update is None:
            return
        try:
            self._on_update({
                "kind": kind,
                "monitors": [m.to_dict() for m in self.store.list_monitors()],
                "events": [e.to_dict() for e in self.store.list_events(limit=30)],
                **(payload or {}),
            })
        except Exception:
            pass

    def create_monitor(
        self,
        *,
        name: str,
        resource: str,
        monitor_type: str,
        description: str = "",
        purpose: str = "observe",
        config: dict[str, Any] | None = None,
        interval_seconds: int = 300,
        permission_scope: str = "read_only",
        notification_policy: dict[str, Any] | None = None,
        allow_duplicate: bool = False,
    ) -> MonitorDefinition:
        mtype = monitor_type.strip().lower()
        if mtype not in self.adapters:
            raise ValueError(
                f"Unsupported monitor_type '{monitor_type}'. Supported: {', '.join(sorted(self.adapters))}."
            )
        rec = self.store.create_monitor(
            name=name,
            resource=resource,
            monitor_type=mtype,
            description=description,
            purpose=purpose,
            config=config,
            interval_seconds=interval_seconds,
            permission_scope=permission_scope,
            notification_policy=notification_policy,
            allow_duplicate=allow_duplicate,
        )
        if self.audit_store is not None:
            self.audit_store.record_safely(
                tool_name="monitor_create",
                action_name=f"create_{mtype}",
                category="monitor",
                target=rec.monitor_id,
                approval_status="scoped:" + rec.permission_scope,
                status=AuditStatus.SUCCEEDED,
                summary=f"Created monitor '{rec.name}' ({mtype}) for {rec.resource}",
            )
        self._emit_update("created")
        return rec

    def list_monitors(self, *, status: str | None = None, monitor_type: str | None = None) -> list[MonitorDefinition]:
        return self.store.list_monitors(status=status, monitor_type=monitor_type)

    def inspect_monitor(self, monitor_id: str) -> dict[str, Any] | None:
        m = self.store.get_monitor(monitor_id)
        if m is None:
            return None
        return {
            **m.to_dict(include_state=True),
            "recent_runs": self.store.history(monitor_id, limit=10),
            "recent_events": [e.to_dict() for e in self.store.list_events(monitor_id=monitor_id, limit=10)],
        }

    def pause_monitor(self, monitor_id: str) -> MonitorDefinition | None:
        rec = self.store.update_monitor(monitor_id, status=MonitorStatus.PAUSED.value)
        if rec is not None:
            self._emit_update("paused")
        return rec

    def resume_monitor(self, monitor_id: str) -> MonitorDefinition | None:
        rec = self.store.update_monitor(monitor_id, status=MonitorStatus.ACTIVE.value)
        if rec is not None:
            self._emit_update("resumed")
        return rec

    def update_monitor(self, monitor_id: str, **kwargs: Any) -> MonitorDefinition | None:
        rec = self.store.update_monitor(monitor_id, **kwargs)
        if rec is not None:
            self._emit_update("modified")
        return rec

    def delete_monitor(self, monitor_id: str) -> bool:
        ok = self.store.delete_monitor(monitor_id)
        if ok:
            self._emit_update("deleted")
        return ok

    def execute_monitor_action(self, monitor_id: str, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Safe automation gate: read-only monitors cannot execute mutating actions."""
        mon = self.store.get_monitor(monitor_id)
        if mon is None:
            return {"ok": False, "error": f"Monitor '{monitor_id}' not found."}
        if self.dispatcher is None:
            return {"ok": False, "error": "No central ToolDispatcher attached."}

        entry = self.dispatcher.registry.get(tool_name)
        is_action = True if entry is None else bool(entry.is_action)
        if mon.permission_scope == "read_only" and is_action:
            msg = (
                f"Blocked: monitor '{mon.name}' ({mon.monitor_id}) has read_only permission scope "
                f"and cannot execute mutating action '{tool_name}'."
            )
            if self.audit_store is not None:
                self.audit_store.record_safely(
                    tool_name=tool_name,
                    action_name="monitor_action_blocked",
                    category="monitor_security",
                    target=mon.monitor_id,
                    approval_status="denied",
                    status=AuditStatus.BLOCKED,
                    summary=msg,
                )
            return {"ok": False, "refused": True, "error": msg}

        # Standard-scope actions STILL pass through central ToolDispatcher + PermissionPolicy!
        res = self.dispatcher.dispatch(ToolCall(id=f"mon-{uuid.uuid4().hex[:6]}", name=tool_name, arguments=arguments))
        return {"ok": res.ok, "refused": res.refused, "declined": res.declined, "data": res.data, "error": res.error}

    def _call_with_timeout(self, adapter: MonitorAdapter, monitor: MonitorDefinition, timeout_s: float) -> AdapterResult:
        fut = self._executor.submit(adapter.poll, monitor)
        try:
            return fut.result(timeout=timeout_s)
        except concurrent.futures.TimeoutError:
            fut.cancel()
            return AdapterResult(ok=False, error=f"Monitor poll timed out after {timeout_s:.1f}s.")
        except Exception as exc:
            return AdapterResult(ok=False, error=str(exc))

    def run_now(
        self,
        monitor_id: str,
        *,
        now_utc: datetime | None = None,
        timeout_seconds: float | None = None,
        max_retries: int | None = None,
        cancel_event: threading.Event | None = None,
    ) -> dict[str, Any]:
        mon = self.store.get_monitor(monitor_id)
        if mon is None:
            return {"ok": False, "error": f"Monitor '{monitor_id}' not found."}
        return self._run_monitor(
            mon,
            now_utc=now_utc,
            timeout_seconds=timeout_seconds,
            max_retries=max_retries,
            cancel_event=cancel_event,
        )

    def _run_monitor(
        self,
        mon: MonitorDefinition,
        *,
        now_utc: datetime | None = None,
        timeout_seconds: float | None = None,
        max_retries: int | None = None,
        cancel_event: threading.Event | None = None,
    ) -> dict[str, Any]:
        adapter = self.adapters.get(mon.monitor_type)
        if adapter is None:
            return {"ok": False, "monitor_id": mon.monitor_id, "error": f"No adapter for '{mon.monitor_type}'."}

        with self._lock:
            if mon.monitor_id in self._in_flight:
                return {"ok": False, "monitor_id": mon.monitor_id, "skipped": True, "error": "Already running."}
            self._in_flight.add(mon.monitor_id)

        start_mono = time.monotonic()
        now = now_utc or datetime.now(timezone.utc)
        started_s = now.isoformat(timespec="seconds")
        eff_timeout = float(timeout_seconds if timeout_seconds is not None else mon.config.get("timeout_seconds", self.default_timeout_seconds))
        eff_retries = int(max_retries if max_retries is not None else mon.config.get("max_retries", self.max_retries))
        cancel = cancel_event or self._stop

        try:
            result = AdapterResult(ok=False, error="No attempts executed.")
            attempt = 0
            for attempt in range(1, max(0, eff_retries) + 2):
                if cancel.is_set():
                    result = AdapterResult(ok=False, error="Cancelled before poll completed.")
                    break
                result = self._call_with_timeout(adapter, mon, eff_timeout)
                if result.ok or result.retry_after_seconds is not None:
                    break
                if attempt <= eff_retries and not cancel.is_set():
                    # Tiny retry delay; keep bounded for responsiveness.
                    cancel.wait(min(0.25 * attempt, 1.0))

            elapsed_ms = (time.monotonic() - start_mono) * 1000.0
            fin_dt = datetime.now(timezone.utc) if now_utc is None else now
            fin_s = fin_dt.isoformat(timespec="seconds")
            next_s = (fin_dt + timedelta(seconds=mon.interval_seconds)).isoformat(timespec="seconds")

            if result.ok:
                new_events: list[MonitorEvent] = []
                notifs: list[dict[str, Any]] = []
                for raw_ev in result.events:
                    ev = MonitorEvent(
                        event_id=f"evt-{uuid.uuid4().hex[:8]}",
                        monitor_id=mon.monitor_id,
                        source=mon.monitor_type,
                        resource=mon.resource,
                        event_type=str(raw_ev.get("event_type") or "change"),
                        timestamp=fin_s,
                        previous_state=dict(raw_ev.get("previous_state") or {}),
                        new_state=dict(raw_ev.get("new_state") or {}),
                        severity=str(raw_ev.get("severity") or "info"),
                        summary=str(raw_ev.get("summary") or f"Change detected on {mon.name}"),
                        evidence=str(raw_ev.get("evidence") or ""),
                        source_ref=str(raw_ev.get("source_ref") or mon.resource),
                        dedupe_key=str(raw_ev.get("dedupe_key") or f"{mon.monitor_id}:{uuid.uuid4().hex[:8]}"),
                    )
                    stored_ev, is_new = self.store.record_event(ev)
                    if is_new and stored_ev is not None:
                        new_events.append(stored_ev)
                        notif = self.notifier.route(stored_ev, monitor_policy=mon.notification_policy)
                        notifs.append(notif.to_dict())

                self.store.record_run(
                    mon.monitor_id,
                    status="succeeded",
                    duration_ms=elapsed_ms,
                    attempt=attempt,
                    events_count=len(new_events),
                    summary=result.summary or ("Unchanged" if result.unchanged else f"{len(new_events)} event(s)"),
                    error=None,
                    started_at=started_s,
                    finished_at=fin_s,
                    new_state=result.new_state,
                    next_run_at=next_s,
                    backoff_until=None,
                    consecutive_errors=0,
                    monitor_status=MonitorStatus.ACTIVE.value,
                    succeeded=True,
                )
                if new_events:
                    self._emit_update("events", {"new_events": [e.to_dict() for e in new_events], "notifications": notifs})
                return {
                    "ok": True,
                    "monitor_id": mon.monitor_id,
                    "attempt": attempt,
                    "unchanged": result.unchanged,
                    "events_count": len(new_events),
                    "events": [e.to_dict() for e in new_events],
                    "notifications": notifs,
                    "summary": result.summary,
                }

            # Failure path: bounded exponential backoff (or Retry-After).
            errors = mon.consecutive_errors + 1
            delay_s = (
                min(self.max_backoff_seconds, float(result.retry_after_seconds))
                if result.retry_after_seconds is not None
                else min(self.max_backoff_seconds, 30.0 * (2 ** max(0, errors - 1)))
            )
            backoff_s = (fin_dt + timedelta(seconds=delay_s)).isoformat(timespec="seconds")
            self.store.record_run(
                mon.monitor_id,
                status="failed",
                duration_ms=elapsed_ms,
                attempt=attempt,
                events_count=0,
                summary=f"Failed (attempt {attempt}; backoff {int(delay_s)}s)",
                error=result.error,
                started_at=started_s,
                finished_at=fin_s,
                next_run_at=backoff_s,
                backoff_until=backoff_s,
                consecutive_errors=errors,
                monitor_status=MonitorStatus.ERROR.value,
                succeeded=False,
            )
            if self.audit_store is not None:
                self.audit_store.record_safely(
                    tool_name="monitor_poll",
                    action_name=f"poll_{mon.monitor_type}",
                    category="monitor",
                    target=mon.monitor_id,
                    approval_status="scoped:" + mon.permission_scope,
                    status=AuditStatus.FAILED,
                    duration_ms=elapsed_ms,
                    summary=f"Monitor '{mon.name}' failed (backoff {int(delay_s)}s)",
                    failure_reason=result.error,
                )
            self._emit_update("error")
            return {
                "ok": False,
                "monitor_id": mon.monitor_id,
                "attempt": attempt,
                "error": result.error,
                "backoff_seconds": delay_s,
            }
        finally:
            with self._lock:
                self._in_flight.discard(mon.monitor_id)

    def tick(self, *, now_utc: datetime | None = None) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        for mon in self.store.due_monitors(now_utc=now_utc):
            if self._stop.is_set():
                break
            results.append(self._run_monitor(mon, now_utc=now_utc))
        return results

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="jarvis-monitor-loop", daemon=True)
        self._thread.start()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception as exc:
                logger.warning("MonitorEngine tick warning: %s", exc)
            self._stop.wait(self.poll_interval_seconds)

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
        self._executor.shutdown(wait=False, cancel_futures=True)
