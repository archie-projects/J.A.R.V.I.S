"""Secret detection, redaction, and payload sanitization for audit and memory.

Reuses `src.brain.http_utils.redact_secrets` and adds Luhn card-number checks,
OTP/verification-code redaction, PEM private-key detection, labelled-secret
detection, environment secret scrubbing, and screenshot/clipboard stripping.
(Pattern approach informed by Apache-2.0 OpenUltron `ultron_safety.py`.)
"""

from __future__ import annotations

import os
import re
from typing import Any

from src.brain.http_utils import redact_secrets

REDACTED = "[REDACTED]"

_PEM_KEY_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|$)",
    re.DOTALL,
)
_LABELLED_SECRET_RE = re.compile(
    r"(?i)\b(password|passcode|passwd|pwd|pin|cvv|cvc|secret|api[ _-]?key|"
    r"access[ _-]?token|refresh[ _-]?token|auth[ _-]?token|private[ _-]?key)"
    r"(\s*(?:is|:|=)\s*)(['\"]?)([^\s'\";,}\]]+)\3"
)
_OTP_RE = re.compile(
    r"(?i)\b(otp|one[- ]time(?: password| passcode| code)?|verification code|"
    r"security code|2fa(?: code)?|recovery code)\b([^.\n\d]{0,32}?)\b(\d{4,8})\b"
)
_CARD_RE = re.compile(r"\b(?:\d[ -]?){12,18}\d\b")
_KEY_PREFIX_RE = re.compile(
    r"\b(?:nvapi-[A-Za-z0-9_\-]{12,}|sk-[A-Za-z0-9_\-]{8,}|rk-[A-Za-z0-9_\-]{8,}|"
    r"pk-[A-Za-z0-9_\-]{8,}|AIza[A-Za-z0-9_\-]{12,}|gh[pousr]_[A-Za-z0-9_]{12,}|"
    r"github_pat_[A-Za-z0-9_]{16,}|AKIA[0-9A-Z]{16}|xox[abpr]-[A-Za-z0-9\-]{10,}|"
    r"eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,})\b"
)
_ENV_SECRET_MARKERS = ("KEY", "TOKEN", "PASSWORD", "PASSWD", "SECRET", "_ICS")
_MAX_AUDIT_STR_LEN = 300


def _luhn_valid(digits: str) -> bool:
    if not digits.isdigit() or not (13 <= len(digits) <= 19):
        return False
    total = 0
    alt = False
    for ch in reversed(digits):
        d = int(ch)
        if alt:
            d = d * 2 - 9 if d > 4 else d * 2
        total += d
        alt = not alt
    return total % 10 == 0


def _env_secret_values() -> tuple[str, ...]:
    values = {
        v
        for k, v in os.environ.items()
        if any(marker in k.upper() for marker in _ENV_SECRET_MARKERS) and len(v.strip()) >= 8
    }
    return tuple(sorted(values, key=len, reverse=True))


def detect_sensitive(text: str, extra_secrets: tuple[str, ...] = ()) -> str | None:
    """Return a short reason if `text` appears to contain credentials/secrets, else None."""
    if not text:
        return None
    for secret in (*extra_secrets, *_env_secret_values()):
        if secret and len(secret) >= 8 and secret in text:
            return "Contains an active secret environment value."
    if _PEM_KEY_RE.search(text):
        return "Contains a PEM private key block."
    if _KEY_PREFIX_RE.search(text):
        return "Contains an API key or bearer token pattern."
    if _LABELLED_SECRET_RE.search(text):
        return "Contains a labelled password, PIN, token, or secret."
    if _OTP_RE.search(text):
        return "Contains a one-time verification code or OTP."
    for match in _CARD_RE.finditer(text):
        digits = re.sub(r"[\s-]", "", match.group(0))
        if _luhn_valid(digits):
            return "Contains a payment card number."
    return None


def redact_audit_text(
    text: str,
    *,
    extra_secrets: tuple[str, ...] = (),
    max_len: int | None = None,
) -> str:
    """Redact credentials, tokens, OTPs, PEM blocks, and card numbers from text."""
    if not text:
        return text
    secrets = tuple(sorted({*extra_secrets, *_env_secret_values()}, key=len, reverse=True))
    cleaned = redact_secrets(text, extra_secrets=secrets)
    cleaned = _PEM_KEY_RE.sub("[REDACTED:PRIVATE_KEY]", cleaned)
    cleaned = _KEY_PREFIX_RE.sub(REDACTED, cleaned)
    cleaned = _LABELLED_SECRET_RE.sub(
        lambda m: m.group(0)
        if m.group(4).startswith("[REDACTED")
        else f"{m.group(1)}{m.group(2)}{m.group(3)}{REDACTED}{m.group(3)}",
        cleaned,
    )
    cleaned = _OTP_RE.sub(lambda m: f"{m.group(1)}{m.group(2)}{REDACTED}", cleaned)

    def _mask_card(match: re.Match[str]) -> str:
        digits = re.sub(r"[\s-]", "", match.group(0))
        return "[REDACTED:CARD]" if _luhn_valid(digits) else match.group(0)

    cleaned = _CARD_RE.sub(_mask_card, cleaned)
    if max_len is not None and len(cleaned) > max_len:
        cleaned = cleaned[:max_len] + "...[truncated]"
    return cleaned


def sanitize_for_audit(
    value: Any,
    *,
    key_name: str = "",
    extra_secrets: tuple[str, ...] = (),
    depth: int = 0,
) -> Any:
    """Recursively strip images/clipboard/secrets so audit rows stay safe and compact."""
    lower_key = key_name.lower()
    if depth > 4:
        return "<nested>"
    if any(k in lower_key for k in ("password", "passwd", "secret", "api_key", "apikey", "token", "credential", "authorization")):
        return REDACTED
    if "clipboard" in lower_key and isinstance(value, (str, bytes)):
        return f"<redacted:clipboard len={len(value)}>"
    if any(k in lower_key for k in ("image", "screenshot_bytes", "png", "jpeg", "base64")):
        return "<omitted:binary_image>"
    if isinstance(value, (bytes, bytearray)):
        return f"<omitted:bytes len={len(value)}>"
    if isinstance(value, str):
        if value.startswith("data:image/"):
            return "<omitted:data_url_image>"
        return redact_audit_text(value, extra_secrets=extra_secrets, max_len=_MAX_AUDIT_STR_LEN)
    if isinstance(value, dict):
        return {
            str(k): sanitize_for_audit(v, key_name=str(k), extra_secrets=extra_secrets, depth=depth + 1)
            for k, v in list(value.items())[:25]
        }
    if isinstance(value, (list, tuple)):
        return [
            sanitize_for_audit(item, key_name=key_name, extra_secrets=extra_secrets, depth=depth + 1)
            for item in value[:20]
        ]
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return redact_audit_text(str(value), extra_secrets=extra_secrets, max_len=_MAX_AUDIT_STR_LEN)
