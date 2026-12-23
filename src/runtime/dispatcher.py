"""Validated, timeout-guarded tool execution dispatcher."""

from __future__ import annotations

import concurrent.futures
import logging
import time
from typing import Any

from src.brain.http_utils import redact_secrets
from src.brain.models import ToolCall

from .tools import ToolExecutionResult, ToolRegistry

logger = logging.getLogger(__name__)


class ToolDispatcher:
    """Validates tool calls against ToolRegistry and enforces timeouts."""

    def __init__(
        self,
        registry: ToolRegistry,
        *,
        timeout_seconds: float = 25.0,
        secrets: tuple[str, ...] = (),
    ) -> None:
        self.registry = registry
        self.timeout_seconds = max(0.5, float(timeout_seconds))
        self._secrets = secrets

    def dispatch(self, call: ToolCall) -> ToolExecutionResult:
        entry = self.registry.get(call.name)
        if entry is None:
            logger.warning("Rejected unknown tool request: %s", call.name)
            return ToolExecutionResult(
                ok=False,
                tool=call.name,
                error=f"Unknown or unregistered tool '{call.name}'.",
                refused=True,
            )

        required = entry.spec.parameters.get("required") or []
        if not isinstance(call.arguments, dict):
            return ToolExecutionResult(
                ok=False,
                tool=call.name,
                error="Tool arguments must be a JSON object.",
            )
        missing = [field for field in required if field not in call.arguments]
        if missing:
            return ToolExecutionResult(
                ok=False,
                tool=call.name,
                error=f"Missing required argument(s): {', '.join(missing)}.",
            )

        logger.debug(
            "Dispatching tool '%s' (is_action=%s) args=%s",
            call.name,
            entry.is_action,
            redact_secrets(str(call.arguments), self._secrets),
        )

        start = time.monotonic()
        executor = concurrent.futures.ThreadPoolExecutor(max_workers=1)
        future = executor.submit(entry.handler, dict(call.arguments))
        try:
            result = future.result(timeout=self.timeout_seconds)
            elapsed_ms = (time.monotonic() - start) * 1000.0
            return ToolExecutionResult(
                ok=result.ok,
                tool=result.tool,
                data=result.data,
                error=redact_secrets(result.error, self._secrets) if result.error else None,
                refused=result.refused,
                approval_required=result.approval_required,
                declined=result.declined,
                duration_ms=elapsed_ms,
            )
        except concurrent.futures.TimeoutError:
            future.cancel()
            elapsed_ms = (time.monotonic() - start) * 1000.0
            return ToolExecutionResult(
                ok=False,
                tool=call.name,
                error=f"Tool '{call.name}' timed out after {self.timeout_seconds}s.",
                duration_ms=elapsed_ms,
            )
        except Exception as exc:
            elapsed_ms = (time.monotonic() - start) * 1000.0
            safe_err = redact_secrets(f"Tool execution error: {exc}", self._secrets)
            logger.error("Tool '%s' raised an exception: %s", call.name, safe_err)
            return ToolExecutionResult(
                ok=False,
                tool=call.name,
                error=safe_err,
                duration_ms=elapsed_ms,
            )
        finally:
            executor.shutdown(wait=False, cancel_futures=True)
