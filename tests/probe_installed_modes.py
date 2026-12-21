"""Use the installed commands and catalog helper with an owned loopback origin.

No operator installation, external account, shell profile or browser is used.
Only the test owns the mock management listener and its temporary installation.
"""

from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import threading

from claude_fixture import isolated_environment
from codex_stream_fixture import temporary_codex_translator
from probe_reasoning_modes import ASTRA, SOL, Origin
from smoke_api_contract import rich_catalog
import smoke_managed_runtime as smoke

import accounts
import api_profile
import process_identity
import quota_recovery
import rolling_runtime
import runtime_bundle

SOURCE = Path(__file__).resolve().parents[1]


class Endpoint(Origin):
    def do_GET(self):
        management = self.path.startswith("/v0/management/")
        key = self.server.management if management else "a" * 64
        if self.headers.get("Authorization") != "Bearer " + key:
            self.send_error(401)
            return
        if self.path == "/v0/management/auth-files/models?name=fixture.json":
            self.server.registration_reads += 1
            if self.server.registration_reads == 2:
                self.server.catalog = self.server.all_rows
        models = [{"id": row["slug"]} for row in self.server.catalog]
        if self.path == "/v1/models":
            response = {"data": models}
        elif self.path == "/v1/models?client_version=cpa":
            response = {"models": self.server.catalog}
        elif self.path == "/v0/management/auth-files":
            response = {"files": [{"provider": "codex", "name": "fixture.json", "disabled": False,
                                   "status": "active", "unavailable": False}]}
        elif self.path == "/v0/management/auth-files/models?name=fixture.json":
            response = {"models": models}
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(response).encode())

    def do_POST(self):
        if self.path != "/v1/responses":
            self.send_error(404)
            return
        super().do_POST()


def exercise(parent: Path, bundle: Path, server: ThreadingHTTPServer):
    root = parent / "installed bridge"
    commands = root / "bin" if os.name == "nt" else parent / "commands"
    command = commands / ("harnesslift.cmd" if os.name == "nt" else "harnesslift")
    work = parent / "work"
    work.mkdir(mode=0o700)
    client = parent / "client"
    client.mkdir(mode=0o700)
    env = isolated_environment(parent)
    env.update(CLAUDE_CODEX_PYTHON_BIN=sys.executable, CLAUDE_CONFIG_DIR=str(client),
               CLAUDE_CODEX_CLAUDE_BIN=os.environ["CLAUDE_CODEX_TEST_BIN"],
               CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1", DISABLE_TELEMETRY="1",
               CLAUDE_CODEX_STATUSLINE_ADAPTER="0", CLAUDE_CODEX_PDF_GUARD="0",
               CLAUDE_CODE_MAX_RETRIES="0", HTTP_PROXY="http://127.0.0.1:9",
               HTTPS_PROXY="http://127.0.0.1:9", NO_PROXY="127.0.0.1,localhost")
    subprocess.run([sys.executable, "install.py", "--root", root, "--bin-dir", commands, "--runtime-bundle", bundle],
                   cwd=SOURCE, stdin=subprocess.DEVNULL, timeout=240, capture_output=True, env=env, check=True)
    binary = root / "bin" / ("cli-proxy-api.exe" if os.name == "nt" else "cli-proxy-api")
    with temporary_codex_translator(binary, server.server_port, model=ASTRA, additional_models=(SOL,)) as (port, key, _):
        server.catalog = [row for row in rich_catalog(port, key)["models"] if row["slug"] in (ASTRA, SOL)]
    assert len(server.catalog) == 2
    server.all_rows = server.catalog
    server.registration_reads = 0
    runtime = root / "runtime"
    runtime_bundle.private_dir(runtime)
    session = runtime / "session-synthetic"
    runtime_bundle.private_dir(session)
    for name, contents in (("config.yaml", "synthetic"), ("key", "a" * 64), ("proxy.log", "")):
        api_profile.write_private(session / name, contents)
    api_profile.write_private(root / "auth" / "fixture.json", json.dumps({
        "type": "codex", "account_id": "fixture-only", "email": "fixture@example.invalid", "disabled": False}))
    rolling_runtime.write(runtime / "service.json", {"process_identity": process_identity.stamp(os.getpid()),
                           "pid": os.getpid(), "port": server.server_port, "session": session.name})
    server.management = accounts.Management(root).key

    def invoke(*args, ok=True):
        result = subprocess.run([command, *args], cwd=work, env=env, stdin=subprocess.DEVNULL,
                                timeout=120, capture_output=True)
        if (result.returncode == 0) != ok:
            raise RuntimeError(f"Installed command returned unexpected status {result.returncode}. Output withheld")
        return result

    Origin.release.set()
    scopes = set()
    try:
        # Keep the private watcher from doing anything outside this mock. The
        # shell wrapper, account selection and discovery run without patches.
        with quota_recovery.monitor_lock(root / "runtime-quota") as owned:
            assert owned
            assert json.loads(invoke("account", "status").stdout)["status"] == "locally_active"
            listing = invoke("models").stdout
            assert b"persistent-advertised" in listing and b"ultra-advertised-base=xhigh" in listing
            # The origin can add a row between initial discovery and backend
            # publication. Exercise that exact sequence on the first launch.
            server.catalog = [row for row in server.all_rows if row["slug"] == ASTRA]
            for flags, model, expected in (
                    (["--persistence"], ASTRA, None), (["--effort", "ultra"], SOL, "xhigh"),
                    (["--model", ASTRA, "--ultra"], ASTRA, "xhigh"),
                    (["--model", SOL, "--effort", "max"], SOL, "max"), (["--effort=persistent"], ASTRA, None)):
                smoke.MODEL = model
                cursor = len(Origin.requests)
                reads = server.registration_reads
                controls = ["--restricted"]
                if expected == "xhigh":
                    controls.extend(["--tools", "Agent,Workflow,Read"])
                result = invoke(*flags, *controls, "--strict-mcp-config", "--mcp-config",
                                '{"mcpServers":{}}', "--permission-mode", "dontAsk",
                                "--output-format", "json", "-p", "synthetic-mode-prompt")
                assert b"FIXTURE" in result.stdout
                assert server.registration_reads - reads >= (4 if reads == 0 else 2)
                assert len(server.catalog) == 2
                matches = [(req, headers) for req, headers in zip(Origin.requests[cursor:], Origin.records[cursor:])
                           if "synthetic-mode-prompt" in json.dumps(req["input"])]
                assert len(matches) == 1, "Expected one main turn"
                body, (marker, scope) = matches[0]
                reasoning = body.get("reasoning", {})
                assert body["model"] == model and reasoning.get("effort") == expected and marker is None
                context = json.dumps([body.get("instructions"), body["input"]]).lower()
                assert ("ultracode" in context) == (expected == "xhigh")
                persistent = expected is None
                assert bool(reasoning.get("experimental", {}).get("persistent")) == persistent
                assert sum(tool.get("type") == "clock" for tool in body.get("tools", [])) == int(persistent)
                if persistent:
                    assert reasoning["experimental"]["persistent"]["deadline"] == "24h"
                    assert scope and scope not in scopes
                    scopes.add(scope)
            rejected = (["--model", SOL, "--persistent"], ["--ultra", "--persistent"],
                        ["--ultra", "--tools", ""], ["api", "--persistent"],
                        ["--ultra", "--tools", "Agent,Read"],
                        ["--ultra", "--settings", '{"env":{"CLAUDE_CODE_DISABLE_WORKFLOWS":"1"}}'])
            for flags in rejected:
                before = len(Origin.requests)
                result = invoke(*flags, ok=False)
                assert b"Bridge failed" in result.stderr and len(Origin.requests) == before
            # The client can keep Agent and xhigh while dropping Workflow.
            # Exercise the actual Messages guard with settings the launcher
            # does not own. No prompt inspection or permission overrides.
            smoke.MODEL = SOL
            disabled = (["--restricted"], ["--setting-sources", "user"],
                        ["--setting-sources", "", "--settings", '{"permissions":{"deny":["Workflow"]}}'])
            policy = client / "settings.json"
            policy.write_text('{"disableWorkflows":true}', encoding="utf-8")
            for flags in disabled:
                cursor = len(Origin.requests)
                result = invoke("--ultra", *flags, "--strict-mcp-config", "--mcp-config",
                                '{"mcpServers":{}}', "--permission-mode", "dontAsk",
                                "--output-format", "json", "-p", "blocked-workflow-fixture", ok=False)
                assert b"both Agent and Workflow" in result.stdout + result.stderr
                assert all("blocked-workflow-fixture" not in json.dumps(req["input"])
                           for req in Origin.requests[cursor:])
                assert json.loads(policy.read_bytes())["disableWorkflows"] is True
            return len(rejected), len(disabled)
    finally:
        if rolling_runtime.state(root):
            rolling_runtime.stop(root)


def main():
    bundle = Path(sys.argv[1]).resolve()
    runtime_bundle.verify(bundle)
    with smoke.FixtureDirectory(prefix="harnesslift-command-") as temp, \
            ThreadingHTTPServer(("127.0.0.1", 0), Endpoint) as server:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            rejected, disabled = exercise(Path(temp).resolve(), bundle, server)
        finally:
            server.shutdown()
            worker.join(timeout=5)
    print(json.dumps({"synthetic_only": True, "installed_command_checks": 5,
                      "catalog_expansion_before_inference": True, "launcher_refusals": rejected,
                      "workflow_policy_refusals": disabled, "refused_before_inference": rejected + disabled}))


if __name__ == "__main__":
    main()
