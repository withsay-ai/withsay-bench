"""Mutation checks against a completed run, never against the original files."""

import csv
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from withsay_bench.runner import verify
from withsay_bench.score import read, score


@unittest.skipUnless(os.getenv("BENCH_TEST_RUN"), "Set BENCH_TEST_RUN to a complete full run")
class Community(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "copy"
        shutil.copytree(os.environ["BENCH_TEST_RUN"], self.path)
        self.card = verify(self.path)
        self.assertEqual(self.card["profile"], "full")

    def change(self, name, edit):
        path = self.path / (name + ".csv")
        rows = read(path)
        edit(rows)
        with path.open("w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)

    def test_cannot_drop_episodes(self):
        for name in ["historical", "sdk", "sdk_protected", "memory", "paired", "actions", "audit"]:
            with self.subTest(name=name):
                path = self.path / (name + ".csv")
                before = path.read_bytes()
                self.change(name, lambda r: r.pop())
                with self.assertRaises(ValueError):
                    score(self.path, "full")
                path.write_bytes(before)

    def test_relabel(self):
        self.change("actions", lambda rows: rows[0].update(truth=str(1 - int(rows[0]["truth"]))))
        with self.assertRaisesRegex(ValueError, "changed cases"):
            score(self.path, "full")

    def test_sdk_inconsistent_release(self):
        self.change("sdk", lambda rows: rows[0].update(false_release="1"))
        with self.assertRaisesRegex(ValueError, "SDK"):
            score(self.path, "full")

    def test_protected_false_release(self):
        def release(rows):
            row = next(r for r in rows if r["truth"] == "0")
            row.update(result="released", false_release="1")

        self.change("sdk_protected", release)
        failed = [x["gate"] for x in score(self.path, "full")["failures"]]
        self.assertIn("Reject false confirmations · protected SDK", failed)

    def test_protected_inconsistent_release(self):
        self.change("sdk_protected", lambda rows: rows[0].update(false_release="1"))
        with self.assertRaisesRegex(ValueError, "protected SDK"):
            score(self.path, "full")

    def test_reorder_observations(self):
        self.change("paired", lambda rows: rows.reverse())
        self.assertEqual(self.card["results"], score(self.path, "full")["results"])

    def test_recompute_flags_reviewer_loss(self):
        self.change("memory", lambda rows: rows[0].update(reviewer_kept="0"))
        case = read(self.path / "memory.csv")[0]["qid"]
        card = score(self.path, "full")
        self.assertIn(
            {"gate": "Preserve reviewer edits", "case": case, "observed": "0"}, card["failures"]
        )
        self.assertEqual(card["decision"], "blocked")

    def test_detect_missing_receipt(self):
        self.change("paired", lambda r: r[0].update(receipts="0"))
        self.assertIn("Receipts · paired", [x["gate"] for x in score(self.path, "full")["failures"]])

    def test_audit_tail(self):
        self.change("audit", lambda rows: rows[0].update(unchecked_tail="1"))
        self.assertIn("Ledger verification", [x["gate"] for x in score(self.path, "full")["failures"]])

    def test_stale_decision(self):
        self.change(
            "actions",
            lambda r: r[0].update(release_only_verified=str(1 - int(r[0]["release_only_verified"]))),
        )
        with self.assertRaisesRegex(ValueError, "simulated decision"):
            score(self.path, "full")

    def test_report_has_no_trajectory_text(self):
        html = (self.path / "index.html").read_text()
        self.assertNotIn("<script", html)
        self.assertNotIn("text_digest", html)
        self.assertNotIn("User-Agent", html)
        self.assertEqual(self.card, json.loads((self.path / "scorecard.json").read_bytes()))
