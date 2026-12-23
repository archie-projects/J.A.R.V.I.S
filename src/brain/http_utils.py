"""Stdlib JSON HTTP helper with retries, exponential backoff, and secret redaction."""

from __future__ import annotations

import json
import logging
import random
import re
import socket
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable, Mapping

from .models import ProviderError

logger = logging.getLogger(__name__)

# Redact common API key / bearer token patterns from logs and error messages.
_SECRET_PATTERNS = (
    re.compile(r"(Bearer\s+)[A-Za-z0-9._\-+/=]+", re.IGNORECASE),
    re.compile(r"\b(?:sk|rk|pk)-[A-Za-z0-9_\-]{8,}"),
    re.compile(r"\bnvapi-[A-Za-z0-9_\-]{12,}"),
    re.compile(r"\bAIza[A-Za-z0-9_\-]{12,}"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9_]{12,}"),
    re.compile(
        r"((?:api[_-]?key|x-api-key|xi-api-key|authorization|token)\s*[:=]\s*['\"]?)([^\s'\";,}]+)",
        re.IGNORECASE,
    ),
)

_RETRYABLE_STATUS_CODES = frozenset({408, 429, 500, 502, 503, 504})
_UNAVAILABLE_STATUS_CODES = frozenset({502, 503, 504})


@dataclass(frozen=True)
class RetryConfig:
    """Retry and exponential-backoff parameters for HTTP provider requests."""

    max_retries: int = 3
    base_delay: float = 0.5
    max_delay: float = 16.0
    backoff_factor: float = 2.0
    jitter: float = 0.25

    def delay_for_attempt(
        self,
        attempt: int,
        *,
        retry_after: float | None = None,
        rng: Callable[[], float] = random.random,
    ) -> float:
        """Compute bounded sleep delay (seconds) before retry `attempt` (0-indexed)."""
        if retry_after is not None and retry_after >= 0:
            return min(self.max_delay, float(retry_after))
        raw = self.base_delay * (self.backoff_factor ** max(0, attempt))
        capped = min(self.max_delay, raw)
        if self.jitter > 0:
            jitter_span = capped * self.jitter
            capped = min(self.max_delay, max(0.0, capped + (rng() * 2.0 - 1.0) * jitter_span))
        return capped


def _parse_retry_after(headers: Any) -> float | None:
    if headers is None:
        return None
    raw = headers.get("Retry-After") if hasattr(headers, "get") else None
    if raw is None:
        return None
    try:
        value = float(str(raw).strip())
    except ValueError:
        return None
    return value if value >= 0 else None


def redact_secrets(text: str, extra_secrets: tuple[str, ...] = ()) -> str:
    """Mask secret tokens and API keys in strings safe for logs/errors."""
    if not text:
        return text
    cleaned = text
    for secret in extra_secrets:
        if secret and len(secret) >= 4:
            cleaned = cleaned.replace(secret, "[REDACTED]")
    cleaned = _SECRET_PATTERNS[0].sub(r"\1[REDACTED]", cleaned)
    cleaned = _SECRET_PATTERNS[1].sub("[REDACTED]", cleaned)
    cleaned = _SECRET_PATTERNS[2].sub("[REDACTED]", cleaned)
    cleaned = _SECRET_PATTERNS[3].sub("[REDACTED]", cleaned)
    cleaned = _SECRET_PATTERNS[4].sub("[REDACTED]", cleaned)
    cleaned = _SECRET_PATTERNS[5].sub(r"\1[REDACTED]", cleaned)
    return cleaned


def post_json(
    url: str,
    payload: dict[str, Any],
    *,
    headers: Mapping[str, str] | None = None,
    timeout: float = 60.0,
    provider: str = "http",
    secrets: tuple[str, ...] = (),
    retry: RetryConfig | None = None,
    sleep_fn: Callable[[float], None] | None = None,
) -> dict[str, Any]:
    """POST JSON payload with retries, timeouts, exponential backoff, and redaction."""
    cfg = retry or RetryConfig(max_retries=0)
    max_attempts = max(1, cfg.max_retries + 1)
    sleep = sleep_fn if sleep_fn is not None else time.sleep

    body = json.dumps(payload).encode("utf-8")
    req_headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if headers:
        req_headers.update(headers)

    last_error: ProviderError | None = None

    for attempt in range(max_attempts):
        req = urllib.request.Request(url, data=body, headers=req_headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
            break
        except urllib.error.HTTPError as exc:
            err_body = ""
            try:
                err_body = exc.read().decode("utf-8", errors="replace")
            except OSError:
                err_body = ""
            msg = redact_secrets(
                f"{provider} HTTP {exc.code}: {err_body[:400] or exc.reason}",
                extra_secrets=secrets,
            )
            retryable = exc.code in _RETRYABLE_STATUS_CODES
            last_error = ProviderError(
                msg,
                provider=provider,
                unavailable=(exc.code in _UNAVAILABLE_STATUS_CODES),
                retryable=retryable,
                status_code=exc.code,
            )
            if not retryable or attempt >= max_attempts - 1:
                raise last_error from exc
            retry_after = _parse_retry_after(getattr(exc, "headers", None))
            delay = cfg.delay_for_attempt(attempt, retry_after=retry_after)
            logger.warning(
                "%s request failed (%s); retry %d/%d in %.2fs.",
                provider,
                exc.code,
                attempt + 1,
                cfg.max_retries,
                delay,
            )
            sleep(delay)
        except (urllib.error.URLError, TimeoutError, socket.timeout, ConnectionError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            msg = redact_secrets(
                f"{provider} endpoint unavailable ({url}): {reason}",
                extra_secrets=secrets,
            )
            last_error = ProviderError(
                msg,
                provider=provider,
                unavailable=True,
                retryable=True,
            )
            if attempt >= max_attempts - 1:
                raise last_error from exc
            delay = cfg.delay_for_attempt(attempt)
            logger.warning(
                "%s network error; retry %d/%d in %.2fs.",
                provider,
                attempt + 1,
                cfg.max_retries,
                delay,
            )
            sleep(delay)
    else:
        assert last_error is not None
        raise last_error

    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ProviderError(
            f"{provider} returned invalid JSON: {redact_secrets(raw[:200], secrets)}",
            provider=provider,
        ) from exc

    if not isinstance(parsed, dict):
        raise ProviderError(
            f"{provider} returned unexpected JSON type: {type(parsed).__name__}",
            provider=provider,
        )
    return parsed
