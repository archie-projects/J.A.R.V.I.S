"""Data models for the J.A.R.V.I.S. SQLite action audit log."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any


class AuditStatus(str, Enum):
    """Normalized execution/policy statuses stored in the audit log."""

    ALLOWED = "allowed"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    BLOCKED = "blocked"
    APPROVED = "approved"
    DENIED = "denied"
    DECLINED = "declined"
    TIMEOUT = "timeout"


@dataclass(frozen=True)
class AuditEntry:
    """Immutable view of a single recorded audit event."""

    id: int
    timestamp: str
    tool_name: str
    action_name: str
    category: str
    target: str
    approval_status: str
    status: str
    duration_ms: float
    summary: str
    failure_reason: str | None
    metadata: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "timestamp": self.timestamp,
            "tool_name": self.tool_name,
            "action_name": self.action_name,
            "category": self.category,
            "target": self.target,
            "approval_status": self.approval_status,
            "status": self.status,
            "duration_ms": round(self.duration_ms, 2),
            "summary": self.summary,
            "failure_reason": self.failure_reason,
            "metadata": self.metadata,
        }
