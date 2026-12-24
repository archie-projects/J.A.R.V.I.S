"""Comprehensive tests for Milestone E: filesystem, documents, system, and execution."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Sequence

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.agent import AgentLoop, AgentTask, TaskStatus, VerificationState  # noqa: E402
from src.audit import AuditStore  # noqa: E402
from src.brain import Message, ModelProvider, ModelResponse, ToolCall, ToolSpec  # noqa: E402
from src.desktop import PermissionPolicy  # noqa: E402
from src.documents import (  # noqa: E402
    csv_read,
    csv_write,
    doc_compare,
    docx_read,
    docx_write,
    pdf_read,
    xlsx_read,
    xlsx_write,
)
from src.exec import CommandRisk, classify_command, run_command, run_python  # noqa: E402
from src.files import (  # noqa: E402
    FilesystemPolicy,
    FilesystemPolicyError,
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
from src.runtime import ToolDispatcher, ToolRegistry, register_environment_tools  # noqa: E402
from src.system import sys_network, sys_overview, sys_processes, sys_storage  # noqa: E402


def _make_minimal_pdf(path: Path, text: str) -> None:
    """Write a valid single-page PDF containing `text` (no external library needed)."""
    esc = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = f"BT /F1 12 Tf 72 720 Td ({esc}) Tj ET\n".encode("latin-1")
    objs = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
        b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >> endobj\n",
        f"4 0 obj << /Length {len(stream)} >> stream\n".encode("ascii") + stream + b"endstream endobj\n",
        b"5 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n",
        b"6 0 obj << /Title (JARVIS Sample PDF) /Author (Milestone E Test) >> endobj\n",
    ]
    buf = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objs:
        offsets.append(len(buf))
        buf.extend(obj)
    xref_pos = len(buf)
    buf.extend(f"xref\n0 {len(objs) + 1}\n".encode("ascii"))
    buf.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        buf.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    buf.extend(
        f"trailer << /Size {len(objs) + 1} /Root 1 0 R /Info 6 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii")
    )
    path.write_bytes(bytes(buf))


class _ScriptedProvider(ModelProvider):
    def __init__(self, fn) -> None:
        self._fn = fn
        self._n = 0

    @property
    def name(self) -> str:
        return "scripted"

    @property
    def model(self) -> str:
        return "scripted-e"

    def generate(self, messages: Sequence[Message], tools: Sequence[ToolSpec] | None = None) -> ModelResponse:
        self._n += 1
        return self._fn(self._n, list(messages))


class TestFilesystemPolicyAndOps(unittest.TestCase):
    def test_blocks_traversal_symlink_escape_and_sensitive_files(self) -> None:
        with tempfile.TemporaryDirectory() as outer, tempfile.TemporaryDirectory() as home:
            home_p = Path(home)
            outside = Path(outer) / "secret.txt"
            outside.write_text("outside secret", encoding="utf-8")
            esc_link = home_p / "escape_link.txt"
            esc_link.symlink_to(outside)

            fp = FilesystemPolicy(allowed_roots=[home_p])
            with self.assertRaises(FilesystemPolicyError):
                fp.resolve_safe(home_p / ".." / "etc" / "passwd")
            with self.assertRaises(FilesystemPolicyError):
                fp.resolve_safe(esc_link, must_exist=True)
            with self.assertRaises(FilesystemPolicyError):
                fp.resolve_safe(home_p / ".ssh" / "id_ed25519")
            with self.assertRaises(FilesystemPolicyError):
                fp.resolve_safe(home_p / ".env")
            with self.assertRaises(FilesystemPolicyError):
                fp.resolve_safe(home_p / "Cookies")
            # .env.example is explicitly safe!
            self.assertEqual(fp.resolve_safe(home_p / ".env.example"), (home_p / ".env.example").resolve())

    def test_crud_edit_diff_duplicates_and_no_silent_overwrite(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            fp = FilesystemPolicy(allowed_roots=[root])
            self.assertTrue(fs_mkdir(str(root / "sub"), policy=fp)["verified"])

            f1 = root / "sub" / "a.txt"
            self.assertTrue(fs_write_text(str(f1), "alpha\nbeta\n", policy=fp)["verified"])
            # Silent overwrite refused!
            ow = fs_write_text(str(f1), "overwrite!", policy=fp, overwrite=False)
            self.assertFalse(ow["ok"])
            self.assertTrue(ow["refused"])

            self.assertTrue(fs_edit_text(str(f1), "beta", "gamma", policy=fp)["verified"])
            rd = fs_read_text(str(f1), policy=fp)
            self.assertIn("gamma", rd["content"])
            self.assertIn('<untrusted_mcp_output server="filesystem"', rd["content"])

            f2 = root / "sub" / "b.txt"
            self.assertTrue(fs_copy(str(f1), str(f2), policy=fp)["verified"])
            dups = fs_duplicates(str(root), policy=fp)
            self.assertEqual(len(dups["duplicate_groups"]), 1)

            f3 = root / "sub" / "c.txt"
            self.assertTrue(fs_move(str(f2), str(f3), policy=fp)["verified"])
            self.assertTrue(fs_diff(str(f1), str(f3), policy=fp)["identical"])
            self.assertEqual(fs_stat(str(f3), policy=fp)["mime_type"], "text/plain")
            self.assertEqual(fs_search(str(root), policy=fp, name_glob="*.txt", content_query="gamma")["count"], 2)
            self.assertTrue(fs_list(str(root / "sub"), policy=fp)["count"] == 2)
            self.assertTrue(fs_delete(str(f3), policy=fp)["verified"])


class TestDocuments(unittest.TestCase):
    def test_pdf_docx_xlsx_csv_roundtrip_and_compare(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            fp = FilesystemPolicy(allowed_roots=[root])

            # Real PDF
            pdf_p = root / "sample.pdf"
            _make_minimal_pdf(pdf_p, "JARVIS PDF Section One: System Ready")
            p_res = pdf_read(str(pdf_p), policy=fp)
            self.assertTrue(p_res["ok"], p_res)
            self.assertTrue(p_res["verified"])
            self.assertEqual(p_res["total_pages"], 1)
            self.assertIn("System Ready", p_res["content"])

            # DOCX write + read + verify
            docx_p = root / "report.docx"
            dw = docx_write(
                str(docx_p),
                title="Test Report",
                sections=[{"heading": "Overview", "body": "All checks green."}],
                tables=[[["Metric", "Value"], ["RAM", "16 GB"]]],
                policy=fp,
            )
            self.assertTrue(dw["ok"], dw)
            self.assertTrue(dw["verified"])
            dr = docx_read(str(docx_p), policy=fp)
            self.assertTrue(dr["ok"])
            self.assertIn("All checks green.", dr["content"])
            self.assertEqual(dr["table_count"], 1)

            # XLSX write + read + verify
            xlsx_p = root / "data.xlsx"
            xw = xlsx_write(
                str(xlsx_p),
                sheet="Metrics",
                rows=[["Item", "Count"], ["PDFs", 3], ["Apps", 77]],
                policy=fp,
            )
            self.assertTrue(xw["ok"], xw)
            self.assertTrue(xw["verified"])
            xr = xlsx_read(str(xlsx_p), sheet="Metrics", policy=fp)
            self.assertTrue(xr["ok"])
            self.assertEqual(xr["rows"][1], ["PDFs", 3])

            # CSV write + read
            csv_p = root / "data.csv"
            self.assertTrue(csv_write(str(csv_p), [["k", "v"], ["a", "1"]], policy=fp)["verified"])
            self.assertEqual(csv_read(str(csv_p), policy=fp)["total_rows"], 2)

            # Mixed compare
            cmp_res = doc_compare(str(pdf_p), str(docx_p), policy=fp)
            self.assertTrue(cmp_res["ok"])
            self.assertFalse(cmp_res["identical"])


class TestSystemAndExec(unittest.TestCase):
    def test_system_awareness_read_only(self) -> None:
        ov = sys_overview()
        self.assertTrue(ov["ok"])
        self.assertIn("kernel", ov)
        self.assertTrue(sys_storage()["ok"])
        self.assertTrue(sys_processes(limit=5)["count"] >= 1)
        self.assertTrue(sys_network()["ok"])

    def test_command_risk_classifier_structured(self) -> None:
        self.assertEqual(classify_command("ls -la").risk, CommandRisk.READ_ONLY)
        self.assertEqual(classify_command("df -h").risk, CommandRisk.READ_ONLY)
        self.assertEqual(classify_command("uname -a").risk, CommandRisk.READ_ONLY)
        self.assertEqual(classify_command("git status").risk, CommandRisk.READ_ONLY)
        self.assertEqual(classify_command("git log -n 5").risk, CommandRisk.READ_ONLY)

        # Shell operators, mutating ops, flags, env dumps, unknown binaries require approval!
        for cmd in (
            "ls | grep foo",
            "echo hi > out.txt",
            "find . -exec rm {} +",
            "git commit -m test",
            "pacman -S foo",
            "systemctl restart foo",
            "rm -rf /tmp/x",
            "python3 -c 'print(1)'",
            "env",
            "cat ~/.ssh/id_rsa",
            "some_unknown_binary",
        ):
            rep = classify_command(cmd)
            self.assertTrue(rep.requires_approval, f"{cmd} => {rep}")

        # Privilege escalation is DENIED outright.
        for bad in ("sudo ls", "pkexec id", "doas pacman -S x", "su root"):
            rep = classify_command(bad)
            self.assertEqual(rep.risk, CommandRisk.DENY, bad)
            self.assertTrue(rep.denied)

    def test_run_command_timeout_kills_process_group_and_python_gated(self) -> None:
        # Read-only executes cleanly without approval.
        ro = run_command(["uname", "-s"])
        self.assertTrue(ro["ok"])
        self.assertIn("Linux", ro["stdout"])

        # sudo denied outright even with approving policy.
        approving = PermissionPolicy(approval_handler=lambda _r, _o: True)
        self.assertTrue(run_command(["sudo", "id"], approval_policy=approving)["refused"])

        # Python denied when approval handler returns False.
        denying = PermissionPolicy(approval_handler=lambda _r, _o: False)
        py_denied = run_python("print('nope')", approval_policy=denying)
        self.assertTrue(py_denied["declined"])

        # Python approved captures stdout/stderr separately & redacts secrets.
        py_ok = run_python(
            "import sys; print('out=nvapi-SECRET'); print('err_line', file=sys.stderr)",
            approval_policy=approving,
            secrets=("nvapi-SECRET",),
        )
        self.assertTrue(py_ok["ok"])
        self.assertNotIn("nvapi-SECRET", py_ok["stdout"])
        self.assertIn("err_line", py_ok["stderr"])

        # Timeout terminates process group cleanly.
        py_to = run_python("import time; time.sleep(10)", timeout=0.6, approval_policy=approving)
        self.assertFalse(py_to["ok"])
        self.assertTrue(py_to["timed_out"])

    def test_agent_loop_multi_step_fs_system_and_verify(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            fp = FilesystemPolicy(allowed_roots=[root])
            reg = ToolRegistry()
            audit = AuditStore(root / "audit.db")
            register_environment_tools(reg, permission_policy=PermissionPolicy(), fs_policy=fp)
            disp = ToolDispatcher(reg, audit_store=audit)
            report_path = str(root / "sys_report.md")

            def _script(step, msgs):
                if step == 1:
                    return ModelResponse(tool_calls=(ToolCall(id="1", name="sys_overview", arguments={}),))
                if step == 2:
                    ov = json.loads([m.content for m in msgs if m.role.value == "tool"][0])["data"]
                    md = f"# System Specs\n\n- Kernel: {ov['kernel']}\n- CPU cores: {ov['cpu']['logical_cores']}\n"
                    return ModelResponse(tool_calls=(ToolCall(id="2", name="fs_write_text", arguments={"path": report_path, "content": md}),))
                if step == 3:
                    return ModelResponse(tool_calls=(ToolCall(id="3", name="fs_read_text", arguments={"path": report_path}),))
                return ModelResponse(content="Created and verified system specification report.")

            loop = AgentLoop(_ScriptedProvider(_script), reg, disp, max_steps=6)
            done = loop.run(AgentTask(task_id="e2e-e", goal="Create and verify system specs report"))
            self.assertEqual(done.status, TaskStatus.COMPLETED)
            self.assertEqual(done.verification_state, VerificationState.VERIFIED)
            self.assertTrue(Path(report_path).is_file())
            self.assertEqual(len(audit.recent(limit=10)), 3)


if __name__ == "__main__":
    unittest.main()
