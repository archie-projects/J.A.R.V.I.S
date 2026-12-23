"""Explicit memory tools registered into ToolRegistry (never auto-saves turns)."""

from __future__ import annotations

import sqlite3
from typing import Any

from src.brain.models import ToolSpec
from src.memory import MemoryCategory, MemorySecurityError, MemoryStore

from .tools import ToolExecutionResult, ToolRegistry

_VALID_CATEGORIES = [c.value for c in MemoryCategory]


def register_memory_tools(
    registry: ToolRegistry,
    memory_store: MemoryStore,
    *,
    default_project: str = "",
) -> None:
    """Register `memory_search` (observe) and `memory_save` (explicit action)."""

    def _search(args: dict[str, Any]) -> ToolExecutionResult:
        try:
            records = memory_store.search(
                str(args.get("query") or ""),
                category=args.get("category"),
                tags=args.get("tags"),
                project=args.get("project") or None,
                limit=int(args.get("limit", 10)),
            )
        except (sqlite3.Error, ValueError, OSError) as exc:
            return ToolExecutionResult(ok=False, tool="memory_search", error=str(exc))
        return ToolExecutionResult(
            ok=True,
            tool="memory_search",
            data=[r.to_dict() for r in records],
        )

    def _save(args: dict[str, Any]) -> ToolExecutionResult:
        try:
            record = memory_store.add(
                str(args["content"]),
                category=args.get("category") or MemoryCategory.EXPLICIT,
                tags=args.get("tags") or (),
                project=str(args.get("project") or default_project),
                importance=int(args.get("importance", 3)),
                confidence=float(args.get("confidence", 1.0)),
                source="assistant_explicit",
                expires_at=args.get("expires_at"),
            )
        except MemorySecurityError as exc:
            return ToolExecutionResult(
                ok=False,
                tool="memory_save",
                error=str(exc),
                refused=True,
            )
        except (sqlite3.Error, ValueError, OSError) as exc:
            return ToolExecutionResult(ok=False, tool="memory_save", error=str(exc))
        return ToolExecutionResult(
            ok=True,
            tool="memory_save",
            data=record.to_dict(),
        )

    registry.register(
        ToolSpec(
            name="memory_search",
            description="Search explicitly saved persistent memories by keywords, category, tags, or project.",
            parameters={
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "category": {"type": "string", "enum": _VALID_CATEGORIES},
                    "tags": {"type": "array", "items": {"type": "string"}},
                    "project": {"type": "string"},
                    "limit": {"type": "integer"},
                },
            },
            category="observe",
        ),
        _search,
        is_action=False,
    )
    registry.register(
        ToolSpec(
            name="memory_save",
            description=(
                "Explicitly save a durable, non-sensitive fact, preference, or project decision. "
                "Rejects passwords, API keys, tokens, OTPs, private keys, and card numbers."
            ),
            parameters={
                "type": "object",
                "required": ["content"],
                "properties": {
                    "content": {"type": "string"},
                    "category": {"type": "string", "enum": _VALID_CATEGORIES},
                    "tags": {"type": "array", "items": {"type": "string"}},
                    "project": {"type": "string"},
                    "importance": {"type": "integer", "minimum": 1, "maximum": 5},
                    "confidence": {"type": "number", "minimum": 0.0, "maximum": 1.0},
                    "expires_at": {"type": "string"},
                },
            },
            category="action",
        ),
        _save,
        is_action=True,
    )
