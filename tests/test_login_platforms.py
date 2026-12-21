"""Synthetic user-unit and Windows proxy classification. Never enable a service."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import autostart
import runtime_bundle


class WindowsNetwork(unittest.TestCase):
    def test_categories_do_not_expose_configuration(self):
        for automatic, pac, proxy, bypass, category in (
                (True, True, "", "", "pac_requires_manual_configuration"),
                (True, False, "", "", "auto_detection_requires_manual_configuration"),
                (False, False, "", "", "no_explicit_system_proxy"),
                (False, False, "socks=private:1001", "", "socks_only_requires_manual_configuration"),
                (False, False, "http=private", "<local>", "system_bypass_requires_manual_configuration"),
                (False, False, "https=private", "", "system_proxy_not_inherited")):
            self.assertEqual(autostart.windows_proxy_category(automatic=automatic, pac=pac,
                                                              proxy=proxy, bypass=bypass), category)


@unittest.skipIf(os.name == "nt", "POSIX unit paths")
class LinuxLogin(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        folder = Path(temporary.name).resolve()
        self.root = folder / 'test %s $HOME "fixture"'
        runtime_bundle.private_dir(self.root)
        runtime_bundle.private_dir(self.root / "runtime")
        env = patch.dict(os.environ, {"XDG_CONFIG_HOME": str(folder / "config"), "OPENAI_API_KEY": "PRIVATE_FIXTURE"})
        env.start()
        self.addCleanup(env.stop)
        self.path = autostart.linux_unit(self.root)
        self.commands = []

    def control(self, *args):
        self.commands.append(args)
        output = {"--version": b"systemd 255 (255.4)\n", "--property=FragmentPath": os.fsencode(self.path) + b"\n"}
        return SimpleNamespace(stdout=next((output[item] for item in args if item in output), b""), returncode=0)

    def test_enable_disable_preserves_live_processes(self):
        with patch.object(autostart, "systemctl", side_effect=self.control):
            autostart.enable_linux(self.root)
            self.assertTrue(autostart.linux_enabled(self.root))
            contents = self.path.read_text()
            self.assertIn("ExitType=cgroup", contents)
            self.assertIn("%%s $$HOME", contents)
            self.assertNotIn("PRIVATE_FIXTURE", contents)
            self.assertIn('"watch-user"', contents)
            self.assertEqual(0o600, self.path.stat().st_mode & 0o777)
            autostart.enable_linux(self.root)
            self.assertIn(("enable", "--now", self.path.name), self.commands)
            autostart.disable_linux(self.root)
            self.assertIn(("disable", self.path.name), self.commands)
            self.assertFalse(any("stop" in command or "restart" in command for command in self.commands))
            self.assertFalse(autostart.linux_enabled(self.root))
            self.assertFalse(self.path.exists())

    def test_tamper_and_dropin_refusal(self):
        self.path.parent.mkdir(parents=True)
        self.path.write_text("unrelated")
        with patch.object(autostart, "systemctl", side_effect=self.control):
            for fn in (autostart.enable_linux, autostart.disable_linux):
                with self.assertRaisesRegex(RuntimeError, "[Uu]nrelated"):
                    fn(self.root)
        self.assertEqual(self.path.read_text(), "unrelated")
        self.path.unlink()
        def overridden(*args):
            if "--property=DropInPaths" in args:
                return SimpleNamespace(stdout=b"other.conf", returncode=0)
            return self.control(*args)
        with patch.object(autostart, "systemctl", side_effect=overridden), self.assertRaisesRegex(RuntimeError, "override"):
            autostart.enable_linux(self.root)
        self.assertFalse(self.path.exists())
        self.assertFalse(any("enable" in command for command in self.commands))

    def test_failed_manager_and_unsafe_paths(self):
        for result in (SimpleNamespace(returncode=1, stdout=b""), SimpleNamespace(returncode=0, stdout=b"systemd 249")):
            with patch.object(autostart, "systemctl", return_value=result), self.assertRaisesRegex(RuntimeError, "250"):
                autostart.enable_linux(self.root)
            self.assertFalse(self.path.exists())
        for value in ("relative", "/tmp/one\nExecStart=unsafe"):
            with self.assertRaises(RuntimeError):
                autostart.linux_definition(self.root, python=value)
        with patch.dict(os.environ, XDG_CONFIG_HOME="relative"), self.assertRaises(RuntimeError):
            autostart.linux_unit(self.root)

    def test_watcher_rechecks_enabled_and_does_not_kill_children(self):
        with patch.object(autostart, "linux_enabled", side_effect=[True, False]), \
                patch.object(autostart, "run_once") as check, patch.object(autostart.time, "sleep"), \
                patch.object(autostart.os, "waitpid", side_effect=ChildProcessError), \
                patch.object(autostart.os, "kill") as signal:
            self.assertEqual(autostart.linux_watch(self.root), 0)
        signal.assert_not_called()
        check.assert_called_once()

    @unittest.skipUnless(sys.platform == "linux" and shutil.which("systemd-analyze"), "systemd parser required")
    def test_real_unit_parser(self):
        self.path.parent.mkdir(parents=True)
        self.path.write_bytes(autostart.linux_definition(self.root))
        result = subprocess.run(["systemd-analyze", "verify", str(self.path)], stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=20)
        self.assertEqual(result.returncode, 0, "Synthetic unit failed systemd verification")
