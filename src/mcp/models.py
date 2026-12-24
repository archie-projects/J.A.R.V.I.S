"""Structured data models and exceptions for the J.A.R.V.I.S. MCP Client Hub."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class McpTrustLevel(str, Enum):
    """Trust tier governing default approval policy for an MCP server's tools."""

    UNTRUSTED = "untrusted"
    STANDARD = "standard"
    TRUSTED = "trusted"


class McpError(RuntimeError):
    """Base error for MCP client lifecycle and invocation failures."""


class McpConfigError(McpError):
    """Raised when an MCP configuration file or server entry is invalid."""


class McpProtocolError(McpError):
    """Raised when an MCP server returns invalid JSON-RPC or an error payload."""

    def __init__(self, message: str, *, code: int | None = None) -> None:
        super().__init__(message)
        self.code = code


class McpTimeoutError(McpError):
    """Raised when an MCP handshake or tool invocation exceeds its timeout."""


@dataclass(frozen=True)
class McpServerConfig:
    """Configuration for a single stdio MCP server process."""

    name: str
    command: str
    args: tuple[str, ...] = ()
    env: dict[str, str] = field(default_factory=dict)
    cwd: str | None = None
    enabled: bool = True
    trust_level: McpTrustLevel = McpTrustLevel.UNTRUSTED
    allow_tools: frozenset[str] = field(default_factory=frozenset)
    deny_tools: frozenset[str] = field(default_factory=frozenset)
    read_only_tools: frozenset[str] = field(default_factory=frozenset)
    pass_env: frozenset[str] = field(default_factory=frozenset)
    timeout_seconds: float = 30.0
    max_output_bytes: int = 32_000
    description: str = ""

    def safe_dict(self) -> dict[str, Any]:
        """Return a redacted view safe for logs, CLI output, and HUD status."""
        return {
            "name": self.name,
            "command": self.command,
            "args": list(self.args),
            "env_keys": sorted(self.env.keys()),
            "pass_env": sorted(self.pass_env),
            "cwd": self.cwd,
            "enabled": self.enabled,
            "trust_level": self.trust_level.value,
            "allow_tools": sorted(self.allow_tools),
            "deny_tools": sorted(self.deny_tools),
            "read_only_tools": sorted(self.read_only_tools),
            "timeout_seconds": self.timeout_seconds,
            "max_output_bytes": self.max_output_bytes,
            "description": self.description,
        }


@dataclass(frozen=True)
class McpToolInfo:
    """Normalized metadata for a single tool discovered from an MCP server."""

    server: str
    name: str
    qualified_name: str
    description: str = ""
    input_schema: dict[str, Any] = field(
        default_factory=lambda: {"type": "object", "properties": {}}
    )
    annotations: dict[str, Any] = field(default_factory=dict)

    @property
    def read_only_hint(self) -> bool:
        return bool(self.annotations.get("readOnlyHint") is True)

    @property
    def destructive_hint(self) -> bool:
        return bool(self.annotations.get("destructiveHint") is True)

    def to_dict(self) -> dict[str, Any]:
        return {
            "server": self.server,
            "name": self.name,
            "qualified_name": self.qualified_name,
            "description": self.description,
            "read_only_hint": self.read_only_hint,
            "destructive_hint": self.destructive_hint,
        }


@dataclass(frozen=True)
class McpToolResult:
    """Structured result returned by calling an MCP tool."""

    ok: bool
    server: str
    tool: str
    content_text: str = ""
    structured_content: Any = None
    images_meta: tuple[dict[str, Any], ...] = ()
    is_error: bool = False
    truncated: bool = False
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "ok": self.ok,
            "server": self.server,
            "tool": self.tool,
            "is_error": self.is_error,
            "truncated": self.truncated,
        }
        if self.content_text:
            payload["content"] = self.content_text
        if self.structured_content is not None:
            payload["structured_content"] = self.structured_content
        if self.images_meta:
            payload["images"] = list(self.images_meta)
        if self.error:
            payload["error"] = self.error
        return payload


@dataclass(frozen=True)
class McpServerStatus:
    """Runtime lifecycle status of an MCP server managed by McpClientHub."""

    name: str
    state: str  # "stopped" | "disabled" | "connecting" | "ready" | "error"
    enabled: bool = True
    trust_level: str = McpTrustLevel.UNTRUSTED.value
    pid: int | None = None
    protocol_version: str = ""
    server_info: dict[str, Any] = field(default_factory=dict)
    tools: tuple[str, ...] = ()
    last_error: str | None = None
    stderr_tail: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "state": self.state,
            "enabled": self.enabled,
            "trust_level": self.trust_level,
            "pid": self.pid,
            "protocol_version": self.protocol_version,
            "server_info": self.server_info,
            "tools_count": len(self.tools),
            "tools": list(self.tools),
            "last_error": self.last_error,
            "stderr_tail": list(self.stderr_tail),
        }
