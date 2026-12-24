"""Unit and integration tests for Phase G1 Application Registry and grounded execution."""

from __future__ import annotations

import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.apps import (  # noqa: E402
    AppRegistry,
    build_launch_argv,
    open_app,
    parse_desktop_file,
    parse_exec_template,
    validate_http_url,
)
from src.audit import AuditStore  # noqa: E402
from src.brain import ToolCall  # noqa: E402
from src.desktop import DesktopActions, DesktopObserver, DesktopResult, PermissionPolicy  # noqa: E402
from src.desktop.models import ActionCategory, PolicyDecision, PolicyOutcome  # noqa: E402
from src.runtime import ToolDispatcher, ToolRegistry, register_app_tools  # noqa: E402


def _make_exec_script(directory: Path, name: str) -> Path:
    path = directory / name
    path.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


def _write_desktop(directory: Path, desktop_id: str, body: str) -> Path:
    path = directory / f"{desktop_id}.desktop"
    path.write_text(body, encoding="utf-8")
    return path


class TestDesktopParserAndFieldCodes(unittest.TestCase):
    def test_parses_exec_field_codes_and_percent_escape(self) -> None:
        argv, accepts_urls = parse_exec_template('helium-browser --flag="a b" %U %i --tag=100%%')
        self.assertTrue(accepts_urls)
        self.assertEqual(argv, ("helium-browser", "--flag=a b", "%U_PLACEHOLDER%", "--tag=100%"))

        argv2, urls2 = parse_exec_template("kitty -e htop %f %F")
        self.assertFalse(urls2)
        self.assertEqual(argv2, ("kitty", "-e", "htop"))

    def test_url_validation_rejects_unsafe_schemes(self) -> None:
        self.assertEqual(validate_http_url("https://www.youtube.com"), "https://www.youtube.com")
        self.assertEqual(validate_http_url("http://localhost:8080/test"), "http://localhost:8080/test")
        for bad in ("", "javascript:alert(1)", "file:///etc/passwd", "https://", "https://a\nb"):
            with self.assertRaises(ValueError):
                validate_http_url(bad)

    def test_parses_helium_style_desktop_entry_outside_path(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            extra_bin = root / "optbin"
            extra_bin.mkdir()
            exe = _make_exec_script(extra_bin, "helium-browser")
            df = _write_desktop(
                root,
                "helium",
                """[Desktop Entry]
Version=1.0
Name=Helium Browser
GenericName=Web Browser
GenericName[de]=Web-Browser
Comment=Access the Internet
Exec=helium-browser %U
Terminal=false
Type=Application
Categories=Network;WebBrowser;

[Desktop Action new-window]
Name=New Window
Exec=helium-browser
""",
            )
            entry = parse_desktop_file(df, extra_bin_dirs=[str(extra_bin)])
            self.assertIsNotNone(entry)
            assert entry is not None
            self.assertEqual(entry.name, "Helium Browser")
            self.assertTrue(entry.available)
            self.assertEqual(entry.executable_path, str(exe))
            self.assertTrue(entry.accepts_urls)
            self.assertIn("helium", entry.aliases)
            self.assertEqual(
                build_launch_argv(entry, url="https://www.youtube.com"),
                [str(exe), "https://www.youtube.com"],
            )
            self.assertEqual(build_launch_argv(entry), [str(exe)])

    def test_skips_hidden_and_non_application_entries(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            h = _write_desktop(root, "hidden", "[Desktop Entry]\nType=Application\nName=Hid\nExec=foo\nHidden=true\n")
            lnk = _write_desktop(root, "link", "[Desktop Entry]\nType=Link\nName=Link\nURL=https://x\n")
            self.assertIsNone(parse_desktop_file(h))
            self.assertIsNone(parse_desktop_file(lnk))


class TestAppRegistryDiscovery(unittest.TestCase):
    def test_user_dir_overrides_system_dir_and_resolves_aliases(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            user_dir = root / "user_apps"
            sys_dir = root / "sys_apps"
            bin_dir = root / "bin"
            for d in (user_dir, sys_dir, bin_dir):
                d.mkdir()
            _make_exec_script(bin_dir, "helium-browser")
            _make_exec_script(bin_dir, "my-helium-override")

            _write_desktop(
                sys_dir,
                "helium",
                "[Desktop Entry]\nType=Application\nName=Helium Browser\nExec=helium-browser %U\nCategories=WebBrowser;\n",
            )
            _write_desktop(
                user_dir,
                "helium",
                "[Desktop Entry]\nType=Application\nName=Helium Custom\nExec=my-helium-override %U\nCategories=WebBrowser;\n",
            )

            reg = AppRegistry([user_dir, sys_dir], extra_bin_dirs=[str(bin_dir)])
            found = reg.find_app("helium")
            self.assertIsNotNone(found)
            assert found is not None
            self.assertEqual(found.name, "Helium Custom")
            self.assertEqual(found.executable, "my-helium-override")

    def test_list_apps_filters_hidden_and_unavailable(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            apps_dir = root / "apps"
            bin_dir = root / "bin"
            apps_dir.mkdir()
            bin_dir.mkdir()
            _make_exec_script(bin_dir, "real-app")

            _write_desktop(apps_dir, "real", "[Desktop Entry]\nType=Application\nName=Real App\nExec=real-app\n")
            _write_desktop(apps_dir, "missing", "[Desktop Entry]\nType=Application\nName=Missing App\nExec=no-such-bin-xyz\n")
            _write_desktop(apps_dir, "nodisp", "[Desktop Entry]\nType=Application\nName=Hidden UI\nExec=real-app\nNoDisplay=true\n")

            reg = AppRegistry([apps_dir], extra_bin_dirs=[str(bin_dir)])
            visible = reg.list_apps()
            self.assertEqual([a.desktop_id for a in visible], ["real"])
            all_inc = reg.list_apps(include_hidden=True, only_available=False)
            self.assertEqual(len(all_inc), 3)


class TestGroundedOpenApp(unittest.TestCase):
    def _build_env(self, root: Path) -> tuple[AppRegistry, Path]:
        apps_dir = root / "apps"
        bin_dir = root / "bin"
        apps_dir.mkdir()
        bin_dir.mkdir()
        exe = _make_exec_script(bin_dir, "helium-browser")
        _write_desktop(
            apps_dir,
            "helium",
            "[Desktop Entry]\nType=Application\nName=Helium Browser\nExec=helium-browser %U\nStartupWMClass=helium\nCategories=Network;WebBrowser;\n",
        )
        return AppRegistry([apps_dir], extra_bin_dirs=[str(bin_dir)]), exe

    def test_open_app_missing_returns_structured_failure_and_suggestions(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            reg, _ = self._build_env(Path(td))
            obs = MagicMock(spec=DesktopObserver)
            act = MagicMock(spec=DesktopActions)
            out = open_app("nonexistent_browser", registry=reg, observer=obs, actions=act)
            self.assertFalse(out.ok)
            self.assertFalse(out.window_verified)
            act.launch.assert_not_called()

    def test_open_app_verifies_new_window_and_workspace(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            reg, exe = self._build_env(Path(td))
            obs = MagicMock(spec=DesktopObserver)
            obs.desktop.side_effect = [
                DesktopResult(ok=True, operation="desktop", exit_code=0, data={"windows": []}),
                DesktopResult(
                    ok=True,
                    operation="desktop",
                    exit_code=0,
                    data={
                        "windows": [
                            {"address": "0xabc", "class": "helium", "title": "YouTube - Helium", "workspace": {"id": 2, "name": "2"}}
                        ]
                    },
                ),
            ]
            act = MagicMock(spec=DesktopActions)
            act.launch.return_value = DesktopResult(ok=True, operation="launch", exit_code=0, data={"address": "0xabc"})

            out = open_app(
                "helium",
                workspace="2",
                url="https://www.youtube.com",
                registry=reg,
                observer=obs,
                actions=act,
            )
            self.assertTrue(out.ok)
            self.assertTrue(out.window_verified)
            self.assertTrue(out.workspace_verified)
            self.assertFalse(out.partial)
            self.assertEqual(out.command, (str(exe), "https://www.youtube.com"))
            act.launch.assert_called_once()

    def test_open_app_never_claims_success_when_no_window_appears(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            reg, _ = self._build_env(Path(td))
            obs = MagicMock(spec=DesktopObserver)
            obs.desktop.side_effect = [
                DesktopResult(ok=True, operation="desktop", exit_code=0, data={"windows": []}),
                DesktopResult(ok=True, operation="desktop", exit_code=0, data={"windows": []}),
            ]
            act = MagicMock(spec=DesktopActions)
            act.launch.return_value = DesktopResult(
                ok=False, operation="launch", exit_code=1, error="no new window appeared within 10s"
            )
            out = open_app("helium", workspace="2", registry=reg, observer=obs, actions=act)
            self.assertFalse(out.ok)
            self.assertFalse(out.window_verified)
            self.assertIn("no new window appeared", out.error or "")

    def test_open_app_reports_partial_when_wrong_workspace(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            reg, _ = self._build_env(Path(td))
            obs = MagicMock(spec=DesktopObserver)
            obs.desktop.side_effect = [
                DesktopResult(ok=True, operation="desktop", exit_code=0, data={"windows": []}),
                DesktopResult(
                    ok=True,
                    operation="desktop",
                    exit_code=0,
                    data={"windows": [{"address": "0x99", "class": "helium", "title": "Helium", "workspace": {"name": "1"}}]},
                ),
            ]
            act = MagicMock(spec=DesktopActions)
            act.launch.return_value = DesktopResult(ok=True, operation="launch", exit_code=0, data={"address": "0x99"})
            out = open_app("helium", workspace="2", registry=reg, observer=obs, actions=act)
            self.assertFalse(out.ok)
            self.assertTrue(out.window_verified)
            self.assertFalse(out.workspace_verified)
            self.assertTrue(out.partial)

    def test_open_app_refuses_sudo_entry_via_permission_policy(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            apps_dir = root / "apps"
            apps_dir.mkdir()
            _write_desktop(
                apps_dir,
                "badtool",
                "[Desktop Entry]\nType=Application\nName=Bad Root Tool\nExec=sudo id\n",
            )
            reg = AppRegistry([apps_dir])
            obs = MagicMock(spec=DesktopObserver)
            obs.desktop.return_value = DesktopResult(ok=True, operation="desktop", exit_code=0, data={"windows": []})
            fake_client = MagicMock()
            act = DesktopActions(client=fake_client, policy=PermissionPolicy())
            out = open_app("badtool", registry=reg, observer=obs, actions=act)
            self.assertFalse(out.ok)
            self.assertTrue(out.refused)
            fake_client.run_verb.assert_not_called()

    def test_tool_registry_dispatcher_and_audit_integration(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            reg, _ = self._build_env(root)
            obs = MagicMock(spec=DesktopObserver)
            obs.desktop.side_effect = [
                DesktopResult(ok=True, operation="desktop", exit_code=0, data={"windows": []}),
                DesktopResult(
                    ok=True,
                    operation="desktop",
                    exit_code=0,
                    data={"windows": [{"address": "0x1", "class": "helium", "title": "Helium", "workspace": {"name": "3"}}]},
                ),
            ]
            act = MagicMock(spec=DesktopActions)
            act.launch.return_value = DesktopResult(ok=True, operation="launch", exit_code=0, data={"address": "0x1"})

            treg = ToolRegistry()
            audit = AuditStore(root / "audit.db")
            register_app_tools(treg, observer=obs, actions=act, app_registry=reg)
            self.assertIn("list_apps", treg.observe_names())
            self.assertIn("find_app", treg.observe_names())
            self.assertIn("open_app", treg.action_names())

            disp = ToolDispatcher(treg, audit_store=audit)
            found = disp.dispatch(ToolCall(id="1", name="find_app", arguments={"name": "helium"}))
            self.assertTrue(found.ok)
            self.assertEqual(found.data["desktop_id"], "helium")

            opened = disp.dispatch(ToolCall(id="2", name="open_app", arguments={"name": "helium", "workspace": "3"}))
            self.assertTrue(opened.ok)
            self.assertTrue(opened.data["window_verified"])
            self.assertEqual(len(audit.recent(limit=10)), 2)


if __name__ == "__main__":
    unittest.main()
