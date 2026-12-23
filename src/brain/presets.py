"""Configurable provider presets for OpenAI-compatible and Anthropic cloud APIs.

Model IDs on free tiers change over time, so presets supply safe defaults that
can always be overridden via `JARVIS_CLOUD_MODEL` / `JARVIS_CLOUD_BASE_URL`.
No API keys are ever stored here, and consumer subscriptions are not assumed
to include API credits.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class ProviderPreset:
    """Metadata and defaults for a named cloud AI provider."""

    name: str
    protocol: str  # "openai_compat" or "anthropic"
    base_url: str
    api_key_env: str
    default_model: str = ""
    extra_headers: dict[str, str] = field(default_factory=dict)
    notes: str = ""


PROVIDER_PRESETS: dict[str, ProviderPreset] = {
    "nvidia": ProviderPreset(
        name="nvidia",
        protocol="openai_compat",
        base_url="https://integrate.api.nvidia.com/v1",
        api_key_env="NVIDIA_API_KEY",
        default_model="nvidia/nemotron-3.5-lightning-30b-a3b",
        notes=(
            "NVIDIA Build Nemotron free prototyping tier (~40 RPM, dynamic). "
            "OpenAI-compatible; supports tool calling."
        ),
    ),
    "openrouter": ProviderPreset(
        name="openrouter",
        protocol="openai_compat",
        base_url="https://openrouter.ai/api/v1",
        api_key_env="OPENROUTER_API_KEY",
        default_model="nvidia/nemotron-3.5-lightning:free",
        extra_headers={"X-Title": "J.A.R.V.I.S."},
        notes=(
            "OpenRouter free tier (20 RPM; 50 RPD standard or 1000 RPD after "
            "$10 lifetime credit). Set JARVIS_CLOUD_MODEL=openrouter/free or any :free ID."
        ),
    ),
    "openai": ProviderPreset(
        name="openai",
        protocol="openai_compat",
        base_url="https://api.openai.com/v1",
        api_key_env="OPENAI_API_KEY",
        default_model="",
        notes="OpenAI API (paid). Set JARVIS_CLOUD_MODEL explicitly.",
    ),
    "gemini_compat": ProviderPreset(
        name="gemini_compat",
        protocol="openai_compat",
        base_url="https://generativelanguage.googleapis.com/v1beta/openai",
        api_key_env="GEMINI_API_KEY",
        default_model="",
        notes="Gemini OpenAI-compatible API. Set JARVIS_CLOUD_MODEL explicitly.",
    ),
    "anthropic": ProviderPreset(
        name="anthropic",
        protocol="anthropic",
        base_url="https://api.anthropic.com",
        api_key_env="ANTHROPIC_API_KEY",
        default_model="",
        notes="Anthropic Messages API (paid). Set JARVIS_CLOUD_MODEL explicitly.",
    ),
}

PROVIDER_ALIASES: dict[str, str] = {
    "nemotron": "nvidia",
    "nvidia_nim": "nvidia",
    "gemini": "gemini_compat",
    "claude": "anthropic",
}


def resolve_provider_name(name: str) -> str:
    """Normalize provider name and resolve common aliases."""
    normalized = (name or "mock").strip().lower()
    return PROVIDER_ALIASES.get(normalized, normalized)


def get_provider_preset(name: str) -> ProviderPreset | None:
    """Return the preset for `name` (after alias resolution), or None."""
    return PROVIDER_PRESETS.get(resolve_provider_name(name))


def list_provider_presets() -> dict[str, dict[str, object]]:
    """Return a secret-free summary of all registered cloud provider presets."""
    return {
        key: {
            "protocol": p.protocol,
            "base_url": p.base_url,
            "api_key_env": p.api_key_env,
            "default_model": p.default_model or "<configure JARVIS_CLOUD_MODEL>",
            "notes": p.notes,
        }
        for key, p in PROVIDER_PRESETS.items()
    }
