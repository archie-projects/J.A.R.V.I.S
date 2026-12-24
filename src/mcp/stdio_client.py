"""Minimal, dependency-free JSON-RPC 2.0 MCP client over stdio."""

from __future__ import annotations

import collections
import ctypes
import json
import logging
import os
import signal
import subprocess
import threading
from typing import Any, Mapping

from .models import (
    McpError,
    McpProtocolError,
    McpServerConfig,
    McpTimeoutError,
    McpToolInfo,
    McpToolResult,
)
from .security import build_scoped_env, wrap_untrusted_output

logger = logging.getLogger(__name__)

PROTOCOL_VERSION = "2024-11-05"
_PR_SET_PDEATHSIG = 1
_MAX_STDERR_LINES = 40
_MAX_PAGINATION_PAGES = 20


def _make_pdeathsig_preexec() -> Any:
    """Ask the Linux kernel to SIGTERM the MCP child if the parent dies."""
    if os.name != "posix":
        return None
    try:
        libc = ctypes.CDLL("libc.so.6", use_errno=True)
    except OSError:
        return None

    def _preexec() -> None:
        try:
            libc.prctl(_PR_SET_PDEATHSIG, signal.SIGTERM, 0, 0, 0)
        except Exception:
            pass

    return _preexec


class _PendingRequest:
    __slots__ = ("event", "response", "error")

    def __init__(self) -> None:
        self.event = threading.Event()
        self.response: dict[str, Any] | None = None
        self.error: str | None = None


class McpStdioClient:
    """Thread-safe MCP stdio client using newline-delimited JSON-RPC 2.0."""

    def __init__(
        self,
        config: McpServerConfig,
        *,
        client_name: str = "jarvis-mcp-hub",
        client_version: str = "0.1.0",
        base_env: Mapping[str, str] | None = None,
    ) -> None:
        self.config = config
        self._client_name = client_name
        self._client_version = client_version
        self._base_env = base_env
        self._proc: subprocess.Popen[str] | None = None
        self._write_lock = threading.Lock()
        self._pending_lock = threading.Lock()
        self._pending: dict[int, _PendingRequest] = {}
        self._next_id = 1
        self._stdout_thread: threading.Thread | None = None
        self._stderr_thread: threading.Thread | None = None
        self._stderr_tail: collections.deque[str] = collections.deque(maxlen=_MAX_STDERR_LINES)
        self._closed = threading.Event()
        self.protocol_version: str = ""
        self.server_info: dict[str, Any] = {}

    @property
    def pid(self) -> int | None:
        return self._proc.pid if self._proc is not None else None

    @property
    def is_running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None and not self._closed.is_set()

    @property
    def stderr_tail(self) -> tuple[str, ...]:
        return tuple(self._stderr_tail)

    def start(self, *, timeout: float | None = None) -> dict[str, Any]:
        """Spawn the MCP server subprocess and complete the initialize handshake."""
        if self.is_running:
            return {"protocolVersion": self.protocol_version, "serverInfo": self.server_info}

        self._closed.clear()
        self._stderr_tail.clear()
        scoped_env = build_scoped_env(self.config, base_env=self._base_env)
        cmd = [self.config.command, *self.config.args]

        try:
            self._proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                shell=False,
                env=scoped_env,
                cwd=self.config.cwd,
                start_new_session=True,
                preexec_fn=_make_pdeathsig_preexec(),
            )
        except OSError as exc:
            raise McpError(
                f"Failed to start MCP server '{self.config.name}' ({self.config.command}): {exc}"
            ) from exc

        self._stdout_thread = threading.Thread(
            target=self._read_stdout_loop,
            name=f"mcp-stdout-{self.config.name}",
            daemon=True,
        )
        self._stderr_thread = threading.Thread(
            target=self._read_stderr_loop,
            name=f"mcp-stderr-{self.config.name}",
            daemon=True,
        )
        self._stdout_thread.start()
        self._stderr_thread.start()

        eff_timeout = timeout if timeout is not None else self.config.timeout_seconds
        try:
            result = self._request(
                "initialize",
                {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": {
                        "name": self._client_name,
                        "version": self._client_version,
                    },
                },
                timeout=eff_timeout,
            )
            self.protocol_version = str(result.get("protocolVersion") or PROTOCOL_VERSION)
            info = result.get("serverInfo")
            self.server_info = dict(info) if isinstance(info, Mapping) else {}
            self._notify("notifications/initialized")
            return result
        except Exception:
            self.close()
            raise

    def list_tools(
        self,
        *,
        qualified_name_fn: Any = None,
        timeout: float | None = None,
    ) -> list[McpToolInfo]:
        """Discover all tools exposed by the server (following cursor pagination)."""
        eff_timeout = timeout if timeout is not None else self.config.timeout_seconds
        tools: list[McpToolInfo] = []
        cursor: str | None = None
        seen_cursors: set[str] = set()

        for _ in range(_MAX_PAGINATION_PAGES):
            params: dict[str, Any] = {}
            if cursor:
                params["cursor"] = cursor
            result = self._request("tools/list", params, timeout=eff_timeout)
            raw_tools = result.get("tools") or []
            if not isinstance(raw_tools, list):
                raise McpProtocolError(
                    f"MCP server '{self.config.name}' returned non-list 'tools'."
                )
            for item in raw_tools:
                if not isinstance(item, Mapping):
                    continue
                tname = str(item.get("name") or "").strip()
                if not tname:
                    continue
                schema = item.get("inputSchema")
                if not isinstance(schema, Mapping):
                    schema = {"type": "object", "properties": {}}
                ann = item.get("annotations")
                annotations = dict(ann) if isinstance(ann, Mapping) else {}
                qname = (
                    qualified_name_fn(self.config.name, tname)
                    if qualified_name_fn is not None
                    else f"mcp_{self.config.name}__{tname}"
                )
                tools.append(
                    McpToolInfo(
                        server=self.config.name,
                        name=tname,
                        qualified_name=qname,
                        description=str(item.get("description") or "").strip(),
                        input_schema=dict(schema),
                        annotations=annotations,
                    )
                )
            next_cursor = result.get("nextCursor")
            if not next_cursor or not isinstance(next_cursor, str):
                break
            if next_cursor in seen_cursors:
                logger.warning(
                    "MCP server '%s' repeated pagination cursor; stopping.",
                    self.config.name,
                )
                break
            seen_cursors.add(next_cursor)
            cursor = next_cursor
        return tools

    def call_tool(
        self,
        tool_name: str,
        arguments: Mapping[str, Any] | None = None,
        *,
        timeout: float | None = None,
        wrap_untrusted: bool = True,
    ) -> McpToolResult:
        """Invoke a tool on this MCP server and return a normalized, bounded result."""
        eff_timeout = timeout if timeout is not None else self.config.timeout_seconds
        try:
            result = self._request(
                "tools/call",
                {"name": tool_name, "arguments": dict(arguments or {})},
                timeout=eff_timeout,
            )
        except McpError as exc:
            return McpToolResult(
                ok=False,
                server=self.config.name,
                tool=tool_name,
                is_error=True,
                error=str(exc),
            )

        is_error = bool(result.get("isError", False))
        content = result.get("content") or []
        text_parts: list[str] = []
        images_meta: list[dict[str, Any]] = []

        if isinstance(content, list):
            for block in content:
                if not isinstance(block, Mapping):
                    continue
                btype = str(block.get("type") or "")
                if btype == "text":
                    text_parts.append(str(block.get("text") or ""))
                elif btype == "image":
                    data = block.get("data")
                    images_meta.append({
                        "mimeType": str(block.get("mimeType") or "image/png"),
                        "bytes_b64": len(data) if isinstance(data, str) else 0,
                    })
                elif btype == "resource":
                    res = block.get("resource")
                    if isinstance(res, Mapping) and isinstance(res.get("text"), str):
                        text_parts.append(res["text"])
                    else:
                        text_parts.append(json.dumps(block, ensure_ascii=False))
                else:
                    text_parts.append(json.dumps(block, ensure_ascii=False))

        combined = "\n".join(p for p in text_parts if p)
        truncated = False
        if combined and wrap_untrusted:
            combined, truncated = wrap_untrusted_output(
                self.config.name,
                tool_name,
                combined,
                max_bytes=self.config.max_output_bytes,
            )
        elif combined:
            raw = combined.encode("utf-8", errors="replace")
            if len(raw) > self.config.max_output_bytes:
                combined = raw[: self.config.max_output_bytes].decode("utf-8", errors="ignore") + "\n...[truncated]"
                truncated = True

        structured = result.get("structuredContent")
        err_msg: str | None = None
        if is_error:
            err_msg = combined or f"MCP tool '{tool_name}' reported an error."

        return McpToolResult(
            ok=not is_error,
            server=self.config.name,
            tool=tool_name,
            content_text=combined,
            structured_content=structured,
            images_meta=tuple(images_meta),
            is_error=is_error,
            truncated=truncated,
            error=err_msg,
        )

    def _notify(self, method: str, params: Mapping[str, Any] | None = None) -> None:
        msg: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = dict(params)
        self._send_json(msg)

    def _request(
        self,
        method: str,
        params: Mapping[str, Any] | None,
        *,
        timeout: float,
    ) -> dict[str, Any]:
        if not self.is_running:
            raise McpError(f"MCP server '{self.config.name}' is not running.")

        pending = _PendingRequest()
        with self._pending_lock:
            req_id = self._next_id
            self._next_id += 1
            self._pending[req_id] = pending

        payload: dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method}
        if params is not None:
            payload["params"] = dict(params)

        try:
            self._send_json(payload)
        except Exception:
            with self._pending_lock:
                self._pending.pop(req_id, None)
            raise

        if not pending.event.wait(timeout=max(0.1, float(timeout))):
            with self._pending_lock:
                self._pending.pop(req_id, None)
            raise McpTimeoutError(
                f"MCP server '{self.config.name}' timed out on '{method}' after {timeout:.1f}s."
            )

        if pending.error is not None:
            raise McpError(pending.error)

        resp = pending.response or {}
        if "error" in resp and isinstance(resp["error"], Mapping):
            err = resp["error"]
            raise McpProtocolError(
                f"MCP server '{self.config.name}' error on '{method}': {err.get('message', 'unknown')}",
                code=err.get("code") if isinstance(err.get("code"), int) else None,
            )
        result = resp.get("result")
        if not isinstance(result, Mapping):
            raise McpProtocolError(
                f"MCP server '{self.config.name}' returned invalid result for '{method}'."
            )
        return dict(result)

    def _send_json(self, obj: Mapping[str, Any]) -> None:
        proc = self._proc
        if proc is None or proc.stdin is None or proc.poll() is not None:
            raise McpError(f"MCP server '{self.config.name}' stdin is closed.")
        line = json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n"
        with self._write_lock:
            try:
                proc.stdin.write(line)
                proc.stdin.flush()
            except (BrokenPipeError, OSError, ValueError) as exc:
                raise McpError(
                    f"Failed writing to MCP server '{self.config.name}': {exc}"
                ) from exc

    def _read_stdout_loop(self) -> None:
        proc = self._proc
        if proc is None or proc.stdout is None:
            return
        try:
            for line in proc.stdout:
                stripped = line.strip()
                if not stripped:
                    continue
                try:
                    msg = json.loads(stripped)
                except json.JSONDecodeError:
                    logger.debug(
                        "MCP server '%s' emitted non-JSON stdout line: %.120s",
                        self.config.name,
                        stripped,
                    )
                    continue
                if not isinstance(msg, Mapping):
                    continue
                msg_id = msg.get("id")
                if msg_id is None:
                    # Server-initiated notification (log/progress/etc.) — safe to ignore.
                    continue
                if isinstance(msg_id, int):
                    with self._pending_lock:
                        pending = self._pending.pop(msg_id, None)
                    if pending is not None:
                        pending.response = dict(msg)
                        pending.event.set()
        except Exception as exc:
            logger.debug("MCP stdout reader for '%s' exited: %s", self.config.name, exc)
        finally:
            self._fail_all_pending(
                f"MCP server '{self.config.name}' closed stdout unexpectedly."
            )

    def _read_stderr_loop(self) -> None:
        proc = self._proc
        if proc is None or proc.stderr is None:
            return
        try:
            for line in proc.stderr:
                cleaned = line.rstrip("\r\n")
                if cleaned:
                    self._stderr_tail.append(cleaned[:400])
        except Exception:
            pass

    def _fail_all_pending(self, reason: str) -> None:
        with self._pending_lock:
            items = list(self._pending.values())
            self._pending.clear()
        for pending in items:
            if pending.error is None and pending.response is None:
                pending.error = reason
            pending.event.set()

    def close(self, *, grace_seconds: float = 1.5) -> None:
        """Gracefully shut down the MCP server process and fail any pending requests."""
        self._closed.set()
        self._fail_all_pending(f"MCP server '{self.config.name}' shut down.")
        proc = self._proc
        self._proc = None
        if proc is None:
            return

        try:
            if proc.stdin is not None:
                proc.stdin.close()
        except OSError:
            pass

        if proc.poll() is None:
            try:
                proc.wait(timeout=grace_seconds)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(proc.pid, signal.SIGTERM)
                except OSError:
                    proc.terminate()
                try:
                    proc.wait(timeout=grace_seconds)
                except subprocess.TimeoutExpired:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except OSError:
                        proc.kill()
                    proc.wait(timeout=1.0)

        for stream in (proc.stdout, proc.stderr):
            if stream is not None:
                try:
                    stream.close()
                except OSError:
                    pass
