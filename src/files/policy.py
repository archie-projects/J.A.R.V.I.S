"""Explicit filesystem boundary, symlink-escape, and sensitive-file protection."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Sequence


class FilesystemPolicyError(PermissionError):
    """Raised when a path escapes allowed roots or touches a protected secret location."""


_SENSITIVE_DIR_PARTS: frozenset[str] = frozenset({
    ".ssh",
    ".gnupg",
    ".aws",
    ".kube",
    ".password-store",
    ".pki",
    "keyrings",
    "gcloud",
    "mozilla",
    "chromium",
    "google-chrome",
    "helium-browser",
})

_SENSITIVE_FILE_NAMES: frozenset[str] = frozenset({
    ".netrc",
    ".git-credentials",
    ".npmrc",
    ".pypirc",
    "cookies",
    "cookies.sqlite",
    "login data",
    "logins.json",
    "key4.db",
    "web data",
    "shadow",
    "gshadow",
    "id_rsa",
    "id_dsa",
    "id_ecdsa",
    "id_ed25519",
    "authorized_keys",
    "known_hosts",
})

_SENSITIVE_NAME_RE = re.compile(
    r"(^\.env($|\.(?!example$)))|(\.(pem|key|p12|pfx|kdbx)$)|(^id_(rsa|dsa|ecdsa|ed25519))",
    re.IGNORECASE,
)

_PROTECTED_SYSTEM_PREFIXES: tuple[str, ...] = (
    "/etc/shadow",
    "/etc/gshadow",
    "/etc/sudoers",
    "/boot",
    "/proc/kcore",
    "/dev",
)


class FilesystemPolicy:
    """Enforces allowed roots, no symlink escapes, and sensitive-path protection."""

    def __init__(
        self,
        allowed_roots: Sequence[str | Path] | None = None,
        *,
        extra_excluded_names: Sequence[str] = (),
        allow_sensitive: bool = False,
    ) -> None:
        roots = allowed_roots if allowed_roots is not None else [Path.home()]
        self.allowed_roots: tuple[Path, ...] = tuple(Path(r).expanduser().resolve() for r in roots)
        self.excluded_names = frozenset(n.lower() for n in extra_excluded_names)
        self.allow_sensitive = allow_sensitive

    def is_within_roots(self, path: Path) -> bool:
        for root in self.allowed_roots:
            try:
                path.relative_to(root)
                return True
            except ValueError:
                continue
        return False

    def is_sensitive_path(self, path: Path) -> tuple[bool, str]:
        """Return (True, reason) if `path` looks like credentials, keys, or browser profile data."""
        raw_str = str(path)
        for prefix in _PROTECTED_SYSTEM_PREFIXES:
            if raw_str == prefix or raw_str.startswith(prefix + "/"):
                return True, f"Protected system path '{prefix}'."

        lower_parts = [p.lower() for p in path.parts]
        for part in lower_parts:
            if part in _SENSITIVE_DIR_PARTS:
                return True, f"Protected sensitive directory '{part}'."
            if part in self.excluded_names:
                return True, f"Excluded path segment '{part}'."

        name_low = path.name.lower()
        if name_low in _SENSITIVE_FILE_NAMES:
            return True, f"Protected credential/secret file '{path.name}'."
        if _SENSITIVE_NAME_RE.search(path.name):
            return True, f"Protected secret/key pattern '{path.name}'."
        return False, ""

    def resolve_safe(
        self,
        raw_path: str | Path,
        *,
        base_dir: str | Path | None = None,
        must_exist: bool = False,
        reject_symlink: bool = False,
        allow_sensitive_override: bool = False,
    ) -> Path:
        """Expand, resolve symlinks, check allowed roots, and reject sensitive paths."""
        raw = str(raw_path or "").strip()
        if not raw or "\x00" in raw:
            raise FilesystemPolicyError("Path must be non-empty and must not contain NUL bytes.")

        candidate = Path(os.path.expanduser(raw))
        if not candidate.is_absolute():
            anchor = Path(base_dir).expanduser() if base_dir is not None else self.allowed_roots[0]
            candidate = anchor / candidate

        if reject_symlink and candidate.is_symlink():
            raise FilesystemPolicyError(f"Refusing symlink target '{candidate}'.")

        try:
            resolved = candidate.resolve(strict=must_exist)
        except OSError as exc:
            if must_exist:
                raise
            # Walk up to nearest existing parent to prevent escape via dangling symlink.
            parent = candidate.parent
            while not parent.exists() and parent != parent.parent:
                parent = parent.parent
            resolved = parent.resolve() / candidate.relative_to(parent)

        if not self.is_within_roots(resolved):
            raise FilesystemPolicyError(
                f"Access denied: '{raw}' resolves to '{resolved}', outside allowed roots."
            )

        if not self.allow_sensitive and not allow_sensitive_override:
            sens, reason = self.is_sensitive_path(resolved)
            if sens:
                raise FilesystemPolicyError(f"Access denied to '{raw}': {reason}")
            # Also check the unresolved name so a symlink named `.env` cannot bypass checks.
            sens_orig, reason_orig = self.is_sensitive_path(candidate)
            if sens_orig:
                raise FilesystemPolicyError(f"Access denied to '{raw}': {reason_orig}")

        return resolved
