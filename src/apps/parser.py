"""Safe XDG `.desktop` entry parser, field-code handler, and executable resolver."""

from __future__ import annotations

import configparser
import os
import re
import shlex
import urllib.parse
from pathlib import Path
from typing import Sequence

from .models import AppEntry

# Standard Linux desktop binary locations searched in addition to current PATH.
FALLBACK_BIN_DIRS: tuple[str, ...] = (
    "/usr/local/bin",
    "/usr/bin",
    "/bin",
    "/var/lib/flatpak/exports/bin",
    "/snap/bin",
)

# Single-letter XDG field codes dropped when launching without file/icon args.
_DROP_FIELD_CODES = frozenset({"%f", "%F", "%u", "%U", "%d", "%D", "%n", "%N", "%i", "%c", "%k", "%v", "%m"})
_URL_FIELD_CODES = frozenset({"%u", "%U"})
_SPLIT_LIST_RE = re.compile(r"[;]+")
_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")


def _default_search_path_dirs() -> list[str]:
    dirs: list[str] = []
    seen: set[str] = set()
    env_path = os.environ.get("PATH", "")
    candidates = [
        *env_path.split(os.pathsep),
        str(Path.home() / ".local" / "bin"),
        str(Path.home() / ".local" / "share" / "flatpak" / "exports" / "bin"),
        *FALLBACK_BIN_DIRS,
    ]
    for d in candidates:
        cleaned = d.strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            dirs.append(cleaned)
    return dirs


def resolve_executable(
    executable: str,
    *,
    extra_dirs: Sequence[str] = (),
) -> tuple[bool, str]:
    """Return `(available, resolved_path)` checking PATH and standard desktop bin dirs."""
    exe = (executable or "").strip()
    if not exe:
        return False, ""
    if os.path.isabs(exe):
        if os.path.isfile(exe) and os.access(exe, os.X_OK):
            return True, exe
        return False, exe

    search_dirs = list(extra_dirs) + _default_search_path_dirs()
    for directory in search_dirs:
        candidate = os.path.join(directory, exe)
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return True, candidate
    return False, ""


def validate_http_url(url: str) -> str:
    """Allow only clean http:// or https:// URLs with a non-empty host."""
    raw = (url or "").strip()
    if not raw:
        raise ValueError("URL must not be empty.")
    if any(ch in raw for ch in ("\r", "\n", "\x00")):
        raise ValueError("URL contains invalid control characters.")
    parsed = urllib.parse.urlparse(raw)
    if parsed.scheme.lower() not in ("http", "https"):
        raise ValueError(f"Only http:// and https:// URLs are allowed (got '{parsed.scheme or '<none>'}').")
    if not parsed.netloc:
        raise ValueError(f"URL is missing a hostname: '{raw}'.")
    return raw


def _parse_bool(raw: str) -> bool:
    return (raw or "").strip().lower() in ("true", "1", "yes")


def _split_semicolon_list(raw: str) -> tuple[str, ...]:
    if not raw:
        return ()
    return tuple(item.strip() for item in _SPLIT_LIST_RE.split(raw) if item.strip())


def _normalize_alias(text: str) -> str:
    return " ".join(_NON_ALNUM_RE.sub(" ", (text or "").lower()).split())


def _build_aliases(
    *,
    desktop_id: str,
    name: str,
    executable: str,
    startup_wm_class: str,
    generic_name: str,
    keywords: tuple[str, ...],
) -> tuple[str, ...]:
    raw_candidates: list[str] = [
        name,
        desktop_id,
        os.path.basename(executable),
        startup_wm_class,
    ]
    # Common display-name suffix stripping: e.g. "Helium Browser" -> "helium"
    lower_name = name.lower().strip()
    for suffix in (" web browser", " browser", " application", " app"):
        if lower_name.endswith(suffix):
            stripped = name[: len(name) - len(suffix)].strip()
            if stripped:
                raw_candidates.append(stripped)

    # Also allow hyphen-stem of executable (e.g. "helium-browser" -> "helium")
    exe_base = os.path.basename(executable).lower()
    if "-" in exe_base:
        head = exe_base.split("-", 1)[0]
        if len(head) >= 3:
            raw_candidates.append(head)

    if generic_name:
        raw_candidates.append(generic_name)
    raw_candidates.extend(keywords[:8])

    aliases: list[str] = []
    seen: set[str] = set()
    for item in raw_candidates:
        norm = _normalize_alias(item)
        if norm and norm not in seen:
            seen.add(norm)
            aliases.append(norm)
    return tuple(aliases)


def parse_exec_template(exec_raw: str) -> tuple[tuple[str, ...], bool]:
    """Safely tokenize a `.desktop` `Exec=` line without invoking a shell.

    Returns `(clean_argv_template, accepts_urls)`. Field codes such as `%f`, `%F`,
    `%i`, `%c`, `%k` are stripped; `%%` unescapes to `%`. `%u`/`%U` sets
    `accepts_urls=True` and is replaced only when an explicit validated URL is
    passed via `build_launch_argv()`.
    """
    tokens = shlex.split(exec_raw, posix=True)
    if not tokens:
        return (), False

    accepts_urls = False
    clean: list[str] = []
    for tok in tokens:
        if tok in _URL_FIELD_CODES:
            accepts_urls = True
            clean.append("%U_PLACEHOLDER%")
            continue
        if tok in _DROP_FIELD_CODES:
            continue
        # Handle embedded field codes inside an argument safely.
        if any(code in tok for code in _URL_FIELD_CODES):
            accepts_urls = True
            tok = tok.replace("%U", "").replace("%u", "")
        for code in _DROP_FIELD_CODES:
            if code in tok:
                tok = tok.replace(code, "")
        tok = tok.replace("%%", "%")
        if tok:
            clean.append(tok)

    return tuple(clean), accepts_urls


def build_launch_argv(entry: AppEntry, *, url: str | None = None) -> list[str]:
    """Materialize a safe, shell-free argv list for launching `entry`."""
    validated_url = validate_http_url(url) if url else None
    argv: list[str] = []
    url_inserted = False

    # Use resolved absolute path when available so Hyprland doesn't fail on a narrower PATH.
    exe_cmd = entry.executable_path if (entry.available and entry.executable_path) else entry.executable

    for idx, tok in enumerate(entry.argv):
        if tok == "%U_PLACEHOLDER%":
            if validated_url is not None and not url_inserted:
                argv.append(validated_url)
                url_inserted = True
            continue
        if idx == 0:
            argv.append(exe_cmd)
        else:
            argv.append(tok)

    if not argv and exe_cmd:
        argv.append(exe_cmd)

    if validated_url is not None and not url_inserted:
        if entry.accepts_urls or "WebBrowser" in entry.categories:
            argv.append(validated_url)
        else:
            raise ValueError(
                f"Application '{entry.name}' does not declare URL support (no %u/%U or WebBrowser category)."
            )
    return argv


def parse_desktop_file(
    path: Path,
    *,
    source_dir: str = "",
    extra_bin_dirs: Sequence[str] = (),
) -> AppEntry | None:
    """Parse one XDG `.desktop` file into an `AppEntry`, or return None to skip."""
    parser = configparser.RawConfigParser(interpolation=None, strict=False)
    parser.optionxform = str  # preserve case of keys (Name vs Name[en])
    try:
        parser.read(path, encoding="utf-8")
    except (OSError, configparser.Error, UnicodeDecodeError):
        return None

    if not parser.has_section("Desktop Entry"):
        return None
    section = parser["Desktop Entry"]

    if section.get("Type", "").strip() != "Application":
        return None
    if _parse_bool(section.get("Hidden", "")):
        return None

    name = section.get("Name", "").strip()
    exec_raw = section.get("Exec", "").strip()
    if not name or not exec_raw:
        return None

    try:
        argv_template, accepts_urls = parse_exec_template(exec_raw)
    except ValueError:
        return None
    if not argv_template:
        return None

    executable = argv_template[0]
    try_exec = section.get("TryExec", "").strip()
    available, resolved_path = resolve_executable(executable, extra_dirs=extra_bin_dirs)
    if try_exec:
        try_ok, _ = resolve_executable(try_exec, extra_dirs=extra_bin_dirs)
        available = available and try_ok

    desktop_id = path.stem
    generic_name = section.get("GenericName", "").strip()
    comment = section.get("Comment", "").strip()
    categories = _split_semicolon_list(section.get("Categories", ""))
    keywords = _split_semicolon_list(section.get("Keywords", ""))
    startup_wm_class = section.get("StartupWMClass", "").strip()
    terminal = _parse_bool(section.get("Terminal", ""))
    no_display = _parse_bool(section.get("NoDisplay", ""))

    aliases = _build_aliases(
        desktop_id=desktop_id,
        name=name,
        executable=executable,
        startup_wm_class=startup_wm_class,
        generic_name=generic_name,
        keywords=keywords,
    )

    return AppEntry(
        desktop_id=desktop_id,
        name=name,
        exec_raw=exec_raw,
        argv=argv_template,
        executable=executable,
        executable_path=resolved_path,
        available=available,
        desktop_path=str(path),
        source_dir=source_dir or str(path.parent),
        generic_name=generic_name,
        comment=comment,
        categories=categories,
        keywords=keywords,
        startup_wm_class=startup_wm_class,
        terminal=terminal,
        no_display=no_display,
        accepts_urls=accepts_urls or ("WebBrowser" in categories),
        aliases=aliases,
    )
