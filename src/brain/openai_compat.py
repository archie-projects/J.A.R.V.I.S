"""OpenAI-compatible Chat Completions HTTP adapter.

Supports OpenAI, OpenRouter, Gemini OpenAI-compatible endpoints, and local
OpenAI-compatible servers (llama.cpp server, vLLM, LM Studio).
Does not assume any consumer subscription grants API access or credits.
"""

from __future__ import annotations

import json
from typing import Any, Mapping, Sequence

from .http_utils import RetryConfig, post_json
from .models import Message, ModelResponse, ProviderError, Role, ToolCall, ToolSpec


def _to_openai_messages(messages: Sequence[Message]) -> list[dict[str, Any]]:
    payload: list[dict[str, Any]] = []
    for msg in messages:
        entry: dict[str, Any] = {"role": msg.role.value, "content": msg.content}
        if msg.role == Role.ASSISTANT and msg.tool_calls:
            entry["content"] = msg.content or None
            entry["tool_calls"] = [
                {
                    "id": tc.id,
                    "type": "function",
                    "function": {
                        "name": tc.name,
                        "arguments": json.dumps(tc.arguments),
                    },
                }
                for tc in msg.tool_calls
            ]
        elif msg.role == Role.TOOL:
            if msg.tool_call_id:
                entry["tool_call_id"] = msg.tool_call_id
            if msg.name:
                entry["name"] = msg.name
        payload.append(entry)
    return payload


def _to_openai_tools(tools: Sequence[ToolSpec] | None) -> list[dict[str, Any]]:
    if not tools:
        return []
    return [
        {
            "type": "function",
            "function": {
                "name": t.name,
                "description": t.description,
                "parameters": t.parameters,
            },
        }
        for t in tools
    ]


class OpenAICompatibleProvider:
    """Provider adapter speaking the OpenAI Chat Completions HTTP API."""

    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        api_key: str = "",
        name: str = "openai_compat",
        timeout: float = 60.0,
        require_api_key: bool = True,
        extra_headers: Mapping[str, str] | None = None,
        retry: RetryConfig | None = None,
    ) -> None:
        self.name = name
        self.model = model
        self.base_url = base_url.rstrip("/")
        self._api_key = api_key
        self.timeout = timeout
        self.require_api_key = require_api_key
        self._extra_headers = dict(extra_headers) if extra_headers else {}
        self.retry = retry

    def generate(
        self,
        messages: Sequence[Message],
        tools: Sequence[ToolSpec] | None = None,
    ) -> ModelResponse:
        if not self.base_url or not self.model:
            raise ProviderError(
                f"{self.name} requires both base_url and model to be configured.",
                provider=self.name,
                unavailable=True,
            )
        if self.require_api_key and not self._api_key:
            raise ProviderError(
                f"{self.name} API key is not set (configure JARVIS_CLOUD_API_KEY).",
                provider=self.name,
                unavailable=True,
            )

        endpoint = (
            self.base_url
            if self.base_url.endswith("/chat/completions")
            else f"{self.base_url}/chat/completions"
        )
        headers = dict(self._extra_headers)
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"

        body: dict[str, Any] = {
            "model": self.model,
            "messages": _to_openai_messages(messages),
        }
        tool_defs = _to_openai_tools(tools)
        if tool_defs:
            body["tools"] = tool_defs

        raw = post_json(
            endpoint,
            body,
            headers=headers,
            timeout=self.timeout,
            provider=self.name,
            secrets=(self._api_key,) if self._api_key else (),
            retry=self.retry,
        )
        return self._parse_response(raw)

    def _parse_response(self, raw: dict[str, Any]) -> ModelResponse:
        choices = raw.get("choices") or []
        if not choices or not isinstance(choices[0], dict):
            raise ProviderError(
                f"{self.name} returned no choices.",
                provider=self.name,
            )
        choice = choices[0]
        message = choice.get("message") or {}
        content = message.get("content") or ""
        if not isinstance(content, str):
            content = str(content)

        parsed_calls: list[ToolCall] = []
        for idx, tc in enumerate(message.get("tool_calls") or []):
            if not isinstance(tc, dict):
                continue
            fn = tc.get("function") or {}
            raw_args = fn.get("arguments", "{}")
            if isinstance(raw_args, str):
                try:
                    args = json.loads(raw_args) if raw_args.strip() else {}
                except json.JSONDecodeError:
                    args = {"_raw_arguments": raw_args}
            elif isinstance(raw_args, dict):
                args = raw_args
            else:
                args = {}
            parsed_calls.append(
                ToolCall(
                    id=str(tc.get("id") or f"call_{idx + 1}"),
                    name=str(fn.get("name") or ""),
                    arguments=args if isinstance(args, dict) else {},
                )
            )

        usage_raw = raw.get("usage") or {}
        usage: dict[str, int] = {}
        for k in ("prompt_tokens", "completion_tokens", "total_tokens"):
            if isinstance(usage_raw.get(k), int):
                usage[k] = usage_raw[k]

        return ModelResponse(
            content=content,
            tool_calls=tuple(parsed_calls),
            provider=self.name,
            model=str(raw.get("model") or self.model),
            finish_reason=str(choice.get("finish_reason") or "stop"),
            usage=usage,
            raw=raw,
        )
