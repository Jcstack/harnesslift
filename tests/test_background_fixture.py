"""Regression checks for the isolated warm supervisor, without an account."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import uuid

from smoke_managed_runtime import background_command, background_labels, reply_status


class BackgroundFixtureTests(unittest.TestCase):
    def test_cli_logs_survive_a_non_utf8_system_locale(self):
        marker = "“test”"
        with self.assertRaises(UnicodeDecodeError):
            marker.encode().decode("cp1252")
        with tempfile.TemporaryDirectory() as temp:
            command = [sys.executable, "-I", "-c",
                       f"import sys; sys.stdout.buffer.write({marker.encode()!r})"]
            self.assertEqual(background_command(command, temp, os.environ).decode("utf-8"), marker)
        self.assertEqual(background_labels("“TLS” 127.0.0.1:1/"), {"tls", "refused_endpoint"})
        self.assertEqual(background_labels("127.0.0.1:12345/"), set())

    def test_diagnostics_never_include_output_or_paths(self):
        failure = subprocess.CompletedProcess([], 1, b"private diagnostic \xff", b"private workspace")
        with patch.object(subprocess, "run", return_value=failure) as run:
            with self.assertRaises(RuntimeError) as raised:
                background_command(["private", "logs"], "private path", {})
        self.assertNotIn("private", str(raised.exception))
        self.assertIn("workspace", str(raised.exception))
        self.assertNotIn("text", run.call_args.kwargs)
        self.assertNotIn("encoding", run.call_args.kwargs)

    def test_reply_belongs_to_the_expected_session_and_role(self):
        sid = str(uuid.uuid4())
        with tempfile.TemporaryDirectory() as temp:
            config = Path(temp)
            path = config / "projects" / "owned" / (sid + ".jsonl")
            path.parent.mkdir(parents=True)
            self.assertEqual(reply_status(config, "*"), "missing_session")
            row = {"type": "user", "message": {"content": [{"type": "text", "text": "FIXTURE"}]}}
            path.write_text(json.dumps(row) + "\n", encoding="utf-8")
            self.assertEqual(reply_status(config, sid), "no_reply")
            row["type"] = "assistant"
            reply = json.dumps(row).encode()
            path.write_bytes(reply[:-1])
            self.assertEqual(reply_status(config, sid), "partial_record")
            path.write_bytes(reply + b"\r\n")
            self.assertEqual(reply_status(config, sid), "reply")
            self.assertEqual(reply_status(config, str(uuid.uuid4())), "missing_transcript")
            other = config / "projects" / "other" / path.name
            other.parent.mkdir()
            other.write_bytes(reply)
            with self.assertRaisesRegex(RuntimeError, "Ambiguous"):
                reply_status(config, sid)
