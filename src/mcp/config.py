"""Loader for standard `mcp.json` (`mcpServers`) configuration files."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Mapping

from .models import McpConfigError, McpServerConfig, McpTrustLevel

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MCP_CONFIG_PATH = PROJECT_ROOT / "config" / "mcp.json"

_SERVER_NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")


def _expand_token(value: str, *, project_root: Path) -> str:
    """Safely expand `${PROJECT_ROOT}` and `${HOME}` placeholders without shell eval."""
    out = value.replace("${PROJECT_ROOT}", str(project_root))
    out = out.replace("${HOME}", str(Path.home()))
    return os.path.expanduser(out) if out.startswith("~/") else out


def _as_str_frozenset(raw: Any, field_name: str, server_name: str) -> frozenset[str]:
    if raw is None:
        return frozenset()
    if not isinstance(raw, list) or not all(isinstance(x, str) for x in raw):
        raise McpConfigError(
            f"MCP server '{server_name}' field '{field_name}' must be a list of strings."
        )
    return frozenset(x.strip() for x in raw if x.strip())


def parse_server_config(
    name: str,
    raw: Mapping[str, Any],
    *,
    project_root: Path = PROJECT_ROOT,
) -> McpServerConfig:
    """Validate and construct one `McpServerConfig` from a JSON mapping."""
    if not _SERVER_NAME_RE.match(name):
        raise McpConfigError(
            f"Invalid MCP server name '{name}'. Use 1-32 characters from [A-Za-z0-9_-]."
        )
    if not isinstance(raw, Mapping):
        raise McpConfigError(f"MCP server '{name}' configuration must be a JSON object.")

    command = raw.get("command")
    if not isinstance(command, str) or not command.strip():
        raise McpConfigError(f"MCP server '{name}' requires a non-empty string 'command'.")
    command = _expand_token(command.strip(), project_root=project_root)

    raw_args = raw.get("args", [])
    if not isinstance(raw_args, list) or not all(isinstance(a, str) for a in raw_args):
        raise McpConfigError(f"MCP server '{name}' field 'args' must be a list of strings.")
    args = tuple(_expand_token(a, project_root=project_root) for a in raw_args)

    raw_env = raw.get("env", {})
    if not isinstance(raw_env, Mapping) or not all(
        isinstance(k, str) and isinstance(v, str) for k, v in raw_env.items()
    ):
        raise McpConfigError(f"MCP server '{name}' field 'env' must map strings to strings.")
    env = {k: _expand_token(v, project_root=project_root) for k, v in raw_env.items()}

    cwd_raw = raw.get("cwd")
    if cwd_raw is not None and (not isinstance(cwd_raw, str) or not cwd_raw.strip()):
        raise McpConfigError(f"MCP server '{name}' field 'cwd' must be a non-empty string.")
    cwd = _expand_token(cwd_raw.strip(), project_root=project_root) if cwd_raw else None

    enabled = raw.get("enabled", True)
    if not isinstance(enabled, bool):
        raise McpConfigError(f"MCP server '{name}' field 'enabled' must be a boolean.")

    trust_raw = str(raw.get("trustLevel", McpTrustLevel.UNTRUSTED.value)).strip().lower()
    try:
        trust_level = McpTrustLevel(trust_raw)
    except ValueError as exc:
        raise McpConfigError(
            f"MCP server '{name}' has invalid trustLevel '{trust_raw}'. "
            "Use 'untrusted', 'standard', or 'trusted'."
        ) from exc

    timeout_raw = raw.get("timeoutSeconds", 30.0)
    try:
        timeout_seconds = max(1.0, float(timeout_raw))
    except (TypeError, ValueError) as exc:
        raise McpConfigError(
            f"MCP server '{name}' field 'timeoutSeconds' must be a number."
        ) from exc

    max_out_raw = raw.get("maxOutputBytes", 32_000)
    try:
        max_output_bytes = max(256, min(256_000, int(max_out_raw)))
    except (TypeError, ValueError) as exc:
        raise McpConfigError(
            f"MCP server '{name}' field 'maxOutputBytes' must be an integer."
        ) from exc

    description = str(raw.get("description") or "").strip()

    return McpServerConfig(
        name=name,
        command=command,
        args=args,
        env=env,
        cwd=cwd,
        enabled=enabled,
        trust_level=trust_level,
        allow_tools=_as_str_frozenset(raw.get("allowTools"), "allowTools", name),
        deny_tools=_as_str_frozenset(raw.get("denyTools"), "denyTools", name),
        read_only_tools=_as_str_frozenset(raw.get("readOnlyTools"), "readOnlyTools", name),
        pass_env=_as_str_frozenset(raw.get("passEnv"), "passEnv", name),
        timeout_seconds=timeout_seconds,
        max_output_bytes=max_output_bytes,
        description=description,
    )


def load_mcp_config(
    path: str | Path = DEFAULT_MCP_CONFIG_PATH,
    *,
    project_root: Path = PROJECT_ROOT,
) -> list[McpServerConfig]:
    """Load MCP server definitions from `path`. Missing file returns an empty list."""
    cfg_path = Path(path)
    if not cfg_path.is_file():
        return []
    try:
        raw_text = cfg_path.read_text(encoding="utf-8")
        data = json.loads(raw_text)
    except (OSError, json.JSONDecodeError) as exc:
        raise McpConfigError(f"Failed to load MCP config '{cfg_path}': {exc}") from exc

    if not isinstance(data, Mapping):
        raise McpConfigError(f"MCP config '{cfg_path}' root must be a JSON object.")

    servers_raw = data.get("mcpServers", {})
    if not isinstance(servers_raw, Mapping):
        raise McpConfigError(f"MCP config '{cfg_path}' field 'mcpServers' must be an object.")

    configs: list[McpServerConfig] = []
    for name, entry in servers_raw.items():
        if not isinstance(name, str) or name.startswith("_"):
            continue  # allow commented example entries prefixed with '_'
        configs.append(parse_server_config(name, entry, project_root=project_root))
    return configs
