"""Scalable dynamic tool selector preventing prompt bloat across large MCP registries."""

from __future__ import annotations

import re
from typing import Sequence

from src.brain.models import ToolSpec
from src.runtime.tools import ToolRegistry

_TOKEN_RE = re.compile(r"[a-z0-9]{2,}")
_STOPWORDS = frozenset({
    "the", "and", "for", "with", "that", "this", "from", "into", "your",
    "have", "what", "when", "where", "how", "can", "could", "would", "please",
    "just", "about", "then", "than", "make", "tell", "give", "want", "need",
    "you", "are", "was", "were", "will", "not", "but", "all", "one", "out",
})


def _tokenize(text: str) -> set[str]:
    return {t for t in _TOKEN_RE.findall(text.lower()) if t not in _STOPWORDS}


class ToolSelector:
    """Dynamically chooses the most relevant subset of registered tools for a turn.

    Avoids flooding the model context when dozens or hundreds of MCP tools are
    registered, while always keeping core observation/task capabilities visible
    when space allows.
    """

    def __init__(
        self,
        registry: ToolRegistry,
        *,
        max_tools: int = 24,
        always_include: Sequence[str] = (
            "desktop_observe",
            "find_app",
            "open_app",
            "memory_search",
            "task_list",
            "task_status",
        ),
    ) -> None:
        self.registry = registry
        self.max_tools = max(4, int(max_tools))
        self.always_include = tuple(always_include)

    def select(
        self,
        goal: str,
        *,
        recent_context: str = "",
        extra_include: Sequence[str] = (),
        max_tools: int | None = None,
    ) -> list[ToolSpec]:
        """Return up to `limit` relevant tool specs ranked for `goal`."""
        all_specs = self.registry.specs()
        limit = max(1, int(max_tools if max_tools is not None else self.max_tools))
        if len(all_specs) <= limit:
            return all_specs

        query_tokens = _tokenize(f"{goal} {recent_context}")
        pinned_set = set(self.always_include) | set(extra_include)

        scored: list[tuple[int, int, str, ToolSpec]] = []
        for spec in all_specs:
            is_pinned = 1 if spec.name in pinned_set else 0
            name_tokens = _tokenize(spec.name.replace("_", " ").replace("-", " "))
            desc_tokens = _tokenize(spec.description)
            overlap_name = len(query_tokens & name_tokens)
            overlap_desc = len(query_tokens & desc_tokens)
            score = (overlap_name * 5) + (overlap_desc * 2)
            # Mild bonus for exact substring matches of meaningful tokens inside tool name.
            low_name = spec.name.lower()
            for tok in query_tokens:
                if len(tok) >= 4 and tok in low_name:
                    score += 3
            if spec.category == "observe":
                score += 1
            scored.append((is_pinned, score, spec.name, spec))

        # Keep pinned tools first (bounded by limit), then highest relevance score.
        scored.sort(key=lambda item: (-item[0], -item[1], item[2]))
        return [item[3] for item in scored[:limit]]

    def capability_summary(self) -> str:
        """Compact summary of available tool groups for planning."""
        observe = self.registry.observe_names()
        action = self.registry.action_names()
        mcp_servers: dict[str, int] = {}
        for name in observe + action:
            if name.startswith("mcp_") and "__" in name:
                srv = name[4:].split("__", 1)[0]
                mcp_servers[srv] = mcp_servers.get(srv, 0) + 1
        parts = [
            f"{len(observe)} observation tools",
            f"{len(action)} action tools",
        ]
        if mcp_servers:
            srv_str = ", ".join(f"{k}({v})" for k, v in sorted(mcp_servers.items()))
            parts.append(f"MCP servers: {srv_str}")
        return "; ".join(parts)
