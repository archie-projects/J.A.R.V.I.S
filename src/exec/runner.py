"""Bounded, process-group-managed command & Python execution.

NOTE: This is policy-gated, timeout-bounded, scoped-environment host execution
— it is NOT a container, seccomp, or VM sandbox. Do not claim otherwise.
"""

from __future__ import annotations

import ctypes
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Mapping, Sequence

from src.audit import redact_audit_text
from src.desktop.models import ActionCategory, PermissionRequest, PolicyDecision, PolicyOutcome
from src.desktop.policy import PermissionPolicy
from src.files.policy import FilesystemPolicy

from .policy import CommandRisk, classify_command

_PR_SET_PDEATHSIG = 1
_SAFE_ENV_KEYS = frozenset({
    "PATH", "HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "TERM", "TMPDIR",
    "XDG_RUNTIME_DIR", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME",
})


def _make_pdeathsig() -> Any:
    if os.name != "posix":
        return None
    try:
        libc = ctypes.CDLL("libc.so.6", use_errno=True)
    except OSError:
        return None

    def _fn() -> None:
        try:
            libc.prctl(_PR_SET_PDEATHSIG, signal.SIGTERM, 0, 0, 0)
        except Exception:
            pass

    return _fn


def _scoped_env(extra: Mapping[str, str] | None = None) -> dict[str, str]:
    out = {k: os.environ[k] for k in _SAFE_ENV_KEYS if k in os.environ and os.environ[k]}
    if extra:
        out.update(extra)
    return out


def _kill_group(proc: subprocess.Popen[bytes]) -> None:
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except OSError:
        proc.terminate()
    try:
        proc.wait(timeout=1.5)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            proc.kill()
        try:
            proc.wait(timeout=1.0)
        except subprocess.TimeoutExpired:
            pass


def _frame(tool: str, text: str, max_bytes: int) -> tuple[str, bool]:
    from src.mcp.security import wrap_untrusted_output

    return wrap_untrusted_output("exec", tool, text, max_bytes=max_bytes)


def _execute_argv(
    argv: Sequence[str],
    *,
    cwd: Path,
    timeout: float,
    max_output_bytes: int,
    secrets: tuple[str, ...],
    tool_label: str,
    shell: bool = False,
) -> dict[str, Any]:
    start = time.monotonic()
    cmd: Any = argv[0] if (shell and len(argv) == 1) else list(argv)
    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=str(cwd),
            env=_scoped_env(),
            shell=shell,
            start_new_session=True,
            preexec_fn=_make_pdeathsig(),
        )
    except OSError as exc:
        return {"ok": False, "exit_code": None, "error": f"Failed to start command: {exc}"}

    timed_out = False
    try:
        stdout_b, stderr_b = proc.communicate(timeout=max(0.5, min(120.0, float(timeout))))
    except subprocess.TimeoutExpired:
        timed_out = True
        _kill_group(proc)
        try:
            stdout_b, stderr_b = proc.communicate(timeout=1.0)
        except Exception:
            stdout_b, stderr_b = b"", b""

    elapsed_ms = (time.monotonic() - start) * 1000.0
    out_raw = redact_audit_text(
        stdout_b[: max_output_bytes * 2].decode("utf-8", errors="replace"),
        extra_secrets=secrets,
    )
    err_raw = redact_audit_text(
        stderr_b[: max_output_bytes * 2].decode("utf-8", errors="replace"),
        extra_secrets=secrets,
    )
    stdout_txt, out_trunc = _frame(f"{tool_label}_stdout", out_raw, max_output_bytes) if out_raw else ("", False)
    stderr_txt, err_trunc = _frame(f"{tool_label}_stderr", err_raw, max_output_bytes) if err_raw else ("", False)

    rc = proc.returncode
    ok = (not timed_out) and (rc == 0)
    return {
        "ok": ok,
        "exit_code": rc,
        "timed_out": timed_out,
        "duration_ms": round(elapsed_ms, 2),
        "cwd": str(cwd),
        "stdout": stdout_txt,
        "stderr": stderr_txt,
        "truncated": bool(out_trunc or err_trunc or len(stdout_b) > max_output_bytes * 2 or len(stderr_b) > max_output_bytes * 2),
        "isolation": "policy_and_timeout_bounded_host_execution_not_sandbox",
        "error": (f"Command timed out after {timeout:.1f}s (process group terminated)." if timed_out else (None if ok else f"Exited with status {rc}.")),
    }


def run_command(
    command: str | Sequence[str],
    *,
    cwd: str | Path | None = None,
    timeout: float = 20.0,
    max_output_bytes: int = 24_000,
    approval_policy: PermissionPolicy | None = None,
    fs_policy: FilesystemPolicy | None = None,
    secrets: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Classify risk, enforce approvals, and execute a bounded command (argv, shell=False)."""
    fp = fs_policy or FilesystemPolicy()
    pol = approval_policy or PermissionPolicy()
    report = classify_command(command, fs_policy=fp)

    if report.denied:
        return {
            "ok": False,
            "refused": True,
            "risk": report.to_dict(),
            "error": report.reason,
        }

    if report.requires_approval:
        cat = (
            ActionCategory.DESTRUCTIVE
            if report.risk == CommandRisk.HIGH_RISK
            else ActionCategory.SYSTEM_CHANGE
        )
        req = PermissionRequest(action="exec_command", args={"argv": list(report.argv), "cwd": str(cwd or "")})
        outcome = PolicyOutcome(PolicyDecision.REQUIRE_APPROVAL, cat, report.reason)
        if not pol.consult_approval(req, outcome):
            return {
                "ok": False,
                "refused": True,
                "approval_required": True,
                "declined": True,
                "risk": report.to_dict(),
                "error": f"Approval required and not granted: {report.reason}",
            }

    work_dir = Path.cwd()
    if cwd is not None and str(cwd).strip():
        try:
            work_dir = fp.resolve_safe(cwd, must_exist=True)
        except Exception as exc:
            return {"ok": False, "refused": True, "risk": report.to_dict(), "error": str(exc)}

    result = _execute_argv(
        report.argv,
        cwd=work_dir,
        timeout=timeout,
        max_output_bytes=max_output_bytes,
        secrets=secrets,
        tool_label="exec_command",
        shell=False,
    )
    result["risk"] = report.to_dict()
    return result


def run_python(
    code: str | None = None,
    *,
    script_path: str | None = None,
    args: Sequence[str] = (),
    cwd: str | Path | None = None,
    timeout: float = 20.0,
    max_output_bytes: int = 24_000,
    approval_policy: PermissionPolicy | None = None,
    fs_policy: FilesystemPolicy | None = None,
    secrets: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Execute Python code or a script file (ALWAYS approval-gated, bounded, scoped env)."""
    fp = fs_policy or FilesystemPolicy()
    pol = approval_policy or PermissionPolicy()

    if not (code and code.strip()) and not (script_path and script_path.strip()):
        return {"ok": False, "error": "Provide either 'code' or 'script_path'."}

    detail: dict[str, Any] = {"mode": "script" if script_path else "inline"}
    if script_path:
        try:
            sp = fp.resolve_safe(script_path, must_exist=True)
        except Exception as exc:
            return {"ok": False, "refused": True, "error": str(exc)}
        detail["script_path"] = str(sp)
        argv = [sys.executable, "-I", str(sp), *[str(a) for a in args]]
    else:
        detail["code_preview"] = (code or "")[:200]
        argv = [sys.executable, "-I", "-c", str(code)]

    req = PermissionRequest(action="exec_python", args=detail)
    outcome = PolicyOutcome(
        PolicyDecision.REQUIRE_APPROVAL,
        ActionCategory.SYSTEM_CHANGE,
        "Executing arbitrary Python code requires explicit approval.",
    )
    if not pol.consult_approval(req, outcome):
        return {
            "ok": False,
            "refused": True,
            "approval_required": True,
            "declined": True,
            "error": "Approval required and not granted: Executing arbitrary Python code requires explicit approval.",
        }

    work_dir = Path.cwd()
    if cwd is not None and str(cwd).strip():
        try:
            work_dir = fp.resolve_safe(cwd, must_exist=True)
        except Exception as exc:
            return {"ok": False, "refused": True, "error": str(exc)}

    return _execute_argv(
        argv,
        cwd=work_dir,
        timeout=timeout,
        max_output_bytes=max_output_bytes,
        secrets=secrets,
        tool_label="exec_python",
        shell=False,
    )
