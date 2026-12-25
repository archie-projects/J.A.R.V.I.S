"""Provider-independent AI brain models, interfaces, context, presets, and adapters."""

from .anthropic_provider import AnthropicProvider
from .context import ConversationContext
from .conversation import (
    ConversationTracker,
    ReferenceResolution,
    TurnRecord,
    classify_turn,
    extract_entities,
)
from .http_utils import RetryConfig, redact_secrets
from .local_provider import LocalHttpProvider
from .mock_provider import MockProvider
from .models import Message, ModelResponse, ProviderError, Role, ToolCall, ToolSpec
from .openai_compat import OpenAICompatibleProvider
from .presets import (
    PROVIDER_ALIASES,
    PROVIDER_PRESETS,
    ProviderPreset,
    get_provider_preset,
    list_provider_presets,
    resolve_provider_name,
)
from .provider import ModelProvider
from .router import ProviderRouter

__all__ = [
    "AnthropicProvider",
    "ConversationContext",
    "ConversationTracker",
    "LocalHttpProvider",
    "Message",
    "MockProvider",
    "ModelProvider",
    "ModelResponse",
    "OpenAICompatibleProvider",
    "PROVIDER_ALIASES",
    "PROVIDER_PRESETS",
    "ProviderError",
    "ProviderPreset",
    "ProviderRouter",
    "ReferenceResolution",
    "RetryConfig",
    "Role",
    "ToolCall",
    "ToolSpec",
    "TurnRecord",
    "classify_turn",
    "extract_entities",
    "get_provider_preset",
    "list_provider_presets",
    "redact_secrets",
    "resolve_provider_name",
]
