"""Multi-server MCP client hub integrated with ToolRegistry, PermissionPolicy, and AuditStore."""

from __future__ import annotations

import logging
import re
import threading
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from src.audit import redact_audit_text
from src.brain.models import ToolSpec
from src.desktop.models import PolicyDecision
from src.desktop.policy import PermissionPolicy
from src.runtime.tools import ToolExecutionResult, ToolRegistry

from .config import DEFAULT_MCP_CONFIG_PATH, load_mcp_config
from .models import (
    McpError,
    McpServerConfig,
    McpServerStatus,
    McpToolInfo,
    McpToolResult,
)
from .security import evaluate_mcp_tool_policy
from .stdio_client import McpStdioClient

logger = logging.getLogger(__name__)

_SAFE_SEGMENT_RE = re.compile(r"[^A-Za-z0-9_-]+")


def qualified_tool_name(server_name: str, tool_name: str) -> str:
    """Build a collision-free, provider-safe tool name `mcp_<server>__<tool>`."""
    s = _SAFE_SEGMENT_RE.sub("_", server_name.strip()).strip("_") or "server"
    t = _SAFE_SEGMENT_RE.sub("_", tool_name.strip()).strip("_") or "tool"
    # Keep under common 64-character tool-name limits across LLM providers.
    full = f"mcp_{s}__{t}"
    return full[:64]


ClientFactory = Callable[[McpServerConfig], McpStdioClient]


class McpClientHub:
    """Manages multiple stdio MCP servers, tool discovery, approvals, and cleanup."""

    def __init__(
        self,
        configs: Sequence[McpServerConfig] = (),
        *,
        policy: PermissionPolicy | None = None,
        secrets: tuple[str, ...] = (),
        client_factory: ClientFactory | None = None,
        base_env: Mapping[str, str] | None = None,
    ) -> None:
        self._lock = threading.Lock()
        self._configs: dict[str, McpServerConfig] = {cfg.name: cfg for cfg in configs}
        self._clients: dict[str, McpStdioClient] = {}
        self._tools: dict[str, list[McpToolInfo]] = {}
        self._statuses: dict[str, McpServerStatus] = {}
        self._registered_tools: dict[str, list[str]] = {}
        self.policy = policy or PermissionPolicy()
        self._secrets = secrets
        self._base_env = base_env
        self._client_factory = client_factory or (
            lambda cfg: McpStdioClient(cfg, base_env=self._base_env)
        )
        for cfg in configs:
            self._statuses[cfg.name] = McpServerStatus(
                name=cfg.name,
                state="disabled" if not cfg.enabled else "stopped",
                enabled=cfg.enabled,
                trust_level=cfg.trust_level.value,
            )

    @classmethod
    def from_config_file(
        cls,
        path: str | Path = DEFAULT_MCP_CONFIG_PATH,
        *,
        policy: PermissionPolicy | None = None,
        secrets: tuple[str, ...] = (),
        base_env: Mapping[str, str] | None = None,
    ) -> "McpClientHub":
        configs = load_mcp_config(path)
        return cls(configs, policy=policy, secrets=secrets, base_env=base_env)

    @property
    def server_names(self) -> list[str]:
        with self._lock:
            return sorted(self._configs.keys())

    def add_server(self, config: McpServerConfig) -> None:
        with self._lock:
            self._configs[config.name] = config
            if config.name not in self._statuses:
                self._statuses[config.name] = McpServerStatus(
                    name=config.name,
                    state="disabled" if not config.enabled else "stopped",
                    enabled=config.enabled,
                    trust_level=config.trust_level.value,
                )

    def start_enabled(self) -> dict[str, McpServerStatus]:
        """Connect all enabled servers independently (failures never abort startup)."""
        with self._lock:
            enabled = [cfg for cfg in self._configs.values() if cfg.enabled]
        for cfg in enabled:
            self.start_server(cfg.name)
        return self.status_map()

    def start_server(self, name: str) -> McpServerStatus:
        """Start one configured MCP server and discover its tools."""
        with self._lock:
            cfg = self._configs.get(name)
            if cfg is None:
                raise McpError(f"Unknown MCP server '{name}'.")
            existing = self._clients.get(name)
            if existing is not None and existing.is_running:
                return self._statuses[name]
            self._statuses[name] = McpServerStatus(
                name=name,
                state="connecting",
                enabled=cfg.enabled,
                trust_level=cfg.trust_level.value,
            )

        client = self._client_factory(cfg)
        try:
            client.start(timeout=cfg.timeout_seconds)
            tools = client.list_tools(
                qualified_name_fn=qualified_tool_name,
                timeout=cfg.timeout_seconds,
            )
        except Exception as exc:
            safe_err = redact_audit_text(str(exc), extra_secrets=self._secrets)
            logger.warning("MCP server '%s' failed to start: %s", name, safe_err)
            tail = client.stderr_tail
            client.close()
            status = McpServerStatus(
                name=name,
                state="error",
                enabled=cfg.enabled,
                trust_level=cfg.trust_level.value,
                last_error=safe_err,
                stderr_tail=tail,
            )
            with self._lock:
                self._statuses[name] = status
                self._tools.pop(name, None)
            return status

        status = McpServerStatus(
            name=name,
            state="ready",
            enabled=cfg.enabled,
            trust_level=cfg.trust_level.value,
            pid=client.pid,
            protocol_version=client.protocol_version,
            server_info=dict(client.server_info),
            tools=tuple(t.qualified_name for t in tools),
            stderr_tail=client.stderr_tail,
        )
        with self._lock:
            self._clients[name] = client
            self._tools[name] = tools
            self._statuses[name] = status
        logger.info("MCP server '%s' ready (%d tools)", name, len(tools))
        return status

    def stop_server(self, name: str, *, registry: ToolRegistry | None = None) -> None:
        """Disconnect one server and optionally unregister its tools from `registry`."""
        with self._lock:
            client = self._clients.pop(name, None)
            reg_names = self._registered_tools.pop(name, [])
            cfg = self._configs.get(name)
            self._tools.pop(name, None)
            if cfg is not None:
                self._statuses[name] = McpServerStatus(
                    name=name,
                    state="disabled" if not cfg.enabled else "stopped",
                    enabled=cfg.enabled,
                    trust_level=cfg.trust_level.value,
                )
        if registry is not None:
            for qname in reg_names:
                registry.unregister(qname)
        if client is not None:
            client.close()

    def discover_tools(self) -> list[McpToolInfo]:
        """Return all tools discovered across currently ready servers."""
        with self._lock:
            out: list[McpToolInfo] = []
            for server in sorted(self._tools.keys()):
                out.extend(self._tools[server])
            return out

    def status_map(self) -> dict[str, McpServerStatus]:
        with self._lock:
            return dict(self._statuses)

    def safe_status_list(self) -> list[dict[str, Any]]:
        with self._lock:
            return [self._statuses[k].to_dict() for k in sorted(self._statuses.keys())]

    def register_into(self, registry: ToolRegistry) -> list[str]:
        """Register all discovered tools from ready servers into `registry`."""
        registered: list[str] = []
        with self._lock:
            snapshot = [
                (server_name, self._configs[server_name], list(tool_list))
                for server_name, tool_list in sorted(self._tools.items())
                if server_name in self._configs
            ]

        for server_name, cfg, tool_list in snapshot:
            server_reg: list[str] = []
            for info in tool_list:
                # Skip tools explicitly denied by config so they never even enter the prompt.
                if info.name in cfg.deny_tools or info.qualified_name in cfg.deny_tools:
                    continue
                if cfg.allow_tools and (
                    info.name not in cfg.allow_tools
                    and info.qualified_name not in cfg.allow_tools
                ):
                    continue
                if info.qualified_name in registry:
                    logger.warning(
                        "Skipping duplicate MCP tool '%s' (already registered).",
                        info.qualified_name,
                    )
                    continue

                is_read_only = (
                    info.name in cfg.read_only_tools
                    or (cfg.trust_level.value != "untrusted" and info.read_only_hint)
                )
                desc_prefix = f"[MCP:{server_name}] "
                description = desc_prefix + (info.description or f"Call '{info.name}' on {server_name}.")
                if not is_read_only:
                    description += " (Policy-checked external tool.)"

                registry.register(
                    ToolSpec(
                        name=info.qualified_name,
                        description=description,
                        parameters=info.input_schema,
                        category="observe" if is_read_only else "action",
                    ),
                    self._make_tool_handler(cfg, info),
                    is_action=not is_read_only,
                )
                registered.append(info.qualified_name)
                server_reg.append(info.qualified_name)

            with self._lock:
                self._registered_tools[server_name] = server_reg
        return registered

    def _make_tool_handler(
        self,
        cfg: McpServerConfig,
        info: McpToolInfo,
    ) -> Callable[[dict[str, Any]], ToolExecutionResult]:
        def _handler(args: dict[str, Any]) -> ToolExecutionResult:
            request, outcome = evaluate_mcp_tool_policy(cfg, info, args, policy=self.policy)
            if outcome.decision == PolicyDecision.DENY:
                return ToolExecutionResult(
                    ok=False,
                    tool=info.qualified_name,
                    error=outcome.reason,
                    refused=True,
                )
            if outcome.decision == PolicyDecision.REQUIRE_APPROVAL:
                approved = self.policy.consult_approval(request, outcome)
                if not approved:
                    return ToolExecutionResult(
                        ok=False,
                        tool=info.qualified_name,
                        error=f"Approval required and not granted: {outcome.reason}",
                        refused=True,
                        approval_required=True,
                        declined=True,
                    )

            is_read_only = (
                info.name in cfg.read_only_tools
                or (cfg.trust_level.value != "untrusted" and info.read_only_hint)
            )

            with self._lock:
                client = self._clients.get(cfg.name)
            if client is None or not client.is_running:
                # Only auto-restart automatically for read-only calls; never blindly replay mutations!
                if is_read_only:
                    try:
                        status = self.start_server(cfg.name)
                    except Exception:
                        status = None
                    with self._lock:
                        client = self._clients.get(cfg.name)
                    if status is None or client is None or not client.is_running:
                        return ToolExecutionResult(
                            ok=False,
                            tool=info.qualified_name,
                            error=f"MCP server '{cfg.name}' is not running and automatic restart failed.",
                        )
                else:
                    return ToolExecutionResult(
                        ok=False,
                        tool=info.qualified_name,
                        error=(
                            f"MCP server '{cfg.name}' is not running. Refusing automatic restart+replay "
                            "for non-read-only tool; restart server explicitly and verify state."
                        ),
                    )

            mcp_res: McpToolResult = client.call_tool(
                info.name,
                args,
                timeout=cfg.timeout_seconds,
                wrap_untrusted=True,
            )
            # Detect crash mid-call and mark server status honestly so future calls know.
            if not mcp_res.ok and not client.is_running:
                with self._lock:
                    prev_st = self._statuses.get(cfg.name)
                    if prev_st is not None:
                        self._statuses[cfg.name] = McpServerStatus(
                            name=cfg.name,
                            state="error",
                            enabled=cfg.enabled,
                            trust_level=cfg.trust_level.value,
                            tool_count=prev_st.tool_count,
                            last_error=f"MCP server exited during '{info.name}'",
                        )
            clean_err = (
                redact_audit_text(mcp_res.error, extra_secrets=self._secrets)
                if mcp_res.error
                else None
            )
            data = mcp_res.to_dict()
            if "content" in data and isinstance(data["content"], str):
                data["content"] = redact_audit_text(data["content"], extra_secrets=self._secrets)

            return ToolExecutionResult(
                ok=mcp_res.ok,
                tool=info.qualified_name,
                data=data,
                error=clean_err,
            )

        return _handler

    def shutdown(self, *, registry: ToolRegistry | None = None) -> None:
        """Cleanly stop all managed MCP server subprocesses."""
        with self._lock:
            names = list(self._clients.keys())
        for name in names:
            self.stop_server(name, registry=registry)
