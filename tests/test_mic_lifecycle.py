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
from src.interfaces.voice_diag import _is_pw_record_process, evaluate_warnings  # noqa: E402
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

    def test_is_pw_record_process_matches_executable_not_shell_text(self) -> None:
        self.assertTrue(_is_pw_record_process("pw-record", "pw-record --raw --format s16 -"))
        self.assertTrue(_is_pw_record_process("pw-cat", "/usr/bin/pw-record --raw -"))
        self.assertFalse(
            _is_pw_record_process(
                "bash",
                "bash -c python3 -c \"cmd=['pw-record', '--raw']\"",
            )
        )


class TestRawAudioAndShutdownRace(unittest.TestCase):
    def test_raw_flag_present_on_all_three_pipewire_commands(self) -> None:
        captured_cmds: list[tuple[list[str], dict]] = []

        class _FakeProc:
            def __init__(self, cmd: list[str], **kwargs: object) -> None:
                captured_cmds.append((list(cmd), dict(kwargs)))
                self.pid = 9999
                self.stdout = io.BytesIO(b"")
                self.stderr = io.BytesIO(b"")
                self.stdin = io.BytesIO()

            def poll(self) -> int | None:
                return None

            def terminate(self) -> None:
                pass

            def wait(self, timeout: float | None = None) -> int:
                return 0

        # 1. PipeWireAudioInput.start()
        with (
            patch("src.voice.audio_io.shutil.which", return_value="/usr/bin/pw-record"),
            patch("src.voice.audio_io.resolve_pipewire_input_target", return_value="alsa_input.test"),
            patch("src.voice.audio_io.subprocess.Popen", side_effect=_FakeProc),
        ):
            inp = PipeWireAudioInput(device="alsa_input.test")
            inp.start()
            inp.stop()

        # 2. PipeWireWakeInputTransport._open_pw_record() & 3. PipeWireStreamingOutputTransport._ensure_player()
        try:
            import pipecat  # noqa: F401
        except ImportError:
            # Verify at least PipeWireAudioInput under system Python without pipecat.
            self.assertEqual(len(captured_cmds), 1)
            self.assertIn("--raw", captured_cmds[0][0])
            self.assertTrue(captured_cmds[0][1].get("start_new_session"))
            return

        from src.voice.pipewire_transport import WakeGateController, build_pipewire_transport

        transport = build_pipewire_transport(wake_engine=None, gate=WakeGateController())
        with (
            patch("src.voice.pipewire_transport.shutil.which", return_value="/usr/bin/pw-record"),
            patch("src.voice.pipewire_transport.resolve_pipewire_input_target", return_value="alsa_input.test"),
            patch("src.voice.pipewire_transport.subprocess.Popen", side_effect=_FakeProc),
        ):
            transport.input()._open_pw_record()
            transport.input()._terminate_proc()
            transport.output()._ensure_player()
            transport.output().stop_playback_now()

        self.assertEqual(len(captured_cmds), 3)
        for cmd, kwargs in captured_cmds:
            self.assertIn("--raw", cmd, f"Missing --raw in {cmd}")
            self.assertTrue(kwargs.get("start_new_session"), f"Missing start_new_session for {cmd}")
        self.assertEqual(captured_cmds[0][0][0], "pw-record")
        self.assertEqual(captured_cmds[1][0][0], "pw-record")
        self.assertEqual(captured_cmds[2][0][0], "pw-play")

    def test_output_transport_registers_ready_on_start(self) -> None:
        try:
            from pipecat.frames.frames import StartFrame
            from pipecat.transports.base_output import BaseOutputTransport
        except ImportError:
            self.skipTest("pipecat not installed in this Python interpreter")

        import asyncio
        from src.voice.pipewire_transport import WakeGateController, build_pipewire_transport

        transport = build_pipewire_transport(wake_engine=None, gate=WakeGateController())
        out = transport.output()
        called: list[object] = []

        async def _fake_super_start(_self: object, _frame: object) -> None:
            pass

        async def _fake_ready(_frame: object) -> None:
            called.append(_frame)

        out.set_transport_ready = _fake_ready
        with patch.object(BaseOutputTransport, "start", new=_fake_super_start):
            frame = StartFrame()
            asyncio.run(out.start(frame))
        self.assertEqual(called, [frame])

    def test_raw_s16le_pcm_rms_peak_no_au_header_confusion(self) -> None:
        import struct
        from src.voice import pcm_s16le_peak, pcm_s16le_rms

        quiet_pcm = struct.pack("<1280h", *([100, -100] * 640))
        self.assertFalse(quiet_pcm.startswith(b".snd"))
        self.assertAlmostEqual(pcm_s16le_rms(quiet_pcm), 100 / 32768.0, places=4)
        self.assertAlmostEqual(pcm_s16le_peak(quiet_pcm), 100 / 32768.0, places=4)

    def test_no_reconnect_after_request_stop_on_rc1(self) -> None:
        try:
            import pipecat  # noqa: F401
        except ImportError:
            self.skipTest("pipecat not installed in this Python interpreter")

        from src.voice.pipewire_transport import WakeGateController, build_pipewire_transport

        spawn_count = 0
        errors: list[str] = []

        class _ExitOneProc:
            def __init__(self, *_a: object, **_kw: object) -> None:
                nonlocal spawn_count
                spawn_count += 1
                self.pid = 7000 + spawn_count
                self.stdout = io.BytesIO(b"")
                self.stderr = io.BytesIO(b"")

            def poll(self) -> int:
                return 1

            def terminate(self) -> None:
                pass

            def wait(self, timeout: float | None = None) -> int:
                return 1

        transport = build_pipewire_transport(
            wake_engine=None,
            gate=WakeGateController(),
            on_mic_error=errors.append,
        )
        inp = transport.input()
        inp.request_stop()
        inp.set_mic_enabled(True)
        self.assertFalse(inp.mic_enabled)

        # Simulate signal arriving right before EOF/rc=1 inside an active loop.
        inp._stop_event.clear()
        inp._mic_enabled.set()

        def _spawn_then_stop(*a: object, **kw: object) -> _ExitOneProc:
            p = _ExitOneProc(*a, **kw)
            inp.request_stop()
            return p

        with (
            patch("src.voice.pipewire_transport.shutil.which", return_value="/usr/bin/pw-record"),
            patch("src.voice.pipewire_transport.resolve_pipewire_input_target", return_value="alsa_input.test"),
            patch("src.voice.pipewire_transport.subprocess.Popen", side_effect=_spawn_then_stop),
        ):
            inp._capture_loop()

        self.assertEqual(spawn_count, 1)
        self.assertEqual(errors, [])

    def test_hud_server_clean_sigint_and_sigterm_shutdown(self) -> None:
        import signal
        from src.ui.bridge import probe_existing_server

        for sig in (signal.SIGTERM, signal.SIGINT):
            with self.subTest(sig=sig.name), tempfile.TemporaryDirectory() as td:
                sock = Path(td) / "sig.sock"
                env = {
                    "PATH": "/usr/bin:/bin",
                    "JARVIS_MEMORY_ENABLED": "false",
                    "JARVIS_AUDIT_ENABLED": "false",
                    "JARVIS_VOICE_RUNTIME": "off",
                }
                proc = subprocess.Popen(
                    [sys.executable, "-m", "src.interfaces.hud_server", "--socket", str(sock), "--no-desktop-tools"],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    env=env,
                )
                try:
                    deadline = time.monotonic() + 5.0
                    while time.monotonic() < deadline and not probe_existing_server(sock, timeout=0.2):
                        time.sleep(0.05)
                    self.assertIsNotNone(probe_existing_server(sock, timeout=0.5))
                    proc.send_signal(sig)
                    rc = proc.wait(timeout=5.0)
                    self.assertEqual(rc, 0)
                    self.assertFalse(sock.exists())
                finally:
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait(timeout=2.0)
                    if proc.stdout:
                        proc.stdout.close()
                    if proc.stderr:
                        proc.stderr.close()


if __name__ == "__main__":
    unittest.main()
