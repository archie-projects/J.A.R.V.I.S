"""Automated tests for server ownership locking, stderr draining, device selection, and diagnostics."""

from __future__ import annotations

import io
import json
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.brain import MockProvider  # noqa: E402
from src.interfaces.voice_diag import evaluate_warnings  # noqa: E402
from src.runtime import JarvisOrchestrator, ToolRegistry  # noqa: E402
from src.ui import (  # noqa: E402
    AlreadyRunningError,
    HudBridgeService,
    HudInstanceLock,
    HudSocketServer,
    probe_existing_server,
)
from src.voice import (  # noqa: E402
    AudioDevice,
    AudioDeviceError,
    PipeWireAudioInput,
    StderrDrainer,
    is_virtual_source,
    read_exact_bytes,
    resolve_pipewire_input_target,
    select_physical_input_device,
)


def _make_server(sock_path: Path) -> HudSocketServer:
    orch = JarvisOrchestrator(MockProvider(), ToolRegistry())
    bridge = HudBridgeService(orch)
    return HudSocketServer(bridge, socket_path=sock_path)


class TestSingleInstanceLockAndSocketOwnership(unittest.TestCase):
    def test_duplicate_server_refuses_to_overwrite_live_socket(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            sock = Path(td) / "hud.sock"
            s1 = _make_server(sock)
            s1.start()
            try:
                alive = probe_existing_server(sock)
                self.assertIsNotNone(alive)
                self.assertEqual(alive["type"], "pong")

                s2 = _make_server(sock)
                with self.assertRaises(AlreadyRunningError):
                    s2.start()

                # First server's socket must still be intact and live.
                self.assertTrue(sock.exists())
                self.assertIsNotNone(probe_existing_server(sock))
            finally:
                s1.stop()

            self.assertFalse(sock.exists())

            # Lock released -> fresh server can start cleanly.
            s3 = _make_server(sock)
            s3.start()
            try:
                self.assertIsNotNone(probe_existing_server(sock))
            finally:
                s3.stop()

    def test_stale_socket_recovered_once_lock_acquired(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            sock = Path(td) / "stale.sock"
            # Create an orphaned dead Unix socket file with no owner process.
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as raw:
                raw.bind(str(sock))
            self.assertTrue(sock.exists())
            self.assertIsNone(probe_existing_server(sock))

            srv = _make_server(sock)
            srv.start()
            try:
                self.assertIsNotNone(probe_existing_server(sock))
            finally:
                srv.stop()
            self.assertFalse(sock.exists())

    def test_lock_exclusive_and_released_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            sock = Path(td) / "locktest.sock"
            l1 = HudInstanceLock(sock)
            l2 = HudInstanceLock(sock)
            l1.acquire()
            try:
                with self.assertRaises(AlreadyRunningError):
                    l2.acquire()
            finally:
                l1.release()
            # Re-acquiring succeeds after release.
            l2.acquire()
            l2.release()

    def test_get_voice_diagnostics_ipc_command(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            sock = Path(td) / "diag.sock"
            srv = _make_server(sock)
            srv.start()
            try:
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
                    client.settimeout(2.0)
                    client.connect(str(sock))
                    # Read initial state_snapshot
                    buf = client.recv(65536).decode("utf-8")
                    self.assertIn("state_snapshot", buf)
                    client.sendall(b'{"type":"get_voice_diagnostics","id":"d1"}\n')
                    resp = ""
                    deadline = time.monotonic() + 2.0
                    while time.monotonic() < deadline and "voice_diagnostics" not in resp:
                        resp += client.recv(65536).decode("utf-8")
                    diag = next(
                        json.loads(line)
                        for line in resp.splitlines()
                        if line.strip() and "voice_diagnostics" in line
                    )
                    self.assertEqual(diag["id"], "d1")
                    self.assertIn("server_pid", diag)
                    self.assertIn("capture", diag)
            finally:
                srv.stop()


class TestDeviceSelection(unittest.TestCase):
    def _sample_devices(self) -> list[AudioDevice]:
        return [
            AudioDevice(id="87", name="easyeffects_source", kind="input", is_default=True),
            AudioDevice(
                id="61",
                name="alsa_output.speaker.monitor",
                kind="input",
                is_monitor=True,
            ),
            AudioDevice(
                id="62",
                name="alsa_input.pci-0000_00_1f.3-platform-skl_hda_dsp_generic.HiFi__Mic1__source",
                kind="input",
                is_default=False,
            ),
        ]

    def test_prefers_physical_mic_over_virtual_default_and_monitor(self) -> None:
        devs = self._sample_devices()
        self.assertTrue(is_virtual_source(devs[0]))
        self.assertTrue(is_virtual_source(devs[1]))
        self.assertFalse(is_virtual_source(devs[2]))

        chosen = select_physical_input_device(devs, "")
        self.assertIsNotNone(chosen)
        assert chosen is not None
        self.assertEqual(chosen.name, devs[2].name)

    def test_explicit_selector_and_missing_selector_error(self) -> None:
        devs = self._sample_devices()
        self.assertEqual(select_physical_input_device(devs, "easyeffects_source"), devs[0])
        self.assertIsNone(select_physical_input_device(devs, "nonexistent_mic"))

        with patch("src.voice.audio_io.list_audio_devices", return_value=(devs, [])):
            self.assertEqual(resolve_pipewire_input_target(""), devs[2].name)
            with self.assertRaises(AudioDeviceError):
                resolve_pipewire_input_target("missing_device")


class TestStderrDrainingAndSubprocessLifecycle(unittest.TestCase):
    def test_stderr_drainer_handles_large_output_without_deadlock(self) -> None:
        # Emit >128 KiB to stderr (exceeds Linux 64 KiB pipe buffer) and exit 0.
        script = (
            "import sys; "
            "[sys.stderr.write(f'warn-{i:04d} ' + 'x'*80 + '\\n') for i in range(1800)]; "
            "sys.stderr.flush()"
        )
        proc = subprocess.Popen(
            [sys.executable, "-c", script],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        drainer = StderrDrainer(proc.stderr, max_lines=10)
        try:
            rc = proc.wait(timeout=5.0)
            drainer.join(timeout=1.0)
            self.assertEqual(rc, 0)
            tail = drainer.tail(5)
            self.assertEqual(len(tail), 5)
            self.assertTrue(tail[-1].startswith("warn-1799"))
        finally:
            if proc.stdout:
                proc.stdout.close()
            if proc.stderr:
                proc.stderr.close()

    def test_read_exact_bytes_handles_fragmented_reads(self) -> None:
        class _Frag:
            def __init__(self) -> None:
                self._chunks = [b"ab", b"cde", b"fgh"]

            def read(self, n: int) -> bytes:
                if not self._chunks:
                    return b""
                c = self._chunks.pop(0)
                return c[:n]

        self.assertEqual(read_exact_bytes(_Frag(), 8), b"abcdefgh")
        self.assertEqual(read_exact_bytes(io.BytesIO(b"123"), 8), b"123")

    def test_pipewire_input_stop_terminates_child_and_reports_failure(self) -> None:
        inp = PipeWireAudioInput(device="test_mic")
        fake_proc = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(30)"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        inp._proc = fake_proc
        inp._stderr_drainer = StderrDrainer(fake_proc.stderr)
        self.assertEqual(inp.capture_pid, fake_proc.pid)
        inp.stop()
        self.assertIsNone(inp.capture_pid)
        self.assertIsNotNone(fake_proc.poll())

        # Unexpected non-zero exit populates last_error with stderr tail.
        err_proc = subprocess.Popen(
            [sys.executable, "-c", "import sys; sys.stderr.write('target not found\\n'); sys.exit(2)"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        inp._proc = err_proc
        inp._stderr_drainer = StderrDrainer(err_proc.stderr)
        err_proc.wait(timeout=3.0)
        time.sleep(0.05)
        with self.assertRaises(AudioDeviceError) as ctx:
            inp.read_frame(16)
        self.assertIn("target not found", str(ctx.exception))
        inp.stop()


class TestVoiceDiagnosticsEvaluator(unittest.TestCase):
    def test_flags_duplicates_orphans_missing_capture_and_virtual_source(self) -> None:
        warnings = evaluate_warnings(
            hud_procs=[{"pid": 100}, {"pid": 200}],
            rec_procs=[{"pid": 300, "ppid": 100}],
            sock_info={
                "reachable": True,
                "diagnostics": {
                    "server_pid": 200,
                    "mic_enabled": True,
                    "capture": {"capture_active": False},
                },
            },
            inputs=[{"id": "87", "name": "easyeffects_source", "is_virtual": True}],
            routes=[{"id": "12", "source_id": "87"}],
        )
        joined = " | ".join(warnings)
        self.assertIn("Multiple hud_server", joined)
        self.assertIn("not the socket owner", joined)
        self.assertIn("capture_active=false", joined)
        self.assertIn("easyeffects_source", joined)


if __name__ == "__main__":
    unittest.main()
