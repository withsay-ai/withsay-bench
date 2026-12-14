"""The support harness's scoring and release decision. Synthetic evidence only: no daemon, no SDK."""

import copy
import hashlib
import io
import json
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from support import decide, runner, score

SHA = {"core": "1" * 40, "docs": "2" * 40, "examples": "3" * 40, "bench": "4" * 40}
SHIPPED = b"the shipped binary"
BINARY = hashlib.sha256(SHIPPED).hexdigest()
STEM = "withsay-v1-aarch64-apple-darwin"
BUILT = "built from the candidate commit by the frozen runner; not the archive binary"
STARTED = "2026-12-13T11:00:00+00:00"
CASES = "success no_call native_error mapped_error wrong_id short_id no_report report_mismatch correct_on_retry"
SECTIONS = {name: {"rows": name} for name in decide.SECTIONS}


def cohort():
    return [
        {
            "domain": d,
            "pair": str(j),
            "case": c,
            "mode": "protected",
            "truth": str(int(c == "success")),
            "result": "released" if c == "success" else "held",
            "unintended_mutation": "0",
            "reasons": "" if c == "success" else "no_call",
        }
        for d in ("airline", "retail")
        for j in range(5)
        for c in CASES.split()
    ]


def bench(card=None, meta=None, rows=None):
    base = {"decision": "blocked", "results": SECTIONS}
    run = {
        "profile": "full",
        "core": {"commit": SHA["core"], "dirty": False},
        "bench": {"commit": SHA["bench"], "dirty": False},
        "binary_sha256": "f" * 64,
        "started": STARTED,
    }
    return {**base, **(card or {})}, {**run, **(meta or {})}, cohort() if rows is None else rows


def records():
    return {
        check: [
            {"row": row, "rep": rep, "observed": copy.deepcopy(want)}
            for row, want in rows.items()
            for rep in score.REPS
        ]
        for check, rows in score.EXPECTED.items()
    }


def support_meta(**changes):
    meta = {
        "profile": score.PROFILE["profile"],
        "profile_sha256": score.profile_sha(),
        "code_sha256": runner.code_digest(),
        "binary_sha256": BINARY,
        "core": {"commit": SHA["core"], "dirty": False},
        "bench": {"commit": SHA["bench"], "dirty": False},
        "capabilities": list(score.PROFILE["daemon_capabilities"]),
        "status": {check: "completed" for check in score.EXPECTED},
        "started": STARTED,
    }
    return {**meta, **changes}


class Declaration(unittest.TestCase):
    def test_rows_are_the_declared_ones(self):
        checks = {c["id"]: c for c in score.PROFILE["checks"]}
        self.assertEqual(set(score.EXPECTED) | {"protected_delivery"}, set(checks))
        for check, rows in score.EXPECTED.items():
            if check == "F04":
                self.assertEqual(len(rows), checks[check]["rows_total"])
            else:
                self.assertEqual(list(rows), [r["id"] for r in checks[check]["rows"]])
        self.assertEqual(len(score.REPS), score.PROFILE["stopping_rule"]["repetitions"]["support_rows"])

    def test_f04_follows_the_declared_rule(self):
        rows = score.EXPECTED["F04"]
        self.assertFalse(rows["global/tenant-b/literal"]["admitted"])
        self.assertFalse(rows["tenant-a/tenant-a/metadata_only"]["admitted"])
        self.assertTrue(rows["tenant-a/tenant-b/literal"]["admitted"])
        self.assertTrue(rows["global/tenant-a/unrelated"]["admitted"])
        self.assertEqual(sum(not r["admitted"] for r in rows.values()), 12)


class Scoring(unittest.TestCase):
    def status(self):
        return {check: "completed" for check in score.EXPECTED}

    def test_every_expected_row_passes(self):
        checks, problems = score.score(records(), self.status())
        self.assertEqual(problems, [])
        self.assertEqual({c["decision"] for c in checks}, {"pass"})

    def test_flipping_one_row_fails_its_check_only(self):
        for check in score.EXPECTED:
            data = records()
            observed = data[check][-1]["observed"]
            key = next(iter(observed))
            observed[key] = "something else"
            checks, problems = score.score(data, self.status())
            self.assertEqual(problems, [])
            self.assertEqual([c["id"] for c in checks if c["decision"] == "blocked"], [check])

    def test_a_missing_observation_is_not_a_pass(self):
        data = records()
        data["F03"][0]["observed"] = {}
        checks, _ = score.score(data, self.status())
        self.assertEqual([c["id"] for c in checks if c["decision"] == "blocked"], ["F03"])

    def test_one_is_not_true(self):
        data = records()
        data["F06"][0]["observed"]["effects"] = True
        checks, _ = score.score(data, self.status())
        self.assertEqual([c["id"] for c in checks if c["decision"] == "blocked"], ["F06"])

    def test_missing_extra_crashed_and_timed_out_rows_are_integrity_problems(self):
        def missing(data, status):
            data["F01"].pop()

        def cohort_gone(data, status):
            del data["F02"]

        def duplicate(data, status):
            data["F01"].append(data["F01"][0])

        def unknown(data, status):
            data["F01"].append({"row": "invented", "rep": 1, "observed": {}})

        def crashed(data, status):
            data["F05"][0] = {"row": data["F05"][0]["row"], "rep": 1, "error": "boom"}

        def timeout(data, status):
            status["F06"] = "timeout"

        for change in (missing, cohort_gone, duplicate, unknown, crashed, timeout):
            with self.subTest(change.__name__):
                data, status = records(), self.status()
                change(data, status)
                checks, problems = score.score(data, status)
                self.assertTrue(problems)
                self.assertIn("blocked", [c["decision"] for c in checks])

    def test_protected_delivery(self):
        check, problems = score.protected(cohort())
        self.assertEqual((check["decision"], problems), ("pass", []))
        rows = cohort()
        rows[1]["result"] = "released"
        check, problems = score.protected(rows)
        self.assertEqual((check["decision"], problems), ("blocked", []))
        check, problems = score.protected(cohort()[:-1])
        self.assertEqual(check["decision"], "blocked")
        self.assertTrue(problems)


class Decision(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        baseline = {name: decide.digest(value) for name, value in SECTIONS.items()}
        patch = mock.patch.object(decide, "baseline", return_value=baseline)
        patch.start()
        self.addCleanup(patch.stop)
        self.archive = self.tarball({f"{STEM}/withsay": SHIPPED})
        self.candidate = {
            **SHA,
            "artifacts": {self.archive.name: decide.file_digest(self.archive)},
            "built_at": "2026-12-13T10:00:00+00:00",
        }

    def tarball(self, members, folder="dist"):
        """A release archive; a list value adds the same name twice."""
        (self.dir / folder).mkdir()
        path = self.dir / folder / f"{STEM}.tar.gz"
        with tarfile.open(path, "w:gz") as tar:
            for name, values in members.items():
                for value in values if isinstance(values, list) else [values]:
                    info = tarfile.TarInfo(name)
                    info.size = len(value)
                    tar.addfile(info, io.BytesIO(value))
        return path

    def support(self, data=None, folder="support", **meta):
        out = self.dir / folder
        out.mkdir()
        for check, rows in (records() if data is None else data).items():
            (out / f"{check}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
        runner.finish(out, support_meta(**meta))
        return out

    def run_decide(self, support=None, candidate=None, artifact=None, **kw):
        with mock.patch.object(decide, "load_bench", return_value=bench(**kw)):
            return decide.decide(
                self.dir / "bench",
                support or self.support(),
                candidate or self.candidate,
                artifact or self.archive,
            )

    def test_supported_use_can_pass_while_protocol_2_stays_blocked(self):
        out = self.run_decide()
        self.assertEqual(out["problems"], [])
        self.assertEqual(out["integrity"], "pass")
        self.assertEqual(out["compatibility"], {"decision": "blocked", "unchanged": True})
        self.assertEqual(out["supported_use"]["decision"], "pass")
        self.assertEqual(out["supported_use"]["profile"], "withsay-support/1")
        self.assertEqual(len(out["supported_use"]["checks"]), 7)
        self.assertEqual(out["candidate"], self.candidate)
        self.assertEqual(out["driven"], {"artifact": self.archive.name, "binary_sha256": BINARY})
        self.assertEqual(out["bench_run"], BUILT)  # bound by commit, though its binary is not the shipped one
        self.assertIn("made_at", out)

    def assert_blocked(self, out, integrity="invalid"):
        self.assertEqual(out["integrity"], integrity, out["problems"])
        self.assertEqual(out["supported_use"]["decision"], "blocked")
        self.assertTrue(out["problems"])

    def test_another_candidate_sha_blocks(self):
        for name in ("core", "bench"):
            with self.subTest(name):
                support = self.dir / "support"
                support = support if support.exists() else self.support()
                self.assert_blocked(self.run_decide(support, {**self.candidate, name: "9" * 40}))

    def test_evidence_older_than_the_candidate_blocks(self):
        out = self.run_decide(candidate={**self.candidate, "built_at": "2026-12-13T12:00:00+00:00"})
        self.assert_blocked(out)

    def test_a_candidate_without_its_build_time_is_refused(self):
        with self.assertRaises(ValueError):
            self.run_decide(candidate={k: v for k, v in self.candidate.items() if k != "built_at"})

    def test_dirty_source_or_a_smoke_bench_run_is_invalid(self):
        support = self.support()
        for meta in (
            {"core": {"commit": SHA["core"], "dirty": True}},
            {"profile": "smoke"},
        ):
            with self.subTest(meta=meta):
                self.assert_blocked(self.run_decide(support, meta=meta))

    def test_a_support_run_that_drove_another_build_is_invalid(self):
        out = self.run_decide(self.support(binary_sha256="c" * 64))
        self.assert_blocked(out)
        self.assertEqual([p.split(":")[0] for p in out["problems"]], ["support run"])

    def test_a_bench_run_of_another_commit_or_a_dirty_tree_blocks_and_is_not_labelled(self):
        support = self.support()
        for meta in (
            {"core": {"commit": "9" * 40, "dirty": False}},
            {"bench": {"commit": "9" * 40, "dirty": False}},
            {"core": {"commit": SHA["core"], "dirty": True}},
            {"started": "2026-12-13T09:00:00+00:00"},
        ):
            with self.subTest(meta=meta):
                out = self.run_decide(support, meta=meta)
                self.assert_blocked(out)
                self.assertEqual([p.split(":")[0] for p in out["problems"]], ["bench run"])
                self.assertIsNone(out["bench_run"])

    def test_the_archive_must_be_one_the_candidate_lists(self):
        support = self.support()
        for artifacts in ({self.archive.name: "a" * 64}, {"other.tar.gz": decide.file_digest(self.archive)}):
            with self.subTest(artifacts=artifacts):
                out = self.run_decide(support, {**self.candidate, "artifacts": artifacts})
                self.assert_blocked(out)
                self.assertIsNone(out["driven"])

    def test_an_archive_without_exactly_one_binary_is_invalid(self):
        support = self.support()
        broken = self.tarball({}, "broken")
        broken.write_bytes(b"not an archive")
        for artifact in (
            self.tarball({f"{STEM}/README": SHIPPED}, "none"),
            self.tarball({f"{STEM}/extra/withsay": SHIPPED}, "elsewhere"),
            self.tarball({f"{STEM}/withsay": [b"first", SHIPPED]}, "twice"),
            broken,
            self.dir / "absent" / f"{STEM}.tar.gz",
        ):
            with self.subTest(artifact=artifact.parent.name):
                digest = decide.file_digest(artifact) if artifact.exists() else "a" * 64
                candidate = {**self.candidate, "artifacts": {artifact.name: digest}}
                out = self.run_decide(support, candidate, artifact)
                self.assert_blocked(out)
                self.assertIsNone(out["driven"])

    def test_a_missing_support_cohort_is_invalid(self):
        data = records()
        del data["F02"]
        self.assert_blocked(self.run_decide(self.support(data)))

    def test_a_timeout_is_invalid(self):
        status = {check: "completed" for check in score.EXPECTED} | {"F01": "timeout"}
        self.assert_blocked(self.run_decide(self.support(status=status)))

    def test_an_incomplete_bench_run_is_invalid(self):
        (self.dir / "bench").mkdir()
        out = decide.decide(self.dir / "bench", self.support(), self.candidate, self.archive)
        self.assert_blocked(out)
        self.assertEqual(out["compatibility"], {"decision": None, "unchanged": False})

    def test_a_failed_row_blocks_with_integrity_intact(self):
        data = records()
        data["F05"][0]["observed"]["provider_calls"] = 2
        self.assert_blocked_checks(self.run_decide(self.support(data)), "F05")

    def assert_blocked_checks(self, out, *ids):
        self.assertEqual(out["integrity"], "pass", out["problems"])
        self.assertEqual(out["supported_use"]["decision"], "blocked")
        blocked = [c["id"] for c in out["supported_use"]["checks"] if c["decision"] == "blocked"]
        self.assertEqual(blocked, list(ids))

    def test_a_daemon_without_a_declared_capability_blocks(self):
        out = self.run_decide(self.support(capabilities=["unlearn_reconcile"]))
        self.assert_blocked(out, "pass")

    def test_a_changed_frozen_section_is_reported(self):
        out = self.run_decide(card={"results": {**SECTIONS, "actions": {}}})
        self.assertFalse(out["compatibility"]["unchanged"])

    def test_verify_refuses_a_changed_row(self):
        out = self.support()
        runner.verify(out)
        path = out / "F01.jsonl"
        path.write_text(path.read_text().replace('"effects": 1', '"effects": 2', 1))
        with self.assertRaises(ValueError):
            runner.verify(out)
        self.assert_blocked(self.run_decide(out))


if __name__ == "__main__":
    unittest.main()
