"""Provider-independent interface for cloud, local, and mock AI backends."""

from __future__ import annotations

from typing import Protocol, Sequence, runtime_checkable

from .models import Message, ModelResponse, ToolSpec


@runtime_checkable
class ModelProvider(Protocol):
    """Any LLM backend usable by the J.A.R.V.I.S. orchestrator."""

    name: str
    model: str

    def generate(
        self,
        messages: Sequence[Message],
        tools: Sequence[ToolSpec] | None = None,
    ) -> ModelResponse:
        """Generate an assistant turn (text and/or tool calls)."""
        ...
