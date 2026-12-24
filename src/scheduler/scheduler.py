"""SQLite-persisted, DST-safe task scheduler (one-time, interval, 5-field cron)."""

from __future__ import annotations

import contextlib
import json
import logging
import re
import sqlite3
import threading
import time
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from src.audit import AuditStatus, AuditStore
from src.brain.models import ToolSpec
from src.runtime.tools import ToolExecutionResult, ToolRegistry

logger = logging.getLogger(__name__)

_DOW_MAP = {"sun": 0, "mon": 1, "tue": 2, "wed": 3, "thu": 4, "fri": 5, "sat": 6}


def _parse_cron_field(field: str, min_val: int, max_val: int, *, names: dict[str, int] | None = None) -> set[int]:
    values: set[int] = set()
    for part in field.split(","):
        p = part.strip().lower()
        if not p:
            raise ValueError(f"Empty cron field segment in '{field}'.")
        step = 1
        if "/" in p:
            p, step_s = p.split("/", 1)
            step = int(step_s)
            if step <= 0:
                raise ValueError(f"Invalid cron step '{step_s}'.")
        if p == "*":
            lo, hi = min_val, max_val
        elif "-" in p:
            lo_s, hi_s = p.split("-", 1)
            lo = names[lo_s] if (names and lo_s in names) else int(lo_s)
            hi = names[hi_s] if (names and hi_s in names) else int(hi_s)
        else:
            lo = hi = names[p] if (names and p in names) else int(p)
        if lo < min_val or hi > max_val or lo > hi:
            raise ValueError(f"Cron value out of range [{min_val}, {max_val}]: '{part}'.")
        values.update(range(lo, hi + 1, step))
    return values


def resolve_timezone(tz_name: str = "UTC") -> ZoneInfo:
    try:
        return ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


def next_cron_run(cron_expr: str, after_utc: datetime, tz_name: str = "UTC") -> datetime:
    """Compute the next UTC run time for a 5-field cron expression using ZoneInfo (DST-safe)."""
    fields = cron_expr.strip().split()
    if len(fields) != 5:
        raise ValueError(f"Cron expression must have 5 fields (min hour dom mon dow): '{cron_expr}'.")
    minutes = _parse_cron_field(fields[0], 0, 59)
    hours = _parse_cron_field(fields[1], 0, 23)
    doms = _parse_cron_field(fields[2], 1, 31)
    months = _parse_cron_field(fields[3], 1, 12)
    dows = _parse_cron_field(fields[4], 0, 7, names=_DOW_MAP)
    if 7 in dows:
        dows.discard(7)
        dows.add(0)

    tz = resolve_timezone(tz_name)
    cur = after_utc.astimezone(tz).replace(second=0, microsecond=0) + timedelta(minutes=1)
    # Bounded search across ~2 years so invalid expressions (e.g. Feb 31) never hang.
    for _ in range(366 * 2 * 24 * 60):
        if cur.month not in months:
            next_m = 1 if cur.month == 12 else cur.month + 1
            next_y = cur.year + (1 if cur.month == 12 else 0)
            cur = cur.replace(year=next_y, month=next_m, day=1, hour=0, minute=0)
            continue
        if cur.day not in doms or ((cur.weekday() + 1) % 7) not in dows:
            cur = (cur + timedelta(days=1)).replace(hour=0, minute=0)
            continue
        if cur.hour not in hours:
            cur = (cur + timedelta(hours=1)).replace(minute=0)
            continue
        if cur.minute not in minutes:
            cur += timedelta(minutes=1)
            continue
        return cur.astimezone(timezone.utc)
    raise ValueError(f"Could not find next run for cron expression '{cron_expr}'.")


def compute_next_run(
    schedule_type: str,
    schedule_expr: str,
    *,
    tz_name: str = "UTC",
    now_utc: datetime | None = None,
) -> datetime | None:
    """Return next UTC datetime (or None for completed one-time jobs)."""
    now = now_utc or datetime.now(timezone.utc)
    stype = schedule_type.strip().lower()
    if stype == "once":
        dt = datetime.fromisoformat(schedule_expr.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=resolve_timezone(tz_name))
        return dt.astimezone(timezone.utc)
    if stype == "interval":
        seconds = float(schedule_expr)
        if seconds < 1.0:
            raise ValueError("Interval schedule must be >= 1 second.")
        return now + timedelta(seconds=seconds)
    if stype == "cron":
        return next_cron_run(schedule_expr, now, tz_name=tz_name)
    raise ValueError(f"Unsupported schedule_type '{schedule_type}' (use once, interval, or cron).")


_SCHEMA = """
CREATE TABLE IF NOT EXISTS schedules (
    schedule_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    goal TEXT NOT NULL,
    schedule_type TEXT NOT NULL,
    schedule_expr TEXT NOT NULL,
    timezone TEXT NOT NULL DEFAULT 'UTC',
    status TEXT NOT NULL DEFAULT 'active',
    next_run_at TEXT,
    last_run_at TEXT,
    last_run_key TEXT,
    run_count INTEGER NOT NULL DEFAULT 0,
    max_retries INTEGER NOT NULL DEFAULT 1,
    allow_overlap INTEGER NOT NULL DEFAULT 0,
    permission_scope TEXT NOT NULL DEFAULT 'read_only',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS schedule_runs (
    run_id INTEGER PRIMARY KEY AUTOINCREMENT,
    schedule_id TEXT NOT NULL,
    run_key TEXT NOT NULL UNIQUE,
    task_id TEXT,
    status TEXT NOT NULL,
    attempt INTEGER NOT NULL DEFAULT 1,
    summary TEXT NOT NULL DEFAULT '',
    error TEXT,
    started_at TEXT NOT NULL,
    finished_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_schedules_due ON schedules(status, next_run_at);
"""


@dataclass(frozen=True)
class ScheduleRecord:
    schedule_id: str
    name: str
    goal: str
    schedule_type: str
    schedule_expr: str
    timezone: str
    status: str
    next_run_at: str | None
    last_run_at: str | None
    run_count: int
    max_retries: int
    allow_overlap: bool
    permission_scope: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "schedule_id": self.schedule_id,
            "name": self.name,
            "goal": self.goal,
            "schedule_type": self.schedule_type,
            "schedule_expr": self.schedule_expr,
            "timezone": self.timezone,
            "status": self.status,
            "next_run_at": self.next_run_at,
            "last_run_at": self.last_run_at,
            "run_count": self.run_count,
            "max_retries": self.max_retries,
            "allow_overlap": self.allow_overlap,
            "permission_scope": self.permission_scope,
        }


class TaskScheduler:
    """Persistent SQLite scheduler dispatching due jobs through AsyncTaskRunner.

    Zero external dependencies; supports one-time, interval, and 5-field cron
    with ZoneInfo DST safety, overlap prevention, retry tracking, and
    duplicate-run guards across restarts (`UNIQUE(run_key)`).
    """

    def __init__(
        self,
        db_path: str | Path,
        *,
        dispatch_fn: Callable[[ScheduleRecord], tuple[bool, str, str | None]],
        audit_store: AuditStore | None = None,
        poll_seconds: float = 1.0,
        on_update: Callable[[list[dict[str, Any]]], None] | None = None,
    ) -> None:
        self.db_path = Path(db_path)
        self._dispatch_fn = dispatch_fn
        self.audit_store = audit_store
        self.poll_seconds = max(0.05, float(poll_seconds))
        self._on_update = on_update
        self._lock = threading.Lock()
        self._in_flight: set[str] = set()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._init_db()

    @contextlib.contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=5.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA busy_timeout=5000;")
            with conn:
                yield conn
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(_SCHEMA)

    def _row_to_rec(self, r: sqlite3.Row) -> ScheduleRecord:
        return ScheduleRecord(
            schedule_id=str(r["schedule_id"]),
            name=str(r["name"]),
            goal=str(r["goal"]),
            schedule_type=str(r["schedule_type"]),
            schedule_expr=str(r["schedule_expr"]),
            timezone=str(r["timezone"]),
            status=str(r["status"]),
            next_run_at=r["next_run_at"],
            last_run_at=r["last_run_at"],
            run_count=int(r["run_count"]),
            max_retries=int(r["max_retries"]),
            allow_overlap=bool(r["allow_overlap"]),
            permission_scope=str(r["permission_scope"]),
        )

    def _notify(self) -> None:
        if self._on_update is not None:
            try:
                self._on_update([s.to_dict() for s in self.list_schedules()])
            except Exception:
                pass

    def create(
        self,
        name: str,
        goal: str,
        *,
        schedule_type: str,
        schedule_expr: str,
        tz_name: str = "UTC",
        max_retries: int = 1,
        allow_overlap: bool = False,
        permission_scope: str = "read_only",
        now_utc: datetime | None = None,
    ) -> ScheduleRecord:
        if not name.strip() or not goal.strip():
            raise ValueError("Schedule name and goal must not be empty.")
        # Scheduled jobs may never request privileged escalation silently.
        scope = permission_scope.strip().lower()
        if scope not in ("read_only", "standard"):
            raise ValueError("Scheduled permission_scope must be 'read_only' or 'standard'.")
        now = now_utc or datetime.now(timezone.utc)
        next_dt = compute_next_run(schedule_type, schedule_expr, tz_name=tz_name, now_utc=now)
        sid = f"sch-{uuid.uuid4().hex[:8]}"
        now_s = now.isoformat(timespec="seconds")
        next_s = next_dt.isoformat(timespec="seconds") if next_dt else None
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO schedules (
                    schedule_id, name, goal, schedule_type, schedule_expr, timezone,
                    status, next_run_at, max_retries, allow_overlap, permission_scope,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'active', ?, ?, ?, ?, ?, ?)
                """,
                (sid, name.strip()[:120], goal.strip()[:1000], schedule_type.strip().lower(),
                 schedule_expr.strip(), tz_name, next_s, max(0, int(max_retries)),
                 1 if allow_overlap else 0, scope, now_s, now_s),
            )
            row = conn.execute("SELECT * FROM schedules WHERE schedule_id = ?", (sid,)).fetchone()
        rec = self._row_to_rec(row)
        self._notify()
        return rec

    def list_schedules(self, *, status: str | None = None) -> list[ScheduleRecord]:
        with self._lock, self._connect() as conn:
            if status:
                rows = conn.execute(
                    "SELECT * FROM schedules WHERE status = ? ORDER BY created_at DESC", (status,)
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM schedules ORDER BY created_at DESC").fetchall()
        return [self._row_to_rec(r) for r in rows]

    def get(self, schedule_id: str) -> ScheduleRecord | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM schedules WHERE schedule_id = ?", (schedule_id,)).fetchone()
        return self._row_to_rec(row) if row else None

    def cancel(self, schedule_id: str) -> bool:
        now_s = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "UPDATE schedules SET status = 'cancelled', next_run_at = NULL, updated_at = ? WHERE schedule_id = ? AND status = 'active'",
                (now_s, schedule_id),
            )
            changed = cur.rowcount > 0
        if changed:
            self._notify()
        return changed

    def history(self, schedule_id: str | None = None, *, limit: int = 20) -> list[dict[str, Any]]:
        lim = max(1, min(100, int(limit)))
        with self._lock, self._connect() as conn:
            if schedule_id:
                rows = conn.execute(
                    "SELECT * FROM schedule_runs WHERE schedule_id = ? ORDER BY run_id DESC LIMIT ?",
                    (schedule_id, lim),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM schedule_runs ORDER BY run_id DESC LIMIT ?", (lim,)).fetchall()
        return [dict(r) for r in rows]

    def tick(self, *, now_utc: datetime | None = None) -> list[dict[str, Any]]:
        """Execute all currently due schedules once (idempotent via UNIQUE run_key)."""
        now = now_utc or datetime.now(timezone.utc)
        now_s = now.isoformat(timespec="seconds")
        with self._lock, self._connect() as conn:
            due_rows = conn.execute(
                "SELECT * FROM schedules WHERE status = 'active' AND next_run_at IS NOT NULL AND next_run_at <= ?",
                (now_s,),
            ).fetchall()

        results: list[dict[str, Any]] = []
        for row in due_rows:
            rec = self._row_to_rec(row)
            if not rec.allow_overlap:
                with self._lock:
                    if rec.schedule_id in self._in_flight:
                        continue
                    self._in_flight.add(rec.schedule_id)
            run_key = f"{rec.schedule_id}:{rec.next_run_at}"
            try:
                # Duplicate-execution protection across restarts!
                with self._lock, self._connect() as conn:
                    exists = conn.execute("SELECT 1 FROM schedule_runs WHERE run_key = ?", (run_key,)).fetchone()
                    if exists is not None:
                        continue
                    conn.execute(
                        "INSERT INTO schedule_runs (schedule_id, run_key, status, attempt, started_at) VALUES (?, ?, 'running', 1, ?)",
                        (rec.schedule_id, run_key, now_s),
                    )

                ok = False
                summary = ""
                err: str | None = None
                attempt = 0
                for attempt in range(1, rec.max_retries + 2):
                    try:
                        ok, summary, task_id = self._dispatch_fn(rec)
                        err = None if ok else summary
                    except Exception as exc:
                        ok, summary, task_id, err = False, str(exc), None, str(exc)
                    if ok:
                        break

                fin_s = datetime.now(timezone.utc).isoformat(timespec="seconds")
                next_dt = (
                    None
                    if rec.schedule_type == "once"
                    else compute_next_run(rec.schedule_type, rec.schedule_expr, tz_name=rec.timezone, now_utc=now)
                )
                new_status = "completed" if rec.schedule_type == "once" else "active"
                with self._lock, self._connect() as conn:
                    conn.execute(
                        "UPDATE schedule_runs SET task_id=?, status=?, attempt=?, summary=?, error=?, finished_at=? WHERE run_key=?",
                        (task_id, "succeeded" if ok else "failed", attempt, summary[:300], err, fin_s, run_key),
                    )
                    conn.execute(
                        "UPDATE schedules SET status=?, next_run_at=?, last_run_at=?, last_run_key=?, run_count=run_count+1, updated_at=? WHERE schedule_id=?",
                        (new_status, next_dt.isoformat(timespec="seconds") if next_dt else None, fin_s, run_key, fin_s, rec.schedule_id),
                    )
                if self.audit_store is not None:
                    self.audit_store.record_safely(
                        tool_name="scheduler",
                        action_name=f"schedule_{rec.schedule_type}",
                        category="scheduler",
                        target=rec.schedule_id,
                        approval_status="scoped:" + rec.permission_scope,
                        status=AuditStatus.SUCCEEDED if ok else AuditStatus.FAILED,
                        summary=f"{rec.name}: {summary[:160]}",
                        failure_reason=err,
                    )
                results.append({"schedule_id": rec.schedule_id, "ok": ok, "run_key": run_key, "summary": summary, "attempt": attempt})
            finally:
                with self._lock:
                    self._in_flight.discard(rec.schedule_id)
        if results:
            self._notify()
        return results

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="jarvis-scheduler", daemon=True)
        self._thread.start()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception as exc:
                logger.warning("Scheduler tick error: %s", exc)
            self._stop.wait(self.poll_seconds)

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None


def register_scheduler_tools(
    registry: ToolRegistry,
    scheduler: TaskScheduler,
    *,
    default_timezone: str = "UTC",
) -> None:
    """Expose persistent scheduling primitives to the agent."""

    def _create(args: dict[str, Any]) -> ToolExecutionResult:
        try:
            rec = scheduler.create(
                str(args["name"]),
                str(args["goal"]),
                schedule_type=str(args["schedule_type"]),
                schedule_expr=str(args["schedule_expr"]),
                tz_name=str(args.get("timezone") or default_timezone or "UTC"),
                max_retries=int(args.get("max_retries", 1)),
                allow_overlap=bool(args.get("allow_overlap", False)),
                permission_scope=str(args.get("permission_scope") or "read_only"),
            )
        except (ValueError, KeyError) as exc:
            return ToolExecutionResult(ok=False, tool="schedule_create", error=str(exc))
        return ToolExecutionResult(ok=True, tool="schedule_create", data=rec.to_dict())

    def _list(args: dict[str, Any]) -> ToolExecutionResult:
        items = scheduler.list_schedules(status=args.get("status"))
        return ToolExecutionResult(ok=True, tool="schedule_list", data={"count": len(items), "schedules": [i.to_dict() for i in items]})

    def _cancel(args: dict[str, Any]) -> ToolExecutionResult:
        sid = str(args["schedule_id"])
        ok = scheduler.cancel(sid)
        return ToolExecutionResult(ok=ok, tool="schedule_cancel", data={"schedule_id": sid, "cancelled": ok}, error=None if ok else f"Active schedule '{sid}' not found.")

    def _history(args: dict[str, Any]) -> ToolExecutionResult:
        rows = scheduler.history(args.get("schedule_id"), limit=int(args.get("limit", 20)))
        return ToolExecutionResult(ok=True, tool="schedule_history", data={"count": len(rows), "runs": rows})

    registry.register(ToolSpec(name="schedule_create", description="Create a persistent one-time, interval (seconds), or 5-field cron scheduled task.", parameters={"type": "object", "required": ["name", "goal", "schedule_type", "schedule_expr"], "properties": {"name": {"type": "string"}, "goal": {"type": "string"}, "schedule_type": {"type": "string", "enum": ["once", "interval", "cron"]}, "schedule_expr": {"type": "string"}, "timezone": {"type": "string"}, "max_retries": {"type": "integer"}, "permission_scope": {"type": "string", "enum": ["read_only", "standard"]}}}, category="action"), _create, is_action=True)
    registry.register(ToolSpec(name="schedule_list", description="List persistent scheduled/recurring tasks and next-run times.", parameters={"type": "object", "properties": {"status": {"type": "string"}}}, category="observe"), _list, is_action=False)
    registry.register(ToolSpec(name="schedule_cancel", description="Cancel an active scheduled task.", parameters={"type": "object", "required": ["schedule_id"], "properties": {"schedule_id": {"type": "string"}}}, category="action"), _cancel, is_action=True)
    registry.register(ToolSpec(name="schedule_history", description="Inspect execution history of scheduled jobs.", parameters={"type": "object", "properties": {"schedule_id": {"type": "string"}, "limit": {"type": "integer"}}}, category="observe"), _history, is_action=False)
