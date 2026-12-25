"""SQLite persistence for monitors, execution history, events, and notifications."""

from __future__ import annotations

import contextlib
import hashlib
import json
import sqlite3
import threading
import uuid
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from src.audit.redactor import detect_sensitive, redact_audit_text

from .models import (
    EventSeverity,
    MonitorDefinition,
    MonitorEvent,
    MonitorStatus,
    NotificationRecord,
    utc_now_iso,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MONITORS_DB_PATH = PROJECT_ROOT / "config" / "monitors.db"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS monitors (
    monitor_id          TEXT PRIMARY KEY,
    name                TEXT NOT NULL,
    description         TEXT NOT NULL DEFAULT '',
    resource            TEXT NOT NULL,
    monitor_type        TEXT NOT NULL,
    purpose             TEXT NOT NULL DEFAULT 'observe',
    resource_key        TEXT NOT NULL,
    config_json         TEXT NOT NULL DEFAULT '{}',
    interval_seconds    INTEGER NOT NULL DEFAULT 300,
    status              TEXT NOT NULL DEFAULT 'active',
    permission_scope    TEXT NOT NULL DEFAULT 'read_only',
    notif_policy_json   TEXT NOT NULL DEFAULT '{}',
    last_run_at         TEXT,
    last_success_at     TEXT,
    next_run_at         TEXT,
    last_state_json     TEXT NOT NULL DEFAULT '{}',
    consecutive_errors  INTEGER NOT NULL DEFAULT 0,
    last_error          TEXT,
    backoff_until       TEXT,
    created_at          TEXT NOT NULL,
    updated_at          TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS monitor_runs (
    run_id       INTEGER PRIMARY KEY AUTOINCREMENT,
    monitor_id   TEXT NOT NULL,
    status       TEXT NOT NULL,
    duration_ms  REAL NOT NULL DEFAULT 0.0,
    attempt      INTEGER NOT NULL DEFAULT 1,
    events_count INTEGER NOT NULL DEFAULT 0,
    summary      TEXT NOT NULL DEFAULT '',
    error        TEXT,
    started_at   TEXT NOT NULL,
    finished_at  TEXT
);

CREATE TABLE IF NOT EXISTS events (
    event_id        TEXT PRIMARY KEY,
    monitor_id      TEXT NOT NULL,
    source          TEXT NOT NULL,
    resource        TEXT NOT NULL,
    event_type      TEXT NOT NULL,
    timestamp       TEXT NOT NULL,
    prev_state_json TEXT NOT NULL DEFAULT '{}',
    new_state_json  TEXT NOT NULL DEFAULT '{}',
    severity        TEXT NOT NULL,
    summary         TEXT NOT NULL,
    evidence        TEXT NOT NULL DEFAULT '',
    source_ref      TEXT NOT NULL DEFAULT '',
    dedupe_key      TEXT NOT NULL UNIQUE,
    suppressed      INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS notifications (
    notification_id   TEXT PRIMARY KEY,
    event_id          TEXT NOT NULL,
    monitor_id        TEXT NOT NULL,
    severity          TEXT NOT NULL,
    title             TEXT NOT NULL,
    body              TEXT NOT NULL,
    channels_json     TEXT NOT NULL DEFAULT '[]',
    delivered         INTEGER NOT NULL DEFAULT 0,
    suppressed_reason TEXT,
    group_key         TEXT NOT NULL,
    group_count       INTEGER NOT NULL DEFAULT 1,
    timestamp         TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS notification_prefs (
    id                 INTEGER PRIMARY KEY CHECK (id = 1),
    enabled_channels   TEXT NOT NULL DEFAULT '["hud","cli","voice"]',
    min_severity       TEXT NOT NULL DEFAULT 'info',
    quiet_hours_start  TEXT NOT NULL DEFAULT '',
    quiet_hours_end    TEXT NOT NULL DEFAULT '',
    allow_critical_in_quiet INTEGER NOT NULL DEFAULT 1,
    cooldown_seconds   INTEGER NOT NULL DEFAULT 300,
    group_window_seconds INTEGER NOT NULL DEFAULT 60,
    updated_at         TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_monitors_due ON monitors(status, next_run_at);
CREATE INDEX IF NOT EXISTS idx_monitor_runs_mid ON monitor_runs(monitor_id, run_id DESC);
CREATE INDEX IF NOT EXISTS idx_events_ts ON events(timestamp DESC);
CREATE INDEX IF NOT EXISTS idx_events_mid ON events(monitor_id, timestamp DESC);
CREATE INDEX IF NOT EXISTS idx_notifications_ts ON notifications(timestamp DESC);
CREATE INDEX IF NOT EXISTS idx_notifications_group ON notifications(group_key, timestamp DESC);
"""


def _resource_key(monitor_type: str, resource: str, purpose: str) -> str:
    raw = f"{monitor_type.strip().lower()}|{resource.strip().lower()}|{purpose.strip().lower()}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def _safe_json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True)


def _loads_dict(raw: str | None) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except json.JSONDecodeError:
        return {}


class MonitorStore:
    """Thread-safe SQLite store for proactive monitors, events, and notifications."""

    def __init__(
        self,
        db_path: str | Path = DEFAULT_MONITORS_DB_PATH,
        *,
        secrets: tuple[str, ...] = (),
    ) -> None:
        self.db_path = Path(db_path)
        self._secrets = secrets
        self._lock = threading.Lock()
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
            row = conn.execute("SELECT id FROM notification_prefs WHERE id = 1").fetchone()
            if row is None:
                conn.execute(
                    "INSERT INTO notification_prefs (id, updated_at) VALUES (1, ?)",
                    (utc_now_iso(),),
                )

    def _reject_secrets(self, text: str, label: str) -> None:
        reason = detect_sensitive(text, extra_secrets=self._secrets)
        if reason is not None:
            raise ValueError(f"Refusing to persist sensitive data in {label}: {reason}")

    def _redact(self, text: str | None) -> str | None:
        if text is None:
            return None
        return redact_audit_text(text, extra_secrets=self._secrets)

    def _row_to_monitor(self, r: sqlite3.Row) -> MonitorDefinition:
        return MonitorDefinition(
            monitor_id=str(r["monitor_id"]),
            name=str(r["name"]),
            description=str(r["description"]),
            resource=str(r["resource"]),
            monitor_type=str(r["monitor_type"]),
            purpose=str(r["purpose"]),
            config=_loads_dict(r["config_json"]),
            interval_seconds=int(r["interval_seconds"]),
            status=str(r["status"]),
            permission_scope=str(r["permission_scope"]),
            notification_policy=_loads_dict(r["notif_policy_json"]),
            last_run_at=r["last_run_at"],
            last_success_at=r["last_success_at"],
            next_run_at=r["next_run_at"],
            last_state=_loads_dict(r["last_state_json"]),
            consecutive_errors=int(r["consecutive_errors"]),
            last_error=r["last_error"],
            backoff_until=r["backoff_until"],
            created_at=str(r["created_at"]),
            updated_at=str(r["updated_at"]),
        )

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
        now_utc: datetime | None = None,
    ) -> MonitorDefinition:
        clean_name = name.strip()[:120]
        clean_res = resource.strip()[:500]
        clean_type = monitor_type.strip().lower()
        clean_purpose = (purpose or "observe").strip().lower()[:80]
        if not clean_name or not clean_res:
            raise ValueError("Monitor name and resource are required.")
        if permission_scope not in ("read_only", "standard"):
            raise ValueError("permission_scope must be 'read_only' or 'standard'.")
        eff_interval = max(10, int(interval_seconds))
        cfg = dict(config or {})
        pol = dict(notification_policy or {})

        self._reject_secrets(clean_name, "monitor name")
        self._reject_secrets(clean_res, "monitor resource")
        self._reject_secrets(description, "monitor description")
        self._reject_secrets(_safe_json(cfg), "monitor config")

        rkey = _resource_key(clean_type, clean_res, clean_purpose)
        now = now_utc or datetime.now(timezone.utc)
        now_s = now.isoformat(timespec="seconds")
        # Due immediately on creation so first baseline observation happens cleanly.
        next_s = now_s
        mid = f"mon-{uuid.uuid4().hex[:8]}"

        with self._lock, self._connect() as conn:
            if not allow_duplicate:
                dup = conn.execute(
                    "SELECT monitor_id, name FROM monitors WHERE resource_key = ?",
                    (rkey,),
                ).fetchone()
                if dup is not None:
                    raise ValueError(
                        f"Duplicate monitor already exists for this resource and purpose: "
                        f"{dup['monitor_id']} ({dup['name']}). Set allow_duplicate=true to override."
                    )
            conn.execute(
                """
                INSERT INTO monitors (
                    monitor_id, name, description, resource, monitor_type, purpose, resource_key,
                    config_json, interval_seconds, status, permission_scope, notif_policy_json,
                    next_run_at, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, ?, ?, ?)
                """,
                (
                    mid,
                    clean_name,
                    description.strip()[:400],
                    clean_res,
                    clean_type,
                    clean_purpose,
                    rkey,
                    _safe_json(cfg),
                    eff_interval,
                    permission_scope,
                    _safe_json(pol),
                    next_s,
                    now_s,
                    now_s,
                ),
            )
            row = conn.execute("SELECT * FROM monitors WHERE monitor_id = ?", (mid,)).fetchone()
        assert row is not None
        return self._row_to_monitor(row)

    def get_monitor(self, monitor_id: str) -> MonitorDefinition | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM monitors WHERE monitor_id = ?", (monitor_id,)).fetchone()
        return self._row_to_monitor(row) if row else None

    def list_monitors(self, *, status: str | None = None, monitor_type: str | None = None) -> list[MonitorDefinition]:
        clauses: list[str] = []
        params: list[Any] = []
        if status:
            clauses.append("status = ?")
            params.append(status.strip().lower())
        if monitor_type:
            clauses.append("monitor_type = ?")
            params.append(monitor_type.strip().lower())
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._lock, self._connect() as conn:
            rows = conn.execute(f"SELECT * FROM monitors {where} ORDER BY created_at DESC", params).fetchall()
        return [self._row_to_monitor(r) for r in rows]

    def due_monitors(self, now_utc: datetime | None = None) -> list[MonitorDefinition]:
        now_s = (now_utc or datetime.now(timezone.utc)).isoformat(timespec="seconds")
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM monitors
                WHERE status IN ('active', 'error')
                  AND (next_run_at IS NULL OR next_run_at <= ?)
                  AND (backoff_until IS NULL OR backoff_until <= ?)
                ORDER BY COALESCE(next_run_at, created_at) ASC
                """,
                (now_s, now_s),
            ).fetchall()
        return [self._row_to_monitor(r) for r in rows]

    def update_monitor(
        self,
        monitor_id: str,
        *,
        name: str | None = None,
        description: str | None = None,
        config: dict[str, Any] | None = None,
        interval_seconds: int | None = None,
        status: str | None = None,
        notification_policy: dict[str, Any] | None = None,
        permission_scope: str | None = None,
    ) -> MonitorDefinition | None:
        current = self.get_monitor(monitor_id)
        if current is None:
            return None
        new_name = (name.strip()[:120] if name is not None else current.name)
        new_desc = (description.strip()[:400] if description is not None else current.description)
        new_cfg = dict(config) if config is not None else dict(current.config)
        new_pol = dict(notification_policy) if notification_policy is not None else dict(current.notification_policy)
        new_int = max(10, int(interval_seconds)) if interval_seconds is not None else current.interval_seconds
        new_status = status.strip().lower() if status is not None else current.status
        if new_status not in {s.value for s in MonitorStatus}:
            raise ValueError(f"Invalid monitor status '{new_status}'.")
        new_scope = permission_scope.strip().lower() if permission_scope is not None else current.permission_scope
        if new_scope not in ("read_only", "standard"):
            raise ValueError("permission_scope must be 'read_only' or 'standard'.")

        self._reject_secrets(new_name, "monitor name")
        self._reject_secrets(new_desc, "monitor description")
        self._reject_secrets(_safe_json(new_cfg), "monitor config")

        now_s = utc_now_iso()
        next_s = None if new_status == MonitorStatus.PAUSED.value else (current.next_run_at or now_s)
        backoff_s = None if new_status == MonitorStatus.ACTIVE.value and status is not None else current.backoff_until
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                UPDATE monitors
                SET name=?, description=?, config_json=?, interval_seconds=?, status=?,
                    permission_scope=?, notif_policy_json=?, next_run_at=?, backoff_until=?, updated_at=?
                WHERE monitor_id=?
                """,
                (
                    new_name, new_desc, _safe_json(new_cfg), new_int, new_status,
                    new_scope, _safe_json(new_pol), next_s, backoff_s, now_s, monitor_id,
                ),
            )
            row = conn.execute("SELECT * FROM monitors WHERE monitor_id = ?", (monitor_id,)).fetchone()
        return self._row_to_monitor(row) if row else None

    def delete_monitor(self, monitor_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM monitors WHERE monitor_id = ?", (monitor_id,))
            return cur.rowcount > 0

    def record_run(
        self,
        monitor_id: str,
        *,
        status: str,
        duration_ms: float,
        attempt: int,
        events_count: int,
        summary: str,
        error: str | None,
        started_at: str,
        finished_at: str,
        new_state: dict[str, Any] | None = None,
        next_run_at: str | None = None,
        backoff_until: str | None = None,
        consecutive_errors: int = 0,
        monitor_status: str | None = None,
        succeeded: bool = False,
    ) -> None:
        clean_summary = (self._redact(summary) or "")[:400]
        clean_err = (self._redact(error)[:400] if error else None)
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO monitor_runs (
                    monitor_id, status, duration_ms, attempt, events_count, summary, error, started_at, finished_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (monitor_id, status, round(float(duration_ms), 2), int(attempt), int(events_count),
                 clean_summary, clean_err, started_at, finished_at),
            )
            fields = [
                "last_run_at=?",
                "next_run_at=?",
                "backoff_until=?",
                "consecutive_errors=?",
                "last_error=?",
                "updated_at=?",
            ]
            params: list[Any] = [
                finished_at, next_run_at, backoff_until, int(consecutive_errors), clean_err, finished_at
            ]
            if succeeded:
                fields.append("last_success_at=?")
                params.append(finished_at)
            if new_state is not None:
                fields.append("last_state_json=?")
                params.append(_safe_json(new_state))
            if monitor_status is not None:
                fields.append("status=?")
                params.append(monitor_status)
            params.append(monitor_id)
            conn.execute(f"UPDATE monitors SET {', '.join(fields)} WHERE monitor_id=?", params)

    def history(self, monitor_id: str | None = None, *, limit: int = 30) -> list[dict[str, Any]]:
        lim = max(1, min(100, int(limit)))
        with self._lock, self._connect() as conn:
            if monitor_id:
                rows = conn.execute(
                    "SELECT * FROM monitor_runs WHERE monitor_id = ? ORDER BY run_id DESC LIMIT ?",
                    (monitor_id, lim),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM monitor_runs ORDER BY run_id DESC LIMIT ?",
                    (lim,),
                ).fetchall()
        return [dict(r) for r in rows]

    def record_event(self, event: MonitorEvent) -> tuple[MonitorEvent | None, bool]:
        """Persist event with UNIQUE dedupe_key. Returns (event, True) if new, (None, False) if duplicate."""
        clean_summary = (self._redact(event.summary) or "")[:500]
        clean_ev = (self._redact(event.evidence) or "")[:4000]
        try:
            with self._lock, self._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO events (
                        event_id, monitor_id, source, resource, event_type, timestamp,
                        prev_state_json, new_state_json, severity, summary, evidence,
                        source_ref, dedupe_key, suppressed
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        event.event_id, event.monitor_id, event.source, event.resource,
                        event.event_type, event.timestamp, _safe_json(event.previous_state),
                        _safe_json(event.new_state), event.severity, clean_summary,
                        clean_ev, event.source_ref, event.dedupe_key, 1 if event.suppressed else 0,
                    ),
                )
        except sqlite3.IntegrityError:
            return None, False
        return MonitorEvent(
            event_id=event.event_id,
            monitor_id=event.monitor_id,
            source=event.source,
            resource=event.resource,
            event_type=event.event_type,
            timestamp=event.timestamp,
            previous_state=event.previous_state,
            new_state=event.new_state,
            severity=event.severity,
            summary=clean_summary,
            evidence=clean_ev,
            source_ref=event.source_ref,
            dedupe_key=event.dedupe_key,
            suppressed=event.suppressed,
        ), True

    def list_events(
        self,
        *,
        monitor_id: str | None = None,
        severity: str | None = None,
        event_type: str | None = None,
        limit: int = 40,
    ) -> list[MonitorEvent]:
        clauses: list[str] = []
        params: list[Any] = []
        if monitor_id:
            clauses.append("monitor_id = ?")
            params.append(monitor_id)
        if severity:
            clauses.append("severity = ?")
            params.append(severity.strip().lower())
        if event_type:
            clauses.append("event_type = ?")
            params.append(event_type.strip().lower())
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        lim = max(1, min(200, int(limit)))
        params.append(lim)
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM events {where} ORDER BY timestamp DESC LIMIT ?",
                params,
            ).fetchall()
        return [
            MonitorEvent(
                event_id=str(r["event_id"]),
                monitor_id=str(r["monitor_id"]),
                source=str(r["source"]),
                resource=str(r["resource"]),
                event_type=str(r["event_type"]),
                timestamp=str(r["timestamp"]),
                previous_state=_loads_dict(r["prev_state_json"]),
                new_state=_loads_dict(r["new_state_json"]),
                severity=str(r["severity"]),
                summary=str(r["summary"]),
                evidence=str(r["evidence"]),
                source_ref=str(r["source_ref"]),
                dedupe_key=str(r["dedupe_key"]),
                suppressed=bool(r["suppressed"]),
            )
            for r in rows
        ]

    def get_notification_prefs(self) -> dict[str, Any]:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM notification_prefs WHERE id = 1").fetchone()
        if row is None:
            return {
                "enabled_channels": ["hud", "cli", "voice"],
                "min_severity": "info",
                "quiet_hours_start": "",
                "quiet_hours_end": "",
                "allow_critical_in_quiet": True,
                "cooldown_seconds": 300,
                "group_window_seconds": 60,
            }
        try:
            channels = json.loads(row["enabled_channels"])
        except json.JSONDecodeError:
            channels = ["hud", "cli", "voice"]
        return {
            "enabled_channels": [str(c) for c in channels],
            "min_severity": str(row["min_severity"]),
            "quiet_hours_start": str(row["quiet_hours_start"]),
            "quiet_hours_end": str(row["quiet_hours_end"]),
            "allow_critical_in_quiet": bool(row["allow_critical_in_quiet"]),
            "cooldown_seconds": int(row["cooldown_seconds"]),
            "group_window_seconds": int(row["group_window_seconds"]),
            "updated_at": str(row["updated_at"]),
        }

    def update_notification_prefs(self, updates: dict[str, Any]) -> dict[str, Any]:
        cur = self.get_notification_prefs()
        channels = updates.get("enabled_channels", cur["enabled_channels"])
        min_sev = str(updates.get("min_severity", cur["min_severity"])).strip().lower()
        if min_sev not in {s.value for s in EventSeverity}:
            raise ValueError(f"Invalid min_severity '{min_sev}'.")
        qh_start = str(updates.get("quiet_hours_start", cur["quiet_hours_start"])).strip()
        qh_end = str(updates.get("quiet_hours_end", cur["quiet_hours_end"])).strip()
        allow_crit = bool(updates.get("allow_critical_in_quiet", cur["allow_critical_in_quiet"]))
        cooldown = max(0, int(updates.get("cooldown_seconds", cur["cooldown_seconds"])))
        group_win = max(0, int(updates.get("group_window_seconds", cur["group_window_seconds"])))
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                UPDATE notification_prefs
                SET enabled_channels=?, min_severity=?, quiet_hours_start=?, quiet_hours_end=?,
                    allow_critical_in_quiet=?, cooldown_seconds=?, group_window_seconds=?, updated_at=?
                WHERE id = 1
                """,
                (json.dumps(list(channels)), min_sev, qh_start, qh_end, 1 if allow_crit else 0, cooldown, group_win, utc_now_iso()),
            )
        return self.get_notification_prefs()

    def last_notification_for_group(self, group_key: str) -> NotificationRecord | None:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM notifications WHERE group_key = ? AND delivered = 1 ORDER BY timestamp DESC LIMIT 1",
                (group_key,),
            ).fetchone()
        return self._row_to_notification(row) if row else None

    def record_notification(self, rec: NotificationRecord) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO notifications (
                    notification_id, event_id, monitor_id, severity, title, body,
                    channels_json, delivered, suppressed_reason, group_key, group_count, timestamp
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    rec.notification_id, rec.event_id, rec.monitor_id, rec.severity,
                    (self._redact(rec.title) or "")[:200],
                    (self._redact(rec.body) or "")[:800],
                    json.dumps(list(rec.channels)),
                    1 if rec.delivered else 0,
                    rec.suppressed_reason,
                    rec.group_key,
                    int(rec.group_count),
                    rec.timestamp,
                ),
            )

    def list_notifications(self, *, limit: int = 30, delivered_only: bool = False) -> list[NotificationRecord]:
        lim = max(1, min(200, int(limit)))
        where = "WHERE delivered = 1" if delivered_only else ""
        with self._lock, self._connect() as conn:
            rows = conn.execute(f"SELECT * FROM notifications {where} ORDER BY timestamp DESC LIMIT ?", (lim,)).fetchall()
        return [self._row_to_notification(r) for r in rows]

    def _row_to_notification(self, r: sqlite3.Row) -> NotificationRecord:
        try:
            chs = tuple(str(c) for c in json.loads(r["channels_json"]))
        except json.JSONDecodeError:
            chs = ()
        return NotificationRecord(
            notification_id=str(r["notification_id"]),
            event_id=str(r["event_id"]),
            monitor_id=str(r["monitor_id"]),
            severity=str(r["severity"]),
            title=str(r["title"]),
            body=str(r["body"]),
            channels=chs,
            delivered=bool(r["delivered"]),
            suppressed_reason=r["suppressed_reason"],
            group_key=str(r["group_key"]),
            group_count=int(r["group_count"]),
            timestamp=str(r["timestamp"]),
        )
