"""Append-only SQLite action and safety audit log."""

from __future__ import annotations

import contextlib
import json
import logging
import sqlite3
import threading
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .models import AuditEntry, AuditStatus
from .redactor import redact_audit_text, sanitize_for_audit

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_AUDIT_DB_PATH = PROJECT_ROOT / "config" / "audit.db"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS audit_events (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp       TEXT    NOT NULL,
    tool_name       TEXT    NOT NULL,
    action_name     TEXT    NOT NULL,
    category        TEXT    NOT NULL,
    target          TEXT    NOT NULL DEFAULT '',
    approval_status TEXT    NOT NULL DEFAULT 'not_required',
    status          TEXT    NOT NULL,
    duration_ms     REAL    NOT NULL DEFAULT 0.0,
    summary         TEXT    NOT NULL DEFAULT '',
    failure_reason  TEXT,
    metadata_json   TEXT    NOT NULL DEFAULT '{}'
);

CREATE INDEX IF NOT EXISTS idx_audit_timestamp       ON audit_events (timestamp DESC);
CREATE INDEX IF NOT EXISTS idx_audit_action_name     ON audit_events (action_name);
CREATE INDEX IF NOT EXISTS idx_audit_status          ON audit_events (status);
CREATE INDEX IF NOT EXISTS idx_audit_approval_status ON audit_events (approval_status);
"""


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class AuditStore:
    """Thread-safe, append-only SQLite audit log with automatic secret redaction."""

    def __init__(
        self,
        db_path: str | Path = DEFAULT_AUDIT_DB_PATH,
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
        with self._lock:
            with self._connect() as conn:
                conn.executescript(_SCHEMA)

    def _row_to_entry(self, row: sqlite3.Row) -> AuditEntry:
        try:
            metadata = json.loads(row["metadata_json"])
            if not isinstance(metadata, dict):
                metadata = {}
        except json.JSONDecodeError:
            metadata = {}
        return AuditEntry(
            id=int(row["id"]),
            timestamp=str(row["timestamp"]),
            tool_name=str(row["tool_name"]),
            action_name=str(row["action_name"]),
            category=str(row["category"]),
            target=str(row["target"]),
            approval_status=str(row["approval_status"]),
            status=str(row["status"]),
            duration_ms=float(row["duration_ms"]),
            summary=str(row["summary"]),
            failure_reason=row["failure_reason"],
            metadata=metadata,
        )

    def record(
        self,
        *,
        tool_name: str,
        action_name: str = "",
        category: str = "general",
        target: str = "",
        approval_status: str = "not_required",
        status: AuditStatus | str = AuditStatus.SUCCEEDED,
        duration_ms: float = 0.0,
        summary: str = "",
        failure_reason: str | None = None,
        metadata: dict[str, Any] | None = None,
        timestamp: str | None = None,
    ) -> AuditEntry:
        """Append one sanitized audit record."""
        status_val = status.value if isinstance(status, AuditStatus) else str(status)
        ts = timestamp or _utc_now_iso()
        clean_tool = redact_audit_text(tool_name, extra_secrets=self._secrets, max_len=120)
        clean_action = redact_audit_text(action_name or tool_name, extra_secrets=self._secrets, max_len=120)
        clean_cat = redact_audit_text(category, extra_secrets=self._secrets, max_len=80)
        clean_target = redact_audit_text(target, extra_secrets=self._secrets, max_len=240)
        clean_approval = redact_audit_text(approval_status, extra_secrets=self._secrets, max_len=40)
        clean_summary = redact_audit_text(summary, extra_secrets=self._secrets, max_len=400)
        clean_failure = (
            redact_audit_text(failure_reason, extra_secrets=self._secrets, max_len=400)
            if failure_reason
            else None
        )
        clean_meta = sanitize_for_audit(metadata or {}, extra_secrets=self._secrets)
        meta_json = json.dumps(clean_meta, ensure_ascii=False)

        with self._lock:
            with self._connect() as conn:
                cur = conn.execute(
                    """
                    INSERT INTO audit_events (
                        timestamp, tool_name, action_name, category, target,
                        approval_status, status, duration_ms, summary,
                        failure_reason, metadata_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        ts,
                        clean_tool,
                        clean_action,
                        clean_cat,
                        clean_target,
                        clean_approval,
                        status_val,
                        max(0.0, float(duration_ms)),
                        clean_summary,
                        clean_failure,
                        meta_json,
                    ),
                )
                row_id = int(cur.lastrowid)
                row = conn.execute("SELECT * FROM audit_events WHERE id = ?", (row_id,)).fetchone()
        assert row is not None
        return self._row_to_entry(row)

    def record_safely(self, **kwargs: Any) -> AuditEntry | None:
        """Append an audit entry; swallow DB errors so policy enforcement never breaks."""
        try:
            return self.record(**kwargs)
        except (sqlite3.Error, OSError) as exc:
            logger.warning(
                "Audit log write failed: %s",
                redact_audit_text(str(exc), extra_secrets=self._secrets, max_len=200),
            )
            return None

    def get(self, entry_id: int) -> AuditEntry | None:
        with self._lock:
            with self._connect() as conn:
                row = conn.execute("SELECT * FROM audit_events WHERE id = ?", (int(entry_id),)).fetchone()
        return self._row_to_entry(row) if row else None

    def recent(
        self,
        *,
        limit: int = 20,
        action: str | None = None,
        status: str | None = None,
        approval_status: str | None = None,
        since: str | None = None,
        until: str | None = None,
    ) -> list[AuditEntry]:
        clauses: list[str] = []
        params: list[Any] = []
        if action:
            clauses.append("(action_name = ? OR tool_name = ?)")
            params.extend([action, action])
        if status:
            clauses.append("status = ?")
            params.append(status)
        if approval_status:
            clauses.append("approval_status = ?")
            params.append(approval_status)
        if since:
            clauses.append("timestamp >= ?")
            params.append(since)
        if until:
            clauses.append("timestamp <= ?")
            params.append(until)

        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT * FROM audit_events {where} ORDER BY id DESC LIMIT ?"
        params.append(max(1, min(500, int(limit))))
        with self._lock:
            with self._connect() as conn:
                rows = conn.execute(sql, params).fetchall()
        return [self._row_to_entry(r) for r in rows]

    def count(self) -> int:
        with self._lock:
            with self._connect() as conn:
                row = conn.execute("SELECT COUNT(*) AS cnt FROM audit_events").fetchone()
        return int(row["cnt"]) if row else 0

    def export_json(
        self,
        output_path: str | Path,
        *,
        limit: int = 500,
        action: str | None = None,
        status: str | None = None,
        since: str | None = None,
        until: str | None = None,
    ) -> int:
        """Export sanitized audit records to a JSON report file."""
        entries = self.recent(limit=limit, action=action, status=status, since=since, until=until)
        payload = {
            "exported_at": _utc_now_iso(),
            "count": len(entries),
            "entries": [e.to_dict() for e in entries],
        }
        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        return len(entries)

    def clear(self, *, confirm: bool = False) -> int:
        """Delete all audit records ONLY when explicitly confirmed."""
        if not confirm:
            raise PermissionError("Clearing the audit log requires confirm=True.")
        with self._lock:
            with self._connect() as conn:
                cur = conn.execute("DELETE FROM audit_events")
                return int(cur.rowcount)
