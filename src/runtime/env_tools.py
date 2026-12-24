"""Registers Milestone E filesystem, document, system, and execution tools."""

from __future__ import annotations

from typing import Any

from src.brain.models import ToolSpec
from src.desktop.models import ActionCategory, PermissionRequest, PolicyDecision, PolicyOutcome
from src.desktop.policy import PermissionPolicy
from src.documents import (
    csv_read,
    csv_write,
    doc_compare,
    doc_read,
    docx_read,
    docx_write,
    pdf_read,
    xlsx_read,
    xlsx_write,
)
from src.exec import run_command, run_python
from src.files import (
    FilesystemPolicy,
    fs_copy,
    fs_delete,
    fs_diff,
    fs_duplicates,
    fs_edit_text,
    fs_list,
    fs_mkdir,
    fs_move,
    fs_read_text,
    fs_search,
    fs_stat,
    fs_write_text,
)
from src.system import (
    sys_apps_summary,
    sys_audio,
    sys_display,
    sys_network,
    sys_overview,
    sys_processes,
    sys_storage,
)

from .tools import ToolExecutionResult, ToolRegistry


def _to_result(tool: str, payload: dict[str, Any]) -> ToolExecutionResult:
    return ToolExecutionResult(
        ok=bool(payload.get("ok")),
        tool=tool,
        data=payload,
        error=payload.get("error"),
        refused=bool(payload.get("refused", False)),
        approval_required=bool(payload.get("approval_required", False)),
        declined=bool(payload.get("declined", False)),
    )


def _require_approval(
    policy: PermissionPolicy,
    action: str,
    reason: str,
    args: dict[str, Any],
    category: ActionCategory = ActionCategory.DESTRUCTIVE,
) -> ToolExecutionResult | None:
    req = PermissionRequest(action=action, args=args)
    out = PolicyOutcome(PolicyDecision.REQUIRE_APPROVAL, category, reason)
    if policy.consult_approval(req, out):
        return None
    return ToolExecutionResult(
        ok=False,
        tool=action,
        error=f"Approval required and not granted: {reason}",
        refused=True,
        approval_required=True,
        declined=True,
    )


def register_environment_tools(
    registry: ToolRegistry,
    *,
    permission_policy: PermissionPolicy | None = None,
    fs_policy: FilesystemPolicy | None = None,
    secrets: tuple[str, ...] = (),
) -> FilesystemPolicy:
    """Register reusable fs_*, doc_*, sys_*, and exec_* capabilities."""
    pol = permission_policy or PermissionPolicy()
    fp = fs_policy or FilesystemPolicy()

    def _obs(name: str, desc: str, props: dict[str, Any], fn, *, required: list[str] | None = None) -> None:
        registry.register(
            ToolSpec(
                name=name,
                description=desc,
                parameters={"type": "object", "required": required or [], "properties": props},
                category="observe",
            ),
            lambda a, _n=name, _f=fn: _to_result(_n, _f(a)),
            is_action=False,
        )

    def _act(name: str, desc: str, props: dict[str, Any], fn, *, required: list[str] | None = None) -> None:
        registry.register(
            ToolSpec(
                name=name,
                description=desc,
                parameters={"type": "object", "required": required or [], "properties": props},
                category="action",
            ),
            lambda a, _n=name, _f=fn: _to_result(_n, _f(a)),
            is_action=True,
        )

    # --- Filesystem (observe) ---
    _obs("fs_list", "List directory contents within allowed home boundaries.", {"path": {"type": "string"}, "include_hidden": {"type": "boolean"}, "limit": {"type": "integer"}}, lambda a: fs_list(str(a.get("path") or "~"), policy=fp, include_hidden=bool(a.get("include_hidden", False)), limit=int(a.get("limit", 100))))
    _obs("fs_stat", "Inspect file/folder metadata, MIME type, size, permissions.", {"path": {"type": "string"}}, lambda a: fs_stat(str(a["path"]), policy=fp), required=["path"])
    _obs("fs_search", "Recursively search files by glob and optional text content.", {"root": {"type": "string"}, "name_glob": {"type": "string"}, "content_query": {"type": "string"}, "max_results": {"type": "integer"}, "max_depth": {"type": "integer"}}, lambda a: fs_search(str(a.get("root") or "~"), policy=fp, name_glob=str(a.get("name_glob") or "*"), content_query=str(a.get("content_query") or ""), max_results=int(a.get("max_results", 50)), max_depth=int(a.get("max_depth", 6))))
    _obs("fs_read_text", "Read UTF-8 text file safely (untrusted-framed, size-capped).", {"path": {"type": "string"}, "max_bytes": {"type": "integer"}}, lambda a: fs_read_text(str(a["path"]), policy=fp, max_bytes=int(a.get("max_bytes", 32_000)), secrets=secrets), required=["path"])
    _obs("fs_diff", "Compute unified diff between two text files.", {"path_a": {"type": "string"}, "path_b": {"type": "string"}}, lambda a: fs_diff(str(a["path_a"]), str(a["path_b"]), policy=fp), required=["path_a", "path_b"])
    _obs("fs_duplicates", "Find duplicate files under a directory via size+SHA-256.", {"root": {"type": "string"}, "max_files": {"type": "integer"}}, lambda a: fs_duplicates(str(a["root"]), policy=fp, max_files=int(a.get("max_files", 1000))), required=["root"])

    # --- Filesystem (mutating / gated) ---
    _act("fs_mkdir", "Create a directory within allowed roots and verify it exists.", {"path": {"type": "string"}}, lambda a: fs_mkdir(str(a["path"]), policy=fp), required=["path"])

    def _write_text(args: dict[str, Any]) -> ToolExecutionResult:
        overwrite = bool(args.get("overwrite", False))
        if overwrite:
            blocked = _require_approval(pol, "fs_write_text", f"Overwriting file '{args['path']}'.", args, ActionCategory.DESTRUCTIVE)
            if blocked is not None:
                return blocked
        return _to_result("fs_write_text", fs_write_text(str(args["path"]), str(args["content"]), policy=fp, overwrite=overwrite, secrets=secrets))

    registry.register(ToolSpec(name="fs_write_text", description="Atomically write a text file (refuses silent overwrite; overwrite=true requires approval).", parameters={"type": "object", "required": ["path", "content"], "properties": {"path": {"type": "string"}, "content": {"type": "string"}, "overwrite": {"type": "boolean"}}}, category="action"), _write_text, is_action=True)

    _act("fs_edit_text", "Apply an exact search/replace edit and verify result.", {"path": {"type": "string"}, "old_text": {"type": "string"}, "new_text": {"type": "string"}, "replace_all": {"type": "boolean"}}, lambda a: fs_edit_text(str(a["path"]), str(a["old_text"]), str(a["new_text"]), policy=fp, replace_all=bool(a.get("replace_all", False))), required=["path", "old_text", "new_text"])

    def _copy(args: dict[str, Any]) -> ToolExecutionResult:
        overwrite = bool(args.get("overwrite", False))
        if overwrite:
            blocked = _require_approval(pol, "fs_copy", f"Overwriting copy destination '{args['dst']}'.", args, ActionCategory.DESTRUCTIVE)
            if blocked is not None:
                return blocked
        return _to_result("fs_copy", fs_copy(str(args["src"]), str(args["dst"]), policy=fp, overwrite=overwrite))

    registry.register(ToolSpec(name="fs_copy", description="Copy a file safely inside allowed roots and verify byte size.", parameters={"type": "object", "required": ["src", "dst"], "properties": {"src": {"type": "string"}, "dst": {"type": "string"}, "overwrite": {"type": "boolean"}}}, category="action"), _copy, is_action=True)

    def _move(args: dict[str, Any]) -> ToolExecutionResult:
        overwrite = bool(args.get("overwrite", False))
        if overwrite:
            blocked = _require_approval(pol, "fs_move", f"Overwriting move destination '{args['dst']}'.", args, ActionCategory.DESTRUCTIVE)
            if blocked is not None:
                return blocked
        return _to_result("fs_move", fs_move(str(args["src"]), str(args["dst"]), policy=fp, overwrite=overwrite))

    registry.register(ToolSpec(name="fs_move", description="Move/rename a file or directory safely without silent overwrite.", parameters={"type": "object", "required": ["src", "dst"], "properties": {"src": {"type": "string"}, "dst": {"type": "string"}, "overwrite": {"type": "boolean"}}}, category="action"), _move, is_action=True)

    def _delete(args: dict[str, Any]) -> ToolExecutionResult:
        rec = bool(args.get("recursive", False))
        reason = f"Deleting {'directory recursively' if rec else 'path'} '{args['path']}'."
        blocked = _require_approval(pol, "fs_delete", reason, args, ActionCategory.DESTRUCTIVE)
        if blocked is not None:
            return blocked
        return _to_result("fs_delete", fs_delete(str(args["path"]), policy=fp, recursive=rec))

    registry.register(ToolSpec(name="fs_delete", description="Delete a file or directory (ALWAYS requires explicit approval).", parameters={"type": "object", "required": ["path"], "properties": {"path": {"type": "string"}, "recursive": {"type": "boolean"}}}, category="action"), _delete, is_action=True)

    # --- Documents (observe + verified write) ---
    _obs("doc_read", "Read PDF, DOCX, XLSX, CSV, Markdown, or text document safely.", {"path": {"type": "string"}}, lambda a: doc_read(str(a["path"]), policy=fp), required=["path"])
    _obs("doc_compare", "Compare extracted text of two documents (mixed formats supported).", {"path_a": {"type": "string"}, "path_b": {"type": "string"}}, lambda a: doc_compare(str(a["path_a"]), str(a["path_b"]), policy=fp), required=["path_a", "path_b"])
    _obs("pdf_read", "Extract metadata and per-page text from a PDF.", {"path": {"type": "string"}, "max_pages": {"type": "integer"}}, lambda a: pdf_read(str(a["path"]), policy=fp, max_pages=int(a.get("max_pages", 30))), required=["path"])
    _obs("docx_read", "Extract text, tables, and metadata from a DOCX file.", {"path": {"type": "string"}}, lambda a: docx_read(str(a["path"]), policy=fp), required=["path"])
    _obs("xlsx_read", "Read sheets and row values from an XLSX spreadsheet.", {"path": {"type": "string"}, "sheet": {"type": "string"}, "max_rows": {"type": "integer"}}, lambda a: xlsx_read(str(a["path"]), sheet=a.get("sheet"), max_rows=int(a.get("max_rows", 100)), policy=fp), required=["path"])
    _obs("csv_read", "Read rows from a CSV file.", {"path": {"type": "string"}, "max_rows": {"type": "integer"}}, lambda a: csv_read(str(a["path"]), policy=fp, max_rows=int(a.get("max_rows", 100))), required=["path"])

    def _docx_write(args: dict[str, Any]) -> ToolExecutionResult:
        ow = bool(args.get("overwrite", False))
        if ow:
            b = _require_approval(pol, "docx_write", f"Overwriting DOCX '{args['path']}'.", args)
            if b is not None:
                return b
        return _to_result("docx_write", docx_write(str(args["path"]), title=str(args.get("title") or ""), sections=args.get("sections") or (), tables=args.get("tables") or (), policy=fp, overwrite=ow))

    def _xlsx_write(args: dict[str, Any]) -> ToolExecutionResult:
        ow = bool(args.get("overwrite", False))
        if ow:
            b = _require_approval(pol, "xlsx_write", f"Overwriting XLSX '{args['path']}'.", args)
            if b is not None:
                return b
        return _to_result("xlsx_write", xlsx_write(str(args["path"]), sheets=args.get("sheets"), rows=args.get("rows"), sheet=str(args.get("sheet") or "Sheet1"), policy=fp, overwrite=ow))

    def _csv_write(args: dict[str, Any]) -> ToolExecutionResult:
        ow = bool(args.get("overwrite", False))
        if ow:
            b = _require_approval(pol, "csv_write", f"Overwriting CSV '{args['path']}'.", args)
            if b is not None:
                return b
        return _to_result("csv_write", csv_write(str(args["path"]), args.get("rows") or [], policy=fp, overwrite=ow))

    registry.register(ToolSpec(name="docx_write", description="Create and verify a DOCX document.", parameters={"type": "object", "required": ["path"], "properties": {"path": {"type": "string"}, "title": {"type": "string"}, "sections": {"type": "array"}, "tables": {"type": "array"}, "overwrite": {"type": "boolean"}}}, category="action"), _docx_write, is_action=True)
    registry.register(ToolSpec(name="xlsx_write", description="Create and verify an XLSX spreadsheet.", parameters={"type": "object", "required": ["path"], "properties": {"path": {"type": "string"}, "sheet": {"type": "string"}, "rows": {"type": "array"}, "sheets": {"type": "object"}, "overwrite": {"type": "boolean"}}}, category="action"), _xlsx_write, is_action=True)
    registry.register(ToolSpec(name="csv_write", description="Create and verify a CSV file.", parameters={"type": "object", "required": ["path", "rows"], "properties": {"path": {"type": "string"}, "rows": {"type": "array"}, "overwrite": {"type": "boolean"}}}, category="action"), _csv_write, is_action=True)

    # --- System Awareness (strictly read-only) ---
    _obs("sys_overview", "Inspect OS, distro, kernel, CPU, RAM, GPU, uptime, and desktop session.", {}, lambda _a: sys_overview())
    _obs("sys_storage", "Inspect disk usage and block devices.", {}, lambda _a: sys_storage())
    _obs("sys_processes", "Inspect top memory/CPU processes (redacted).", {"limit": {"type": "integer"}}, lambda a: sys_processes(limit=int(a.get("limit", 25)), secrets=secrets))
    _obs("sys_network", "Inspect network interfaces, link states, and IP addresses.", {}, lambda _a: sys_network())
    _obs("sys_audio", "Inspect PipeWire/PulseAudio sinks, sources, and defaults.", {}, lambda _a: sys_audio())
    _obs("sys_display", "Inspect Hyprland monitors and active workspace.", {}, lambda _a: sys_display())
    _obs("sys_apps", "Inspect installed desktop applications count and sample.", {}, lambda _a: sys_apps_summary())

    # --- Structured Command & Python Execution ---
    _act("exec_command", "Run a risk-classified command (shell=False). Read-only commands allowed; mutating/high-risk/unknown require approval; privilege escalation denied.", {"command": {}, "cwd": {"type": "string"}, "timeout": {"type": "number"}}, lambda a: run_command(a["command"], cwd=a.get("cwd"), timeout=float(a.get("timeout", 20.0)), approval_policy=pol, fs_policy=fp, secrets=secrets), required=["command"])
    _act("exec_python", "Execute Python code or script (ALWAYS requires approval; isolated -I, timeout-bounded, scoped env).", {"code": {"type": "string"}, "script_path": {"type": "string"}, "args": {"type": "array", "items": {"type": "string"}}, "cwd": {"type": "string"}, "timeout": {"type": "number"}}, lambda a: run_python(a.get("code"), script_path=a.get("script_path"), args=a.get("args") or (), cwd=a.get("cwd"), timeout=float(a.get("timeout", 20.0)), approval_policy=pol, fs_policy=fp, secrets=secrets))

    return fp
