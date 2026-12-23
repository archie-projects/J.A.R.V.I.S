"""Data models and exceptions for J.A.R.V.I.S. persistent memory."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any


class MemoryCategory(str, Enum):
    """Supported long-term memory categories."""

    PREFERENCE = "preference"
    FACT = "fact"
    PROJECT = "project"
    DECISION = "decision"
    CONTEXT = "context"
    EXPLICIT = "explicit"


class MemorySecurityError(ValueError):
    """Raised when memory content appears to hold secrets or credentials."""


@dataclass(frozen=True)
class MemoryRecord:
    """Single persisted memory entry (strictly separate from conversation history)."""

    id: int
    content: str
    category: str
    tags: tuple[str, ...]
    project: str
    importance: int
    confidence: float
    source: str
    created_at: str
    updated_at: str
    expires_at: str | None
    content_hash: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "content": self.content,
            "category": self.category,
            "tags": list(self.tags),
            "project": self.project,
            "importance": self.importance,
            "confidence": self.confidence,
            "source": self.source,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "expires_at": self.expires_at,
        }
