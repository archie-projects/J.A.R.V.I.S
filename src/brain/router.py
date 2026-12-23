"""Cloud-first provider router with optional local model fallback."""

from __future__ import annotations

import logging
from typing import Sequence

from .models import Message, ModelResponse, ProviderError, ToolSpec
from .provider import ModelProvider

logger = logging.getLogger(__name__)


class ProviderRouter:
    """Tries `primary` first and falls back to `fallback` when unavailable/retryable."""

    def __init__(
        self,
        primary: ModelProvider,
        fallback: ModelProvider | None = None,
    ) -> None:
        self.primary = primary
        self.fallback = fallback
        self.last_provider_used: str = primary.name

    @property
    def name(self) -> str:
        return self.last_provider_used

    @property
    def model(self) -> str:
        if self.fallback and self.last_provider_used == self.fallback.name:
            return self.fallback.model
        return self.primary.model

    def generate(
        self,
        messages: Sequence[Message],
        tools: Sequence[ToolSpec] | None = None,
    ) -> ModelResponse:
        try:
            response = self.primary.generate(messages, tools)
            self.last_provider_used = response.provider or self.primary.name
            return response
        except ProviderError as exc:
            if self.fallback is None or not (exc.unavailable or exc.retryable):
                raise
            logger.warning(
                "Primary provider '%s' failed (%s); falling back to '%s'.",
                self.primary.name,
                exc,
                self.fallback.name,
            )
            response = self.fallback.generate(messages, tools)
            self.last_provider_used = response.provider or self.fallback.name
            return response
