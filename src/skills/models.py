"""Data models for declarative SKILL.md metadata and lazy-loaded bodies."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class SkillMeta:
    """Compact index entry kept in memory so initial agent prompts stay small."""

    name: str
    description: str
    when_to_use: str = ""
    version: str = "1.0.0"
    required_tools: tuple[str, ...] = ()
    optional_deps: tuple[str, ...] = ()
    inputs: tuple[str, ...] = ()
    security_notes: str = ""
    examples: tuple[str, ...] = ()
    tags: tuple[str, ...] = ()
    provenance: str = "project"  # "project" | "user" | "external"
    source_path: str = ""
    content_hash: str = ""
    has_script_warning: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "when_to_use": self.when_to_use,
            "version": self.version,
            "required_tools": list(self.required_tools),
            "optional_deps": list(self.optional_deps),
            "inputs": list(self.inputs),
            "security_notes": self.security_notes,
            "examples": list(self.examples),
            "tags": list(self.tags),
            "provenance": self.provenance,
            "source_path": self.source_path,
            "content_hash": self.content_hash[:12],
            "has_script_warning": self.has_script_warning,
        }


@dataclass(frozen=True)
class SkillDocument:
    """Full skill definition loaded lazily only when relevant to the active task."""

    meta: SkillMeta
    instructions: str
    warnings: tuple[str, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, Any]:
        return {
            **self.meta.to_dict(),
            "instructions": self.instructions,
            "warnings": list(self.warnings),
        }
