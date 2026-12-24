"""Safe, verifiable filesystem operations backed by FilesystemPolicy."""

from __future__ import annotations

import difflib
import fnmatch
import hashlib
import mimetypes
import os
import shutil
import stat
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from src.audit import redact_audit_text

from .policy import FilesystemPolicy, FilesystemPolicyError


def _frame_text(tool: str, text: str, *, max_bytes: int = 48_000) -> tuple[str, bool]:
    from src.mcp.security import wrap_untrusted_output

    return wrap_untrusted_output("filesystem", tool, text, max_bytes=max_bytes)


def _iso_mtime(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat(timespec="seconds")


def fs_stat(path: str, *, policy: FilesystemPolicy) -> dict[str, Any]:
    """Inspect metadata, MIME type, size, permissions, and symlink info."""
    try:
        resolved = policy.resolve_safe(path, must_exist=True)
    except (FilesystemPolicyError, OSError) as exc:
        return {"ok": False, "error": str(exc)}

    raw_p = Path(os.path.expanduser(path))
    st = resolved.stat()
    mime, _ = mimetypes.guess_type(resolved.name)
    return {
        "ok": True,
        "path": str(resolved),
        "name": resolved.name,
        "type": "dir" if resolved.is_dir() else ("file" if resolved.is_file() else "other"),
        "size_bytes": st.st_size,
        "mime_type": mime or ("inode/directory" if resolved.is_dir() else "application/octet-stream"),
        "mode": stat.filemode(st.st_mode),
        "modified_at": _iso_mtime(st.st_mtime),
        "is_symlink": raw_p.is_symlink(),
        "verified": True,
    }


def fs_list(
    path: str = "~",
    *,
    policy: FilesystemPolicy,
    include_hidden: bool = False,
    limit: int = 100,
) -> dict[str, Any]:
    """List directory contents respecting allowed roots and sensitive-path exclusions."""
    try:
        resolved = policy.resolve_safe(path, must_exist=True)
    except (FilesystemPolicyError, OSError) as exc:
        return {"ok": False, "error": str(exc)}

    if not resolved.is_dir():
        return {"ok": False, "error": f"'{resolved}' is not a directory."}

    cap = max(1, min(500, int(limit)))
    entries: list[dict[str, Any]] = []
    skipped_sensitive = 0
    truncated = False

    try:
        children = sorted(resolved.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
    except OSError as exc:
        return {"ok": False, "error": f"Cannot list '{resolved}': {exc}"}

    for child in children:
        if not include_hidden and child.name.startswith("."):
            continue
        sens, _ = policy.is_sensitive_path(child)
        if sens:
            skipped_sensitive += 1
            continue
        try:
            real_child = child.resolve(strict=False)
            if not policy.is_within_roots(real_child):
                skipped_sensitive += 1
                continue
            st = real_child.stat() if real_child.exists() else None
        except OSError:
            continue
        entries.append({
            "name": child.name,
            "path": str(child),
            "type": "dir" if (st and stat.S_ISDIR(st.st_mode)) else "file",
            "size_bytes": st.st_size if st else 0,
            "modified_at": _iso_mtime(st.st_mtime) if st else "",
        })
        if len(entries) >= cap:
            truncated = True
            break

    return {
        "ok": True,
        "directory": str(resolved),
        "count": len(entries),
        "entries": entries,
        "skipped_sensitive": skipped_sensitive,
        "truncated": truncated,
        "verified": True,
    }


def fs_search(
    root: str,
    *,
    policy: FilesystemPolicy,
    name_glob: str = "*",
    content_query: str = "",
    max_results: int = 50,
    max_depth: int = 6,
) -> dict[str, Any]:
    """Recursively search filenames (and optional text content) within policy bounds."""
    try:
        base = policy.resolve_safe(root, must_exist=True)
    except (FilesystemPolicyError, OSError) as exc:
        return {"ok": False, "error": str(exc)}
    if not base.is_dir():
        return {"ok": False, "error": f"'{base}' is not a directory."}

    cap = max(1, min(200, int(max_results)))
    depth_cap = max(0, min(12, int(max_depth)))
    q_low = content_query.lower().strip()
    matches: list[dict[str, Any]] = []
    truncated = False

    base_parts = len(base.parts)
    for cur_root, dirnames, filenames in os.walk(base, followlinks=False):
        cur_path = Path(cur_root)
        rel_depth = len(cur_path.parts) - base_parts
        # Prune sensitive directories and enforce depth limit.
        pruned_dirs: list[str] = []
        for d in sorted(dirnames):
            cand = cur_path / d
            if rel_depth >= depth_cap:
                continue
            sens, _ = policy.is_sensitive_path(cand)
            if not sens and not cand.is_symlink():
                pruned_dirs.append(d)
        dirnames[:] = pruned_dirs

        for fname in sorted(filenames):
            fpath = cur_path / fname
            if fpath.is_symlink():
                continue
            sens, _ = policy.is_sensitive_path(fpath)
            if sens:
                continue
            if not fnmatch.fnmatch(fname.lower(), name_glob.lower()):
                continue

            snippet = ""
            if q_low:
                try:
                    if fpath.stat().st_size > 1_000_000:
                        continue
                    data = fpath.read_text(encoding="utf-8", errors="ignore")
                except OSError:
                    continue
                idx = data.lower().find(q_low)
                if idx < 0:
                    continue
                start = max(0, idx - 40)
                end = min(len(data), idx + len(q_low) + 80)
                snippet = " ".join(data[start:end].split())

            try:
                sz = fpath.stat().st_size
                mt = _iso_mtime(fpath.stat().st_mtime)
            except OSError:
                continue
            item: dict[str, Any] = {"name": fname, "path": str(fpath), "size_bytes": sz, "modified_at": mt}
            if snippet:
                item["snippet"] = snippet
            matches.append(item)
            if len(matches) >= cap:
                truncated = True
                break
        if truncated:
            break

    return {
        "ok": True,
        "root": str(base),
        "name_glob": name_glob,
        "content_query": content_query,
        "count": len(matches),
        "matches": matches,
        "truncated": truncated,
        "verified": True,
    }


def fs_read_text(
    path: str,
    *,
    policy: FilesystemPolicy,
    max_bytes: int = 32_000,
    secrets: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Read a UTF-8 text file safely with size cap, redaction, and untrusted framing."""
    try:
        resolved = policy.resolve_safe(path, must_exist=True)
    except (FilesystemPolicyError, OSError) as exc:
        return {"ok": False, "error": str(exc)}
    if not resolved.is_file():
        return {"ok": False, "error": f"'{resolved}' is not a regular file."}

    cap = max(256, min(200_000, int(max_bytes)))
    try:
        with resolved.open("rb") as fh:
            raw = fh.read(cap + 1)
    except OSError as exc:
        return {"ok": False, "error": f"Read failed: {exc}"}

    truncated = len(raw) > cap
    text = redact_audit_text(raw[:cap].decode("utf-8", errors="replace"), extra_secrets=secrets)
    framed, frame_trunc = _frame_text("read_text", text, max_bytes=max(2048, cap + 1024))
    return {
        "ok": True,
        "path": str(resolved),
        "size_bytes": resolved.stat().st_size,
        "content": framed,
        "truncated": bool(truncated or frame_trunc),
        "verified": True,
    }


def fs_mkdir(path: str, *, policy: FilesystemPolicy) -> dict[str, Any]:
    """Create a directory inside allowed roots and verify it exists."""
    try:
        resolved = policy.resolve_safe(path, must_exist=False)
    except (FilesystemPolicyError, OSError) as exc:
        return {"ok": False, "error": str(exc)}

    existed = resolved.exists()
    try:
        resolved.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return {"ok": False, "error": f"mkdir failed: {exc}"}
    verified = resolved.is_dir()
    return {
        "ok": verified,
        "path": str(resolved),
        "already_existed": existed,
        "verified": verified,
    }


def fs_write_text(
    path: str,
    content: str,
    *,
    policy: FilesystemPolicy,
    overwrite: bool = False,
    secrets: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Atomically write a text file; refuses silent overwrites unless `overwrite=True`."""
    try:
        resolved = policy.resolve_safe(path, must_exist=False, reject_symlink=True)
    except (FilesystemPolicyError, OSError) as exc:
        return {"ok": False, "error": str(exc)}

    if resolved.exists() and not overwrite:
        return {
            "ok": False,
            "path": str(resolved),
            "error": f"Refusing to overwrite existing file '{resolved}'. Pass overwrite=true explicitly.",
            "refused": True,
        }
    if resolved.exists() and resolved.is_dir():
        return {"ok": False, "error": f"'{resolved}' is a directory."}

    raw = redact_audit_text(str(content), extra_secrets=secrets).encode("utf-8")
    resolved.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(resolved.parent), prefix=".jarvis-tmp-")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(raw)
        os.replace(tmp_name, resolved)
    except OSError as exc:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        return {"ok": False, "error": f"Write failed: {exc}"}

    verified = resolved.is_file() and resolved.stat().st_size == len(raw)
    return {"ok": verified, "path": str(resolved), "bytes": len(raw), "verified": verified}


def fs_edit_text(
    path: str,
    old_text: str,
    new_text: str,
    *,
    policy: FilesystemPolicy,
    replace_all: bool = False,
) -> dict[str, Any]:
    """Perform a verified, exact search/replace edit on a text file."""
    try:
        resolved = policy.resolve_safe(path, must_exist=True, reject_symlink=True)
    except (FilesystemPolicyError, OSError) as exc:
        return {"ok": False, "error": str(exc)}
    if not resolved.is_file():
        return {"ok": False, "error": f"'{resolved}' is not a regular file."}
    if not old_text:
        return {"ok": False, "error": "old_text must not be empty."}

    try:
        original = resolved.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return {"ok": False, "error": f"Cannot read file for editing: {exc}"}

    occurrences = original.count(old_text)
    if occurrences == 0:
        return {"ok": False, "path": str(resolved), "error": "old_text not found in file."}
    if occurrences > 1 and not replace_all:
        return {
            "ok": False,
            "path": str(resolved),
            "error": f"old_text matched {occurrences} times; provide more context or set replace_all=true.",
        }

    updated = original.replace(old_text, new_text) if replace_all else original.replace(old_text, new_text, 1)
    write_res = fs_write_text(str(resolved), updated, policy=policy, overwrite=True)
    if not write_res.get("ok"):
        return write_res
    reread = resolved.read_text(encoding="utf-8")
    verified = new_text in reread if new_text else (old_text not in reread)
    return {
        "ok": verified,
        "path": str(resolved),
        "replacements": occurrences if replace_all else 1,
        "bytes": len(updated.encode("utf-8")),
        "verified": verified,
    }


def fs_copy(
    src: str,
    dst: str,
    *,
    policy: FilesystemPolicy,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Copy a file safely inside allowed roots and verify byte size matches."""
    try:
        s_path = policy.resolve_safe(src, must_exist=True, reject_symlink=True)
        d_path = policy.resolve_safe(dst, must_exist=False, reject_symlink=True)
    except (FilesystemPolicyError, OSError) as exc:
        return {"ok": False, "error": str(exc)}
    if not s_path.is_file():
        return {"ok": False, "error": "Only regular files are supported by fs_copy."}
    if d_path.exists() and d_path.is_dir():
        d_path = policy.resolve_safe(d_path / s_path.name, must_exist=False, reject_symlink=True)
    if d_path.exists() and not overwrite:
        return {"ok": False, "error": f"Destination '{d_path}' already exists.", "refused": True}

    d_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        shutil.copy2(s_path, d_path)
    except OSError as exc:
        return {"ok": False, "error": f"Copy failed: {exc}"}
    verified = d_path.is_file() and d_path.stat().st_size == s_path.stat().st_size
    return {"ok": verified, "src": str(s_path), "dst": str(d_path), "bytes": d_path.stat().st_size, "verified": verified}


def fs_move(
    src: str,
    dst: str,
    *,
    policy: FilesystemPolicy,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Move or rename a file/directory safely without silent overwrite."""
    try:
        s_path = policy.resolve_safe(src, must_exist=True, reject_symlink=True)
        d_path = policy.resolve_safe(dst, must_exist=False, reject_symlink=True)
    except (FilesystemPolicyError, OSError) as exc:
        return {"ok": False, "error": str(exc)}
    if d_path.exists() and d_path.is_dir():
        d_path = policy.resolve_safe(d_path / s_path.name, must_exist=False, reject_symlink=True)
    if d_path.exists() and not overwrite:
        return {"ok": False, "error": f"Destination '{d_path}' already exists.", "refused": True}

    d_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        shutil.move(str(s_path), str(d_path))
    except OSError as exc:
        return {"ok": False, "error": f"Move failed: {exc}"}
    verified = d_path.exists() and not s_path.exists()
    return {"ok": verified, "src": str(s_path), "dst": str(d_path), "verified": verified}


def fs_delete(
    path: str,
    *,
    policy: FilesystemPolicy,
    recursive: bool = False,
) -> dict[str, Any]:
    """Delete a file or directory (always gated by PermissionPolicy approval)."""
    try:
        target = policy.resolve_safe(path, must_exist=True, reject_symlink=True)
    except (FilesystemPolicyError, OSError) as exc:
        return {"ok": False, "error": str(exc)}
    if target in policy.allowed_roots:
        return {"ok": False, "error": "Refusing to delete an allowed root directory.", "refused": True}

    try:
        if target.is_dir():
            if not recursive:
                target.rmdir()
            else:
                shutil.rmtree(target)
        else:
            target.unlink()
    except OSError as exc:
        return {"ok": False, "error": f"Delete failed: {exc}"}

    verified = not target.exists()
    return {"ok": verified, "deleted": str(target), "verified": verified}


def fs_diff(
    path_a: str,
    path_b: str,
    *,
    policy: FilesystemPolicy,
    max_chars: int = 24_000,
) -> dict[str, Any]:
    """Compute a unified diff comparing two text files."""
    try:
        pa = policy.resolve_safe(path_a, must_exist=True)
        pb = policy.resolve_safe(path_b, must_exist=True)
    except (FilesystemPolicyError, OSError) as exc:
        return {"ok": False, "error": str(exc)}
    try:
        la = pa.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
        lb = pb.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
    except OSError as exc:
        return {"ok": False, "error": str(exc)}

    diff = "".join(difflib.unified_diff(la, lb, fromfile=str(pa), tofile=str(pb)))
    identical = not diff
    framed, truncated = _frame_text("diff", diff or "(files are identical)", max_bytes=max_chars)
    return {
        "ok": True,
        "identical": identical,
        "diff": framed,
        "truncated": truncated,
        "verified": True,
    }


def fs_duplicates(
    root: str,
    *,
    policy: FilesystemPolicy,
    max_files: int = 1000,
) -> dict[str, Any]:
    """Identify duplicate files inside `root` via size bucketing + SHA-256."""
    try:
        base = policy.resolve_safe(root, must_exist=True)
    except (FilesystemPolicyError, OSError) as exc:
        return {"ok": False, "error": str(exc)}
    if not base.is_dir():
        return {"ok": False, "error": f"'{base}' is not a directory."}

    by_size: dict[int, list[Path]] = {}
    scanned = 0
    for cur_root, dirnames, filenames in os.walk(base, followlinks=False):
        cur = Path(cur_root)
        dirnames[:] = [d for d in dirnames if not policy.is_sensitive_path(cur / d)[0] and not (cur / d).is_symlink()]
        for fname in filenames:
            fp = cur / fname
            if fp.is_symlink() or policy.is_sensitive_path(fp)[0]:
                continue
            try:
                sz = fp.stat().st_size
            except OSError:
                continue
            if sz == 0:
                continue
            by_size.setdefault(sz, []).append(fp)
            scanned += 1
            if scanned >= max_files:
                break
        if scanned >= max_files:
            break

    groups: list[dict[str, Any]] = []
    for sz, candidates in by_size.items():
        if len(candidates) < 2:
            continue
        by_hash: dict[str, list[str]] = {}
        for fp in candidates:
            h = hashlib.sha256()
            try:
                with fp.open("rb") as fh:
                    for chunk in iter(lambda: fh.read(65536), b""):
                        h.update(chunk)
            except OSError:
                continue
            by_hash.setdefault(h.hexdigest(), []).append(str(fp))
        for digest, paths in by_hash.items():
            if len(paths) >= 2:
                groups.append({"sha256": digest, "size_bytes": sz, "paths": paths})

    return {
        "ok": True,
        "root": str(base),
        "scanned_files": scanned,
        "duplicate_groups": groups,
        "verified": True,
    }
