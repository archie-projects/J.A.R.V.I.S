"""Typed state, plan, evidence, and lifecycle models for the general agent runtime."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class TaskStatus(str, Enum):
    """Lifecycle status of an asynchronous agent task."""

    QUEUED = "queued"
    RUNNING = "running"
    PAUSED = "paused"
    WAITING_APPROVAL = "waiting_for_approval"
    INTERRUPTED = "interrupted"
    RESUMABLE = "resumable"
    BLOCKED = "blocked"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    TIMED_OUT = "timed_out"


TERMINAL_TASK_STATUSES: frozenset[TaskStatus] = frozenset({
    TaskStatus.COMPLETED,
    TaskStatus.FAILED,
    TaskStatus.CANCELLED,
    TaskStatus.TIMED_OUT,
})

RESUMABLE_TASK_STATUSES: frozenset[TaskStatus] = frozenset({
    TaskStatus.PAUSED,
    TaskStatus.INTERRUPTED,
    TaskStatus.RESUMABLE,
    TaskStatus.BLOCKED,
})


class VerificationState(str, Enum):
    """Honest outcome classification distinguishing attempts from verified evidence."""

    ATTEMPTED = "attempted"
    EXECUTED = "executed"
    VERIFIED = "verified"
    PARTIALLY_COMPLETED = "partially_completed"
    FAILED = "failed"


@dataclass(frozen=True)
class PlanStep:
    """One structured step in a dynamically generated task plan."""

    index: int
    description: str
    status: str = "pending"  # pending | running | done | failed | skipped | blocked
    tool_hint: str = ""
    evidence: str = ""
    error: str | None = None
    depends_on: tuple[int, ...] = ()
    idempotency_key: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "description": self.description,
            "status": self.status,
            "tool_hint": self.tool_hint,
            "evidence": self.evidence,
            "error": self.error,
            "depends_on": list(self.depends_on),
            "idempotency_key": self.idempotency_key,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "PlanStep":
        raw_deps = data.get("depends_on") or ()
        deps = tuple(int(x) for x in raw_deps if isinstance(x, (int, str)) and str(x).isdigit())
        return cls(
            index=int(data.get("index", 0)),
            description=str(data.get("description") or ""),
            status=str(data.get("status") or "pending"),
            tool_hint=str(data.get("tool_hint") or ""),
            evidence=str(data.get("evidence") or ""),
            error=str(data["error"]) if data.get("error") is not None else None,
            depends_on=deps,
            idempotency_key=str(data.get("idempotency_key") or ""),
        )


@dataclass(frozen=True)
class StepEvidence:
    """Recorded, sanitized evidence produced by executing one tool call."""

    step_number: int
    tool_name: str
    arguments_summary: str
    outcome: VerificationState
    ok: bool
    duration_ms: float = 0.0
    summary: str = ""
    error: str | None = None
    refused: bool = False
    declined: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "step_number": self.step_number,
            "tool_name": self.tool_name,
            "arguments_summary": self.arguments_summary,
            "outcome": self.outcome.value,
            "ok": self.ok,
            "duration_ms": round(self.duration_ms, 2),
            "summary": self.summary,
            "error": self.error,
            "refused": self.refused,
            "declined": self.declined,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "StepEvidence":
        raw_out = str(data.get("outcome") or VerificationState.ATTEMPTED.value)
        try:
            outcome = VerificationState(raw_out)
        except ValueError:
            outcome = VerificationState.ATTEMPTED
        return cls(
            step_number=int(data.get("step_number", 0)),
            tool_name=str(data.get("tool_name") or ""),
            arguments_summary=str(data.get("arguments_summary") or ""),
            outcome=outcome,
            ok=bool(data.get("ok", False)),
            duration_ms=float(data.get("duration_ms", 0.0)),
            summary=str(data.get("summary") or ""),
            error=str(data["error"]) if data.get("error") is not None else None,
            refused=bool(data.get("refused", False)),
            declined=bool(data.get("declined", False)),
        )


@dataclass(frozen=True)
class AgentTask:
    """Immutable snapshot of a background or foreground agent task."""

    task_id: str
    goal: str
    status: TaskStatus = TaskStatus.QUEUED
    progress: float = 0.0
    current_step: str = ""
    plan: tuple[PlanStep, ...] = ()
    evidence: tuple[StepEvidence, ...] = ()
    verification_state: VerificationState = VerificationState.ATTEMPTED
    result_summary: str = ""
    error: str | None = None
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)
    started_at: str | None = None
    finished_at: str | None = None
    steps_used: int = 0
    replan_count: int = 0
    provider: str = ""
    model: str = ""
    parent_task_id: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    executed_mutation_keys: tuple[str, ...] = ()
    recovery_events: tuple[str, ...] = ()
    budget: dict[str, Any] = field(default_factory=dict)
    checkpoint_note: str = ""

    @property
    def is_terminal(self) -> bool:
        return self.status in TERMINAL_TASK_STATUSES

    @property
    def is_resumable(self) -> bool:
        return self.status in RESUMABLE_TASK_STATUSES

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "goal": self.goal,
            "status": self.status.value,
            "progress": round(max(0.0, min(1.0, self.progress)), 3),
            "current_step": self.current_step,
            "plan": [p.to_dict() for p in self.plan],
            "evidence": [e.to_dict() for e in self.evidence],
            "verification_state": self.verification_state.value,
            "result_summary": self.result_summary,
            "error": self.error,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "steps_used": self.steps_used,
            "replan_count": self.replan_count,
            "provider": self.provider,
            "model": self.model,
            "parent_task_id": self.parent_task_id,
            "metadata": self.metadata,
            "executed_mutation_keys": list(self.executed_mutation_keys),
            "recovery_events": list(self.recovery_events),
            "budget": dict(self.budget),
            "checkpoint_note": self.checkpoint_note,
        }

    def brief(self) -> dict[str, Any]:
        """Compact summary suitable for voice responses and HUD task badges."""
        return {
            "task_id": self.task_id,
            "goal": self.goal[:120],
            "status": self.status.value,
            "progress": round(max(0.0, min(1.0, self.progress)), 2),
            "current_step": self.current_step[:120],
            "verification_state": self.verification_state.value,
            "steps_used": self.steps_used,
            "replan_count": self.replan_count,
            "result_summary": self.result_summary[:240],
            "error": self.error[:160] if self.error else None,
            "updated_at": self.updated_at,
            "recovery_events": list(self.recovery_events[-4:]),
            "budget": dict(self.budget),
            "plan_count": len(self.plan),
            "has_uncertain_mutation": bool(self.executed_mutation_keys and self.status == TaskStatus.INTERRUPTED),
            "provider": self.provider,
            "model": self.model,
        }
