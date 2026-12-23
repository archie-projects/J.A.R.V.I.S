"""Stdlib JSON HTTP helper and secret-redaction utilities for AI adapters."""

from __future__ import annotations

import json
import re
import socket
import urllib.error
import urllib.request
from typing import Any, Mapping

from .models import ProviderError

# Redact common API key / bearer token patterns from logs and error messages.
_SECRET_PATTERNS = (
    re.compile(r"(Bearer\s+)[A-Za-z0-9._\-+/=]+", re.IGNORECASE),
    re.compile(r"(sk-[A-Za-z0-9_\-]{8,})"),
    re.compile(r"(AIza[A-Za-z0-9_\-]{12,})"),
    re.compile(r"(gh[pousr]_[A-Za-z0-9_]{12,})"),
    re.compile(r"((?:api[_-]?key|x-api-key|authorization|token)\s*[:=]\s*['\"]?)([^\s'\";,}]+)", re.IGNORECASE),
)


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
    cleaned = _SECRET_PATTERNS[4].sub(r"\1[REDACTED]", cleaned)
    return cleaned


def post_json(
    url: str,
    payload: dict[str, Any],
    *,
    headers: Mapping[str, str] | None = None,
    timeout: float = 60.0,
    provider: str = "http",
    secrets: tuple[str, ...] = (),
) -> dict[str, Any]:
    """POST JSON payload using Python stdlib urllib and parse JSON response."""
    body = json.dumps(payload).encode("utf-8")
    req_headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if headers:
        req_headers.update(headers)

    req = urllib.request.Request(url, data=body, headers=req_headers, method="POST")

    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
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
        retryable = exc.code in (408, 429, 500, 502, 503, 504)
        raise ProviderError(
            msg,
            provider=provider,
            unavailable=(exc.code in (502, 503, 504)),
            retryable=retryable,
            status_code=exc.code,
        ) from exc
    except (urllib.error.URLError, TimeoutError, socket.timeout, ConnectionError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        msg = redact_secrets(
            f"{provider} endpoint unavailable ({url}): {reason}",
            extra_secrets=secrets,
        )
        raise ProviderError(
            msg,
            provider=provider,
            unavailable=True,
            retryable=True,
        ) from exc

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
