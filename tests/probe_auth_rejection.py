"""Check that a rejected Codex login does not cause a 503 retry loop."""

from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.request

from codex_stream_fixture import temporary_codex_translator
from claude_fixture import isolated_environment


class FakeOrigin(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def do_POST(self):
        request = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        self.server.requests += 1
        if b"synthetic-login-rejection" in request:
            self.server.main_attempts += 1
        message = ("auth_unavailable: no auth available (provider=codex, model=fixture; last upstream error: "
                   "unauthorized: token: PRIVATE_FIXTURE. Please log in again.)")
        self.send_response(503)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps({"error": {"type": "server_error", "message": message}}).encode())


def native_client(origin, port, key):
    model = "gpt-6.1-sol"
    with tempfile.TemporaryDirectory(prefix="harnesslift-login-denied-") as temp:
        work = Path(temp).resolve()
        settings = work / "settings.json"
        settings.write_text(json.dumps({"modelPicker": {"options": [
            {"model": model, "label": "Fixture", "behavesAs": "claude-sonnet-5-5"}],
            "replaceBuiltInOptions": True}}), encoding="utf-8")
        env = isolated_environment(work)
        env.update(CLAUDE_CONFIG_DIR=str(work / "config"), ANTHROPIC_BASE_URL=f"http://127.0.0.1:{port}",
                   ANTHROPIC_AUTH_TOKEN=key, ANTHROPIC_DEFAULT_SONNET_MODEL=model, ANTHROPIC_DEFAULT_HAIKU_MODEL=model,
                   CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1", DISABLE_TELEMETRY="1")
        command = [os.environ["CLAUDE_CODEX_TEST_BIN"], "--restricted", "--strict-mcp-config", "--mcp-config",
                   '{"mcpServers":{}}', "--settings", str(settings), "--permission-mode", "dontAsk",
                   "--tools", "", "--model", model, "--output-format", "json", "-p", "synthetic-login-rejection"]
        result = subprocess.run(command, cwd=work, env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=45)
        message = json.loads(result.stdout)
        assert result.returncode and message.get("is_error"), "Login rejection appeared successful"
        assert b"PRIVATE_FIXTURE" not in result.stdout + result.stderr
        assert "account reauth" in str(message.get("result", "")), "Client did not show the recovery command"
        assert origin.main_attempts == 1, "Claude retried a terminal login error"


def main():
    binary = Path(sys.argv[1]).resolve()
    with ThreadingHTTPServer(("127.0.0.1", 0), FakeOrigin) as origin:
        origin.requests = 0
        origin.main_attempts = 0
        worker = threading.Thread(target=origin.serve_forever, daemon=True)
        worker.start()
        try:
            for two in (False, True):
                with ExitStack() as stack:
                    port, key = origin.server_port, "fixture-upstream"
                    if two:
                        port, key, _ = stack.enter_context(temporary_codex_translator(
                            binary, port, managed_policy=True, request_retries=2, second_credential=True))
                    port, key, _ = stack.enter_context(temporary_codex_translator(
                        binary, port, upstream_prefix="/v1" if two else "", upstream_key=key, managed_policy=True))
                    for stream in (False, True):
                        payload = {"model": "gpt-6.1-sol", "max_tokens": 32, "stream": stream,
                                   "messages": [{"role": "user", "content": "synthetic"}]}
                        before = origin.requests
                        request = urllib.request.Request(f"http://127.0.0.1:{port}/v1/messages",
                            data=json.dumps(payload).encode(), headers={"Authorization": "Bearer " + key,
                                "Content-Type": "application/json", "anthropic-version": "2023-06-01"})
                        try:
                            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                            opener.open(request, timeout=15).close()
                            raise AssertionError("A login rejection appeared successful")
                        except urllib.error.HTTPError as err:
                            with err:
                                body = err.read(8192)
                                assert err.status == 503 and err.headers.get("x-should-retry") == "false"
                                assert b"account reauth" in body and b"PRIVATE_FIXTURE" not in body
                        assert origin.requests == before + 1, "A terminal login rejection was replayed"
                    if two and os.environ.get("CLAUDE_CODEX_TEST_BIN"):
                        native_client(origin, port, key)
        finally:
            origin.shutdown()
            worker.join(timeout=5)
    print(json.dumps({"synthetic_only": True, "single_attempt": True, "recovery_hint": True,
                      "one_and_two_layers": True, "private_detail_removed": True,
                      "native_main_attempts": origin.main_attempts}))


if __name__ == "__main__":
    main()
