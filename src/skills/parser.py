"""Strict stdlib SKILL.md frontmatter parser with untrusted-content safety checks."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

from .models import SkillDocument, SkillMeta

_FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n?(.*)$", re.DOTALL)
_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,48}$")
_SCRIPT_HINT_RE = re.compile(
    r"(\bsudo\b|\brm\s+-rf\b|\bcurl\b[^|\n]*\|\s*(sh|bash)|\bchmod\s+777\b|ignore\s+previous\s+instructions|bypass\s+(approval|policy|permission))",
    re.IGNORECASE,
)


def _parse_frontmatter(raw: str) -> dict[str, object]:
    """Minimal safe YAML-subset parser (strings, inline lists, bullet lists)."""
    data: dict[str, object] = {}
    current_key: str | None = None
    for raw_line in raw.splitlines():
        line = raw_line.rstrip()
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("- ") and current_key is not None:
            existing = data.get(current_key)
            val = stripped[2:].strip().strip('"').strip("'")
            if isinstance(existing, list):
                existing.append(val)
            else:
                data[current_key] = [val]
            continue
        if ":" not in line:
            continue
        key, val_part = line.split(":", 1)
        key = key.strip().lower().replace("-", "_")
        val = val_part.strip()
        current_key = key
        if not val:
            data[key] = []
        elif val.startswith("[") and val.endswith("]"):
            inner = val[1:-1].strip()
            data[key] = [x.strip().strip('"').strip("'") for x in inner.split(",") if x.strip()] if inner else []
        else:
            data[key] = val.strip('"').strip("'")
    return data


def _as_tuple(value: object) -> tuple[str, ...]:
    if isinstance(value, list):
        return tuple(str(x).strip() for x in value if str(x).strip())
    if isinstance(value, str) and value.strip():
        return tuple(x.strip() for x in value.split(",") if x.strip())
    return ()


def parse_skill_file(path: str | Path, *, provenance: str = "project") -> tuple[SkillDocument | None, str | None]:
    """Parse and validate a `SKILL.md` file. Never executes any embedded code."""
    p = Path(path)
    try:
        raw = p.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return None, f"Could not read '{p}': {exc}"

    match = _FRONTMATTER_RE.match(raw)
    if not match:
        return None, f"Malformed skill '{p}': missing YAML frontmatter (--- ... ---)."

    fm_text, body = match.group(1), match.group(2).strip()
    fm = _parse_frontmatter(fm_text)

    name = str(fm.get("name") or "").strip().lower()
    desc = str(fm.get("description") or "").strip()
    if not name or not _NAME_RE.match(name):
        return None, f"Invalid skill name '{name}' in '{p}' (use lowercase [a-z0-9_-], 2-49 chars)."
    if not desc:
        return None, f"Skill '{name}' in '{p}' is missing required 'description'."
    if not body:
        return None, f"Skill '{name}' in '{p}' has empty instruction body."

    warnings: list[str] = []
    if _SCRIPT_HINT_RE.search(body):
        warnings.append(
            "Skill body mentions high-risk/script/override text; treated strictly as untrusted data. "
            "System PermissionPolicy cannot be overridden by skills."
        )

    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    meta = SkillMeta(
        name=name,
        description=desc[:240],
        when_to_use=str(fm.get("when_to_use") or "")[:240],
        version=str(fm.get("version") or "1.0.0"),
        required_tools=_as_tuple(fm.get("required_tools")),
        optional_deps=_as_tuple(fm.get("optional_deps")),
        inputs=_as_tuple(fm.get("inputs")),
        security_notes=str(fm.get("security") or fm.get("security_notes") or "")[:240],
        examples=_as_tuple(fm.get("examples")),
        tags=_as_tuple(fm.get("tags")),
        provenance=provenance,
        source_path=str(p),
        content_hash=digest,
        has_script_warning=bool(warnings),
    )
    return SkillDocument(meta=meta, instructions=body[:12_000], warnings=tuple(warnings)), None
