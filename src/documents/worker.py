#!/usr/bin/env python3
"""Isolated worker executed inside tools/docs/bin/python for PDF/DOCX/XLSX ops."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any


def _pdf_read(req: dict[str, Any]) -> dict[str, Any]:
    import pypdf

    path = Path(req["path"])
    max_pages = max(1, min(200, int(req.get("max_pages", 30))))
    reader = pypdf.PdfReader(str(path))
    meta = {}
    if reader.metadata:
        for k, v in reader.metadata.items():
            if v is not None:
                meta[str(k).lstrip("/")] = str(v)[:200]
    pages: list[dict[str, Any]] = []
    full_parts: list[str] = []
    total_pages = len(reader.pages)
    for idx in range(min(total_pages, max_pages)):
        txt = (reader.pages[idx].extract_text() or "").strip()
        pages.append({"page": idx + 1, "chars": len(txt), "text": txt})
        if txt:
            full_parts.append(f"--- Page {idx + 1} ---\n{txt}")
    return {
        "ok": True,
        "format": "pdf",
        "path": str(path),
        "total_pages": total_pages,
        "extracted_pages": len(pages),
        "truncated": total_pages > max_pages,
        "metadata": meta,
        "text": "\n\n".join(full_parts),
    }


def _docx_read(req: dict[str, Any]) -> dict[str, Any]:
    import docx

    path = Path(req["path"])
    doc = docx.Document(str(path))
    props = doc.core_properties
    meta = {
        "title": props.title or "",
        "author": props.author or "",
        "subject": props.subject or "",
    }
    paragraphs = [p.text for p in doc.paragraphs if p.text.strip()]
    tables: list[list[list[str]]] = []
    for tbl in doc.tables:
        rows = [[cell.text.strip() for cell in row.cells] for row in tbl.rows]
        tables.append(rows)
    return {
        "ok": True,
        "format": "docx",
        "path": str(path),
        "metadata": meta,
        "paragraph_count": len(paragraphs),
        "table_count": len(tables),
        "text": "\n".join(paragraphs),
        "tables": tables[:20],
    }


def _docx_write(req: dict[str, Any]) -> dict[str, Any]:
    import docx

    path = Path(req["path"])
    doc = docx.Document()
    title = str(req.get("title") or "").strip()
    if title:
        doc.add_heading(title, level=0)
    for item in req.get("sections") or []:
        if isinstance(item, dict):
            heading = str(item.get("heading") or "").strip()
            body = str(item.get("body") or "")
            if heading:
                doc.add_heading(heading, level=int(item.get("level", 1)))
            if body:
                doc.add_paragraph(body)
        elif isinstance(item, str):
            doc.add_paragraph(item)
    for table_rows in req.get("tables") or []:
        if not table_rows:
            continue
        cols = max(len(r) for r in table_rows)
        tbl = doc.add_table(rows=len(table_rows), cols=cols)
        for r_i, row in enumerate(table_rows):
            for c_i, val in enumerate(row):
                tbl.cell(r_i, c_i).text = str(val)
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(path))
    # Reopen and verify written document structure.
    check = docx.Document(str(path))
    return {
        "ok": True,
        "path": str(path),
        "size_bytes": path.stat().st_size,
        "paragraph_count": len(check.paragraphs),
        "table_count": len(check.tables),
        "verified": True,
    }


def _xlsx_read(req: dict[str, Any]) -> dict[str, Any]:
    import openpyxl

    path = Path(req["path"])
    sheet_name = req.get("sheet")
    max_rows = max(1, min(500, int(req.get("max_rows", 100))))
    wb = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
    try:
        names = list(wb.sheetnames)
        target_name = sheet_name if sheet_name in names else names[0]
        ws = wb[target_name]
        rows: list[list[Any]] = []
        total_rows = 0
        for r in ws.iter_rows(values_only=True):
            total_rows += 1
            if len(rows) < max_rows:
                rows.append(["" if v is None else v for v in r])
        return {
            "ok": True,
            "format": "xlsx",
            "path": str(path),
            "sheets": names,
            "active_sheet": target_name,
            "total_rows": total_rows,
            "rows": rows,
            "truncated": total_rows > max_rows,
        }
    finally:
        wb.close()


def _xlsx_write(req: dict[str, Any]) -> dict[str, Any]:
    import openpyxl

    path = Path(req["path"])
    sheets = req.get("sheets") or {}
    if not sheets and req.get("rows") is not None:
        sheets = {str(req.get("sheet") or "Sheet1"): req["rows"]}

    wb = openpyxl.Workbook()
    first = True
    for sname, rows in sheets.items():
        ws = wb.active if first else wb.create_sheet()
        first = False
        ws.title = str(sname)[:31]
        for row in rows:
            ws.append(list(row))
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(str(path))
    wb.close()

    # Reopen and verify sheets/rows.
    verify_wb = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
    try:
        verified_sheets = {name: verify_wb[name].max_row for name in verify_wb.sheetnames}
    finally:
        verify_wb.close()
    return {
        "ok": True,
        "path": str(path),
        "size_bytes": path.stat().st_size,
        "sheets": verified_sheets,
        "verified": bool(verified_sheets),
    }


def main() -> int:
    try:
        req = json.loads(sys.stdin.read())
        op = req.get("op")
        if op == "pdf_read":
            out = _pdf_read(req)
        elif op == "docx_read":
            out = _docx_read(req)
        elif op == "docx_write":
            out = _docx_write(req)
        elif op == "xlsx_read":
            out = _xlsx_read(req)
        elif op == "xlsx_write":
            out = _xlsx_write(req)
        else:
            out = {"ok": False, "error": f"Unknown document op '{op}'."}
    except Exception as exc:
        out = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    sys.stdout.write(json.dumps(out, ensure_ascii=False, default=str))
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
