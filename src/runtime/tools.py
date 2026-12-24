"""Tool catalogue and structured execution results."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Callable

from src.brain.models import ToolSpec


@dataclass(frozen=True)
class ToolExecutionResult:
    """Structured result passed back to the orchestrator and AI provider."""

    ok: bool
    tool: str
    data: Any = None
    error: str | None = None
    refused: bool = False
    approval_required: bool = False
    declined: bool = False
    duration_ms: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "tool": self.tool,
            "data": self.data,
            "error": self.error,
            "refused": self.refused,
            "approval_required": self.approval_required,
            "declined": self.declined,
            "duration_ms": round(self.duration_ms, 2),
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False)


ToolHandler = Callable[[dict[str, Any]], ToolExecutionResult]


@dataclass(frozen=True)
class RegisteredTool:
    """Registered runtime tool with metadata and callable handler."""

    spec: ToolSpec
    handler: ToolHandler
    is_action: bool = False


class ToolRegistry:
    """Explicit allow-list catalogue of tools the AI may request."""

    def __init__(self) -> None:
        self._tools: dict[str, RegisteredTool] = {}

    def register(
        self,
        spec: ToolSpec,
        handler: ToolHandler,
        *,
        is_action: bool = False,
    ) -> None:
        if not spec.name or not spec.name.strip():
            raise ValueError("Tool name must not be empty.")
        if spec.name in self._tools:
            raise ValueError(f"Tool '{spec.name}' is already registered.")
        self._tools[spec.name] = RegisteredTool(
            spec=spec,
            handler=handler,
            is_action=is_action,
        )

    def get(self, name: str) -> RegisteredTool | None:
        return self._tools.get(name)

    def unregister(self, name: str) -> bool:
        """Remove a registered tool by name; returns True if it existed."""
        return self._tools.pop(name, None) is not None

    def specs(self) -> list[ToolSpec]:
        return [entry.spec for entry in self._tools.values()]

    def names(self) -> list[str]:
        return sorted(self._tools.keys())

    def observe_names(self) -> list[str]:
        return sorted(name for name, t in self._tools.items() if not t.is_action)

    def action_names(self) -> list[str]:
        return sorted(name for name, t in self._tools.items() if t.is_action)

    def __contains__(self, name: object) -> bool:
        return name in self._tools

    def __len__(self) -> int:
        return len(self._tools)
