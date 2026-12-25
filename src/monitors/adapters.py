"""Reusable monitor adapters: filesystem/git, web/GitHub releases, system, and tasks.

Zero external dependencies beyond stdlib; reuses existing J.A.R.V.I.S. modules:
- `FilesystemPolicy` (sensitive-path exclusion)
- `validate_public_http_url` & `extract_readable_page` (SSRF-safe web parsing)
- `wrap_untrusted_output` (remote content stays strictly untrusted data)
- `src/system/inspector.py` (read-only Linux inspection)
- `TaskStore` / `TaskScheduler` / `SpecialistDelegator` (zero duplicate state)
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Protocol

from src.files.policy import FilesystemPolicy
from src.mcp.security import wrap_untrusted_output
from src.system import inspector as sys_insp
from src.web.extractor import extract_readable_page
from src.web.security import UnsafeUrlError, validate_public_http_url

from .models import AdapterResult, EventSeverity, MonitorDefinition, MonitorType

DEFAULT_EXCLUDED_DIRS = frozenset({
    ".git", ".hg", ".svn", ".venv", "venv", "node_modules", "__pycache__",
    ".pytest_cache", ".mypy_cache", ".ruff_cache", "cache", "tools", "dist", "build",
})
_MAX_SCAN_FILES = 5000
_MAX_WEB_BYTES = 1_000_000
_GH_REPO_RE = re.compile(r"^(?:https?://github\.com/)?([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?/?$")
_USER_AGENT = "JARVIS-Monitor/0.1 (+local-desktop-assistant)"


class MonitorAdapter(Protocol):
    supported_types: tuple[str, ...]

    def poll(self, monitor: MonitorDefinition) -> AdapterResult:
        ...


def _git_ro(repo: Path, args: list[str], *, timeout: float = 8.0) -> tuple[bool, str]:
    git = shutil.which("git")
    if not git:
        return False, "git not installed"
    try:
        proc = subprocess.run(
            [git, "-C", str(repo), *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            shell=False,
        )
        if proc.returncode != 0:
            return False, (proc.stderr.strip() or f"git exit {proc.returncode}")
        return True, proc.stdout.strip()
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, str(exc)


class FilesystemMonitorAdapter:
    """Monitors project directories (create/modify/delete/rename) and Git repositories."""

    supported_types = (MonitorType.FILESYSTEM.value, MonitorType.GIT_REPO.value)

    def __init__(self, policy: FilesystemPolicy | None = None) -> None:
        self._policy = policy or FilesystemPolicy(allowed_roots=[Path.home(), Path("/tmp")])

    def _scan_dir(self, root: Path, excluded: frozenset[str], max_files: int) -> dict[str, list[int]]:
        snapshot: dict[str, list[int]] = {}
        count = 0
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            dp = Path(dirpath)
            dirnames[:] = [
                d for d in sorted(dirnames)
                if d not in excluded and not (dp / d).is_symlink()
                and not self._policy.is_sensitive_path(dp / d)[0]
            ]
            for fn in sorted(filenames):
                fp = dp / fn
                if fp.is_symlink():
                    continue
                is_sens, _ = self._policy.is_sensitive_path(fp)
                if is_sens:
                    continue
                try:
                    st = fp.stat()
                except OSError:
                    continue
                rel = str(fp.relative_to(root))
                # Store [size, mtime_ns] — lightweight, never reads file contents!
                snapshot[rel] = [int(st.st_size), int(st.st_mtime_ns)]
                count += 1
                if count >= max_files:
                    return snapshot
        return snapshot

    def poll(self, monitor: MonitorDefinition) -> AdapterResult:
        try:
            root = Path(monitor.resource).expanduser().resolve()
        except OSError as exc:
            return AdapterResult(ok=False, error=f"Invalid path '{monitor.resource}': {exc}")

        if not root.exists() or not root.is_dir():
            return AdapterResult(ok=False, error=f"Directory does not exist: {root}")
        is_sens, reason = self._policy.is_sensitive_path(root)
        if is_sens:
            return AdapterResult(ok=False, error=f"Refusing to monitor sensitive path: {reason}")
        if not self._policy.is_within_roots(root):
            return AdapterResult(ok=False, error=f"Path outside allowed monitoring roots: {root}")

        if monitor.monitor_type == MonitorType.GIT_REPO.value:
            return self._poll_git(monitor, root)
        return self._poll_filesystem(monitor, root)

    def _poll_filesystem(self, monitor: MonitorDefinition, root: Path) -> AdapterResult:
        extra_excl = frozenset(str(x) for x in (monitor.config.get("exclude_dirs") or ()))
        excluded = DEFAULT_EXCLUDED_DIRS | extra_excl
        max_files = max(50, min(20_000, int(monitor.config.get("max_files", _MAX_SCAN_FILES))))
        curr = self._scan_dir(root, excluded, max_files)
        prev_files: dict[str, list[int]] = dict(monitor.last_state.get("files") or {})
        initialized = bool(monitor.last_state.get("initialized"))

        new_state = {"initialized": True, "file_count": len(curr), "files": curr}
        if not initialized:
            return AdapterResult(
                ok=True,
                new_state=new_state,
                unchanged=True,
                summary=f"Baseline recorded: {len(curr)} file(s).",
            )

        added = {k: v for k, v in curr.items() if k not in prev_files}
        deleted = {k: v for k, v in prev_files.items() if k not in curr}
        modified = [
            k for k in curr
            if k in prev_files and (curr[k][0] != prev_files[k][0] or curr[k][1] != prev_files[k][1])
        ]

        # Rename heuristic: match deleted & added files with identical (size, mtime_ns)
        renamed: list[tuple[str, str]] = []
        del_by_sig: dict[tuple[int, int], list[str]] = {}
        for path, sig in deleted.items():
            del_by_sig.setdefault((int(sig[0]), int(sig[1])), []).append(path)
        for path, sig in list(added.items()):
            key = (int(sig[0]), int(sig[1]))
            cands = del_by_sig.get(key)
            if cands:
                old_path = cands.pop(0)
                renamed.append((old_path, path))
                del added[path]
                del deleted[old_path]

        events: list[dict[str, Any]] = []
        for old_p, new_p in renamed:
            events.append({
                "event_type": "file_renamed",
                "severity": EventSeverity.INFO.value,
                "summary": f"Renamed: {old_p} -> {new_p}",
                "evidence": f"Same size and mtime signature for {new_p}",
                "source_ref": str(root / new_p),
                "dedupe_key": f"{monitor.monitor_id}:rename:{old_p}:{new_p}:{curr[new_p][1]}",
                "previous_state": {"path": old_p},
                "new_state": {"path": new_p, "size": curr[new_p][0]},
            })
        for path in sorted(added):
            events.append({
                "event_type": "file_created",
                "severity": EventSeverity.INFO.value,
                "summary": f"File created: {path}",
                "evidence": f"size={added[path][0]} bytes",
                "source_ref": str(root / path),
                "dedupe_key": f"{monitor.monitor_id}:create:{path}:{added[path][1]}",
                "previous_state": {},
                "new_state": {"path": path, "size": added[path][0]},
            })
        for path in sorted(modified):
            events.append({
                "event_type": "file_modified",
                "severity": EventSeverity.INFO.value,
                "summary": f"File modified: {path}",
                "evidence": f"size {prev_files[path][0]} -> {curr[path][0]} bytes",
                "source_ref": str(root / path),
                "dedupe_key": f"{monitor.monitor_id}:modify:{path}:{curr[path][1]}",
                "previous_state": {"path": path, "size": prev_files[path][0]},
                "new_state": {"path": path, "size": curr[path][0]},
            })
        for path in sorted(deleted):
            events.append({
                "event_type": "file_deleted",
                "severity": EventSeverity.WARNING.value,
                "summary": f"File deleted: {path}",
                "evidence": f"previous size={deleted[path][0]} bytes",
                "source_ref": str(root / path),
                "dedupe_key": f"{monitor.monitor_id}:delete:{path}:{deleted[path][1]}",
                "previous_state": {"path": path, "size": deleted[path][0]},
                "new_state": {},
            })

        return AdapterResult(
            ok=True,
            new_state=new_state,
            events=tuple(events),
            unchanged=not events,
            summary=(
                f"{len(events)} filesystem change(s) detected."
                if events
                else f"No changes ({len(curr)} file(s))."
            ),
        )

    def _poll_git(self, monitor: MonitorDefinition, root: Path) -> AdapterResult:
        ok_top, top = _git_ro(root, ["rev-parse", "--show-toplevel"])
        if not ok_top:
            return AdapterResult(ok=False, error=f"Not a valid Git repository: {top}")
        repo = Path(top)
        ok_h, head = _git_ro(repo, ["rev-parse", "HEAD"])
        head = head if ok_h else ""
        ok_b, branch = _git_ro(repo, ["rev-parse", "--abbrev-ref", "HEAD"])
        branch = branch if ok_b else ""
        ok_s, status_out = _git_ro(repo, ["status", "--porcelain"])
        if not ok_s:
            return AdapterResult(ok=False, error=f"git status failed: {status_out}")
        dirty_lines = [ln for ln in status_out.splitlines() if ln.strip()]
        dirty_hash = hashlib.sha256("\n".join(dirty_lines).encode("utf-8")).hexdigest()[:16]

        prev = monitor.last_state
        initialized = bool(prev.get("initialized"))
        new_state = {
            "initialized": True,
            "head": head,
            "branch": branch,
            "dirty_count": len(dirty_lines),
            "dirty_hash": dirty_hash,
        }
        if not initialized:
            return AdapterResult(
                ok=True,
                new_state=new_state,
                unchanged=True,
                summary=f"Git baseline recorded ({branch or 'detached'} @ {head[:7] or 'empty'}).",
            )

        events: list[dict[str, Any]] = []
        if head and head != prev.get("head"):
            ok_log, subj = _git_ro(repo, ["log", "-1", "--pretty=%s (%an)"])
            events.append({
                "event_type": "git_new_commit",
                "severity": EventSeverity.INFO.value,
                "summary": f"New commit {head[:7]} on {branch}: {subj if ok_log else ''}".strip(),
                "evidence": f"{str(prev.get('head') or '')[:7]} -> {head[:7]}",
                "source_ref": str(repo),
                "dedupe_key": f"{monitor.monitor_id}:git_commit:{head}",
                "previous_state": {"head": prev.get("head")},
                "new_state": {"head": head, "branch": branch},
            })
        if branch and branch != prev.get("branch"):
            events.append({
                "event_type": "git_branch_changed",
                "severity": EventSeverity.INFO.value,
                "summary": f"Branch changed: {prev.get('branch')} -> {branch}",
                "evidence": f"HEAD {head[:7]}",
                "source_ref": str(repo),
                "dedupe_key": f"{monitor.monitor_id}:git_branch:{branch}:{head}",
                "previous_state": {"branch": prev.get("branch")},
                "new_state": {"branch": branch},
            })
        if monitor.config.get("watch_working_tree", True) and dirty_hash != prev.get("dirty_hash"):
            events.append({
                "event_type": "git_working_tree_changed",
                "severity": EventSeverity.INFO.value,
                "summary": f"Working tree updated ({len(dirty_lines)} changed path(s)).",
                "evidence": "\n".join(dirty_lines[:12]) or "clean",
                "source_ref": str(repo),
                "dedupe_key": f"{monitor.monitor_id}:git_dirty:{dirty_hash}",
                "previous_state": {"dirty_count": prev.get("dirty_count")},
                "new_state": {"dirty_count": len(dirty_lines)},
            })

        return AdapterResult(
            ok=True,
            new_state=new_state,
            events=tuple(events),
            unchanged=not events,
            summary=f"{len(events)} git event(s) detected." if events else "No git changes.",
        )


HttpFetchFn = Callable[[str, dict[str, str], float], tuple[int, dict[str, str], bytes]]


def _default_http_fetch(url: str, headers: dict[str, str], timeout: float) -> tuple[int, dict[str, str], bytes]:
    validate_public_http_url(url, resolve_dns=True)

    class _SafeRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, hdrs, newurl):  # type: ignore[override]
            target = urllib.parse.urljoin(req.full_url, newurl)
            validate_public_http_url(target, resolve_dns=True)
            return super().redirect_request(req, fp, code, msg, hdrs, target)

    opener = urllib.request.build_opener(_SafeRedirect())
    req = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT, **headers})
    try:
        with opener.open(req, timeout=max(2.0, float(timeout))) as resp:
            hdrs = {k.lower(): str(v) for k, v in resp.headers.items()}
            return int(getattr(resp, "status", 200)), hdrs, resp.read(_MAX_WEB_BYTES + 1)
    except urllib.error.HTTPError as exc:
        hdrs = {k.lower(): str(v) for k, v in (exc.headers.items() if exc.headers else ())}
        return int(exc.code), hdrs, b""


class WebMonitorAdapter:
    """Monitors public web pages (ETag/Last-Modified) and GitHub Releases API."""

    supported_types = (MonitorType.WEB_PAGE.value, MonitorType.GITHUB_RELEASE.value)

    def __init__(self, *, http_fetch_fn: HttpFetchFn | None = None, timeout: float = 15.0) -> None:
        self._fetch = http_fetch_fn or _default_http_fetch
        self._timeout = max(2.0, float(timeout))

    def poll(self, monitor: MonitorDefinition) -> AdapterResult:
        if monitor.monitor_type == MonitorType.GITHUB_RELEASE.value:
            return self._poll_github_release(monitor)
        return self._poll_web_page(monitor)

    def _poll_github_release(self, monitor: MonitorDefinition) -> AdapterResult:
        match = _GH_REPO_RE.match(monitor.resource.strip())
        if not match:
            return AdapterResult(ok=False, error=f"Invalid GitHub repository spec: '{monitor.resource}'")
        owner, repo = match.group(1), match.group(2)
        api_url = f"https://api.github.com/repos/{owner}/{repo}/releases/latest"
        headers: dict[str, str] = {"Accept": "application/vnd.github+json"}
        prev = monitor.last_state
        if prev.get("etag"):
            headers["If-None-Match"] = str(prev["etag"])
        if prev.get("last_modified"):
            headers["If-Modified-Since"] = str(prev["last_modified"])

        try:
            status, resp_hdrs, body = self._fetch(api_url, headers, self._timeout)
        except (UnsafeUrlError, urllib.error.URLError, TimeoutError, OSError) as exc:
            return AdapterResult(ok=False, error=f"GitHub release check failed: {exc}")

        if status == 304:
            return AdapterResult(
                ok=True,
                new_state=dict(prev),
                unchanged=True,
                summary=f"Not modified (HTTP 304); latest={prev.get('tag_name', 'unknown')}.",
            )
        if status == 429 or (status == 403 and resp_hdrs.get("x-ratelimit-remaining") == "0"):
            retry_after = float(resp_hdrs.get("retry-after") or 300)
            return AdapterResult(
                ok=False,
                error=f"Rate limited by GitHub API (HTTP {status}).",
                retry_after_seconds=retry_after,
            )
        if status != 200:
            return AdapterResult(ok=False, error=f"GitHub API returned HTTP {status}.")

        try:
            payload = json.loads(body[:_MAX_WEB_BYTES].decode("utf-8", errors="replace"))
        except json.JSONDecodeError as exc:
            return AdapterResult(ok=False, error=f"Invalid GitHub release JSON: {exc}")

        tag = str(payload.get("tag_name") or "").strip()
        rel_name = str(payload.get("name") or tag).strip()
        html_url = str(payload.get("html_url") or f"https://github.com/{owner}/{repo}/releases").strip()
        published_at = str(payload.get("published_at") or "").strip()
        notes_raw = str(payload.get("body") or "")[:1200]
        framed_notes, _ = wrap_untrusted_output("github_release", f"{owner}/{repo}", notes_raw, max_bytes=2000)

        new_state = {
            "initialized": True,
            "tag_name": tag,
            "name": rel_name,
            "html_url": html_url,
            "published_at": published_at,
            "etag": resp_hdrs.get("etag") or prev.get("etag") or "",
            "last_modified": resp_hdrs.get("last-modified") or prev.get("last_modified") or "",
        }
        if not prev.get("initialized"):
            return AdapterResult(
                ok=True,
                new_state=new_state,
                unchanged=True,
                summary=f"Baseline release recorded: {tag or 'none'}.",
            )
        if tag and tag != prev.get("tag_name"):
            return AdapterResult(
                ok=True,
                new_state=new_state,
                events=({
                    "event_type": "new_release",
                    "severity": EventSeverity.INFO.value,
                    "summary": f"New release for {owner}/{repo}: {tag} ({rel_name})",
                    "evidence": framed_notes,
                    "source_ref": html_url,
                    "dedupe_key": f"{monitor.monitor_id}:release:{tag}",
                    "previous_state": {"tag_name": prev.get("tag_name")},
                    "new_state": {"tag_name": tag, "published_at": published_at},
                },),
                summary=f"New release detected: {tag}.",
            )
        return AdapterResult(
            ok=True,
            new_state=new_state,
            unchanged=True,
            summary=f"No new release (latest: {tag}).",
        )

    def _poll_web_page(self, monitor: MonitorDefinition) -> AdapterResult:
        url = monitor.resource.strip()
        prev = monitor.last_state
        headers: dict[str, str] = {"Accept": "text/html,text/plain,application/json;q=0.9"}
        if prev.get("etag"):
            headers["If-None-Match"] = str(prev["etag"])
        if prev.get("last_modified"):
            headers["If-Modified-Since"] = str(prev["last_modified"])

        try:
            status, resp_hdrs, body = self._fetch(url, headers, self._timeout)
        except (UnsafeUrlError, urllib.error.URLError, TimeoutError, OSError) as exc:
            return AdapterResult(ok=False, error=f"Web monitor fetch failed: {exc}")

        if status == 304:
            return AdapterResult(ok=True, new_state=dict(prev), unchanged=True, summary="Unchanged (HTTP 304).")
        if status == 429:
            retry_after = float(resp_hdrs.get("retry-after") or 300)
            return AdapterResult(ok=False, error="Rate limited (HTTP 429).", retry_after_seconds=retry_after)
        if status in (202, 403):
            return AdapterResult(ok=False, error=f"Remote endpoint returned HTTP {status} (restricted/anti-bot).")
        if status >= 400:
            return AdapterResult(ok=False, error=f"Remote endpoint returned HTTP {status}.")

        raw_text = body[:_MAX_WEB_BYTES].decode("utf-8", errors="replace")
        ctype = (resp_hdrs.get("content-type") or "").lower()
        if "html" in ctype or "<html" in raw_text[:400].lower():
            page = extract_readable_page(raw_text, base_url=url, max_links=10)
            title = page.title
            normalized = " ".join(page.text.split())
        else:
            title = ""
            normalized = " ".join(raw_text.split())
        digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:24]
        preview, _ = wrap_untrusted_output("web_monitor", url, normalized[:800], max_bytes=1600)

        new_state = {
            "initialized": True,
            "content_hash": digest,
            "title": title[:160],
            "etag": resp_hdrs.get("etag") or "",
            "last_modified": resp_hdrs.get("last-modified") or "",
            "content_len": len(normalized),
        }
        if not prev.get("initialized"):
            return AdapterResult(
                ok=True,
                new_state=new_state,
                unchanged=True,
                summary=f"Baseline webpage recorded ({title or url}).",
            )
        if digest != prev.get("content_hash"):
            return AdapterResult(
                ok=True,
                new_state=new_state,
                events=({
                    "event_type": "webpage_changed",
                    "severity": EventSeverity.INFO.value,
                    "summary": f"Webpage updated: {title or url}",
                    "evidence": preview,
                    "source_ref": url,
                    "dedupe_key": f"{monitor.monitor_id}:web:{digest}",
                    "previous_state": {"content_hash": prev.get("content_hash")},
                    "new_state": {"content_hash": digest, "content_len": len(normalized)},
                },),
                summary="Webpage content changed.",
            )
        return AdapterResult(ok=True, new_state=new_state, unchanged=True, summary="No webpage content change.")


class SystemHealthAdapter:
    """Lightweight threshold-crossing system health monitor (reuses src/system/inspector.py)."""

    supported_types = (MonitorType.SYSTEM_HEALTH.value,)

    def __init__(self, *, metrics_provider: Callable[[], dict[str, Any]] | None = None) -> None:
        self._metrics_provider = metrics_provider

    def _collect(self, cfg: dict[str, Any]) -> dict[str, Any]:
        if self._metrics_provider is not None:
            return dict(self._metrics_provider())
        metrics: dict[str, Any] = {}
        if "disk_free_gib_min" in cfg:
            metrics["storage"] = sys_insp.sys_storage()
        if any(k in cfg for k in ("mem_used_pct_max", "load_per_core_max", "gpu_temp_c_max")):
            metrics["overview"] = sys_insp.sys_overview()
        if cfg.get("required_processes"):
            metrics["processes"] = sys_insp.sys_processes(limit=100)
        if cfg.get("check_network"):
            metrics["network"] = sys_insp.sys_network()
        if cfg.get("check_audio"):
            metrics["audio"] = sys_insp.sys_audio()
        if cfg.get("check_display"):
            metrics["display"] = sys_insp.sys_display()
        return metrics

    def poll(self, monitor: MonitorDefinition) -> AdapterResult:
        cfg = monitor.config
        try:
            data = self._collect(cfg)
        except Exception as exc:
            return AdapterResult(ok=False, error=f"System health check error: {exc}")

        active_alerts: dict[str, dict[str, Any]] = {}
        prev_alerts: dict[str, Any] = dict(monitor.last_state.get("alerts") or {})

        # Disk threshold
        if "disk_free_gib_min" in cfg:
            min_gib = float(cfg["disk_free_gib_min"])
            mount_filter = str(cfg.get("mount") or "/")
            for m in ((data.get("storage") or {}).get("mounts") or []):
                if m.get("mount") != mount_filter and mount_filter != "*":
                    continue
                free_gib = float(m.get("free_gib", 0.0))
                if free_gib < min_gib:
                    sev = EventSeverity.CRITICAL.value if free_gib < min_gib * 0.5 else EventSeverity.WARNING.value
                    active_alerts[f"disk_low:{m.get('mount')}"] = {
                        "event_type": "low_disk_space",
                        "severity": sev,
                        "summary": f"Low disk space on {m.get('mount')}: {free_gib:.2f} GiB free (threshold {min_gib:.2f} GiB)",
                        "evidence": f"used_pct={m.get('used_pct')}% free_gib={free_gib}",
                        "source_ref": str(m.get("mount")),
                    }

        # Memory & CPU load & GPU temp
        ov = data.get("overview") or {}
        if "mem_used_pct_max" in cfg and ov.get("memory"):
            mem = ov["memory"]
            total = float(mem.get("total_gib") or 0.0)
            used = float(mem.get("used_gib") or 0.0)
            pct = (used / total * 100.0) if total > 0 else 0.0
            if pct > float(cfg["mem_used_pct_max"]):
                active_alerts["mem_pressure"] = {
                    "event_type": "memory_pressure",
                    "severity": EventSeverity.CRITICAL.value if pct >= 95.0 else EventSeverity.WARNING.value,
                    "summary": f"High memory usage: {pct:.1f}% ({used:.1f}/{total:.1f} GiB)",
                    "evidence": f"threshold={cfg['mem_used_pct_max']}%",
                    "source_ref": "system:memory",
                }
        if "load_per_core_max" in cfg and ov.get("cpu"):
            cpu = ov["cpu"]
            cores = max(1, int(cpu.get("logical_cores") or 1))
            load_list = cpu.get("load_avg") or []
            load1 = float(load_list[0]) if load_list else 0.0
            ratio = load1 / cores
            if ratio > float(cfg["load_per_core_max"]):
                active_alerts["cpu_pressure"] = {
                    "event_type": "cpu_pressure",
                    "severity": EventSeverity.WARNING.value,
                    "summary": f"High CPU load: {load1:.2f} ({ratio:.2f}x per core)",
                    "evidence": f"cores={cores} threshold={cfg['load_per_core_max']}",
                    "source_ref": "system:cpu",
                }
        if "gpu_temp_c_max" in cfg:
            max_t = float(cfg["gpu_temp_c_max"])
            for g in (ov.get("gpus") or []):
                try:
                    temp = float(g.get("temp_c", 0))
                except (ValueError, TypeError):
                    continue
                if temp > max_t:
                    active_alerts[f"gpu_temp:{g.get('name')}"] = {
                        "event_type": "gpu_temperature_high",
                        "severity": EventSeverity.CRITICAL.value if temp >= max_t + 10 else EventSeverity.WARNING.value,
                        "summary": f"GPU temperature high ({g.get('name')}): {temp:.0f}°C",
                        "evidence": f"threshold={max_t:.0f}°C",
                        "source_ref": f"gpu:{g.get('name')}",
                    }

        # Required processes
        req_procs = [str(p).strip() for p in (cfg.get("required_processes") or ()) if str(p).strip()]
        if req_procs:
            running = {str(p.get("comm") or "").lower() for p in ((data.get("processes") or {}).get("processes") or [])}
            for proc in req_procs:
                if proc.lower() not in running:
                    active_alerts[f"proc_down:{proc}"] = {
                        "event_type": "process_missing",
                        "severity": EventSeverity.WARNING.value,
                        "summary": f"Expected process not running: {proc}",
                        "evidence": f"Checked against {len(running)} top processes.",
                        "source_ref": f"proc:{proc}",
                    }

        # Network connectivity
        if cfg.get("check_network") and data.get("network"):
            ifaces = (data["network"].get("interfaces") or [])
            up = [i for i in ifaces if str(i.get("state") or "").lower() == "up" and i.get("name") != "lo"]
            if not up:
                active_alerts["network_down"] = {
                    "event_type": "network_disconnected",
                    "severity": EventSeverity.CRITICAL.value,
                    "summary": "No active non-loopback network interface detected.",
                    "evidence": f"interfaces={len(ifaces)}",
                    "source_ref": "system:network",
                }

        # Audio / display checks
        if cfg.get("check_audio") and data.get("audio") and not data["audio"].get("ok"):
            active_alerts["audio_unavailable"] = {
                "event_type": "audio_unavailable",
                "severity": EventSeverity.WARNING.value,
                "summary": "Audio subsystem inspection failed or devices unavailable.",
                "evidence": str(data["audio"].get("error") or ""),
                "source_ref": "system:audio",
            }
        if cfg.get("check_display") and data.get("display") and not data["display"].get("ok"):
            active_alerts["display_unavailable"] = {
                "event_type": "display_health_error",
                "severity": EventSeverity.WARNING.value,
                "summary": "Display/Hyprland session health check failed.",
                "evidence": str(data["display"].get("error") or ""),
                "source_ref": "system:display",
            }

        # Emit ONLY on state transitions (new alert or cleared alert), never every poll!
        events: list[dict[str, Any]] = []
        for akey, alert in active_alerts.items():
            if akey not in prev_alerts:
                events.append({
                    **alert,
                    "dedupe_key": f"{monitor.monitor_id}:sys_open:{akey}:{alert['severity']}",
                    "previous_state": {"active": False},
                    "new_state": {"active": True, "summary": alert["summary"]},
                })
        for akey in prev_alerts:
            if akey not in active_alerts:
                events.append({
                    "event_type": "system_alert_recovered",
                    "severity": EventSeverity.INFO.value,
                    "summary": f"Recovered: {akey}",
                    "evidence": "Condition cleared on latest poll.",
                    "source_ref": akey,
                    "dedupe_key": f"{monitor.monitor_id}:sys_clear:{akey}",
                    "previous_state": {"active": True},
                    "new_state": {"active": False},
                })

        return AdapterResult(
            ok=True,
            new_state={"initialized": True, "alerts": {k: v["severity"] for k, v in active_alerts.items()}},
            events=tuple(events),
            unchanged=not events,
            summary=(
                f"{len(active_alerts)} active alert(s), {len(events)} transition(s)."
                if (active_alerts or events)
                else "All system checks healthy."
            ),
        )


class TaskHealthAdapter:
    """Monitors existing TaskStore, TaskScheduler, and SpecialistDelegator (zero duplication)."""

    supported_types = (MonitorType.TASK_HEALTH.value,)

    def __init__(
        self,
        *,
        task_store: Any = None,
        scheduler: Any = None,
        delegator: Any = None,
    ) -> None:
        self.task_store = task_store
        self.scheduler = scheduler
        self.delegator = delegator

    def poll(self, monitor: MonitorDefinition) -> AdapterResult:
        seen_ids: set[str] = set(str(x) for x in (monitor.last_state.get("seen_failures") or ()))
        new_seen = set(seen_ids)
        events: list[dict[str, Any]] = []

        if self.task_store is not None and hasattr(self.task_store, "list_tasks"):
            for t in self.task_store.list_tasks(limit=40):
                status = getattr(getattr(t, "status", None), "value", str(getattr(t, "status", "")))
                tid = str(getattr(t, "task_id", ""))
                if status in ("failed", "timed_out") and f"task:{tid}:{status}" not in seen_ids:
                    key = f"task:{tid}:{status}"
                    new_seen.add(key)
                    events.append({
                        "event_type": f"task_{status}",
                        "severity": EventSeverity.WARNING.value,
                        "summary": f"Background task {tid} {status}: {str(getattr(t, 'goal', ''))[:80]}",
                        "evidence": str(getattr(t, "error", "") or getattr(t, "result_summary", ""))[:300],
                        "source_ref": f"task:{tid}",
                        "dedupe_key": f"{monitor.monitor_id}:{key}",
                        "previous_state": {},
                        "new_state": {"task_id": tid, "status": status},
                    })

        if self.scheduler is not None and hasattr(self.scheduler, "history"):
            for run in self.scheduler.history(limit=30):
                if run.get("status") == "failed":
                    rk = f"sched:{run.get('run_key') or run.get('run_id')}"
                    if rk not in seen_ids:
                        new_seen.add(rk)
                        events.append({
                            "event_type": "schedule_failed",
                            "severity": EventSeverity.WARNING.value,
                            "summary": f"Scheduled job {run.get('schedule_id')} failed (attempt {run.get('attempt')})",
                            "evidence": str(run.get("error") or run.get("summary") or "")[:300],
                            "source_ref": f"schedule:{run.get('schedule_id')}",
                            "dedupe_key": f"{monitor.monitor_id}:{rk}",
                            "previous_state": {},
                            "new_state": {"schedule_id": run.get("schedule_id"), "attempt": run.get("attempt")},
                        })

        if self.delegator is not None and hasattr(self.delegator, "recent_delegations"):
            for d in self.delegator.recent_delegations(limit=20):
                if not d.get("ok"):
                    dk = f"spec:{d.get('task_id') or d.get('ts')}"
                    if dk not in seen_ids:
                        new_seen.add(dk)
                        events.append({
                            "event_type": "specialist_failed",
                            "severity": EventSeverity.WARNING.value,
                            "summary": f"Specialist '{d.get('specialist')}' delegation failed",
                            "evidence": str(d.get("error") or d.get("status") or "")[:300],
                            "source_ref": f"specialist:{d.get('specialist')}",
                            "dedupe_key": f"{monitor.monitor_id}:{dk}",
                            "previous_state": {},
                            "new_state": {"specialist": d.get("specialist"), "status": d.get("status")},
                        })

        # Keep bounded seen set so state JSON stays small.
        bounded_seen = sorted(new_seen)[-200:]
        return AdapterResult(
            ok=True,
            new_state={"initialized": True, "seen_failures": bounded_seen},
            events=tuple(events),
            unchanged=not events,
            summary=f"{len(events)} new task/schedule/specialist failure(s)." if events else "No new background failures.",
        )


def default_adapters(
    *,
    task_store: Any = None,
    scheduler: Any = None,
    delegator: Any = None,
    fs_policy: FilesystemPolicy | None = None,
    http_fetch_fn: HttpFetchFn | None = None,
    system_metrics_provider: Callable[[], dict[str, Any]] | None = None,
) -> dict[str, MonitorAdapter]:
    """Return mapping of monitor_type -> reusable adapter instance."""
    fs = FilesystemMonitorAdapter(policy=fs_policy)
    web = WebMonitorAdapter(http_fetch_fn=http_fetch_fn)
    sys_a = SystemHealthAdapter(metrics_provider=system_metrics_provider)
    task_a = TaskHealthAdapter(task_store=task_store, scheduler=scheduler, delegator=delegator)
    out: dict[str, MonitorAdapter] = {}
    for adapter in (fs, web, sys_a, task_a):
        for mt in adapter.supported_types:
            out[mt] = adapter
    return out
