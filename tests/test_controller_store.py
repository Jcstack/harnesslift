"""Cold installer, import consistency and bounded source extraction."""

import hashlib
import os
from pathlib import Path
import subprocess
import sys
import sysconfig
import tarfile
import tempfile
import unittest
from unittest.mock import patch

import build_runtime
import controller_store as store
import install
import runtime_bundle


class ControllerStore(unittest.TestCase):
    def test_isolated_windows_target_without_shell_architecture(self):
        with patch.object(runtime_bundle.platform, "system", return_value="Windows"), \
                patch.object(runtime_bundle.platform, "machine", return_value=""):
            for source, target in (("win-amd64", "windows-x86_64"), ("win-arm64", "windows-arm64")):
                with patch.object(sysconfig, "get_platform", return_value=source):
                    self.assertEqual(runtime_bundle.target(), target)
            for unknown in ("win32", "win-arm32", "linux-x86_64", "unknown"):
                with patch.object(sysconfig, "get_platform", return_value=unknown), \
                        self.assertRaisesRegex(RuntimeError, "Unsupported runtime platform"):
                    runtime_bundle.target()
        with patch.object(runtime_bundle.platform, "system", return_value="Windows"), \
                patch.object(runtime_bundle.platform, "machine", return_value="ARM64"), \
                patch.object(sysconfig, "get_platform", return_value="win-amd64"):
            self.assertEqual(runtime_bundle.target(), "windows-arm64")

    def setUp(self):
        fixture = tempfile.TemporaryDirectory()
        self.addCleanup(fixture.cleanup)
        self.parent = Path(fixture.name).resolve()
        self.root = self.parent / "install"
        runtime_bundle.private_dir(self.root)

    def select(self, label):
        files = {"reader.py": b"""from pathlib import Path
print('ready', flush=True)
input()
import sibling
print(sibling.VALUE, Path(sibling.__file__).parent == Path(__file__).parent)
""", "sibling.py": f"VALUE = {label!r}\n".encode()}
        identity = store.stage(self.root, files)
        store.install_entries(self.root, files)
        store.publish(self.root, identity)
        return identity

    def test_atomic_selector_and_late_import(self):
        old = self.select("old")
        command = [sys.executable, "-I", "-S", str(self.root / "reader.py")]
        with subprocess.Popen(command, cwd=self.parent, text=True, stdout=subprocess.PIPE,
                              stdin=subprocess.PIPE, stderr=subprocess.PIPE) as child:
            try:
                self.assertEqual(child.stdout.readline().strip(), "ready")
                new = self.select("new")
                self.assertNotEqual(old, new)
                self.assertEqual(store._selection(self.root), {"current": new, "previous": old})
                self.assertEqual(child.communicate("\n", timeout=10)[0].strip(), "old True")
            finally:
                if child.poll() is None:
                    child.kill()
        self.assertIn("new True", subprocess.check_output(command, text=True, input="\n", timeout=10))
        self.assertEqual(new, self.select("new"))
        self.assertEqual(store._selection(self.root)["previous"], old)
        store.publish(self.root, old)
        self.assertIn("old True", subprocess.check_output(command, text=True, input="\n", timeout=10))

    def test_modified_generation_never_runs_or_replaces_selection(self):
        digest = self.select("old")
        index = self.root / store.INDEX
        saved = index.read_bytes()
        target = self.root / "controllers" / (digest + ".json")
        target.write_bytes(target.read_bytes().replace(b"old", b"bad"))
        with self.assertRaisesRegex(RuntimeError, "integrity"):
            self.select("new")
        self.assertEqual(index.read_bytes(), saved)
        result = subprocess.run([sys.executable, "-I", str(self.root / "reader.py")],
                                input=b"\n", capture_output=True, timeout=10)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, b"")
        for source in ({"../bad.py": b""}, {"bad.py": b"x="}):
            with self.assertRaises((RuntimeError, SyntaxError)):
                store.stage(self.root, source)

    def test_bounded_retention_preserves_loaded_code_and_previous_selector(self):
        first = self.select("first")
        archives = self.root / "controllers"
        unrelated = archives / "other.json"
        unrelated.write_bytes(b"unrelated")
        with patch.object(store, "_loaded", None):
            self.assertIn(b"first", store.installed_bytes(self.root, "sibling.py"))
            previous = first
            for n in range(2 * store.GENERATION_LIMIT):
                new = self.select(str(n))
                self.assertEqual(store._selection(self.root), {"current": new, "previous": previous})
                store._read_generation(self.root, previous)
                previous = new
            self.assertLessEqual(len(list(archives.glob("*.json"))), store.GENERATION_LIMIT + 1)
            self.assertFalse((archives / (first + ".json")).exists())
            self.assertIn(b"first", store.installed_bytes(self.root, "sibling.py"))
            self.assertEqual(unrelated.read_bytes(), b"unrelated")

    def test_retention_race_reloads_before_any_code_runs(self):
        old = self.select("first")
        original = store._read_generation
        changed = False

        def raced(root, digest):
            nonlocal changed
            if digest == old and not changed:
                changed = True
                self.select("next")
                raise FileNotFoundError
            return original(root, digest)

        with patch.object(store, "_loaded", None), patch.object(store, "_read_generation", side_effect=raced):
            self.assertIn(b"next", store.installed_bytes(self.root, "sibling.py"))

    def test_failed_selector_write_keeps_previous_pair(self):
        self.select("first")
        self.select("second")
        previous = store._selection(self.root)
        digest = store.stage(self.root, {"reader.py": b"pass"})
        with patch.object(store.os, "replace", side_effect=OSError), self.assertRaises(OSError):
            store.publish(self.root, digest)
        self.assertEqual(store._selection(self.root), previous)
        self.assertFalse(list(self.root.glob("*.tmp")))

    def test_compatible_upgrade_and_rollback_keep_install_paths_and_live_state(self):
        install.install_root(self.root)
        runtime_bundle.private_dir(self.root / "runtime")
        service = self.root / "runtime" / "service.json"
        runtime_bundle.write_file(service, b"owned active fixture", 0o600)
        files = install.controller_files()
        old = store.stage(self.root, files)
        store.install_entries(self.root, files)
        store.publish(self.root, old)
        launcher = self.root / "launcher.py"
        before = launcher.stat().st_mtime_ns
        newer = {**files, "launcher.py": files["launcher.py"] + b"\n# generation two\n"}
        options = ["install.py", "--root", str(self.root)]
        with patch.object(sys, "argv", [*options, "--controllers-only"]), \
                patch.object(install, "controller_files", return_value=newer):
            install.main()
        new = store._selection(self.root)["current"]
        self.assertNotEqual(old, new)
        with self.assertRaisesRegex(RuntimeError, "different runtime"):
            store.switch_compatible(self.root, {**files, "runtime-source-lock.json": b"{}"})
        self.assertEqual(store._selection(self.root)["current"], new)
        with patch.object(sys, "argv", [*options, "--rollback-controller"]):
            install.main()
        self.assertEqual(store._selection(self.root), {"current": old, "previous": new})
        self.assertEqual(service.read_bytes(), b"owned active fixture")
        self.assertEqual(launcher.stat().st_mtime_ns, before)

    def test_all_installed_modules_use_the_original_root(self):
        files = install.controller_files()
        digest = store.stage(self.root, files)
        store.install_entries(self.root, files)
        store.publish(self.root, digest)
        (self.root / "runtime-source-lock.json").write_bytes(b"{}")
        code = """
import sys
from pathlib import Path
root = Path(sys.argv[1])
sys.path.insert(0, str(root))
import launcher, accounts, autostart, bridge_models, statusline_adapter, quota_recovery, capabilities, runtime_bundle
assert launcher.ROOT == bridge_models.ROOT == statusline_adapter.ROOT == root
assert runtime_bundle.source_lock()["upstream"] == runtime_bundle.UPSTREAM
digest = capabilities.freeze_server(root, "0"*64)
source = root / "capabilities" / "servers" / digest / "native_tools.py"
assert source.read_bytes() == runtime_bundle.controller_bytes(root, "native_tools.py")
assert b"_harnesslift_controller.execute" not in source.read_bytes()
"""
        env = {k: v for k, v in os.environ.items() if k in ("PATH", "SYSTEMROOT", "LOCALAPPDATA", "TMPDIR", "TEMP", "TMP")}
        subprocess.run([sys.executable, "-I", "-c", code, str(self.root)], env=env, cwd=self.parent, timeout=30, check=True)

    def test_active_or_unknown_state_stops_install_before_build(self):
        install.install_root(self.root)
        for dirname in ("runtime", "runtime-api", "runtime-managed"):
            runtime = self.root / dirname
            runtime.mkdir(mode=0o700)
            path = runtime / "service.json"
            path.write_bytes(b"invalid state")
            with patch.object(sys, "argv", ["install.py", "--root", str(self.root),
                    "--bin-dir", str(self.root / "bin")]), patch.object(build_runtime, "build") as build, \
                    self.assertRaisesRegex(RuntimeError, "Recorded service state"):
                install.main()
            build.assert_not_called()
            self.assertEqual(path.read_bytes(), b"invalid state")
            path.unlink()

    def test_failed_publication_restores_legacy_sources_and_both_pointers(self):
        install.install_root(self.root)
        script = self.root / "launcher.py"
        runtime_bundle.write_file(script, b"# old", 0o700)
        stage = self.parent / "stage"
        (stage / "bin").mkdir(parents=True)
        for name in ("bin/cli-proxy-api" + (".exe" if os.name == "nt" else ""),
                     "UPSTREAM-LICENSE", "proxy.sha256", "origin-version.json"):
            (stage / name).write_bytes(b"synthetic")
        bundle = self.parent / "bundle"
        runtime_bundle.pack(script, script, bundle)
        with patch.object(install, "install_commands", side_effect=RuntimeError("interrupted")), \
                self.assertRaisesRegex(RuntimeError, "interrupted"):
            install.publish_install(self.root, self.root / "bin", False, bundle, stage)
        self.assertEqual(script.read_bytes(), b"# old")
        for name in (store.INDEX, "runtime-selected.json", "runtime-previous.json", "proxy.sha256"):
            self.assertFalse((self.root / name).exists())

    @unittest.skipIf(os.name == "nt", "Windows symlink creation requires privileges")
    def test_unsafe_controller_directories(self):
        outside = self.parent / "outside"
        outside.mkdir()
        (self.root / "controllers").symlink_to(outside)
        with self.assertRaises(RuntimeError):
            self.select("fixture")
        self.assertEqual(list(outside.iterdir()), [])

    def test_public_source_hash_traversal_and_link_rejection(self):
        for index, (name, kind) in enumerate((("src/file", tarfile.REGTYPE), ("src/../file", tarfile.REGTYPE),
                                               ("src/link", tarfile.SYMTYPE), ("elsewhere/file", tarfile.REGTYPE))):
            archive = self.parent / "source.tar.gz"
            with tarfile.open(archive, "w:gz") as f:
                info = tarfile.TarInfo(name)
                info.type = kind
                info.size = 0
                f.addfile(info)
            out = self.parent / str(index)
            digest = hashlib.sha256(archive.read_bytes()).hexdigest()
            with self.assertRaisesRegex(RuntimeError, "checksum"):
                build_runtime.extract(archive, out, "src", "0" * 64)
            if index == 0:
                build_runtime.extract(archive, out, "src", digest)
                self.assertTrue((out / "file").is_file())
            else:
                with self.assertRaises(RuntimeError):
                    build_runtime.extract(archive, out, "src", digest)
            self.assertFalse((self.parent / "file").exists())

    def test_source_build_does_not_inherit_service_tokens_or_flags(self):
        with patch.dict(os.environ, {"GOFLAGS": "forbidden", "ANTHROPIC_AUTH_TOKEN": "forbidden",
                                     "OPENAI_API_KEY": "forbidden", "GOWORK": "/tmp/work"}):
            env = build_runtime.build_environment()
            self.assertNotIn("forbidden", env.values())
            self.assertEqual(env["GOWORK"], "off")
