"""Structured data models for the J.A.R.V.I.S desktop-control layer."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum, IntEnum
from typing import Any


class HypruseExitCode(IntEnum):
    """Documented exit codes returned by the hypruse CLI."""

    OK = 0
    ERROR = 1
    USAGE = 2
    REFUSED = 3
    NO_RESULT = 4


class PolicyDecision(str, Enum):
    """Decision returned by PermissionPolicy before an action executes."""

    ALLOW = "allow"
    REQUIRE_APPROVAL = "require_approval"
    DENY = "deny"


class ActionCategory(str, Enum):
    """High-level categories used by the permission policy."""

    OBSERVE = "observe"
    ORDINARY = "ordinary"
    WINDOW_DESTRUCTIVE = "window_destructive"
    DESTRUCTIVE = "destructive"
    PURCHASE = "purchase"
    SEND_MESSAGE = "send_message"
    CREDENTIAL_ACCESS = "credential_access"
    SYSTEM_CHANGE = "system_change"
    PRIVILEGE_ESCALATION = "privilege_escalation"
    CLIPBOARD = "clipboard"


@dataclass(frozen=True)
class PermissionRequest:
    """Description of an action submitted to PermissionPolicy."""

    action: str
    args: dict[str, Any] = field(default_factory=dict)
    context: str = ""
    category_hint: ActionCategory | None = None
    allow_auth: bool = False
    is_agent_window: bool = False


@dataclass(frozen=True)
class PolicyOutcome:
    """Outcome of evaluating a PermissionRequest."""

    decision: PolicyDecision
    category: ActionCategory
    reason: str


@dataclass(frozen=True)
class DesktopResult:
    """Structured result returned by every observer and action operation."""

    ok: bool
    operation: str
    data: Any = None
    exit_code: int = 0
    error: str | None = None
    refused: bool = False
    approval_required: bool = False
    policy: PolicyOutcome | None = None
    raw_stdout: str = ""
    raw_stderr: str = ""

    def to_dict(self) -> dict[str, Any]:
        """Serialize cleanly for JSON logging or LLM tool responses."""
        return {
            "ok": self.ok,
            "operation": self.operation,
            "data": self.data,
            "exit_code": self.exit_code,
            "error": self.error,
            "refused": self.refused,
            "approval_required": self.approval_required,
            "policy": (
                {
                    "decision": self.policy.decision.value,
                    "category": self.policy.category.value,
                    "reason": self.policy.reason,
                }
                if self.policy
                else None
            ),
        }
