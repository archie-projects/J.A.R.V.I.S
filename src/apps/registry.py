"""Application discovery registry scanning XDG `.desktop` directories."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Sequence

from .models import AppEntry
from .parser import _normalize_alias, parse_desktop_file


def default_desktop_dirs() -> tuple[Path, ...]:
    """Return standard XDG application directories (user overrides system)."""
    xdg_data_home = os.environ.get("XDG_DATA_HOME", "").strip()
    user_dir = (
        Path(xdg_data_home) / "applications"
        if xdg_data_home
        else Path.home() / ".local" / "share" / "applications"
    )
    return (user_dir, Path("/usr/share/applications"))


class AppRegistry:
    """Read-only, provider-independent catalogue of installed desktop apps."""

    def __init__(
        self,
        search_dirs: Sequence[Path | str] | None = None,
        *,
        extra_bin_dirs: Sequence[str] = (),
    ) -> None:
        self.search_dirs = tuple(Path(d) for d in (search_dirs if search_dirs is not None else default_desktop_dirs()))
        self.extra_bin_dirs = tuple(extra_bin_dirs)
        self._apps: dict[str, AppEntry] = {}
        self.refresh()

    def refresh(self) -> int:
        """Scan configured `.desktop` directories (earlier dirs win on ID collision)."""
        discovered: dict[str, AppEntry] = {}
        for directory in self.search_dirs:
            if not directory.is_dir():
                continue
            try:
                files = sorted(directory.glob("*.desktop"))
            except OSError:
                continue
            for path in files:
                if not path.is_file():
                    continue
                desktop_id = path.stem
                if desktop_id in discovered:
                    continue  # user directory takes precedence over system directory
                entry = parse_desktop_file(
                    path,
                    source_dir=str(directory),
                    extra_bin_dirs=self.extra_bin_dirs,
                )
                if entry is not None:
                    discovered[desktop_id] = entry
        self._apps = discovered
        return len(self._apps)

    def _score_match(self, entry: AppEntry, norm_query: str) -> int:
        if not norm_query:
            return 10
        score = 0
        name_n = _normalize_alias(entry.name)
        id_n = _normalize_alias(entry.desktop_id)
        exe_n = _normalize_alias(os.path.basename(entry.executable))
        wm_n = _normalize_alias(entry.startup_wm_class)

        if norm_query in (name_n, id_n, exe_n, wm_n):
            score = 100
        elif norm_query in entry.aliases:
            score = 92
        elif name_n.startswith(norm_query) or id_n.startswith(norm_query) or exe_n.startswith(norm_query):
            score = 78
        elif any(a.startswith(norm_query) for a in entry.aliases):
            score = 70
        elif norm_query in name_n or norm_query in id_n or norm_query in exe_n:
            score = 55
        elif any(norm_query in a for a in entry.aliases):
            score = 45
        elif norm_query in _normalize_alias(entry.comment):
            score = 25
        else:
            return 0

        if entry.available:
            score += 6
        if not entry.no_display:
            score += 3
        return score

    def list_apps(
        self,
        *,
        query: str = "",
        include_hidden: bool = False,
        only_available: bool = True,
        limit: int = 50,
    ) -> list[AppEntry]:
        """Return matching apps sorted by relevance then display name."""
        norm_q = _normalize_alias(query)
        scored: list[tuple[int, str, AppEntry]] = []
        for entry in self._apps.values():
            if not include_hidden and entry.no_display:
                continue
            if only_available and not entry.available:
                continue
            s = self._score_match(entry, norm_q)
            if s > 0:
                scored.append((s, entry.name.lower(), entry))
        scored.sort(key=lambda item: (-item[0], item[1]))
        return [entry for _, _, entry in scored[: max(1, min(200, int(limit)))]]

    def find_app(
        self,
        query: str,
        *,
        only_available: bool = False,
    ) -> AppEntry | None:
        """Resolve a spoken or written app name/alias to the best matching `AppEntry`."""
        norm_q = _normalize_alias(query)
        if not norm_q:
            return None
        best_score = 0
        best_entry: AppEntry | None = None
        for entry in self._apps.values():
            if only_available and not entry.available:
                continue
            s = self._score_match(entry, norm_q)
            if s > best_score:
                best_score = s
                best_entry = entry
        return best_entry if best_score >= 45 else None

    def suggest(self, query: str, *, limit: int = 5) -> list[str]:
        norm_q = _normalize_alias(query)
        if not norm_q:
            return []
        matches = self.list_apps(query=query, only_available=True, limit=limit)
        if matches:
            return [m.name for m in matches]
        # Partial token fallback (e.g. "helium app" -> match "helium")
        tokens = [t for t in norm_q.split() if len(t) >= 3]
        seen: set[str] = set()
        out: list[str] = []
        for tok in tokens:
            for m in self.list_apps(query=tok, only_available=True, limit=limit):
                if m.name not in seen:
                    seen.add(m.name)
                    out.append(m.name)
                    if len(out) >= limit:
                        return out
        return out

    def __len__(self) -> int:
        return len(self._apps)
