"""Data models and exceptions for J.A.R.V.I.S. persistent memory (Milestone F upgraded)."""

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
    TASK_OUTCOME = "task_outcome"
    ENVIRONMENT = "environment"
    VERIFIED_KNOWLEDGE = "verified_knowledge"
    TEMPORARY = "temporary"


class MemoryProvenance(str, Enum):
    """Distinguishes user-stated facts from model inferences and verified tool outputs."""

    USER = "user"
    TOOL_VERIFIED = "tool_verified"
    TASK_OUTCOME = "task_outcome"
    ASSISTANT_INFERRED = "assistant_inferred"
    IMPORTED = "imported"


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
    provenance: str = MemoryProvenance.USER.value
    verified: bool = False
    superseded_by: int | None = None
    superseded_at: str | None = None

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
            "provenance": self.provenance,
            "verified": self.verified,
            "superseded_by": self.superseded_by,
            "superseded_at": self.superseded_at,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "expires_at": self.expires_at,
        }
