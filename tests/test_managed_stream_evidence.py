"""Verify Windows handoff failure evidence without a real listener or model."""

from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import smoke_managed_runtime as smoke


class ManagedStreamEvidenceTests(unittest.TestCase):
    def test_fault_metadata_is_bounded_and_failure_propagates_without_replay(self):
        state = {"port": 1, "pid": 11, "current": "new",
                 "generations": {"new": {"port": 2, "pid": 12}}}
        origin = {"port": 3, "pid": 13}
        snapshots = [
            {"transport_failures": {"origin.dial": 2}},
            {"transport_failures": {"origin.dial": 3, "origin.identity": 1, "sensitive": 5}},
        ]
        events = io.StringIO()
        with patch.object(smoke.rolling_runtime, "endpoint_status", side_effect=snapshots), \
                patch.object(smoke.launcher, "listener_pids", side_effect=[{11}, set(), {13}]), \
                patch.object(smoke, "stream", side_effect=RuntimeError("HTTP 502")) as stream, \
                redirect_stdout(events), self.assertRaisesRegex(RuntimeError, "HTTP 502"):
            smoke.cache_after_drain(Path("."), state, origin, {"input": "sensitive"}, "secret", None, 8)
        stream.assert_called_once()
        self.assertNotIn("secret", events.getvalue())
        self.assertNotIn("sensitive", events.getvalue())
        report = json.loads(events.getvalue())
        self.assertEqual(report["transport_delta"], {"origin.dial": 1, "origin.identity": 1})
        self.assertEqual(report["origin_delta"], 0)
        self.assertTrue(report["ingress_listener_matches"])
        self.assertFalse(report["translator_listener_matches"])
        self.assertTrue(report["origin_listener_matches"])
