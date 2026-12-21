"""Keep the November acceptance criteria addressable when their status changes."""

from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]


class PlanCoverageTests(unittest.TestCase):
    def test_open_baseline_has_unique_ids_evidence_and_consistent_completion(self):
        ids = [f"P{priority}.{i:02d}" for priority, count in enumerate((18, 10, 18, 6, 5, 12))
               for i in range(1, count + 1)]
        plan = (ROOT / "PLAN.md").read_text(encoding="utf-8")
        ledger = (ROOT / "PLAN_COVERAGE.md").read_text(encoding="utf-8")
        records = re.findall(r"^- \[([ x])\] .+?<!-- (P\d\.\d{2}) -->$", plan, re.M)
        self.assertEqual([key for _, key in records], ids)
        evidence = re.findall(
            r"^\| \[(P\d\.\d{2})\]\(https://github.com/Jcstack/harnesslift/blob/[a-f0-9]{40}/PLAN.md#L\d+\)"
            r" \| (\w+) \| ([^|]+) \| ([^|]+) \|$", ledger, re.M)
        self.assertEqual([key for key, *_ in evidence], ids)
        for (done, _), (key, status, links, explanation) in zip(records, evidence):
            with self.subTest(item=key):
                self.assertIn(status, {"Partial", "Verified", "Blocked", "Unknown", "Recurring"})
                self.assertEqual(done == "x", status == "Verified")
                self.assertGreater(len(explanation.split()), 8)
                files = re.findall(r"\]\(([^)]+)\)", links)
                self.assertTrue(files)
                for name in files:
                    path = (ROOT / name).resolve()
                    self.assertTrue(path.is_relative_to(ROOT) and path.is_file(), name)

    def test_private_runtime_records_stay_outside_source_allowlist(self):
        rules = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
        self.assertEqual(next(line for line in rules if line and not line.startswith("#")), "*")
        private = ("controllers/", "runtime/", "runtime-managed/", "runtime-api/", "auth/", "accounts/",
                   "runtime-quota/", "controller-selected.json", "runtime-selected.json", "origin-version.json")
        self.assertFalse(any(line.startswith("!" + entry) for entry in private for line in rules))
