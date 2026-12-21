"""Launch the pinned Claude client through the reviewed bridge into a synthetic origin."""

from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from claude_fixture import isolated_environment
import smoke_managed_runtime as smoke
from codex_stream_fixture import temporary_codex_translator
from smoke_api_contract import rich_catalog
import api_profile
import accounts
import bridge_models
import install
import launcher
import process_identity
import quota_recovery
import reasoning_modes
import rolling_runtime
import runtime_bundle


ASTRA = "gpt-6.3-astra"
SOL = "gpt-6.2-sol"


class Origin(smoke.Upstream):
    records = []

    def do_POST(self):
        self.records.append((self.headers.get(reasoning_modes.HEADER) or self.headers.get(reasoning_modes.ULTRA_HEADER),
                             self.headers.get("X-Session-Id")))
        super().do_POST()


def exercise(root, bundle, binary, port, claude):
    runtime_bundle.private_dir(root)
    runtime_bundle.private_dir(root / "bin")
    # Bind the marker to the pinned binary. The server accepting requests is
    # exclusively this fixture's loopback HTTP server, with a made-up key.
    name = "cli-proxy-api" + (".exe" if os.name == "nt" else "")
    runtime_bundle.write_file(root / "bin" / name, binary.read_bytes(), 0o700)
    rolling_runtime.write(root / "origin-version.json",
                          {"version": install.VERSION, "sha256": install.file_hash(binary)})
    runtime_bundle.activate(root, bundle)
    runtime = root / "runtime"
    runtime_bundle.private_dir(runtime)
    source = runtime / "session-fixture"
    runtime_bundle.private_dir(source)
    for filename, contents in (("config.yaml", "synthetic"), ("key", "a" * 64), ("proxy.log", "")):
        api_profile.write_private(source / filename, contents)
    state = {"process_identity": process_identity.stamp(os.getpid()), "pid": os.getpid(),
             "port": port, "session": source.name}
    rolling_runtime.write(runtime / "service.json", state)
    work = root / "work"
    work.mkdir()
    env = isolated_environment(root)
    config = root / "client"
    runtime_bundle.private_dir(config)
    env.update(CLAUDE_CONFIG_DIR=str(config), CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1",
               CLAUDE_CODEX_STATUSLINE_ADAPTER="0", CLAUDE_CODEX_PDF_GUARD="0",
               CLAUDE_CODE_MAX_RETRIES="0", DISABLE_TELEMETRY="1",
               HTTP_PROXY="http://127.0.0.1:9", HTTPS_PROXY="http://127.0.0.1:9",
               NO_PROXY="127.0.0.1,localhost")
    # Exercise the real pinned catalog handler with mock credentials. Only
    # the selected-account registration and inference endpoint are simulated.
    with temporary_codex_translator(binary, port, model=ASTRA, additional_models=(SOL,)) as (local, key, _):
        rows = rich_catalog(local, key)["models"]
        catalog = {row["slug"]: bridge_models.context_metadata(row) for row in rows if row["slug"] in (ASTRA, SOL)}
    models = bridge_models.catalog_snapshot(catalog)
    capabilities = rolling_runtime.model_capabilities(models)
    assert capabilities[ASTRA]["persistent"] and not capabilities[SOL]["persistent"]
    assert all(capabilities[name]["ultra_base"] == "xhigh" for name in (ASTRA, SOL))

    def prepare(action, requested, *, environment):
        assert action == "prepare" and requested == selected
        settings = bridge_models.runtime_settings(catalog)
        return "\t".join([selected, str(models[selected]["context_window"]), str(models[selected]["auto_compact_window"]),
                          str(settings), json.dumps({name: row["context_window"] for name, row in models.items()})])

    def run(command, environment):
        settings = json.loads(Path(command[command.index("--settings") + 1]).read_bytes())
        assert settings["env"]["ANTHROPIC_BASE_URL"].startswith("https://127.0.0.1:")
        if option:
            assert settings["ultracode"] == (option == "--ultra")
            assert "ANTHROPIC_AUTH_TOKEN" not in environment
        cursor = len(Origin.requests)
        result = subprocess.run(command, cwd=work, env=environment, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=50)
        if result.returncode or b"FIXTURE" not in result.stdout:
            labels = [s for s in ("401", "400", "403", "502", "503", "auth", "persistent", "workflow",
                                  "tls", "settings", "model", "invalid", "timeout")
                      if s.encode() in (result.stdout + result.stderr).lower()]
            raise RuntimeError(f"Synthetic Claude launch failed ({option}, {labels}, {len(Origin.requests) - cursor} requests)")
        matches = [(body, headers) for body, headers in zip(Origin.requests[cursor:], Origin.records[cursor:])
                   if "synthetic-mode-prompt" in json.dumps(body["input"])]
        assert matches, "No main Messages request reached the fixture"
        for body, (marker, scope) in matches:
            assert marker is None and body["model"] == selected
            reasoning = body.get("reasoning", {})
            assert reasoning.get("effort") not in ("ultra", "persistent")
            context = json.dumps([body.get("instructions"), body["input"]]).lower()
            assert ("ultracode" in context) == (option == "--ultra")
            if option == "--ultra":
                offered = {t.get("name") for t in body.get("tools", [])}
                assert "Agent" in offered
                if "--tools" in command:
                    assert "Workflow" in offered
            clocks = sum(tool["type"] == "clock" for tool in body.get("tools", []))
            if option == "--persistent":
                assert "effort" not in reasoning and clocks == 1
                assert reasoning["experimental"]["persistent"] == {"deadline": "24h"}
                assert scope and re.fullmatch("v1-[0-9a-f]{32}", scope)
                scopes.add(scope)
            else:
                assert not clocks and not reasoning.get("experimental", {}).get("persistent")
                if option == "--ultra":
                    assert reasoning.get("effort") == "xhigh", "Ultra did not preserve the advertised base"
                else:
                    assert reasoning.get("effort") == "high", "Plain Sol effort changed after a mode launch"
        return 0

    scopes = set()
    try:
        with patch.dict(os.environ, env, clear=True), patch.object(launcher, "ROOT", root), \
                patch.object(bridge_models, "ROOT", root), patch.object(launcher, "helper_output", side_effect=prepare), \
                patch.object(launcher, "managed_catalog", return_value=(models, lambda: None)), \
                patch.object(launcher, "ensure_service", return_value=(runtime, state, False)), \
                patch.object(quota_recovery, "ensure_watch"), patch.object(launcher, "execute_client", side_effect=run):
            for selected, option, flags in (
                    (ASTRA, "--persistent", ["--persistence"]), (ASTRA, "--ultra", ["--ultra"]),
                    (SOL, "--ultra", ["--effort=ultra"]), (SOL, "", ["--effort", "high"]),
                    (ASTRA, "--persistent", ["--effort", "persistent"])):
                # Restricted mode removes Workflow from the default set.
                # Check the regular list with an empty settings scope and the
                # explicit list in restricted mode. The fixture invokes neither.
                standard = option == "--ultra" and selected == SOL
                controls = (["--setting-sources", ""] if standard else
                            ["--restricted", "--tools", "Agent,Workflow,Read"])
                args = flags + [*controls, "--strict-mcp-config", "--mcp-config",
                        '{"mcpServers":{}}', "--permission-mode", "dontAsk", "--output-format", "json",
                        "-p", "synthetic-mode-prompt"]
                with patch.object(smoke, "MODEL", selected):
                    choose_default = flags == ["--persistence"]
                    assert launcher.run_session("claude", "sol" if choose_default else selected,
                                                args, claude, explicit_model=not choose_default) == 0
            cursor = len(Origin.requests)
            selected = SOL
            try:
                launcher.run_session("claude", selected, ["--persistent"], claude)
            except ValueError as error:
                assert "does not advertise" in str(error)
            else:
                raise AssertionError("Unsupported Persistent was silently remapped")
            assert len(Origin.requests) == cursor
        assert len(scopes) == 2
        accounts.hold_account_admission(root)
        snapshot = rolling_runtime.endpoint_status(root, rolling_runtime.state(root))
        assert snapshot["account_hold"] is True and snapshot["origin_active"] == 0
        accounts.release_account_admission(root)
        assert not rolling_runtime.endpoint_status(root, rolling_runtime.state(root))["account_hold"]
    finally:
        if rolling_runtime.state(root):
            rolling_runtime.stop(root)


def main():
    claude = os.environ["CLAUDE_CODEX_TEST_BIN"]
    bundle, binary = (Path(arg).resolve() for arg in sys.argv[1:])
    Origin.release.set()
    with ThreadingHTTPServer(("127.0.0.1", 0), Origin) as server:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            with smoke.FixtureDirectory(prefix="harnesslift-modes-") as directory:
                exercise(Path(directory), bundle, binary, server.server_port, claude)
        finally:
            server.shutdown()
            worker.join(timeout=5)
    print(json.dumps({"synthetic_only": True, "persistent_budget": "pass", "ultra_base": "pass",
                      "catalog_matches": "pass", "unsupported_mode_blocked": "pass", "workflow_context": "pass", "plain_launch": "pass", "isolated_scopes": "pass"}))


if __name__ == "__main__":
    main()
