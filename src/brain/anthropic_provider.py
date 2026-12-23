"""Anthropic Messages API HTTP adapter (stdlib only, no SDK required)."""

from __future__ import annotations

from typing import Any, Sequence

from .http_utils import RetryConfig, post_json
from .models import Message, ModelResponse, ProviderError, Role, ToolCall, ToolSpec


class AnthropicProvider:
    """Adapter speaking the Anthropic Messages API (`/v1/messages`)."""

    def __init__(
        self,
        *,
        model: str,
        api_key: str = "",
        base_url: str = "https://api.anthropic.com",
        api_version: str = "2023-06-01",
        max_tokens: int = 1024,
        timeout: float = 60.0,
        name: str = "anthropic",
        retry: RetryConfig | None = None,
    ) -> None:
        self.name = name
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.api_version = api_version
        self.max_tokens = max_tokens
        self.timeout = timeout
        self._api_key = api_key
        self.retry = retry

    def generate(
        self,
        messages: Sequence[Message],
        tools: Sequence[ToolSpec] | None = None,
    ) -> ModelResponse:
        if not self._api_key:
            raise ProviderError(
                f"{self.name} API key is not set (configure JARVIS_CLOUD_API_KEY).",
                provider=self.name,
                unavailable=True,
            )

        system_parts: list[str] = []
        api_messages: list[dict[str, Any]] = []
        for msg in messages:
            if msg.role == Role.SYSTEM:
                if msg.content:
                    system_parts.append(msg.content)
            elif msg.role == Role.USER:
                api_messages.append({"role": "user", "content": msg.content})
            elif msg.role == Role.ASSISTANT:
                blocks: list[dict[str, Any]] = []
                if msg.content:
                    blocks.append({"type": "text", "text": msg.content})
                for tc in msg.tool_calls:
                    blocks.append({
                        "type": "tool_use",
                        "id": tc.id,
                        "name": tc.name,
                        "input": tc.arguments,
                    })
                api_messages.append({"role": "assistant", "content": blocks or ""})
            elif msg.role == Role.TOOL:
                api_messages.append({
                    "role": "user",
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_use_id": msg.tool_call_id or "",
                            "content": msg.content,
                        }
                    ],
                })

        payload: dict[str, Any] = {
            "model": self.model,
            "max_tokens": self.max_tokens,
            "messages": api_messages,
        }
        if system_parts:
            payload["system"] = "\n\n".join(system_parts)
        if tools:
            payload["tools"] = [
                {
                    "name": t.name,
                    "description": t.description,
                    "input_schema": t.parameters,
                }
                for t in tools
            ]

        endpoint = (
            self.base_url
            if self.base_url.endswith("/v1/messages")
            else f"{self.base_url}/v1/messages"
        )
        headers = {
            "x-api-key": self._api_key,
            "anthropic-version": self.api_version,
        }
        raw = post_json(
            endpoint,
            payload,
            headers=headers,
            timeout=self.timeout,
            provider=self.name,
            secrets=(self._api_key,),
            retry=self.retry,
        )
        return self._parse_response(raw)

    def _parse_response(self, raw: dict[str, Any]) -> ModelResponse:
        text_parts: list[str] = []
        tool_calls: list[ToolCall] = []
        for idx, block in enumerate(raw.get("content") or []):
            if not isinstance(block, dict):
                continue
            btype = block.get("type")
            if btype == "text":
                text_parts.append(str(block.get("text") or ""))
            elif btype == "tool_use":
                args = block.get("input")
                tool_calls.append(
                    ToolCall(
                        id=str(block.get("id") or f"toolu_{idx + 1}"),
                        name=str(block.get("name") or ""),
                        arguments=args if isinstance(args, dict) else {},
                    )
                )

        usage_raw = raw.get("usage") or {}
        usage: dict[str, int] = {}
        if isinstance(usage_raw.get("input_tokens"), int):
            usage["prompt_tokens"] = usage_raw["input_tokens"]
        if isinstance(usage_raw.get("output_tokens"), int):
            usage["completion_tokens"] = usage_raw["output_tokens"]

        return ModelResponse(
            content="\n".join(text_parts).strip(),
            tool_calls=tuple(tool_calls),
            provider=self.name,
            model=str(raw.get("model") or self.model),
            finish_reason=str(raw.get("stop_reason") or "stop"),
            usage=usage,
            raw=raw,
        )
