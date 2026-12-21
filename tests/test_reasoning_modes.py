"""Regression tests for catalog-driven modes and API metadata. No accounts."""

from datetime import datetime, timezone
from contextlib import redirect_stderr
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import api_profile
import bridge_models
import launcher
import reasoning_modes as modes
import runtime_bundle


MODEL = "gpt-6.3-astra"
ROW = {"context_window": 872000, "input_modalities": ["text", "image"],
       "supports_search_tool": True, "multi_agent_reasoning_effort": "xhigh",
       "supported_reasoning_levels": [{"effort": x} for x in (*modes.BASE_EFFORTS, "ultra", "persistent")]}


class ModeTests(unittest.TestCase):
    def test_modes_accept_each_spelling_and_preserve_literals(self):
        for spelling in (["--persistent"], ["--persistence"], ["--effort=persistent"],
                         ["--effort", "persistence"], ["--ultra"], ["--effort", "ultra"]):
            with self.subTest(spelling=spelling):
                which = "ultra" if "ultra" in spelling[-1] else "persistent"
                mode, args = modes.extract([*spelling, "-p", "fixture", "--", "--ultra", "--persistent"])
                self.assertEqual(mode, which)
                self.assertEqual(args, ["-p", "fixture", "--", "--ultra", "--persistent"])
        for args in (["--effort", "ultracode"], ["--effort=low"], ["--", "--ultra"]):
            self.assertEqual(modes.extract(args), (None, args))
        flags = ["--ultra", "--settings", '{"model":"gpt-6.3-astra"}']
        self.assertEqual(launcher.extract_launch_settings(flags), ({"model": MODEL}, ["--ultra"]))

    def test_mode_conflicts_rejected_before_starting_services(self):
        for args in (["--ultra", "--persistent"], ["--ultra", "--effort", "high"],
                     ["--effort=low", "--effort=persistent"], ["--effort", "--persistent"],
                     ["--persistent", "--persistent"]):
            with self.assertRaises(ValueError):
                modes.extract(args)
        for mode in ("persistent", "ultra"):
            for route, controls in (("api", {}), ("subscription", {"ultracode": True}),
                                    ("subscription", {"effortLevel": "high"}),
                                    ("subscription", {"env": {"CLAUDE_CODE_EFFORT_LEVEL": "low"}})):
                with self.assertRaises(ValueError):
                    modes.check_controls(mode, route, controls, [])
        with patch.object(launcher, "ensure_service") as ensure, self.assertRaises(ValueError):
            launcher.run_session("claude", "sol", ["--persistent"], "unused", "api")
        ensure.assert_not_called()
        for flags in (["--bare"], ["--tools", ""], ["--tools=Read,Write"], ["--tools", "Read", "Agent"],
                      ["--tools=Workflow"], ["--tools=Agent,Task"],
                      ["--disallowedTools", "Agent"], ["--disallowed-tools=Read,Workflow"]):
            with self.subTest(flags=flags), self.assertRaises(ValueError):
                modes.check_controls("ultra", "subscription", {}, flags)
        for flags in (["--tools=default"], ["--tools", "Read", "Agent", "Workflow"],
                      ["--tools=Workflow,Agent"], ["--", "--bare"]):
            modes.check_controls("ultra", "subscription", {}, flags)

    def test_workflow_policy_has_priority_and_only_affects_ultra(self):
        for key in ("CLAUDE_CODE_DISABLE_WORKFLOWS", "CLAUDE_CODE_SIMPLE"):
            for value in ("1", "true", "YES", "on"):
                with self.subTest(key=key, value=value), patch.dict(os.environ, {key: value}, clear=True), \
                        patch.object(launcher, "ensure_service") as ensure, \
                        patch.object(modes, "require_client") as require_client:
                    with self.assertRaisesRegex(ValueError, "workflows"):
                        launcher.run_session("claude", "sol", ["--ultra"], "unused")
                    ensure.assert_not_called()
                    require_client.assert_not_called()
                    self.assertEqual(os.environ[key], value)
                    modes.check_controls("persistent", "subscription", {}, [])
            with patch.dict(os.environ, {key: "0"}, clear=True):
                modes.check_controls("ultra", "subscription", {"env": {key: "false"}}, [])
                with self.assertRaisesRegex(ValueError, "workflows"):
                    modes.check_controls("ultra", "subscription", {"env": {key: "1"}}, [])
        with self.assertRaisesRegex(ValueError, "workflows"):
            modes.check_controls("ultra", "subscription", {"disableWorkflows": True}, [])

    def test_catalog_roundtrip_uses_only_known_wire_levels(self):
        snapshot = bridge_models.catalog_snapshot({MODEL: ROW})
        self.assertEqual(snapshot[MODEL]["multi_agent_reasoning_effort"], "xhigh")
        old = {"permissions": {"deny": ["Bash"]}}
        settings, arguments = modes.mode_settings("ultra", MODEL, snapshot[MODEL], old)
        self.assertEqual(settings, {**old, "ultracode": True})
        self.assertEqual(arguments, ["--effort", "xhigh"])
        self.assertNotIn("ultracode", old)
        self.assertEqual(modes.mode_settings("persistent", MODEL, snapshot[MODEL], None),
                         ({"ultracode": False}, []))
        for base in ("unknown", "persistent", "ultra", ["max"], None, "xhigh\nmodel"):
            with self.subTest(base=base), self.assertRaises(ValueError):
                modes.mode_settings("ultra", MODEL, {**ROW, "multi_agent_reasoning_effort": base}, None)
        with self.assertRaises(ValueError):
            modes.mode_settings("persistent", "gpt-6.2-sol", ROW, None)
        with self.assertRaises(ValueError):
            modes.mode_settings("persistent", MODEL, {**ROW, "supported_reasoning_levels": []}, None)
        self.assertFalse(bridge_models.eligible({"supported_reasoning_levels": [{"effort": []}]}))

    def test_per_launch_marker_cannot_leak_to_plain_launches(self):
        values = {"ANTHROPIC_CUSTOM_HEADERS": "Keep: ok\nx-harnesslift-persistent: spoof"}
        modes.apply_headers(values, "persistent")
        first = values["ANTHROPIC_CUSTOM_HEADERS"]
        self.assertRegex(first, r"^Keep: ok\nX-HarnessLift-Persistent: v1-[a-f0-9]{32}$")
        modes.apply_headers(values, "persistent")
        self.assertNotEqual(first, values["ANTHROPIC_CUSTOM_HEADERS"])
        with patch.dict(os.environ, values, clear=True):
            plain = launcher.claude_environment(1111, "fixture", MODEL)
        self.assertEqual(plain["ANTHROPIC_CUSTOM_HEADERS"], "Keep: ok")

    def test_no_persistent_on_unverified_or_old_origin(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            manifest = {"source": runtime_bundle.source_lock()}
            with self.assertRaises(RuntimeError):
                modes.require_mode_runtime(root, None)
            with self.assertRaises(RuntimeError):
                modes.require_mode_runtime(root, manifest)
            with self.assertRaises(RuntimeError):
                modes.require_mode_runtime(root, {"source": {"upstream": "old"}})

    def test_translator_handoff_cannot_admit_an_older_mode_guard(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            proxy = root / "fixture-proxy"
            ingress = root / "fixture-ingress"

            def install(tag, listener):
                proxy.write_bytes(tag.encode())
                ingress.write_bytes(listener)
                runtime_bundle.pack(proxy, ingress, root / tag)
                return runtime_bundle.activate(root, root / tag)

            legacy = install("legacy", b"agent-only")
            compatible = install("compatible", b"both-tools")
            current = install("current", b"both-tools")
            selection = runtime_bundle.selected(root)
            modes.require_mode_ingress(root, current, selection)
            modes.require_mode_ingress(root, compatible, selection)
            with self.assertRaisesRegex(RuntimeError, "running ingress"):
                modes.require_mode_ingress(root, legacy, selection)
            with self.assertRaises(RuntimeError):
                modes.require_mode_ingress(root, "missing", selection)

    def test_auto_cutoff_preserves_explicit_policy(self):
        before = datetime(2027, 2, 16, 17, 59, tzinfo=timezone.utc)
        after = datetime(2027, 2, 16, 18, tzinfo=timezone.utc)
        env = {}
        modes.auto_review(env, before)
        self.assertEqual(env, {"CLAUDE_CODE_AUTO_MODE_SERVER": "0"})
        for initial in ({}, {"CLAUDE_CODE_AUTO_MODE_SERVER": "1"}, {"CLAUDE_CODE_AUTO_MODE_SERVER": "0"}):
            env = dict(initial)
            with redirect_stderr(io.StringIO()) as output:
                modes.auto_review(env, after)
            self.assertEqual(env, initial)
            self.assertIn("denied", output.getvalue())

    def test_version_check_fails_closed(self):
        for output, valid in ((b"2.1.316 (Claude Code)", True), (b"2.1.353", True),
                              (b"2.1.100", False), (b"unknown", False)):
            with patch.object(modes.subprocess, "run") as execute:
                execute.return_value.stdout = output
                execute.return_value.returncode = 0
                if valid:
                    modes.require_client("claude")
                else:
                    with self.assertRaises(RuntimeError):
                        modes.require_client("claude")


class CurrentCardTests(unittest.TestCase):
    def card(self, name, effort):
        return (f"Model ID: `{name}`\n\n{effort}\n\n## Model details\n- Input modalities: text, image\n"
                "- 1,050,000 context window\n## Supported tools\n- web_search\n")

    def test_current_and_unknown_cards(self):
        fixed = "For a fixed [reasoning effort](/docs/reasoning), choose `low`, `medium`, `high`, `xhigh`, or `max`."
        none = "The API rejects requests that set reasoning effort to `none`."
        for name, effort in ((MODEL, fixed), ("gpt-6.2-astra", none), ("gpt-6.2-sol", none)):
            spec = api_profile.parse_model_markdown(name, self.card(name, effort))
            self.assertEqual(spec["context_window"], 1_050_000)
            self.assertEqual([e["effort"] for e in spec["supported_reasoning_levels"]], list(modes.BASE_EFFORTS))
        self.assertIsNone(api_profile.parse_model_markdown("gpt-9-future", self.card("gpt-9-future", none)))
        name = "gpt-6.2-sol"
        for card in (self.card(name, none + "\n`reasoning.effort` supports `low`."),
                     self.card(name, none).replace("web_search", "unknown"),
                     self.card(name, none) + "Model ID: `other`\n"):
            self.assertIsNone(api_profile.parse_model_markdown(name, card))
