"""Subprocess JSON client for the project-local Hypruse 0.17.0 CLI.

Never invokes a shell (`shell=False`), never falls back to arbitrary commands,
and preserves Hypruse's documented exit codes (0 ok, 1 error, 2 usage,
3 refused, 4 no result).
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any, Mapping, Sequence

from .models import DesktopResult, HypruseExitCode

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_HYPRUSE_BIN = PROJECT_ROOT / "bin" / "hypruse"


class HypruseError(RuntimeError):
    """Raised when the Hypruse executable is missing or cannot be invoked."""


class HypruseClient:
    """Thin, structured wrapper around `bin/hypruse <verb> ... --json`."""

    def __init__(
        self,
        binary: str | Path = DEFAULT_HYPRUSE_BIN,
        default_timeout: float = 20.0,
        base_env: Mapping[str, str] | None = None,
    ) -> None:
        self.binary = Path(binary)
        self.default_timeout = default_timeout
        self._base_env = dict(base_env) if base_env is not None else None

    def run_verb(
        self,
        operation: str,
        args: Sequence[str],
        *,
        timeout: float | None = None,
        extra_env: Mapping[str, str] | None = None,
    ) -> DesktopResult:
        """Execute one verified Hypruse verb with `--json` output."""
        if not self.binary.exists():
            return DesktopResult(
                ok=False,
                operation=operation,
                exit_code=int(HypruseExitCode.ERROR),
                error=f"Hypruse binary not found at {self.binary}",
            )

        cmd = [str(self.binary), *args]
        if "--json" not in args:
            cmd.append("--json")

        env = os.environ.copy() if self._base_env is None else dict(self._base_env)
        if extra_env:
            env.update(extra_env)

        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=self.default_timeout if timeout is None else timeout,
                env=env,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return DesktopResult(
                ok=False,
                operation=operation,
                exit_code=int(HypruseExitCode.NO_RESULT),
                error=f"Hypruse command '{operation}' timed out after {timeout or self.default_timeout}s",
            )
        except OSError as exc:
            return DesktopResult(
                ok=False,
                operation=operation,
                exit_code=int(HypruseExitCode.ERROR),
                error=f"Failed to execute Hypruse binary: {exc}",
            )

        return self._parse_process(operation, proc.returncode, proc.stdout, proc.stderr)

    def _parse_process(
        self,
        operation: str,
        returncode: int,
        stdout: str,
        stderr: str,
    ) -> DesktopResult:
        out = stdout.strip()
        err = stderr.strip()
        data: Any = None
        ok = returncode == HypruseExitCode.OK

        if out:
            last_line = out.splitlines()[-1]
            try:
                payload = json.loads(last_line)
                if isinstance(payload, dict) and "result" in payload:
                    data = payload.get("result")
                    if "ok" in payload:
                        ok = bool(payload["ok"]) and returncode == HypruseExitCode.OK
                else:
                    data = payload
            except json.JSONDecodeError:
                data = out

        error_msg: str | None = None
        if not ok:
            error_msg = err or (str(data) if data is not None else f"Exit code {returncode}")

        return DesktopResult(
            ok=ok,
            operation=operation,
            data=data,
            exit_code=returncode,
            error=error_msg,
            refused=(returncode == HypruseExitCode.REFUSED),
            raw_stdout=out,
            raw_stderr=err,
        )
