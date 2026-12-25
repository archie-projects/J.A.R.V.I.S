"""Data models for J.A.R.V.I.S. proactive monitoring, events, and notifications."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class MonitorStatus(str, Enum):
    ACTIVE = "active"
    PAUSED = "paused"
    ERROR = "error"


class MonitorType(str, Enum):
    FILESYSTEM = "filesystem"
    GIT_REPO = "git_repo"
    WEB_PAGE = "web_page"
    GITHUB_RELEASE = "github_release"
    SYSTEM_HEALTH = "system_health"
    TASK_HEALTH = "task_health"


class EventSeverity(str, Enum):
    INFO = "info"
    WARNING = "warning"
    CRITICAL = "critical"


_SEVERITY_RANK = {
    EventSeverity.INFO.value: 1,
    EventSeverity.WARNING.value: 2,
    EventSeverity.CRITICAL.value: 3,
}


def severity_rank(severity: EventSeverity | str) -> int:
    val = severity.value if isinstance(severity, EventSeverity) else str(severity).strip().lower()
    return _SEVERITY_RANK.get(val, 1)


@dataclass(frozen=True)
class MonitorDefinition:
    monitor_id: str
    name: str
    description: str
    resource: str
    monitor_type: str
    purpose: str
    config: dict[str, Any]
    interval_seconds: int
    status: str
    permission_scope: str
    notification_policy: dict[str, Any]
    last_run_at: str | None
    last_success_at: str | None
    next_run_at: str | None
    last_state: dict[str, Any]
    consecutive_errors: int
    last_error: str | None
    backoff_until: str | None
    created_at: str
    updated_at: str

    def to_dict(self, *, include_state: bool = False) -> dict[str, Any]:
        out: dict[str, Any] = {
            "monitor_id": self.monitor_id,
            "name": self.name,
            "description": self.description,
            "resource": self.resource,
            "monitor_type": self.monitor_type,
            "purpose": self.purpose,
            "config": dict(self.config),
            "interval_seconds": self.interval_seconds,
            "status": self.status,
            "permission_scope": self.permission_scope,
            "notification_policy": dict(self.notification_policy),
            "last_run_at": self.last_run_at,
            "last_success_at": self.last_success_at,
            "next_run_at": self.next_run_at,
            "consecutive_errors": self.consecutive_errors,
            "last_error": self.last_error,
            "backoff_until": self.backoff_until,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }
        if include_state:
            out["last_state"] = dict(self.last_state)
        return out


@dataclass(frozen=True)
class MonitorEvent:
    event_id: str
    monitor_id: str
    source: str
    resource: str
    event_type: str
    timestamp: str
    previous_state: dict[str, Any]
    new_state: dict[str, Any]
    severity: str
    summary: str
    evidence: str
    source_ref: str
    dedupe_key: str
    suppressed: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "event_id": self.event_id,
            "monitor_id": self.monitor_id,
            "source": self.source,
            "resource": self.resource,
            "event_type": self.event_type,
            "timestamp": self.timestamp,
            "previous_state": dict(self.previous_state),
            "new_state": dict(self.new_state),
            "severity": self.severity,
            "summary": self.summary,
            "evidence": self.evidence,
            "source_ref": self.source_ref,
            "dedupe_key": self.dedupe_key,
            "suppressed": self.suppressed,
        }


@dataclass(frozen=True)
class NotificationRecord:
    notification_id: str
    event_id: str
    monitor_id: str
    severity: str
    title: str
    body: str
    channels: tuple[str, ...]
    delivered: bool
    suppressed_reason: str | None
    group_key: str
    group_count: int
    timestamp: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "notification_id": self.notification_id,
            "event_id": self.event_id,
            "monitor_id": self.monitor_id,
            "severity": self.severity,
            "title": self.title,
            "body": self.body,
            "channels": list(self.channels),
            "delivered": self.delivered,
            "suppressed_reason": self.suppressed_reason,
            "group_key": self.group_key,
            "group_count": self.group_count,
            "timestamp": self.timestamp,
        }


@dataclass(frozen=True)
class AdapterResult:
    """Output returned by one monitor adapter poll."""

    ok: bool
    new_state: dict[str, Any] = field(default_factory=dict)
    events: tuple[dict[str, Any], ...] = ()
    error: str | None = None
    unchanged: bool = False
    retry_after_seconds: float | None = None
    summary: str = ""
