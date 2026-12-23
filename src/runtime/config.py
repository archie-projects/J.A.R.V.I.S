"""Environment-based runtime configuration with safe `.env` loading."""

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
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_ENV_FILE = PROJECT_ROOT / ".env"
DEFAULT_HYPRUSE_BIN = PROJECT_ROOT / "bin" / "hypruse"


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


def _parse_float(value: str | None, default: float, *, minimum: float = 0.5) -> float:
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
    local_enabled: bool = False
    local_style: str = "ollama"  # "ollama" or "openai"
    local_base_url: str = "http://127.0.0.1:11434"
    local_model: str = ""
    max_tool_steps: int = 8
    tool_timeout_seconds: float = 25.0
    request_timeout_seconds: float = 60.0
    max_history_messages: int = 40
    debug: bool = False
    hypruse_bin: Path = DEFAULT_HYPRUSE_BIN

    @classmethod
    def from_env(
        cls,
        env: Mapping[str, str] | None = None,
        *,
        env_file: str | Path | None = DEFAULT_ENV_FILE,
        provider_override: str | None = None,
        debug_override: bool | None = None,
    ) -> "RuntimeConfig":
        merged: dict[str, str] = {}
        if env_file is not None:
            merged.update(load_dotenv(env_file))
        source = os.environ if env is None else env
        for k, v in source.items():
            merged[k] = v

        provider = (provider_override or merged.get("JARVIS_PROVIDER") or "mock").strip().lower()
        local_style = (merged.get("JARVIS_LOCAL_STYLE") or "ollama").strip().lower()
        if local_style not in ("ollama", "openai"):
            local_style = "ollama"

        hypruse_raw = merged.get("JARVIS_HYPRUSE_BIN", "").strip()
        hypruse_bin = Path(hypruse_raw) if hypruse_raw else DEFAULT_HYPRUSE_BIN

        return cls(
            provider=provider,
            cloud_base_url=merged.get("JARVIS_CLOUD_BASE_URL", "").strip(),
            cloud_model=merged.get("JARVIS_CLOUD_MODEL", "").strip(),
            cloud_api_key=merged.get("JARVIS_CLOUD_API_KEY", "").strip(),
            local_enabled=_parse_bool(merged.get("JARVIS_LOCAL_ENABLED"), default=False),
            local_style=local_style,
            local_base_url=(merged.get("JARVIS_LOCAL_BASE_URL") or "http://127.0.0.1:11434").strip(),
            local_model=merged.get("JARVIS_LOCAL_MODEL", "").strip(),
            max_tool_steps=_parse_int(merged.get("JARVIS_MAX_TOOL_STEPS"), 8, minimum=1),
            tool_timeout_seconds=_parse_float(merged.get("JARVIS_TOOL_TIMEOUT_SECONDS"), 25.0, minimum=0.5),
            request_timeout_seconds=_parse_float(merged.get("JARVIS_REQUEST_TIMEOUT_SECONDS"), 60.0, minimum=1.0),
            max_history_messages=_parse_int(merged.get("JARVIS_MAX_HISTORY_MESSAGES"), 40, minimum=4),
            debug=_parse_bool(merged.get("JARVIS_DEBUG"), default=False)
            if debug_override is None
            else debug_override,
            hypruse_bin=hypruse_bin,
        )

    def safe_dict(self) -> dict[str, Any]:
        """Return a redacted dictionary safe for logs and CLI display."""
        return {
            "provider": self.provider,
            "cloud_base_url": self.cloud_base_url or "<unset>",
            "cloud_model": self.cloud_model or "<unset>",
            "cloud_api_key": "<set>" if self.cloud_api_key else "<unset>",
            "local_enabled": self.local_enabled,
            "local_style": self.local_style,
            "local_base_url": self.local_base_url,
            "local_model": self.local_model or "<unset>",
            "max_tool_steps": self.max_tool_steps,
            "tool_timeout_seconds": self.tool_timeout_seconds,
            "request_timeout_seconds": self.request_timeout_seconds,
            "max_history_messages": self.max_history_messages,
            "debug": self.debug,
            "hypruse_bin": str(self.hypruse_bin),
        }


def build_provider(config: RuntimeConfig) -> ModelProvider:
    """Construct the configured AI provider (with optional local fallback)."""
    name = config.provider.lower()
    if name == "mock":
        return MockProvider()

    local_fallback: ModelProvider | None = None
    if config.local_enabled and config.local_model:
        local_fallback = LocalHttpProvider(
            base_url=config.local_base_url,
            model=config.local_model,
            style="openai" if config.local_style == "openai" else "ollama",
            timeout=config.request_timeout_seconds,
        )

    if name in ("ollama", "local_ollama"):
        return LocalHttpProvider(
            base_url=config.local_base_url,
            model=config.local_model or "local-model",
            style="ollama",
            timeout=config.request_timeout_seconds,
        )

    if name in ("llamacpp", "local_openai"):
        return LocalHttpProvider(
            base_url=config.local_base_url,
            model=config.local_model or "local-model",
            style="openai",
            timeout=config.request_timeout_seconds,
        )

    if name in ("openai", "openai_compat", "openrouter", "gemini_compat"):
        primary: ModelProvider = OpenAICompatibleProvider(
            base_url=config.cloud_base_url,
            model=config.cloud_model,
            api_key=config.cloud_api_key,
            name=name,
            timeout=config.request_timeout_seconds,
        )
        return ProviderRouter(primary, local_fallback) if local_fallback else primary

    if name == "anthropic":
        primary = AnthropicProvider(
            base_url=config.cloud_base_url or "https://api.anthropic.com",
            model=config.cloud_model,
            api_key=config.cloud_api_key,
            timeout=config.request_timeout_seconds,
        )
        return ProviderRouter(primary, local_fallback) if local_fallback else primary

    raise ValueError(
        f"Unsupported provider '{config.provider}'. "
        "Choose one of: mock, openai_compat, openrouter, gemini_compat, "
        "anthropic, ollama, llamacpp."
    )
