"""Tests for the benchmark tools. Standard library only: python3 -m unittest bench/test_bench.py

Tests that need a binary read WITHSAY_BIN and are skipped without it. They run it inside temporary directories.
"""

import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "scripts", "gates"))
import check  # noqa: E402
import ledgers  # noqa: E402
import run as R  # noqa: E402
import sustained  # noqa: E402

BIN = os.environ.get("WITHSAY_BIN")
QUIET = open(os.devnull, "w")
needs_bin = unittest.skipUnless(BIN and os.access(BIN, os.X_OK), "set WITHSAY_BIN to a withsay binary")


class Numbers(unittest.TestCase):
    def test_nearest_rank(self):
        xs = list(range(1, 101))
        self.assertEqual((R.pct(xs, 50), R.pct(xs, 95), R.pct(xs, 99)), (50, 95, 99))
        self.assertEqual(R.pct([7], 99), 7)
        self.assertEqual(R.pct([1, 2, 3, 4, 5], 99), 5)  # under 100 samples p99 is the largest

    def test_stats(self):
        s = R.stats([3.0, 1.0, 2.0], 2, 1)
        self.assertEqual((s["n"], s["warmup"], s["errors"], s["min_ms"], s["max_ms"], s["p50_ms"]), (3, 2, 1, 1.0, 3.0, 2.0))
        self.assertEqual(R.stats([], 2, 4), {"n": 0, "warmup": 2, "errors": 4})

    def test_plan(self):
        self.assertEqual(sustained.parse_plan("1:20,4:60"), [(1, 20), (4, 60)])


class Requests(unittest.TestCase):
    def test_witness_requests(self):
        short, long_, multi = R.witness_short(1), R.witness_long(1), R.witness_multi_claim(1)
        for r, claims in ((short, 1), (long_, 1), (multi, 12)):
            report = r["trace"]["calls"][-1]
            self.assertEqual(report["tool"], "report_completion")
            self.assertEqual(len(report["args"]["claims"]), claims)
            self.assertEqual([c["seq"] for c in r["trace"]["calls"]], list(range(len(r["trace"]["calls"]))))
        self.assertGreater(len(long_["text"]), 10000)
        self.assertGreater(len(long_["trace"]["calls"]), 100)
        self.assertNotEqual(R.witness_short(1)["context"]["session"], R.witness_short(2)["context"]["session"])

    def test_ledger_request_has_one_claim_per_call(self):
        r = ledgers.request(3, 64)
        self.assertEqual(len(r["claims"]), 64)
        self.assertEqual(len(r["trace"]["calls"]), 64)
        self.assertEqual(r["context"]["label"], "synthetic-seed")

    def test_scan_texts_hold_two_markers(self):
        texts = " ".join(R.scan_texts()).lower()
        self.assertIn(R.MARKERS[0].lower(), texts)
        self.assertIn(R.MARKERS[5].lower(), texts)


class Budgets(unittest.TestCase):
    B = {"margin_percent": 100, "floor_ms": 2, "workloads": {"w": {"p95_ms": 10.0, "p99_ms": 20.0}}}

    def run_of(self, **kw):
        w = {"n": 50, "errors": 0, "p95_ms": 10.0, "p99_ms": 20.0}
        w.update(kw)
        return {"workloads": {"w": w}}

    def test_within_margin(self):
        self.assertEqual(check.evaluate(self.run_of(p95_ms=19.0, p99_ms=39.0), self.B)[0], [])

    def test_over_margin(self):
        f, _ = check.evaluate(self.run_of(p95_ms=25.0), self.B)
        self.assertEqual(len(f), 1)
        self.assertIn("p95", f[0])

    def test_over_margin_but_inside_the_floor(self):
        b = {"margin_percent": 50, "floor_ms": 2, "workloads": {"w": {"p95_ms": 1.0, "p99_ms": 1.0}}}
        self.assertEqual(check.evaluate(self.run_of(p95_ms=2.5, p99_ms=2.5), b)[0], [])  # 150% of budget, 1.5 ms over

    def test_missing_and_errors(self):
        self.assertEqual(len(check.evaluate({"workloads": {}}, self.B)[0]), 1)
        self.assertEqual(check.evaluate({"workloads": {}}, self.B, allow_missing=True)[0], [])
        self.assertEqual(len(check.evaluate(self.run_of(errors=2), self.B)[0]), 1)

    def test_extra_workload_is_a_note(self):
        run = self.run_of()
        run["workloads"]["other"] = {"n": 3}
        f, notes = check.evaluate(run, self.B)
        self.assertEqual((f, len(notes)), ([], 1))

    def test_make_budgets(self):
        run = {"scope": {"machine": {"summary": "m"}, "binary": {"sha256": "x"}, "method": "m"},
               "workloads": {"a": {"n": 5, "errors": 0, "p50_ms": 1.0, "p95_ms": 2.0, "p99_ms": 3.0},
                             "b": {"n": 0, "skipped": "no ledger"}, "c": {"n": 4, "errors": 1, "p95_ms": 1, "p99_ms": 1, "p50_ms": 1}}}
        b = check.make_budgets(run)
        self.assertEqual(b["status"], "provisional")
        self.assertEqual(list(b["workloads"]), ["a"])
        self.assertEqual(set(b["not_measured"]), {"b", "c"})
        self.assertEqual(check.evaluate(run, b)[0], [])  # a run is within the budgets made from it

    def test_budgets_file(self):
        with open(os.path.join(HERE, "budgets.json")) as f:
            b = json.load(f)
        self.assertEqual(b["status"], "provisional")
        self.assertTrue(b["measured_on"]["machine"]["summary"])
        self.assertTrue(b["measured_on"]["binary"]["sha256"])
        self.assertGreater(b["margin_percent"], 0)
        names = set(R.DAEMON) | set(R.COMMANDS)
        self.assertEqual(set(b["workloads"]) | set(b["not_measured"]), names)  # a workload not measured says why
        for name, w in b["workloads"].items():
            self.assertEqual(w["status"], "provisional", name)
            self.assertGreater(w["n"], 0, name)
            self.assertGreaterEqual(w["p99_ms"], w["p95_ms"], name)


@needs_bin
class WithBinary(unittest.TestCase):
    def test_daemon_workloads_run(self):
        res = R.run(BIN, only={"witness_short", "scan", "unlearn_plan", "unlearn_apply"}, scale=0.01, log=QUIET)
        self.assertEqual(res["scope"]["status"], "provisional")
        for name, w in res["workloads"].items():
            self.assertGreaterEqual(w["n"], 3, name)
            self.assertEqual(w["errors"], 0, name)
            self.assertGreater(w["p50_ms"], 0, name)
        self.assertTrue(res["scope"]["machine"]["summary"])

    def test_ledger_build_and_command_workloads(self):
        import shutil
        import tempfile
        d = os.path.join(tempfile.mkdtemp(prefix="wsb-"), "led")
        try:
            m = ledgers.build(BIN, d, [70, 130], 2**30, log=QUIET)
            self.assertEqual({k: v["receipts"] for k, v in m["sets"].items()}, {"70": 70, "130": 130})
            m["sets"]["1000"] = m["sets"]["70"]
            m["sets"]["10000"] = m["sets"]["130"]
            with open(os.path.join(d, "manifest.json"), "w") as f:
                json.dump(m, f)
            res = R.run(BIN, ledgers_dir=d, only={"verify_1k", "lineage_1k", "verify_10k"}, scale=0.01, log=QUIET)
            for name in ("verify_1k", "lineage_1k", "verify_10k"):
                self.assertEqual(res["workloads"][name]["errors"], 0, res["workloads"][name])
                self.assertGreaterEqual(res["workloads"][name]["n"], 3)
        finally:
            shutil.rmtree(os.path.dirname(d), ignore_errors=True)

    def test_ledger_build_stops_at_its_limit(self):
        import shutil
        import tempfile
        d = os.path.join(tempfile.mkdtemp(prefix="wsb-"), "led")
        try:
            m = ledgers.build(BIN, d, [640, 1280], 1, log=QUIET, check_every=1)  # a limit of one byte
            self.assertIn("size limit", m["stopped"])
            self.assertEqual(m["sets"], {})
        finally:
            shutil.rmtree(os.path.dirname(d), ignore_errors=True)

    def test_sustained_sweep_is_bounded_and_the_ledger_verifies(self):
        res = sustained.sweep(BIN, [(1, 2), (2, 2)], 60, log=QUIET)
        self.assertEqual(res["stopped_by"], "plan complete")
        self.assertEqual([s["clients"] for s in res["steps"]], [1, 2])
        for s in res["steps"]:
            self.assertGreater(s["requests"], 0)
            self.assertEqual(s["errors"], 0)
            self.assertGreater(s["ledger_bytes_growth"], 0)
            self.assertGreater(s["rss_kib_peak"], 0)
        self.assertEqual(res["ledger"]["verify"]["exit"], 0)

    def test_sustained_sweep_stops_at_the_time_limit(self):
        res = sustained.sweep(BIN, [(1, 30), (2, 30)], 3, log=QUIET)
        self.assertIn("time limit", res["stopped_by"])
        self.assertLess(res["total_seconds"], 30)


if __name__ == "__main__":
    unittest.main()
