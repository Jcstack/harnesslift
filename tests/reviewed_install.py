"""Exercise the public installer and both installed roles in an owned directory."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from claude_fixture import isolated_environment

SOURCE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SOURCE))
import controller_store
import install
import runtime_bundle


def verify(bundle: Path, *, extended: bool):
    manifest, identity = runtime_bundle.verify(bundle)
    with tempfile.TemporaryDirectory(prefix="harnesslift-check-", dir=os.environ.get("RUNNER_TEMP")) as temporary:
        directory = Path(temporary).resolve()
        env = isolated_environment(directory)
        env.update(PYTHONPATH=str(SOURCE), RUNNER_TEMP=str(directory),
                   CLAUDE_CODEX_TEST_BIN=os.environ["CLAUDE_CODEX_TEST_BIN"],
                   CLAUDE_CODEX_PYTHON_BIN=sys.executable, HARNESSLIFT_LIMIT_PROVIDER_UPDATES="1")
        root = directory / "private install"
        commands = root / "bin" if os.name == "nt" else directory / "commands"
        python = sys.executable

        def check(*command, timeout=300):
            subprocess.run(command, env=env, cwd=SOURCE, stdin=subprocess.DEVNULL, timeout=timeout, check=True)

        def probe(name, *args, **kwargs):
            print("Checking", name, flush=True)
            check(python, SOURCE / "tests" / (name + ".py"), *args, **kwargs)

        def install_reviewed():
            check(python, "install.py", "--root", root, "--bin-dir", commands, "--runtime-bundle", bundle)

        install_reviewed()
        selection = controller_store._selection(root)
        installed = runtime_bundle.selected(root)
        assert installed and installed[2] == identity
        assert (root / "launcher.py").read_bytes() == controller_store.ENTRY
        assert controller_store._read_generation(root, selection["current"])["launcher.py"].encode() == (
            SOURCE / "launcher.py").read_bytes()
        name = manifest["binaries"]["proxy"]["file"]
        origin = root / "bin" / name
        proxy = installed[0] / name
        assert install.file_hash(origin) == manifest["binaries"]["proxy"]["sha256"]
        before = install.file_hash(root / "config.yaml")
        install_reviewed()
        assert install.file_hash(root / "config.yaml") == before
        assert controller_store._selection(root) == selection
        check(python, "-I", root / "bridge_models.py", "verify")
        for alias in install.COMMAND_NAMES:
            check(commands / (alias + (".cmd" if os.name == "nt" else "")), "--help")
        # Exercise a warm background supervisor early on every platform.
        # A foreground result cannot establish detached TLS/profile delivery.
        probe("smoke_managed_runtime", bundle, "--claude-client", "--background-client")
        for test in ("smoke_proxy", "smoke_persistent"):
            probe(test, root)
        for test in ("smoke_api_contract", "smoke_transport", "smoke_model_state"):
            probe(test, origin)
        for test in ("probe_proxy_features", "probe_incomplete_nonstream", "probe_toolsearch_cache_batch",
                     "probe_effort_guard_contract", "probe_response_resume_route", "smoke_native_compaction",
                     "probe_gateway_tool_names", "probe_mcp_alias_gateway", "probe_auth_rejection"):
            probe(test, proxy)
        probe("probe_reasoning_modes", bundle, origin)
        probe("probe_tool_contract", "--translator", proxy, "--require-output-guard")
        probe("probe_toolset_http", "--translator", proxy, "--require-guard")
        probe("probe_midconversation_effort", proxy, "--expect-midconversation")
        probe("probe_effort_rejection_gateway", proxy, "--expect-blocked")
        probe("probe_retry_advice", proxy, "--origin-binary", origin, "--request-retries", "2",
              "--second-credential", "--require-advice")
        for flags in (["--verdict", "allow"], ["--verdict", "deny"], ["--verdict", "allow", "--deny-rule"],
                      ["--verdict", "deny", "--server-unavailable"]):
            probe("probe_auto_classifier", "--proxy-binary", proxy, "--origin-binary", origin, *flags)
        probe("probe_managed_recovery", bundle)
        probe("smoke_managed_runtime", bundle, "--claude-client")
        probe("probe_catalog_handoff", bundle)
        probe("probe_runtime_rollback", bundle, "--claude-client")
        probe("probe_stream_keepalive", proxy, bundle)
        probe("smoke_web_state", proxy, "--claude-client")
        probe("probe_dynamic_toolsearch", "--hold-refresh", "--require-discovery", "--require-prefix",
              "--translator", proxy)
        probe("probe_parallel_stream", proxy, "--two-layer-eof-origin", origin)
        if os.name == "nt":
            # Exercise the system temporary path independently of RUNNER_TEMP.
            # Both routes must explicitly approve only the owned target.
            system_temp = env.copy()
            system_temp.pop("RUNNER_TEMP")
            subprocess.run([python, SOURCE / "tests/probe_claude_stream_safety.py",
                            "--proxy-binary", proxy, "--codex-executor", "--file-output",
                            "--case", "healthy", "--case", "denied_target", "--client-timeout", "90"],
                           env=system_temp, cwd=SOURCE, stdin=subprocess.DEVNULL, timeout=240, check=True)
        for options in ([], ["--codex-origin-binary", origin, "--codex-managed-policy"]):
            probe("probe_claude_stream_safety", "--proxy-binary", proxy, "--codex-executor", "--file-output",
                  "--client-timeout", "90", *options, timeout=660)
        if extended:
            probe("probe_installed_modes", bundle, timeout=600)
            for family in ("current-sol", "current-astra", "terra", "luna"):
                probe("probe_effort_roundtrip", proxy, "--family", family)
            for status in ("429", "503"):
                for mode in ("advice", "veto", "backoff", "active"):
                    probe("probe_native_retry_cancel", proxy, "--origin-binary", origin,
                          "--mode", mode, "--status", status)
            if os.name != "nt":
                for mode in ("active", "backoff"):
                    for key in ("ctrl-c", "escape"):
                        probe("probe_interactive_retry_cancel", proxy, "--origin-binary", origin,
                              "--mode", mode, "--interrupt-key", key)
                probe("probe_parallel_stream", proxy, "--resume-interrupted")
            probe("probe_large_payload_latency", bundle)
            probe("probe_settings_handoff", bundle)
            probe("probe_native_compact_progress", proxy)
            probe("probe_cache_diagnostics_route", "--translator", proxy)
            probe("probe_opaque_reasoning_stream", origin, proxy)
        print(json.dumps({"synthetic_only": True, "installed_reviewed_roles": True, "extended": extended}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("--extended", action="store_true")
    options = parser.parse_args()
    verify(options.bundle.resolve(), extended=options.extended)
