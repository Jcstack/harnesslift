"""Renewal must preserve both the selected workspace and the human identity."""

from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import accounts
import api_profile
import rolling_runtime
from test_accounts import tokens


class BridgeLoginTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        accounts.private_directory(self.root / "auth")
        self.original = {**accounts.token_record(tokens("team", "person-a")), "disabled": False, "priority": 7}
        self.fresh = {**accounts.token_record(tokens("team", "person-a")),
                      "access_token": "synthetic-renewed-access", "refresh_token": "synthetic-renewed-refresh"}
        self.active = self.root / "auth" / "selected.json"
        api_profile.write_private(self.active, json.dumps(self.original))
        self.calls = []
        owner = self
        class Manager:
            state = {"pid": 10, "port": 1234}
            key = "fixture"
            def files(self):
                return [{"name": owner.active.name, "disabled": False}]
            def call(self, method, resource, record):
                owner.calls.append((method, resource))
                api_profile.write_private(owner.active, json.dumps(record))
                return {"status": "ok"}
        self.manager = Manager()
        patcher = patch.object(accounts, "Management", return_value=self.manager)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_renewal_replaces_only_selected_grant_with_verified_identity(self):
        with patch.object(accounts, "oauth_grant", return_value=self.fresh) as login, redirect_stdout(io.StringIO()) as output:
            self.assertEqual(accounts.main(["reauth"], root=self.root), 0)
        login.assert_called_once_with(same_owner=True)
        self.assertEqual(self.calls, [("POST", "auth-files?name=selected.json")])
        result = accounts.private_json(self.active)
        self.assertEqual(result["priority"], 7)
        self.assertEqual(result["refresh_token"], self.fresh["refresh_token"])
        self.assertFalse(result["disabled"])
        self.assertNotIn("synthetic", output.getvalue())
        self.assertFalse(list((self.root / "accounts").glob("*.pending")))

    def test_local_status_is_read_only_specific_and_redacted(self):
        for extra, expected in (
            ({"status": "active", "unavailable": False}, "locally_active"),
            ({"status": "error", "status_message": "unauthorized"}, "login_rejected"),
            ({"unavailable": True, "status_message": "token_invalidated"}, "login_rejected"),
            ({"status": "error", "status_message": "503 unauthorized: PRIVATE"}, "unavailable"),
            ({"status": "error", "quota": {"exceeded": True}, "status_message": "quota"}, "quota_limited"),
            ({"disabled": True}, "no_selection"), ({}, "unknown"),
        ):
            row = {"name": "PRIVATE", "disabled": False, "email": "PRIVATE", **extra}
            with self.subTest(expected=expected), patch.object(self.manager, "files", return_value=[row]), \
                    patch.object(accounts, "local_accounts", side_effect=AssertionError), \
                    patch.object(accounts, "oauth_grant", side_effect=AssertionError), \
                    redirect_stdout(io.StringIO()) as output:
                self.assertEqual(accounts.main(["status"], root=self.root), 0)
                report = json.loads(output.getvalue())
                self.assertEqual(report["status"], expected)
                self.assertFalse(report["inference_checked"])
                self.assertNotIn("PRIVATE", output.getvalue())
        with patch.object(self.manager, "files", return_value=[{}, {}]):
            self.assertEqual(accounts.account_status(self.root)["status"], "ambiguous_selection")
        self.assertFalse((self.root / "accounts").exists())
        (self.root / "accounts").mkdir(mode=0o700)
        (self.root / "accounts" / "refresh-fixture.pending").touch()
        self.assertEqual(accounts.account_status(self.root)["status"], "recovery_pending")
        self.assertEqual(self.calls, [])

    def test_rejects_other_person_or_workspace(self):
        for workspace, person in (("team", "person-b"), ("other", "person-a"), ("team", None)):
            fresh = accounts.token_record(tokens(workspace, person))
            with patch.object(accounts, "oauth_grant", return_value=fresh), self.assertRaisesRegex(RuntimeError, "different"):
                accounts.reauthorize(self.root)
        self.assertEqual(self.calls, [])
        self.assertEqual(accounts.private_json(self.active), self.original)

    def test_browser_wait_does_not_lock_or_overwrite_concurrent_refresh(self):
        def login(**kwargs):
            with accounts.switch_lock(self.root):
                api_profile.write_private(self.active, json.dumps({**self.original, "refresh_token": "rotated"}))
            return self.fresh
        with patch.object(accounts, "oauth_grant", side_effect=login), self.assertRaisesRegex(RuntimeError, "changed"):
            accounts.reauthorize(self.root)
        self.assertEqual(self.calls, [])
        self.assertEqual(accounts.private_json(self.active)["refresh_token"], "rotated")

    def test_network_ambiguity_leaves_recoverable_private_checkpoint(self):
        with patch.object(accounts, "oauth_grant", return_value=self.fresh), \
                patch.object(self.manager, "call", side_effect=RuntimeError("private failure")), \
                self.assertRaisesRegex(RuntimeError, "account recover"):
            accounts.reauthorize(self.root)
        pending, = (self.root / "accounts").glob("refresh-*.pending")
        self.assertEqual(accounts.private_json(pending)["record"]["refresh_token"], self.fresh["refresh_token"])
        with redirect_stdout(io.StringIO()):
            accounts.recover_account(self.root)
        self.assertFalse(pending.exists())
        self.assertEqual(accounts.private_json(self.active)["refresh_token"], self.fresh["refresh_token"])

    def test_inflight_request_or_existing_journal_preserves_the_owner(self):
        with patch.object(accounts, "oauth_grant", return_value=self.fresh), \
                patch.object(rolling_runtime, "state", return_value={"pid": 20}), \
                patch.object(rolling_runtime, "endpoint_status", return_value={"active": {"generation": 1}}), \
                self.assertRaisesRegex(RuntimeError, "active bridge requests"):
            accounts.reauthorize(self.root)
        (self.root / "accounts" / "switch.pending").touch()
        with patch.object(accounts, "oauth_grant") as login, self.assertRaisesRegex(RuntimeError, "pending"):
            accounts.reauthorize(self.root)
        login.assert_not_called()
        self.assertEqual(self.calls, [])
