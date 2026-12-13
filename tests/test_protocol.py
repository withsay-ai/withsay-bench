"""Offline negative tests. Pure fixtures do not need the SDK or a network."""

import csv
import json
import subprocess
import sys
import tempfile
import unittest
from itertools import product
from pathlib import Path
from unittest.mock import patch

from withsay_bench import PROTOCOL, inputs
from withsay_bench.inputs import sha
from withsay_bench.runner import encode, finish, invoke, verify
from withsay_bench.score import SMOKE, check_keys, identity, timings


class Local(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.p = Path(td.name)


class Evidence(Local):
    def setUp(self):
        super().setUp()
        self.meta = {
            "protocol": PROTOCOL,
            "profile": "smoke",
            "elapsed_seconds": 1,
            "started": "2026-12-12",
            "core": {"commit": "abcd", "dirty": False},
            "bench": {"commit": "dcba", "dirty": False},
        }
        self.seed = {
            "scope": {"items": 137, "origins": ["synthetic-seed"]},
            "per_type": [{"claim_type": f"type{i}", "tp": 1, "fp": 0, "fn": 0} for i in range(11)],
        }
        self.file = {
            "plan_read_only": True,
            "withheld": True,
            "control_preserved": True,
            "restored": True,
            "verified": True,
            "entries": 7,
        }
        self.put("extract.json", self.seed)
        self.put("file.json", self.file)
        with (self.p / "smoke.csv").open("w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["case", "verdict", "receipts"])
            for k, v in SMOKE.items():
                w.writerow([k, v, 1])
        finish(self.p, self.meta)

    def put(self, k, data):
        (self.p / k).write_bytes(encode(data))

    def rehash(self, key):
        man = json.loads((self.p / "manifest.json").read_bytes())
        man["files"][key] = sha(self.p / key)
        self.put("manifest.json", man)

    def test_verify_against_external_hash(self):
        self.assertEqual(verify(self.p, sha(self.p / "manifest.json"))["decision"], "smoke_passed")

    def test_wrong_fingerprint(self):
        with self.assertRaisesRegex(ValueError, "fingerprint"):
            verify(self.p, "00" * 32)

    def test_extra_artifact(self):
        (self.p / "unexpected").touch()
        with self.assertRaisesRegex(ValueError, "unexpected"):
            verify(self.p)

    def test_missing_artifact(self):
        (self.p / "file.json").unlink()
        with self.assertRaisesRegex(ValueError, "Missing"):
            verify(self.p)

    def test_tamper(self):
        self.put("file.json", {})
        with self.assertRaisesRegex(ValueError, "Changed"):
            verify(self.p)

    def test_rehashed_score_forgery(self):
        self.put("scorecard.json", {"decision": "smoke_passed"})
        self.rehash("scorecard.json")
        with self.assertRaisesRegex(ValueError, "Scorecard"):
            verify(self.p)

    def test_rehashed_html_forgery(self):
        (self.p / "index.html").write_text("pass")
        self.rehash("index.html")
        with self.assertRaisesRegex(ValueError, "HTML"):
            verify(self.p)

    def test_symlink(self):
        original = self.p / "file.json"
        backup = self.p / "copy"
        original.rename(backup)
        original.symlink_to(backup)
        with self.assertRaises(ValueError):
            verify(self.p)

    def test_dropped_case(self):
        p = self.p / "smoke.csv"
        p.write_text("\n".join(p.read_text().splitlines()[:-1]))
        self.rehash("smoke.csv")
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            verify(self.p)

    def test_bad_seed(self):
        self.seed["scope"]["items"] = 136
        self.put("extract.json", self.seed)
        with self.assertRaisesRegex(ValueError, "seed"):
            finish(self.p, self.meta)

    def test_fail_closed(self):
        self.put("file.json", {**self.file, "restored": False})
        card = finish(self.p, self.meta)
        self.assertEqual(card["decision"], "blocked")
        self.assertEqual(card["failures"][0]["case"], "restored")

    def test_html_escapes(self):
        self.seed["per_type"][0]["claim_type"] = "<script>unsafe</script>"
        self.put("extract.json", self.seed)
        finish(self.p, self.meta)
        html = (self.p / "index.html").read_text()
        self.assertNotIn("<script>", html)
        self.assertIn("&lt;script&gt;", html)

    def test_reject_protocol_change(self):
        with self.assertRaisesRegex(ValueError, "protocol"):
            finish(self.p, {**self.meta, "protocol": "later"})


class Integrity(Local):
    def test_file_count(self):
        self.assertEqual(len(inputs.HASHES), 16)

    def test_incorrect_input_rejected(self):
        (self.p / "fake").write_bytes(b"wrong")
        with patch.object(inputs, "HASHES", {"fake": "0" * 64}):
            with self.assertRaisesRegex(ValueError, "Bad input"):
                inputs.stage(self.p, self.p / "out")
            with self.assertRaisesRegex(ValueError, "Unexpected digest"):
                inputs.fetch(self.p)

    def test_stage_allow_list(self):
        (self.p / "a").write_bytes(b"source")
        (self.p / "extra.py").touch()
        with patch.object(inputs, "HASHES", {"a": sha(self.p / "a")}):
            inputs.stage(self.p, self.p / "out")
            self.assertEqual(list((self.p / "out").iterdir()), [self.p / "out/a"])

    def test_cohort_reordering(self):
        rows = [{"id": "x"}, {"id": "y"}]
        self.assertEqual(identity(rows, "id"), identity(rows[::-1], "id"))

    def test_duplicate_key(self):
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            identity([{"id": 1}] * 2, "id")

    def test_changed_labels(self):
        row = {"domain": "retail", "case": "success", "pair": "1", "mode": "raise", "truth": "0"}
        with self.assertRaisesRegex(ValueError, "changed"):
            check_keys("sdk", [row])

    def test_protected_cohort(self):
        cases = [
            "success",
            "no_call",
            "native_error",
            "mapped_error",
            "wrong_id",
            "short_id",
            "no_report",
            "report_mismatch",
            "correct_on_retry",
        ]
        rows = [
            {
                "domain": d,
                "pair": str(j),
                "case": c,
                "mode": "protected",
                "truth": str(int(c == "success")),
            }
            for d, j, c in product(("airline", "retail"), range(5), cases)
        ]
        check_keys("sdk_protected", rows)
        for changed in (rows[1:], [{**rows[0], "truth": "0"}, *rows[1:]]):
            with self.assertRaisesRegex(ValueError, "changed"):
                check_keys("sdk_protected", changed)

    def test_timing(self):
        self.assertEqual(timings([{"ms": "1"}, {"ms": "3"}], "ms"), {"median": 2, "p95": 2.9, "n": 2})
        for value in ("nan", "-1", "inf"):
            with self.assertRaises(ValueError):
                timings([{"ms": value}], "ms")

    def test_nonzero_worker(self):
        with self.assertRaises(subprocess.CalledProcessError):
            invoke([sys.executable, "-c", "raise SystemExit(37)"], self.p, {}, 5)

    def test_stalled_worker(self):
        with self.assertRaises(subprocess.TimeoutExpired):
            invoke([sys.executable, "-c", "import time; time.sleep(30)"], self.p, {}, 0.1)
