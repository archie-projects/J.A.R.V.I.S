"""Cloud-first provider router with circuit breaker and capability-aware fallback."""

from __future__ import annotations

import logging
from typing import Any, Sequence

from .models import Message, ModelResponse, ProviderError, ToolSpec
from .provider import ModelProvider

logger = logging.getLogger(__name__)


class ProviderRouter:
    """Tries `primary` first with circuit breaking and capability-preserving fallback.

    Never silently downgrades a vision-required request to a text-only fallback model.
    """

    def __init__(
        self,
        primary: ModelProvider,
        fallback: ModelProvider | None = None,
        *,
        failure_threshold: int = 3,
        reset_timeout_seconds: float = 30.0,
    ) -> None:
        self.primary = primary
        self.fallback = fallback
        self.last_provider_used: str = primary.name
        from src.agent.resilience import CircuitBreaker

        self._primary_cb = CircuitBreaker(
            name=primary.name,
            failure_threshold=failure_threshold,
            reset_timeout_seconds=reset_timeout_seconds,
        )
        self._fallback_cb = (
            CircuitBreaker(
                name=fallback.name,
                failure_threshold=failure_threshold,
                reset_timeout_seconds=reset_timeout_seconds,
            )
            if fallback is not None
            else None
        )
        self.last_error: str | None = None

    @property
    def name(self) -> str:
        return self.last_provider_used

    @property
    def model(self) -> str:
        if self.fallback and self.last_provider_used == self.fallback.name:
            return self.fallback.model
        return self.primary.model

    def health(self) -> dict[str, Any]:
        return {
            "active_provider": self.last_provider_used,
            "active_model": self.model,
            "primary": self._primary_cb.snapshot(),
            "fallback": self._fallback_cb.snapshot() if self._fallback_cb is not None else None,
            "last_error": self.last_error,
        }

    def generate(
        self,
        messages: Sequence[Message],
        tools: Sequence[ToolSpec] | None = None,
        *,
        require_vision: bool = False,
    ) -> ModelResponse:
        def _try_fallback(reason: str) -> ModelResponse:
            if self.fallback is None:
                raise ProviderError(reason, provider=self.primary.name, unavailable=True)
            if require_vision:
                from src.vision.provider import model_supports_vision

                if not model_supports_vision(self.fallback.model):
                    raise ProviderError(
                        f"Refusing to silently downgrade vision request from '{self.primary.model}' "
                        f"to text-only fallback '{self.fallback.model}'. ({reason})",
                        provider=self.fallback.name,
                        unavailable=True,
                    )
            if self._fallback_cb is not None and not self._fallback_cb.allow_request():
                raise ProviderError(
                    f"Both primary '{self.primary.name}' and fallback '{self.fallback.name}' circuit breakers are open.",
                    provider=self.fallback.name,
                    unavailable=True,
                )
            logger.warning(
                "Primary provider '%s' unavailable (%s); falling back to '%s'.",
                self.primary.name,
                reason,
                self.fallback.name,
            )
            try:
                response = self.fallback.generate(messages, tools)
            except ProviderError as fb_exc:
                if self._fallback_cb is not None and (fb_exc.unavailable or fb_exc.retryable):
                    self._fallback_cb.record_failure()
                self.last_error = str(fb_exc)
                raise
            if self._fallback_cb is not None:
                self._fallback_cb.record_success()
            self.last_provider_used = response.provider or self.fallback.name
            return response

        if not self._primary_cb.allow_request():
            return _try_fallback(f"circuit breaker open for '{self.primary.name}'")

        try:
            response = self.primary.generate(messages, tools)
            self._primary_cb.record_success()
            self.last_error = None
            self.last_provider_used = response.provider or self.primary.name
            return response
        except ProviderError as exc:
            self.last_error = str(exc)
            if exc.unavailable or exc.retryable:
                self._primary_cb.record_failure()
            if self.fallback is None or not (exc.unavailable or exc.retryable):
                raise
            return _try_fallback(str(exc))
