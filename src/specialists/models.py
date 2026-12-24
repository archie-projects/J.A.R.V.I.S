"""Data models for scoped specialist agents and verified delegation outcomes."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class SpecialistProfile:
    """Defines a scoped specialist role that reuses the central AgentLoop."""

    name: str
    description: str
    system_prompt: str
    allowed_tool_prefixes: tuple[str, ...] = ()
    allowed_tools: frozenset[str] = field(default_factory=frozenset)
    max_steps: int = 8
    timeout_seconds: float = 90.0
    read_only_only: bool = False

    def allows_tool(self, tool_name: str, *, is_action: bool) -> bool:
        """Strictly narrow (never expand) what a specialist may invoke."""
        # Specialists may never recursively spawn other specialists or delete tasks.
        if tool_name in ("specialist_delegate", "task_cancel"):
            return False
        if self.read_only_only and is_action:
            return False
        if self.allowed_tools and tool_name in self.allowed_tools:
            return True
        if self.allowed_tool_prefixes and any(tool_name.startswith(p) for p in self.allowed_tool_prefixes):
            return True
        return not (self.allowed_tools or self.allowed_tool_prefixes)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "allowed_tool_prefixes": list(self.allowed_tool_prefixes),
            "allowed_tools": sorted(self.allowed_tools),
            "max_steps": self.max_steps,
            "timeout_seconds": self.timeout_seconds,
            "read_only_only": self.read_only_only,
        }


@dataclass(frozen=True)
class DelegationResult:
    """Untrusted-framed structured output returned by a specialist to the main agent."""

    ok: bool
    specialist: str
    goal: str
    status: str
    verification_state: str
    summary: str
    evidence_count: int
    steps_used: int
    duration_ms: float
    tools_exposed: tuple[str, ...] = ()
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "specialist": self.specialist,
            "goal": self.goal,
            "status": self.status,
            "verification_state": self.verification_state,
            "summary": self.summary,
            "evidence_count": self.evidence_count,
            "steps_used": self.steps_used,
            "duration_ms": round(self.duration_ms, 2),
            "tools_exposed": list(self.tools_exposed),
            "error": self.error,
        }
