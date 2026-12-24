"""Policy-gated document intelligence bridging cleanly to isolated tools/docs/."""

from __future__ import annotations

import csv
import difflib
import json
import subprocess
from pathlib import Path
from typing import Any, Sequence

from src.files.policy import FilesystemPolicy, FilesystemPolicyError

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DOCS_PYTHON = PROJECT_ROOT / "tools" / "docs" / "bin" / "python"
_WORKER_SCRIPT = Path(__file__).with_name("worker.py")


def _frame(tool: str, text: str, *, max_bytes: int = 40_000) -> tuple[str, bool]:
    from src.mcp.security import wrap_untrusted_output

    return wrap_untrusted_output("document", tool, text, max_bytes=max_bytes)


def _run_worker(payload: dict[str, Any], *, docs_python: Path = DEFAULT_DOCS_PYTHON, timeout: float = 30.0) -> dict[str, Any]:
    if not docs_python.is_file():
        return {
            "ok": False,
            "error": (
                f"Isolated document environment not found at '{docs_python}'. "
                "Install pypdf, python-docx, and openpyxl into tools/docs/."
            ),
        }
    try:
        proc = subprocess.run(
            [str(docs_python), str(_WORKER_SCRIPT)],
            input=json.dumps(payload, ensure_ascii=False),
            capture_output=True,
            text=True,
            timeout=timeout,
            shell=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"ok": False, "error": f"Document worker failed: {exc}"}

    if not proc.stdout.strip():
        return {"ok": False, "error": (proc.stderr.strip() or f"Worker exited with code {proc.returncode}.")}
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        return {"ok": False, "error": f"Invalid worker JSON: {exc}"}


def pdf_read(
    path: str,
    *,
    policy: FilesystemPolicy,
    max_pages: int = 30,
    max_chars: int = 32_000,
    docs_python: Path = DEFAULT_DOCS_PYTHON,
) -> dict[str, Any]:
    try:
        resolved = policy.resolve_safe(path, must_exist=True)
    except (FilesystemPolicyError, OSError) as exc:
        return {"ok": False, "error": str(exc)}
    res = _run_worker({"op": "pdf_read", "path": str(resolved), "max_pages": max_pages}, docs_python=docs_python)
    if not res.get("ok"):
        return res
    raw_txt = str(res.get("text") or "")
    text_trunc = len(raw_txt) > max_chars
    framed, frame_trunc = _frame("pdf_read", raw_txt[:max_chars], max_bytes=max(2048, max_chars * 2))
    res["content"] = framed
    res["text"] = ""
    res["truncated"] = bool(res.get("truncated") or text_trunc or frame_trunc)
    res["verified"] = True
    return res


def docx_read(
    path: str,
    *,
    policy: FilesystemPolicy,
    max_chars: int = 32_000,
    docs_python: Path = DEFAULT_DOCS_PYTHON,
) -> dict[str, Any]:
    try:
        resolved = policy.resolve_safe(path, must_exist=True)
    except (FilesystemPolicyError, OSError) as exc:
        return {"ok": False, "error": str(exc)}
    res = _run_worker({"op": "docx_read", "path": str(resolved)}, docs_python=docs_python)
    if not res.get("ok"):
        return res
    raw_txt = str(res.get("text") or "")
    framed, frame_trunc = _frame("docx_read", raw_txt[:max_chars], max_bytes=max(2048, max_chars * 2))
    res["content"] = framed
    res["text"] = ""
    res["truncated"] = bool(len(raw_txt) > max_chars or frame_trunc)
    res["verified"] = True
    return res


def docx_write(
    path: str,
    *,
    title: str = "",
    sections: Sequence[dict[str, Any] | str] = (),
    tables: Sequence[Sequence[Sequence[Any]]] = (),
    policy: FilesystemPolicy,
    overwrite: bool = False,
    docs_python: Path = DEFAULT_DOCS_PYTHON,
) -> dict[str, Any]:
    try:
        resolved = policy.resolve_safe(path, must_exist=False, reject_symlink=True)
    except (FilesystemPolicyError, OSError) as exc:
        return {"ok": False, "error": str(exc)}
    if resolved.exists() and not overwrite:
        return {"ok": False, "error": f"Refusing to overwrite '{resolved}'.", "refused": True}
    return _run_worker(
        {
            "op": "docx_write",
            "path": str(resolved),
            "title": title,
            "sections": list(sections),
            "tables": [list(list(r) for r in t) for t in tables],
        },
        docs_python=docs_python,
    )


def xlsx_read(
    path: str,
    *,
    sheet: str | None = None,
    max_rows: int = 100,
    policy: FilesystemPolicy,
    docs_python: Path = DEFAULT_DOCS_PYTHON,
) -> dict[str, Any]:
    try:
        resolved = policy.resolve_safe(path, must_exist=True)
    except (FilesystemPolicyError, OSError) as exc:
        return {"ok": False, "error": str(exc)}
    res = _run_worker(
        {"op": "xlsx_read", "path": str(resolved), "sheet": sheet, "max_rows": max_rows},
        docs_python=docs_python,
    )
    if res.get("ok"):
        res["verified"] = True
    return res


def xlsx_write(
    path: str,
    *,
    sheets: dict[str, Sequence[Sequence[Any]]] | None = None,
    rows: Sequence[Sequence[Any]] | None = None,
    sheet: str = "Sheet1",
    policy: FilesystemPolicy,
    overwrite: bool = False,
    docs_python: Path = DEFAULT_DOCS_PYTHON,
) -> dict[str, Any]:
    try:
        resolved = policy.resolve_safe(path, must_exist=False, reject_symlink=True)
    except (FilesystemPolicyError, OSError) as exc:
        return {"ok": False, "error": str(exc)}
    if resolved.exists() and not overwrite:
        return {"ok": False, "error": f"Refusing to overwrite '{resolved}'.", "refused": True}
    return _run_worker(
        {
            "op": "xlsx_write",
            "path": str(resolved),
            "sheets": sheets or {},
            "rows": list(rows) if rows is not None else None,
            "sheet": sheet,
        },
        docs_python=docs_python,
    )


def csv_read(path: str, *, policy: FilesystemPolicy, max_rows: int = 100) -> dict[str, Any]:
    try:
        resolved = policy.resolve_safe(path, must_exist=True)
    except (FilesystemPolicyError, OSError) as exc:
        return {"ok": False, "error": str(exc)}
    rows: list[list[str]] = []
    total = 0
    try:
        with resolved.open("r", encoding="utf-8", errors="replace", newline="") as fh:
            reader = csv.reader(fh)
            for row in reader:
                total += 1
                if len(rows) < max(1, min(500, int(max_rows))):
                    rows.append(row)
    except OSError as exc:
        return {"ok": False, "error": str(exc)}
    return {
        "ok": True,
        "format": "csv",
        "path": str(resolved),
        "total_rows": total,
        "rows": rows,
        "truncated": total > len(rows),
        "verified": True,
    }


def csv_write(
    path: str,
    rows: Sequence[Sequence[Any]],
    *,
    policy: FilesystemPolicy,
    overwrite: bool = False,
) -> dict[str, Any]:
    try:
        resolved = policy.resolve_safe(path, must_exist=False, reject_symlink=True)
    except (FilesystemPolicyError, OSError) as exc:
        return {"ok": False, "error": str(exc)}
    if resolved.exists() and not overwrite:
        return {"ok": False, "error": f"Refusing to overwrite '{resolved}'.", "refused": True}
    resolved.parent.mkdir(parents=True, exist_ok=True)
    with resolved.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        for r in rows:
            writer.writerow(list(r))
    check = csv_read(str(resolved), policy=policy, max_rows=500)
    return {
        "ok": bool(check.get("ok") and check.get("total_rows") == len(rows)),
        "path": str(resolved),
        "rows_written": len(rows),
        "verified": bool(check.get("ok") and check.get("total_rows") == len(rows)),
    }


def _extract_plain_for_compare(path: Path, *, policy: FilesystemPolicy, docs_python: Path) -> str:
    suf = path.suffix.lower()
    if suf == ".pdf":
        r = pdf_read(str(path), policy=policy, docs_python=docs_python)
        return str(r.get("content") or "") if r.get("ok") else ""
    if suf == ".docx":
        r = docx_read(str(path), policy=policy, docs_python=docs_python)
        return str(r.get("content") or "") if r.get("ok") else ""
    if suf == ".xlsx":
        r = xlsx_read(str(path), policy=policy, docs_python=docs_python)
        return json.dumps(r.get("rows") or [], ensure_ascii=False, indent=2) if r.get("ok") else ""
    return path.read_text(encoding="utf-8", errors="replace")


def doc_read(path: str, *, policy: FilesystemPolicy, docs_python: Path = DEFAULT_DOCS_PYTHON) -> dict[str, Any]:
    """Dispatch read across PDF, DOCX, XLSX, CSV, Markdown, and plain text."""
    try:
        resolved = policy.resolve_safe(path, must_exist=True)
    except (FilesystemPolicyError, OSError) as exc:
        return {"ok": False, "error": str(exc)}
    suf = resolved.suffix.lower()
    if suf == ".pdf":
        return pdf_read(str(resolved), policy=policy, docs_python=docs_python)
    if suf == ".docx":
        return docx_read(str(resolved), policy=policy, docs_python=docs_python)
    if suf == ".xlsx":
        return xlsx_read(str(resolved), policy=policy, docs_python=docs_python)
    if suf == ".csv":
        return csv_read(str(resolved), policy=policy)
    from src.files.ops import fs_read_text

    return fs_read_text(str(resolved), policy=policy)


def doc_compare(
    path_a: str,
    path_b: str,
    *,
    policy: FilesystemPolicy,
    docs_python: Path = DEFAULT_DOCS_PYTHON,
) -> dict[str, Any]:
    """Compare extracted text of two documents (supports mixed PDF/DOCX/XLSX/MD/TXT)."""
    try:
        pa = policy.resolve_safe(path_a, must_exist=True)
        pb = policy.resolve_safe(path_b, must_exist=True)
    except (FilesystemPolicyError, OSError) as exc:
        return {"ok": False, "error": str(exc)}
    ta = _extract_plain_for_compare(pa, policy=policy, docs_python=docs_python)
    tb = _extract_plain_for_compare(pb, policy=policy, docs_python=docs_python)
    diff = "".join(difflib.unified_diff(ta.splitlines(True), tb.splitlines(True), fromfile=pa.name, tofile=pb.name))
    framed, truncated = _frame("doc_compare", diff or "(documents have identical extracted text)", max_bytes=24_000)
    return {
        "ok": True,
        "identical": not diff,
        "diff": framed,
        "truncated": truncated,
        "verified": True,
    }
