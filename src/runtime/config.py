"""Environment-based runtime configuration with safe `.env` loading and presets."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from src.brain import (
    AnthropicProvider,
    LocalHttpProvider,
    MockProvider,
    ModelProvider,
    OpenAICompatibleProvider,
    ProviderRouter,
    RetryConfig,
    get_provider_preset,
    resolve_provider_name,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_ENV_FILE = PROJECT_ROOT / ".env"
DEFAULT_HYPRUSE_BIN = PROJECT_ROOT / "bin" / "hypruse"
DEFAULT_MEMORY_DB_PATH = PROJECT_ROOT / "config" / "memory.db"
DEFAULT_AUDIT_DB_PATH = PROJECT_ROOT / "config" / "audit.db"
DEFAULT_MCP_CONFIG_PATH = PROJECT_ROOT / "config" / "mcp.json"
DEFAULT_TASKS_DB_PATH = PROJECT_ROOT / "config" / "tasks.db"
DEFAULT_SCHEDULES_DB_PATH = PROJECT_ROOT / "config" / "schedules.db"
DEFAULT_MONITORS_DB_PATH = PROJECT_ROOT / "config" / "monitors.db"


def _parse_bool(value: str | None, default: bool = False) -> bool:
    if value is None or not value.strip():
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


def _parse_int(value: str | None, default: int, *, minimum: int = 1) -> int:
    if value is None or not value.strip():
        return default
    try:
        return max(minimum, int(value.strip()))
    except ValueError:
        return default


def _parse_float(value: str | None, default: float, *, minimum: float = 0.0) -> float:
    if value is None or not value.strip():
        return default
    try:
        return max(minimum, float(value.strip()))
    except ValueError:
        return default


def load_dotenv(path: str | Path = DEFAULT_ENV_FILE) -> dict[str, str]:
    """Parse a simple KEY=VALUE `.env` file without executing shell syntax."""
    env_path = Path(path)
    if not env_path.is_file():
        return {}
    loaded: dict[str, str] = {}
    for raw_line in env_path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export "):].strip()
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
            val = val[1:-1]
        if key:
            loaded[key] = val
    return loaded


@dataclass(frozen=True)
class RuntimeConfig:
    """Configuration for the standalone J.A.R.V.I.S. runtime."""

    provider: str = "mock"
    cloud_base_url: str = ""
    cloud_model: str = ""
    cloud_api_key: str = ""
    cloud_api_key_env: str = ""
    local_enabled: bool = False
    local_style: str = "ollama"  # "ollama" or "openai"
    local_base_url: str = "http://127.0.0.1:11434"
    local_model: str = ""
    max_retries: int = 3
    retry_base_delay: float = 0.5
    retry_max_delay: float = 16.0
    max_tool_steps: int = 8
    tool_timeout_seconds: float = 25.0
    request_timeout_seconds: float = 60.0
    max_history_messages: int = 40
    debug: bool = False
    hypruse_bin: Path = DEFAULT_HYPRUSE_BIN
    memory_enabled: bool = True
    memory_db_path: Path = DEFAULT_MEMORY_DB_PATH
    memory_max_context_items: int = 5
    memory_max_context_chars: int = 800
    memory_project: str = "J.A.R.V.I.S."
    audit_enabled: bool = True
    audit_db_path: Path = DEFAULT_AUDIT_DB_PATH
    mcp_enabled: bool = True
    mcp_config_path: Path = DEFAULT_MCP_CONFIG_PATH
    tasks_db_path: Path = DEFAULT_TASKS_DB_PATH
    task_timeout_seconds: float = 180.0
    max_concurrent_tasks: int = 3
    max_tools_per_turn: int = 24
    scheduler_enabled: bool = True
    schedules_db_path: Path = DEFAULT_SCHEDULES_DB_PATH
    timezone: str = "UTC"
    skills_dir: str = ""
    monitors_enabled: bool = True
    monitors_db_path: Path = DEFAULT_MONITORS_DB_PATH
    monitor_poll_seconds: float = 5.0
    cloud_vision_consent: bool = False
    voice_notifications_enabled: bool = True

    @classmethod
    def from_env(
        cls,
        env: Mapping[str, str] | None = None,
        *,
        env_file: str | Path | None = DEFAULT_ENV_FILE,
        provider_override: str | None = None,
        model_override: str | None = None,
        debug_override: bool | None = None,
    ) -> "RuntimeConfig":
        merged: dict[str, str] = {}
        if env_file is not None:
            merged.update(load_dotenv(env_file))
        source = os.environ if env is None else env
        for k, v in source.items():
            merged[k] = v

        provider = resolve_provider_name(
            provider_override or merged.get("JARVIS_PROVIDER") or "mock"
        )
        preset = get_provider_preset(provider)

        cloud_base_url = merged.get("JARVIS_CLOUD_BASE_URL", "").strip()
        if not cloud_base_url and preset is not None:
            cloud_base_url = preset.base_url

        cloud_model = (model_override or merged.get("JARVIS_CLOUD_MODEL") or "").strip()
        if not cloud_model and preset is not None:
            cloud_model = preset.default_model

        cloud_api_key = merged.get("JARVIS_CLOUD_API_KEY", "").strip()
        cloud_api_key_env = "JARVIS_CLOUD_API_KEY" if cloud_api_key else ""
        if not cloud_api_key and preset is not None:
            preset_key = merged.get(preset.api_key_env, "").strip()
            if preset_key:
                cloud_api_key = preset_key
                cloud_api_key_env = preset.api_key_env
            else:
                cloud_api_key_env = preset.api_key_env

        local_style = (merged.get("JARVIS_LOCAL_STYLE") or "ollama").strip().lower()
        if local_style not in ("ollama", "openai"):
            local_style = "ollama"

        hypruse_raw = merged.get("JARVIS_HYPRUSE_BIN", "").strip()
        hypruse_bin = Path(hypruse_raw) if hypruse_raw else DEFAULT_HYPRUSE_BIN
        mem_db_raw = merged.get("JARVIS_MEMORY_DB_PATH", "").strip()
        audit_db_raw = merged.get("JARVIS_AUDIT_DB_PATH", "").strip()
        mcp_cfg_raw = merged.get("JARVIS_MCP_CONFIG_PATH", "").strip()
        tasks_db_raw = merged.get("JARVIS_TASKS_DB_PATH", "").strip()
        schedules_db_raw = merged.get("JARVIS_SCHEDULES_DB_PATH", "").strip()
        monitors_db_raw = merged.get("JARVIS_MONITORS_DB_PATH", "").strip()

        return cls(
            provider=provider,
            cloud_base_url=cloud_base_url,
            cloud_model=cloud_model,
            cloud_api_key=cloud_api_key,
            cloud_api_key_env=cloud_api_key_env,
            local_enabled=_parse_bool(merged.get("JARVIS_LOCAL_ENABLED"), default=False),
            local_style=local_style,
            local_base_url=(merged.get("JARVIS_LOCAL_BASE_URL") or "http://127.0.0.1:11434").strip(),
            local_model=merged.get("JARVIS_LOCAL_MODEL", "").strip(),
            max_retries=_parse_int(merged.get("JARVIS_MAX_RETRIES"), 3, minimum=0),
            retry_base_delay=_parse_float(merged.get("JARVIS_RETRY_BASE_DELAY"), 0.5, minimum=0.0),
            retry_max_delay=_parse_float(merged.get("JARVIS_RETRY_MAX_DELAY"), 16.0, minimum=0.0),
            max_tool_steps=_parse_int(merged.get("JARVIS_MAX_TOOL_STEPS"), 8, minimum=1),
            tool_timeout_seconds=_parse_float(merged.get("JARVIS_TOOL_TIMEOUT_SECONDS"), 25.0, minimum=0.5),
            request_timeout_seconds=_parse_float(merged.get("JARVIS_REQUEST_TIMEOUT_SECONDS"), 60.0, minimum=1.0),
            max_history_messages=_parse_int(merged.get("JARVIS_MAX_HISTORY_MESSAGES"), 40, minimum=4),
            debug=_parse_bool(merged.get("JARVIS_DEBUG"), default=False)
            if debug_override is None
            else debug_override,
            hypruse_bin=hypruse_bin,
            memory_enabled=_parse_bool(merged.get("JARVIS_MEMORY_ENABLED"), default=True),
            memory_db_path=Path(mem_db_raw) if mem_db_raw else DEFAULT_MEMORY_DB_PATH,
            memory_max_context_items=_parse_int(merged.get("JARVIS_MEMORY_MAX_CONTEXT_ITEMS"), 5, minimum=1),
            memory_max_context_chars=_parse_int(merged.get("JARVIS_MEMORY_MAX_CONTEXT_CHARS"), 800, minimum=100),
            memory_project=(merged.get("JARVIS_MEMORY_PROJECT") or "J.A.R.V.I.S.").strip(),
            audit_enabled=_parse_bool(merged.get("JARVIS_AUDIT_ENABLED"), default=True),
            audit_db_path=Path(audit_db_raw) if audit_db_raw else DEFAULT_AUDIT_DB_PATH,
            mcp_enabled=_parse_bool(merged.get("JARVIS_MCP_ENABLED"), default=True),
            mcp_config_path=Path(mcp_cfg_raw) if mcp_cfg_raw else DEFAULT_MCP_CONFIG_PATH,
            tasks_db_path=Path(tasks_db_raw) if tasks_db_raw else DEFAULT_TASKS_DB_PATH,
            task_timeout_seconds=_parse_float(merged.get("JARVIS_TASK_TIMEOUT_SECONDS"), 180.0, minimum=5.0),
            max_concurrent_tasks=_parse_int(merged.get("JARVIS_MAX_CONCURRENT_TASKS"), 3, minimum=1),
            max_tools_per_turn=_parse_int(merged.get("JARVIS_MAX_TOOLS_PER_TURN"), 24, minimum=4),
            scheduler_enabled=_parse_bool(merged.get("JARVIS_SCHEDULER_ENABLED"), default=True),
            schedules_db_path=Path(schedules_db_raw) if schedules_db_raw else DEFAULT_SCHEDULES_DB_PATH,
            timezone=(merged.get("JARVIS_TIMEZONE") or "UTC").strip(),
            skills_dir=merged.get("JARVIS_SKILLS_DIR", "").strip(),
            monitors_enabled=_parse_bool(merged.get("JARVIS_MONITORS_ENABLED"), default=True),
            monitors_db_path=Path(monitors_db_raw) if monitors_db_raw else DEFAULT_MONITORS_DB_PATH,
            monitor_poll_seconds=_parse_float(merged.get("JARVIS_MONITOR_POLL_SECONDS"), 5.0, minimum=0.5),
            cloud_vision_consent=_parse_bool(merged.get("JARVIS_CLOUD_VISION_CONSENT"), default=False),
            voice_notifications_enabled=_parse_bool(merged.get("JARVIS_VOICE_NOTIFICATIONS_ENABLED"), default=True),
        )

    def safe_dict(self) -> dict[str, Any]:
        """Return a redacted dictionary safe for logs and CLI display."""
        return {
            "provider": self.provider,
            "cloud_base_url": self.cloud_base_url or "<unset>",
            "cloud_model": self.cloud_model or "<unset>",
            "cloud_api_key": "<set>" if self.cloud_api_key else "<unset>",
            "cloud_api_key_env": self.cloud_api_key_env or "<unset>",
            "local_enabled": self.local_enabled,
            "local_style": self.local_style,
            "local_base_url": self.local_base_url,
            "local_model": self.local_model or "<unset>",
            "max_retries": self.max_retries,
            "retry_base_delay": self.retry_base_delay,
            "retry_max_delay": self.retry_max_delay,
            "max_tool_steps": self.max_tool_steps,
            "tool_timeout_seconds": self.tool_timeout_seconds,
            "request_timeout_seconds": self.request_timeout_seconds,
            "max_history_messages": self.max_history_messages,
            "debug": self.debug,
            "hypruse_bin": str(self.hypruse_bin),
            "memory_enabled": self.memory_enabled,
            "memory_db_path": str(self.memory_db_path),
            "memory_max_context_items": self.memory_max_context_items,
            "memory_max_context_chars": self.memory_max_context_chars,
            "memory_project": self.memory_project,
            "audit_enabled": self.audit_enabled,
            "audit_db_path": str(self.audit_db_path),
            "mcp_enabled": self.mcp_enabled,
            "mcp_config_path": str(self.mcp_config_path),
            "tasks_db_path": str(self.tasks_db_path),
            "task_timeout_seconds": self.task_timeout_seconds,
            "max_concurrent_tasks": self.max_concurrent_tasks,
            "max_tools_per_turn": self.max_tools_per_turn,
            "scheduler_enabled": self.scheduler_enabled,
            "schedules_db_path": str(self.schedules_db_path),
            "timezone": self.timezone,
            "skills_dir": self.skills_dir or "<default>",
            "monitors_enabled": self.monitors_enabled,
            "monitors_db_path": str(self.monitors_db_path),
            "monitor_poll_seconds": self.monitor_poll_seconds,
            "cloud_vision_consent": self.cloud_vision_consent,
            "voice_notifications_enabled": self.voice_notifications_enabled,
        }


def build_provider(config: RuntimeConfig) -> ModelProvider:
    """Construct the configured AI provider (with retries and optional local fallback)."""
    name = resolve_provider_name(config.provider)
    if name == "mock":
        return MockProvider()

    cloud_retry = RetryConfig(
        max_retries=config.max_retries,
        base_delay=config.retry_base_delay,
        max_delay=config.retry_max_delay,
    )
    local_retry = RetryConfig(max_retries=1, base_delay=0.25, max_delay=1.0)

    local_fallback: ModelProvider | None = None
    if config.local_enabled and config.local_model:
        local_fallback = LocalHttpProvider(
            base_url=config.local_base_url,
            model=config.local_model,
            style="openai" if config.local_style == "openai" else "ollama",
            timeout=config.request_timeout_seconds,
            retry=local_retry,
        )

    if name in ("ollama", "local_ollama"):
        return LocalHttpProvider(
            base_url=config.local_base_url,
            model=config.local_model or "local-model",
            style="ollama",
            timeout=config.request_timeout_seconds,
            retry=local_retry,
        )

    if name in ("llamacpp", "local_openai"):
        return LocalHttpProvider(
            base_url=config.local_base_url,
            model=config.local_model or "local-model",
            style="openai",
            timeout=config.request_timeout_seconds,
            retry=local_retry,
        )

    preset = get_provider_preset(name)
    if name == "anthropic" or (preset is not None and preset.protocol == "anthropic"):
        primary: ModelProvider = AnthropicProvider(
            base_url=config.cloud_base_url or (preset.base_url if preset else "https://api.anthropic.com"),
            model=config.cloud_model or (preset.default_model if preset else ""),
            api_key=config.cloud_api_key,
            timeout=config.request_timeout_seconds,
            retry=cloud_retry,
        )
        return ProviderRouter(primary, local_fallback) if local_fallback else primary

    if name == "openai_compat" or (preset is not None and preset.protocol == "openai_compat"):
        primary = OpenAICompatibleProvider(
            base_url=config.cloud_base_url or (preset.base_url if preset else ""),
            model=config.cloud_model or (preset.default_model if preset else ""),
            api_key=config.cloud_api_key,
            name=name,
            timeout=config.request_timeout_seconds,
            extra_headers=preset.extra_headers if preset else None,
            retry=cloud_retry,
        )
        return ProviderRouter(primary, local_fallback) if local_fallback else primary

    raise ValueError(
        f"Unsupported provider '{config.provider}'. "
        "Choose one of: mock, nvidia (nemotron), openrouter, openai, "
        "gemini_compat (gemini), anthropic (claude), openai_compat, ollama, llamacpp."
    )
