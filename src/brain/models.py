"""Common provider-independent message, tool, and response models."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class Role(str, Enum):
    """Conversation message roles shared across providers."""

    SYSTEM = "system"
    USER = "user"
    ASSISTANT = "assistant"
    TOOL = "tool"


@dataclass(frozen=True)
class ToolSpec:
    """Provider-neutral schema describing a callable tool."""

    name: str
    description: str
    parameters: dict[str, Any] = field(
        default_factory=lambda: {"type": "object", "properties": {}}
    )
    category: str = "action"  # "observe" or "action"


@dataclass(frozen=True)
class ToolCall:
    """Structured tool invocation requested by an AI model."""

    id: str
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Message:
    """Single message in a provider-independent conversation."""

    role: Role
    content: str = ""
    tool_calls: tuple[ToolCall, ...] = ()
    tool_call_id: str | None = None
    name: str | None = None


@dataclass(frozen=True)
class ModelResponse:
    """Structured response returned by any ModelProvider."""

    content: str = ""
    tool_calls: tuple[ToolCall, ...] = ()
    provider: str = "unknown"
    model: str = "unknown"
    finish_reason: str = "stop"
    usage: dict[str, int] = field(default_factory=dict)
    raw: dict[str, Any] | None = None


class ProviderError(RuntimeError):
    """Error raised when a model provider cannot complete a request."""

    def __init__(
        self,
        message: str,
        *,
        provider: str = "unknown",
        unavailable: bool = False,
        retryable: bool = False,
        status_code: int | None = None,
    ) -> None:
        super().__init__(message)
        self.provider = provider
        self.unavailable = unavailable
        self.retryable = retryable
        self.status_code = status_code
