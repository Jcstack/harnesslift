"""Only owned isolated processes, synthetic local state and no model calls."""

import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
from types import SimpleNamespace

import controller_store as store
import install
import process_identity
import quota_transition
import runtime_bundle

# A separate versioned interpreter simulates a check that is still in flight.
# The successor runs the actual entry, finds no origin service and exits.
INCUMBENT = b'''import os, sys
from pathlib import Path
import quota_recovery as qr
import quota_transition as qt
import runtime_bundle
root = Path(__file__).parent
directory = root / "runtime-quota"
with qr.monitor_lock(directory) as acquired:
    assert acquired
    qt._record(directory / "status.json", {**qt.identity(root), "monitor_pid": os.getpid(),
               "checked_at": qt.time.time(), "status": "probe_throttled", "monitor_protocol": 2})
    qr.initialize_probe_ledger(root, qt.time.monotonic())
    print("checking", flush=True)
    if sys.stdin.readline() != "finish\\n":
        raise SystemExit(1)
    print("released" if qt.yield_if_ready(root, *qr.watch_environment()) else "retained", flush=True)
'''


class CooperativeWatcher(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        runtime_bundle.private_dir(self.root)
        runtime_bundle.private_dir(self.root / "auth")
        runtime_bundle.private_dir(self.root / "bin")
        install.install_config(self.root)
        proxy = self.root / "bin" / ("cli-proxy-api.exe" if os.name == "nt" else "cli-proxy-api")
        runtime_bundle.write_file(proxy, b"fixture only", 0o700)
        runtime_bundle.write_file(self.root / "proxy.sha256", runtime_bundle.file_hash(proxy).encode(), 0o600)
        if os.name == "nt":
            import windows_acl
            windows_acl.lock(list(self.root.rglob("*")))
        self.runtime = self.root / "runtime-quota"
        self.environment = {key: os.environ[key] for key in ("PATH", "SYSTEMROOT", "WINDIR", "COMSPEC",
              "PATHEXT", "LOCALAPPDATA", "APPDATA", "TMPDIR", "TEMP", "TMP", "LANG") if key in os.environ}
        self.environment.update(HOME=str(self.root), USERPROFILE=str(self.root))

    def install(self, *, changed=False):
        files = {**install.controller_files(), "incumbent.py": INCUMBENT}
        if changed:
            files["quota_recovery.py"] += b"\n# new generation\n"
        digest = store.stage(self.root, files)
        store.install_entries(self.root, files)
        store.publish(self.root, digest)
        return digest

    def launch(self, *args):
        return subprocess.Popen([sys.executable, "-I", "-B", *args], cwd=self.root, env=self.environment,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def wait_for(self, path, child=None):
        deadline = time.monotonic() + 12
        while not path.exists():
            if child is not None and child.poll() is not None:
                self.fail("Synthetic child exited before its checkpoint")
            if time.monotonic() > deadline:
                self.fail("Synthetic monitor did not publish its private record")
            time.sleep(.05)

    def test_handoff_acknowledgement_accepts_only_complete_live_lf_or_crlf_frames(self):
        for value in (b"waiting", b"a" * 64):
            for suffix, alive, expected in ((b"\n", True, True), (b"\r\n", True, True),
                                            (b" \n", True, False), (b"\r\r\n", True, False),
                                            (b"", True, False), (b"\n", False, False)):
                with self.subTest(length=len(value), suffix=suffix, alive=alive):
                    child = SimpleNamespace(stdout=io.BytesIO(value + suffix), poll=lambda: None if alive else 1)
                    self.assertEqual(quota_transition._ready(child, value + b"\n"), expected)

    def test_owned_handoff_waits_for_old_query_and_preserves_ledger(self):
        self.install()
        with self.launch("incumbent.py") as old:
            try:
                self.wait_for(self.runtime / "probe-ledger.json")
                self.assertEqual(old.stdout.readline(), "checking\n")
                ledger = (self.runtime / "probe-ledger.json").read_bytes()
                target = self.install(changed=True)
                with self.launch("launcher.py", "quota", "handoff") as caller:
                    try:
                        self.wait_for(self.runtime / "handoff.json", caller)
                        self.assertIsNone(caller.poll())
                        self.assertFalse((self.runtime / "handoff-result.json").exists())
                        result, error = old.communicate("finish\n", timeout=30)
                        self.assertEqual(result.strip(), "released", error)
                        out, error = caller.communicate(timeout=30)
                        self.assertEqual(caller.returncode, 0, error)
                        self.assertEqual(json.loads(out), {"handoff": "lock_acquired"})
                        receipt = json.loads((self.runtime / "handoff-result.json").read_bytes())
                        self.assertEqual(receipt["controller"], target)
                        self.assertNotEqual(receipt["pid"], old.pid)
                        self.assertFalse((self.runtime / "handoff.json").exists())
                        # Acquisition is distinct from process exit. This fixture
                        # has no service, so the new owner exits by itself. Wait
                        # for it to close its lock files before removing the root.
                        deadline = time.monotonic() + 15
                        while process_identity.matches(receipt["pid"], receipt["instance"]):
                            if time.monotonic() >= deadline:
                                self.fail("Synthetic successor stayed alive without an origin")
                            time.sleep(.05)
                        self.assertEqual(ledger, (self.runtime / "probe-ledger.json").read_bytes())
                    finally:
                        if caller.poll() is None:
                            caller.kill()
            finally:
                if old.poll() is None:
                    old.kill()

    def test_obsolete_or_modified_target_never_releases_the_incumbent(self):
        self.install()
        with self.launch("incumbent.py") as old:
            try:
                self.wait_for(self.runtime / "probe-ledger.json")
                status = json.loads((self.runtime / "status.json").read_bytes())
                digest = self.install(changed=True)
                proposal = {"nonce": "a" * 32, "old": status["instance"], "new": digest, "requested_at": time.time()}
                quota_transition._record(self.runtime / "handoff.json", proposal)
                # Tamper after publication, before the child imports its first module.
                (self.root / "controllers" / (digest + ".json")).write_bytes(b"{}")
                out, err = old.communicate("finish\n", timeout=30)
                self.assertEqual(out.strip().splitlines()[-1], "retained", err)
                self.assertEqual(json.loads((self.runtime / "handoff-result.json").read_bytes())["result"], "retained")
            finally:
                if old.poll() is None:
                    old.kill()

    def test_legacy_report_never_triggers_signalling(self):
        runtime_bundle.private_dir(self.runtime)
        quota_transition._record(self.runtime / "status.json", {"monitor_pid": os.getpid(), "checked_at": time.time()})
        with patch.object(quota_transition, "_controller"), patch.object(os, "kill") as signal, \
                self.assertRaisesRegex(RuntimeError, "cooperative"):
            quota_transition.request(self.root, timeout=0)
        signal.assert_not_called()
        self.assertFalse((self.runtime / "handoff.json").exists())
