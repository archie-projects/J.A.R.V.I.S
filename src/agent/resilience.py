"""Reusable fault-classification, idempotency, and circuit-breaker primitives."""

from __future__ import annotations

import hashlib
import json
import threading
import time
from dataclasses import dataclass
from typing import Any


@dataclass
class CircuitBreaker:
    """Thread-safe closed -> open -> half_open circuit breaker (stdlib only)."""

    name: str
    failure_threshold: int = 3
    reset_timeout_seconds: float = 30.0
    _state: str = "closed"
    _failures: int = 0
    _opened_at: float = 0.0
    _lock: threading.Lock = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        self._lock = threading.Lock()

    @property
    def state(self) -> str:
        with self._lock:
            if self._state == "open" and (time.monotonic() - self._opened_at) >= self.reset_timeout_seconds:
                self._state = "half_open"
            return self._state

    def allow_request(self) -> bool:
        st = self.state
        return st in ("closed", "half_open")

    def record_success(self) -> None:
        with self._lock:
            self._failures = 0
            self._state = "closed"
            self._opened_at = 0.0

    def record_failure(self) -> str:
        with self._lock:
            self._failures += 1
            if self._failures >= max(1, self.failure_threshold) or self._state == "half_open":
                self._state = "open"
                self._opened_at = time.monotonic()
            return self._state

    def snapshot(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "state": self.state,
            "failures": self._failures,
            "threshold": self.failure_threshold,
            "reset_timeout_seconds": self.reset_timeout_seconds,
        }


def make_action_idempotency_key(tool_name: str, arguments: Any) -> str:
    """Compute a stable hash key for a tool call to prevent blind duplicate mutations."""
    try:
        canon = json.dumps(arguments, sort_keys=True, ensure_ascii=False)
    except (TypeError, ValueError):
        canon = str(arguments)
    digest = hashlib.sha256(f"{tool_name}:{canon}".encode("utf-8")).hexdigest()[:20]
    return f"{tool_name}:{digest}"


def classify_failure(error: str | None, *, refused: bool = False, declined: bool = False) -> str:
    """Classify a tool/provider failure for adaptive recovery strategies."""
    if declined:
        return "approval_declined"
    if refused:
        return "permission_denied"
    low = (error or "").lower()
    if not low:
        return "unknown"
    if any(k in low for k in ("429", "rate limit", "too many requests", "quota")):
        return "rate_limit"
    if any(k in low for k in ("timeout", "timed out", "deadline exceeded")):
        return "timeout"
    if any(k in low for k in ("stale", "window not found", "no such window", "element not found", "detached")):
        return "stale_ref"
    if any(k in low for k in ("not running", "closed", "broken pipe", "eof", "crashed", "terminated", "connection reset")):
        return "crash"
    if any(k in low for k in ("401", "403", "unauthorized", "invalid api key", "forbidden", "bad request", "400")):
        return "permanent"
    if any(k in low for k in ("502", "503", "504", "500", "unavailable", "network", "dns", "connection refused")):
        return "transient"
    return "error"
