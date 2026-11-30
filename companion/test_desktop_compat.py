"""Tests for desktop capability probing, fallback, launch recovery, and portable installer."""

import io
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from dbus_next import MessageType, Variant
from dbus_next.errors import DBusError, InvalidAddressError

from browser import Dashboard, compatibility_summary, input_issue_message, launch_browser, open_browser
from remote_input import InputGrant, desktop_input, detect_session_type, probe_desktop
from server import Pairing, Rejected
from wayland_input import CLIPBOARD, KEYBOARD, POINTER, REMOTE, WaylandInput, probe_wayland
from x11_input import X11Input, probe_x11


PROJECT_ROOT = Path(__file__).resolve().parent.parent
INSTALL_SCRIPT = PROJECT_ROOT / "packaging" / "install.sh"
ICON_FILE = PROJECT_ROOT / "web" / "relay.png"


class SessionSelectionTests(unittest.TestCase):
    def test_honors_explicit_xdg_session_type(self):
        self.assertEqual(
            detect_session_type({"XDG_SESSION_TYPE": "x11", "WAYLAND_DISPLAY": "wayland-0", "DISPLAY": ":0"}),
            "x11",
        )
        self.assertEqual(
            detect_session_type({"XDG_SESSION_TYPE": "wayland", "DISPLAY": ":0"}),
            "wayland",
        )
        self.assertEqual(
            detect_session_type({"XDG_SESSION_TYPE": "tty", "DISPLAY": ":0", "WAYLAND_DISPLAY": "wayland-0"}),
            "tty",
        )

    def test_infers_session_and_prefers_wayland_when_both_displays_exist(self):
        self.assertEqual(
            detect_session_type({"WAYLAND_DISPLAY": "wayland-0", "DISPLAY": ":0"}),
            "wayland",
        )
        self.assertEqual(
            detect_session_type({"XDG_SESSION_TYPE": "unspecified", "WAYLAND_DISPLAY": "wayland-0", "DISPLAY": ":0"}),
            "wayland",
        )
        self.assertEqual(detect_session_type({"DISPLAY": ":0"}), "x11")
        self.assertEqual(detect_session_type({}), "unknown")


class FakeReply:
    def __init__(self, body=None, message_type=MessageType.METHOD_RETURN):
        self.body = body or []
        self.message_type = message_type


class FakeBus:
    def __init__(self, handler):
        self.handler = handler
        self.disconnected = False

    async def call(self, message):
        return await self.handler(message)

    def disconnect(self):
        self.disconnected = True


class CapabilityProbeTests(unittest.TestCase):
    def test_x11_missing_xtest_and_unreachable_display(self):
        class NoXTestConn:
            def __init__(self):
                self.closed = False

            def has_extension(self, name):
                return False

            def close(self):
                self.closed = True

        fake = NoXTestConn()
        with patch("x11_input.display.Display", return_value=fake):
            res = probe_x11({"DISPLAY": ":0"})
        self.assertTrue(fake.closed)
        self.assertEqual(res["controls"], "unavailable")
        self.assertEqual(res["problems"][0]["code"], "x11_no_xtest")

        from Xlib import error as xerror

        with patch("x11_input.display.Display", side_effect=xerror.DisplayConnectionError(":99", "refused")):
            res = probe_x11({"DISPLAY": ":99"})
        self.assertEqual(res["controls"], "unavailable")
        self.assertEqual(res["problems"][0]["code"], "x11_display_unreachable")

        with patch("x11_input.probe_x11", return_value={"controls": "unavailable", "pointer": False, "keyboard": False, "clipboard": False, "problems": [{"code": "x11_no_xtest", "title": "XTest", "detail": "No XTest."}]}):
            caps = probe_desktop(environ={"XDG_SESSION_TYPE": "x11", "DISPLAY": ":0"})
            self.assertIsNone(desktop_input(caps))
            self.assertEqual(caps["controls"], "unavailable")

    def test_wayland_missing_session_bus(self):
        class FakeConnectFail:
            async def connect(self):
                raise InvalidAddressError("bad bus")

        with patch("wayland_input.MessageBus", return_value=FakeConnectFail()):
            res = probe_wayland(timeout=0.5)
        self.assertEqual(res["controls"], "unavailable")
        self.assertEqual(res["problems"][0]["code"], "wayland_no_session_bus")

    def test_wayland_missing_portal_and_zero_devices(self):
        async def missing_portal(_msg):
            raise DBusError("org.freedesktop.DBus.Error.ServiceUnknown", "no portal")

        class FakeConnect:
            def __init__(self, handler):
                self.bus = FakeBus(handler)

            async def connect(self):
                return self.bus

        conn = FakeConnect(missing_portal)
        with patch("wayland_input.MessageBus", return_value=conn):
            res = probe_wayland(timeout=0.5)
        self.assertTrue(conn.bus.disconnected)
        self.assertEqual(res["controls"], "unavailable")
        self.assertEqual(res["problems"][0]["code"], "wayland_portal_unavailable")

        async def zero_devices(_msg):
            return FakeReply([Variant("u", 0)])

        with patch("wayland_input.MessageBus", return_value=FakeConnect(zero_devices)):
            res = probe_wayland(timeout=0.5)
        self.assertEqual(res["controls"], "unavailable")
        self.assertEqual(res["problems"][0]["code"], "wayland_no_devices")

    def test_wayland_probe_timeout_is_inconclusive_and_allows_attempt(self):
        import asyncio

        async def slow_portal(_msg):
            await asyncio.sleep(0.2)
            return FakeReply([Variant("u", POINTER | KEYBOARD)])

        class FakeConnect:
            async def connect(self):
                return FakeBus(slow_portal)

        with patch("wayland_input.MessageBus", return_value=FakeConnect()):
            with patch("remote_input.detect_session_type", return_value="wayland"):
                caps = probe_desktop(timeout=0.02, environ={"XDG_SESSION_TYPE": "wayland"})
        self.assertEqual(caps["controls"], "inconclusive")
        self.assertIs(desktop_input(caps), WaylandInput)
        self.assertEqual(caps["problems"][0]["code"], "wayland_probe_timeout")

    def test_wayland_partial_devices_and_absent_clipboard(self):
        async def pointer_only(msg):
            if msg.body[0] == REMOTE:
                return FakeReply([Variant("u", POINTER)])
            raise AssertionError("Clipboard should not be queried without keyboard")

        class FakeConnect:
            def __init__(self, handler):
                self.handler = handler

            async def connect(self):
                return FakeBus(self.handler)

        with patch("wayland_input.MessageBus", return_value=FakeConnect(pointer_only)):
            res = probe_wayland(timeout=0.5)
        self.assertEqual(res["controls"], "partial")
        self.assertTrue(res["pointer"])
        self.assertFalse(res["keyboard"])
        self.assertEqual(res["problems"][0]["code"], "wayland_partial_devices")

        async def keyboard_no_clipboard(msg):
            if msg.body[0] == REMOTE:
                return FakeReply([Variant("u", POINTER | KEYBOARD)])
            if msg.body[0] == CLIPBOARD:
                raise DBusError("org.freedesktop.DBus.Error.UnknownInterface", "no clipboard")
            raise AssertionError("Unexpected call")

        with patch("wayland_input.MessageBus", return_value=FakeConnect(keyboard_no_clipboard)):
            res = probe_wayland(timeout=0.5)
        self.assertEqual(res["controls"], "available")
        self.assertTrue(res["pointer"])
        self.assertTrue(res["keyboard"])
        self.assertFalse(res["clipboard"])
        self.assertEqual(res["problems"][0]["code"], "wayland_clipboard_unavailable")

        # InputGrant still reports granted subset accurately.
        backend = WaylandInput()
        backend.pointer = True
        backend.keyboard = False
        grant = InputGrant(backend)
        grant.state = "enabled"
        status = grant.status(phone=True)
        self.assertTrue(status["pointer"])
        self.assertFalse(status["keyboard"])
        self.assertEqual(status["keys"], [])
        self.assertEqual(status["shortcuts"], [])


class ViewOnlyAndDashboardTests(unittest.TestCase):
    def test_view_only_fallback_and_dashboard_compatibility_before_pairing(self):
        caps = {
            "sessionType": "x11",
            "sessionLabel": "X11",
            "backend": None,
            "controls": "unavailable",
            "pointer": False,
            "keyboard": False,
            "clipboard": False,
            "problems": [{"code": "x11_no_xtest", "title": "XTest unavailable", "detail": "No XTest extension."}],
        }
        pairing = Pairing(input_backend=desktop_input(caps), input_issue=input_issue_message(caps))
        dashboard = Dashboard(pairing, "192.168.1.50:8765", None, "0" * 64, capabilities=caps)
        state = dashboard.state()
        self.assertEqual(state["compatibility"]["sessionType"], "x11")
        self.assertEqual(state["compatibility"]["controls"], "unavailable")
        self.assertEqual(state["compatibility"]["problems"][0]["code"], "x11_no_xtest")
        self.assertEqual(state["input"]["state"], "unavailable")
        self.assertEqual(state["input"]["message"], "No XTest extension.")

        # Pairing and live screen sharing still work cleanly.
        req = pairing.request(pairing.snapshot()["code"], "Phone", "192.168.1.60")
        pairing.decide(req, True)
        key = pairing.start_screen(req)
        with self.assertRaises(Rejected) as err:
            pairing.set_input(key, True)
        self.assertEqual(err.exception.status, 409)
        self.assertEqual(err.exception.message, "No XTest extension.")

    def test_open_browser_preserves_ld_library_path_and_launch_prints_recovery(self):
        seen = []

        def fake_web_open(url):
            seen.append((url, os.environ.get("LD_LIBRARY_PATH")))
            return True

        with patch.dict(os.environ, {"LD_LIBRARY_PATH": "/bundle/_internal", "LD_LIBRARY_PATH_ORIG": "/usr/lib"}, clear=False):
            with patch("browser.webbrowser.open", side_effect=fake_web_open):
                self.assertTrue(open_browser("http://127.0.0.1:9999/#tok"))
            self.assertEqual(os.environ.get("LD_LIBRARY_PATH"), "/bundle/_internal")
        self.assertEqual(seen, [("http://127.0.0.1:9999/#tok", "/usr/lib")])

        stderr = io.StringIO()
        with patch("sys.stderr", stderr):
            ok = launch_browser("http://127.0.0.1:9999/#tok", opener=lambda _u: False)
        self.assertFalse(ok)
        self.assertIn("http://127.0.0.1:9999/#tok", stderr.getvalue())
        self.assertIn("Firefox, Chrome, or Chromium", stderr.getvalue())


class InstallerTests(unittest.TestCase):
    def make_bundle(self, directory, marker="v1"):
        bundle = Path(directory)
        bundle.mkdir(parents=True, exist_ok=True)
        binary = bundle / "Relay-Desktop"
        binary.write_text(f"#!/bin/sh\necho {marker}\n")
        binary.chmod(0o755)
        internal = bundle / "_internal"
        internal.mkdir(exist_ok=True)
        (internal / "version.txt").write_text(marker)
        (bundle / "README.md").write_text(f"Readme {marker}\n")
        shutil.copy2(ICON_FILE, bundle / "relay-desktop.png")
        shutil.copy2(INSTALL_SCRIPT, bundle / "install.sh")
        (bundle / "install.sh").chmod(0o755)
        return bundle

    def run_installer(self, script_path, args, env_extra, path_prefix=None):
        env = os.environ.copy()
        env.update(env_extra)
        if path_prefix:
            env["PATH"] = f"{path_prefix}:{env.get('PATH', '')}"
        return subprocess.run(
            ["bash", str(script_path), *args],
            env=env,
            capture_output=True,
            text=True,
        )

    def test_fresh_repeat_upgrade_custom_xdg_spaces_and_uninstall_preserves_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src_v1 = self.make_bundle(root / "extract space" / "Relay Desktop", marker="v1")
            src_v2 = self.make_bundle(root / "extract v2" / "Relay Desktop", marker="v2")
            xdg_data = root / "my data $home"
            xdg_config = root / "my config"
            cfg_dir = xdg_config / "relay"
            cfg_dir.mkdir(parents=True)
            cfg_file = cfg_dir / "internet.json"
            cfg_file.write_text('{"origin": "wss://example.com", "token": "secret"}')

            # Block deb detection from host if any by providing a fake dpkg-query returning not-installed.
            fake_bin = root / "fake-bin"
            fake_bin.mkdir()
            dpkg_q = fake_bin / "dpkg-query"
            dpkg_q.write_text("#!/bin/sh\nexit 1\n")
            dpkg_q.chmod(0o755)

            env = {
                "HOME": str(root),
                "XDG_DATA_HOME": str(xdg_data),
                "XDG_CONFIG_HOME": str(xdg_config),
                "RELAY_SYSTEM_ROOT": str(root / "no-system-install"),
            }
            # Fresh install
            res = self.run_installer(src_v1 / "install.sh", [], env, path_prefix=str(fake_bin))
            self.assertEqual(res.returncode, 0, res.stderr)

            install_dir = xdg_data / "relay-desktop"
            desktop_file = xdg_data / "applications" / "relay-desktop.desktop"
            icon_file = xdg_data / "icons" / "hicolor" / "512x512" / "apps" / "relay-desktop.png"
            self.assertTrue((install_dir / "Relay-Desktop").is_file())
            self.assertEqual((install_dir / "_internal" / "version.txt").read_text(), "v1")
            self.assertTrue(desktop_file.is_file())
            self.assertTrue(icon_file.is_file())
            if shutil.which("desktop-file-validate"):
                val = subprocess.run(["desktop-file-validate", str(desktop_file)], capture_output=True, text=True)
                self.assertEqual(val.returncode, 0, val.stderr)
            desktop_text = desktop_file.read_text()
            self.assertIn(f'Exec="{install_dir}/Relay-Desktop"'.replace("$", r"\$"), desktop_text)
            self.assertIn(f"Icon={icon_file}", desktop_text)

            # Deleting extracted download leaves installed copy working.
            shutil.rmtree(root / "extract space")
            self.assertTrue((install_dir / "Relay-Desktop").is_file())

            # Repeat install from installed copy
            res = self.run_installer(install_dir / "install.sh", [], env, path_prefix=str(fake_bin))
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual((install_dir / "_internal" / "version.txt").read_text(), "v1")

            # Failed upgrade (missing Relay-Desktop in broken source) preserves v1
            broken = root / "broken-bundle"
            broken.mkdir()
            shutil.copy2(INSTALL_SCRIPT, broken / "install.sh")
            res = self.run_installer(broken / "install.sh", [], env, path_prefix=str(fake_bin))
            self.assertNotEqual(res.returncode, 0)
            self.assertEqual((install_dir / "_internal" / "version.txt").read_text(), "v1")

            # Failed copy mid-staging (unreadable file in bundle) preserves v1
            bad_copy = self.make_bundle(root / "bad-copy", marker="bad")
            unreadable = bad_copy / "_internal" / "secret.bin"
            unreadable.write_text("nope")
            unreadable.chmod(0o000)
            try:
                if os.geteuid() != 0:
                    res = self.run_installer(bad_copy / "install.sh", [], env, path_prefix=str(fake_bin))
                    self.assertNotEqual(res.returncode, 0)
                    self.assertEqual((install_dir / "_internal" / "version.txt").read_text(), "v1")
            finally:
                unreadable.chmod(0o644)

            # Upgrade to v2
            res = self.run_installer(src_v2 / "install.sh", [], env, path_prefix=str(fake_bin))
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual((install_dir / "_internal" / "version.txt").read_text(), "v2")

            # Add an unrelated non-installer file inside install_dir to verify uninstall only removes owned files.
            user_note = install_dir / "user-note.txt"
            user_note.write_text("keep me")

            res = self.run_installer(install_dir / "install.sh", ["--uninstall"], env, path_prefix=str(fake_bin))
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertFalse(desktop_file.exists())
            self.assertFalse(icon_file.exists())
            self.assertFalse((install_dir / "Relay-Desktop").exists())
            self.assertTrue(user_note.exists())
            self.assertTrue(cfg_file.exists())

            # If no user files remain, uninstall removes install_dir cleanly.
            user_note.unlink()
            res = self.run_installer(src_v2 / "install.sh", ["--uninstall"], env, path_prefix=str(fake_bin))
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertFalse(install_dir.exists())
            self.assertTrue(cfg_file.exists())

    def test_refuses_install_when_deb_package_is_installed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = self.make_bundle(root / "bundle")
            fake_bin = root / "fake-bin"
            fake_bin.mkdir()
            dpkg_q = fake_bin / "dpkg-query"
            dpkg_q.write_text("#!/bin/sh\necho 'install ok installed'\n")
            dpkg_q.chmod(0o755)
            env = {"HOME": str(root), "XDG_DATA_HOME": str(root / "data")}
            res = self.run_installer(src / "install.sh", [], env, path_prefix=str(fake_bin))
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("Debian package", res.stderr)


if __name__ == "__main__":
    unittest.main()
