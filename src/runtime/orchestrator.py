"""Main J.A.R.V.I.S. orchestrator loop connecting brain, memory, context, and tools."""

from __future__ import annotations

import logging
import sqlite3
from dataclasses import dataclass, field
from typing import Any

from src.brain import ConversationContext, Message, ModelProvider, ProviderError, Role
from src.memory import MemoryStore

from .dispatcher import ToolDispatcher
from .tools import ToolExecutionResult, ToolRegistry

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class TurnResult:
    """Complete outcome of handling one user turn."""

    reply: str
    provider: str
    model: str
    steps_used: int
    tool_trace: list[ToolExecutionResult] = field(default_factory=list)
    stopped_reason: str = "completed"
    error: str | None = None


class JarvisOrchestrator:
    """Coordinates conversation context, bounded memory recall, AI turns, and tools."""

    def __init__(
        self,
        provider: ModelProvider,
        registry: ToolRegistry | None = None,
        *,
        context: ConversationContext | None = None,
        dispatcher: ToolDispatcher | None = None,
        memory_store: MemoryStore | None = None,
        memory_project: str | None = None,
        memory_max_items: int = 5,
        memory_max_chars: int = 800,
        tool_selector: Any = None,
        skill_registry: Any = None,
        conversation_tracker: Any = None,
        max_tool_steps: int = 8,
        tool_timeout_seconds: float = 25.0,
    ) -> None:
        self.provider = provider
        self.registry = registry or ToolRegistry()
        self.context = context or ConversationContext()
        self.dispatcher = dispatcher or ToolDispatcher(
            self.registry,
            timeout_seconds=tool_timeout_seconds,
        )
        self.memory_store = memory_store
        self.memory_project = memory_project
        self.memory_max_items = max(0, int(memory_max_items))
        self.memory_max_chars = max(0, int(memory_max_chars))
        self.tool_selector = tool_selector
        self.skill_registry = skill_registry
        self.conversation_tracker = conversation_tracker
        self.max_tool_steps = max(1, int(max_tool_steps))

    def _build_messages_with_memory(self, query: str) -> list[Message]:
        """Inject compact skill index, conversation context, and bounded memories transiently."""
        msgs = self.context.messages()
        insert_at = 1 if msgs and msgs[0].role == Role.SYSTEM else 0

        if self.skill_registry is not None and hasattr(self.skill_registry, "index_summary"):
            try:
                skill_idx = self.skill_registry.index_summary()
            except Exception as exc:
                logger.warning("Skill index warning in orchestrator: %s", exc)
                skill_idx = ""
            if skill_idx:
                msgs.insert(insert_at, Message(role=Role.SYSTEM, content=skill_idx))
                insert_at += 1

        if self.conversation_tracker is not None and hasattr(self.conversation_tracker, "format_context_block"):
            try:
                convo_blk = self.conversation_tracker.format_context_block(query)
            except Exception as exc:
                logger.warning("ConversationTracker warning in orchestrator: %s", exc)
                convo_blk = ""
            if convo_blk:
                msgs.insert(insert_at, Message(role=Role.SYSTEM, content=convo_blk))
                insert_at += 1

        if self.memory_store is None or self.memory_max_items <= 0:
            return msgs
        try:
            block = self.memory_store.format_for_context(
                query,
                project=self.memory_project,
                max_items=self.memory_max_items,
                max_chars=self.memory_max_chars,
            )
        except (sqlite3.Error, OSError, ValueError) as exc:
            logger.warning("Memory retrieval failed (continuing without memory): %s", exc)
            return msgs
        if not block:
            return msgs
        msgs.insert(insert_at, Message(role=Role.SYSTEM, content=block))
        return msgs

    def handle_user_message(self, text: str) -> TurnResult:
        """Process a single user utterance through optional multi-step tool calls."""
        user_text = text.strip()
        if not user_text:
            return TurnResult(
                reply="",
                provider=self.provider.name,
                model=self.provider.model,
                steps_used=0,
                stopped_reason="empty_input",
            )

        self.context.add_user(user_text)
        if self.conversation_tracker is not None:
            self.conversation_tracker.record_turn("user", user_text, source="orchestrator")
        trace: list[ToolExecutionResult] = []
        last_provider = self.provider.name
        last_model = self.provider.model

        for step in range(1, self.max_tool_steps + 1):
            recent_txt = " ".join(r.tool for r in trace[-4:])
            tool_specs = (
                self.tool_selector.select(user_text, recent_context=recent_txt)
                if self.tool_selector is not None
                else self.registry.specs()
            )
            try:
                response = self.provider.generate(
                    self._build_messages_with_memory(user_text),
                    tools=tool_specs if tool_specs else None,
                )
            except ProviderError as exc:
                logger.warning("Provider error during step %d: %s", step, exc)
                msg = f"I could not reach the AI provider ({exc.provider}): {exc}"
                return TurnResult(
                    reply=msg,
                    provider=exc.provider,
                    model=last_model,
                    steps_used=step,
                    tool_trace=trace,
                    stopped_reason="provider_error",
                    error=str(exc),
                )

            last_provider = response.provider or self.provider.name
            last_model = response.model or self.provider.model

            self.context.add_assistant(
                content=response.content,
                tool_calls=response.tool_calls,
            )

            if not response.tool_calls:
                if self.conversation_tracker is not None and response.content:
                    self.conversation_tracker.record_turn("assistant", response.content, source="orchestrator")
                return TurnResult(
                    reply=response.content,
                    provider=last_provider,
                    model=last_model,
                    steps_used=step,
                    tool_trace=trace,
                    stopped_reason="completed",
                )

            for call in response.tool_calls:
                result = self.dispatcher.dispatch(call)
                trace.append(result)
                self.context.add_tool_result(
                    tool_call_id=call.id,
                    name=call.name,
                    content=result.to_json(),
                )

        return TurnResult(
            reply=(
                f"I reached the safety limit of {self.max_tool_steps} reasoning/tool "
                "step(s) for this request and paused to prevent a loop."
            ),
            provider=last_provider,
            model=last_model,
            steps_used=self.max_tool_steps,
            tool_trace=trace,
            stopped_reason="max_steps_reached",
        )
