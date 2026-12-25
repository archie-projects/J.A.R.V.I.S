"""Opt-in Linux bubblewrap (`bwrap`) isolation helper for workspace-scoped commands.

NOTE: `bwrap` provides mount, PID, IPC, UTS, and optional network namespaces on
Linux systems where unprivileged user namespaces are allowed. It is NOT a VM and
does NOT replace central PermissionPolicy authorization.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Any, Sequence


def detect_bwrap() -> dict[str, Any]:
    """Report whether bubblewrap (`bwrap`) is installed and its version."""
    exe = shutil.which("bwrap")
    if not exe:
        return {"available": False, "path": "", "version": ""}
    version = ""
    try:
        proc = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=3.0, shell=False)
        if proc.returncode == 0:
            version = proc.stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        pass
    return {"available": True, "path": exe, "version": version}


def build_bwrap_argv(
    argv: Sequence[str],
    *,
    workspace: Path,
    writable_workspace: bool = False,
    allow_network: bool = False,
) -> list[str]:
    """Construct a restrictive `bwrap` argv confining `argv` to `workspace`."""
    exe = shutil.which("bwrap")
    if not exe:
        raise FileNotFoundError("bubblewrap (bwrap) is not installed.")
    ws = workspace.resolve()
    cmd: list[str] = [
        exe,
        "--die-with-parent",
        "--new-session",
        "--unshare-pid",
        "--unshare-ipc",
        "--unshare-uts",
    ]
    if not allow_network:
        cmd.append("--unshare-net")
    # Minimal read-only OS runtime binds
    for sys_dir in ("/usr", "/etc/ld.so.cache", "/etc/ssl"):
        if Path(sys_dir).exists():
            cmd.extend(["--ro-bind", sys_dir, sys_dir])
    for link_src, link_dst in (("/usr/bin", "/bin"), ("/usr/lib", "/lib"), ("/usr/lib", "/lib64")):
        if Path(link_src).exists():
            cmd.extend(["--symlink", link_src, link_dst])
    cmd.extend(["--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp"])
    bind_flag = "--bind" if writable_workspace else "--ro-bind"
    cmd.extend([bind_flag, str(ws), str(ws), "--chdir", str(ws), "--", *argv])
    return cmd


def probe_bwrap_sandbox(workspace: str | Path = "/tmp") -> dict[str, Any]:
    """Test whether unprivileged `bwrap` execution actually works on this kernel."""
    info = detect_bwrap()
    if not info["available"]:
        return {**info, "functional": False, "error": "bwrap not installed"}
    ws = Path(workspace).resolve()
    try:
        argv = build_bwrap_argv(["/bin/true"], workspace=ws, writable_workspace=False, allow_network=False)
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=5.0, shell=False)
        return {
            **info,
            "functional": proc.returncode == 0,
            "returncode": proc.returncode,
            "error": proc.stderr.strip()[:240] if proc.returncode != 0 else "",
        }
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {**info, "functional": False, "error": str(exc)}
