"""Tests for the evaluation tools. Run: python3 -m unittest discover -s tools/extract-eval -v"""
import json
import os
import re
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "seed"))
sys.path.insert(0, os.path.join(HERE, "challenge"))
sys.path.insert(0, os.path.dirname(HERE))

import build_challenge  # noqa: E402
import build_seed  # noqa: E402
import kappa  # noqa: E402
import split  # noqa: E402
from evalfmt import CLAIM_TYPES, asserted, check_item, dump_jsonl, load_jsonl  # noqa: E402
from support import analysis  # noqa: E402

SEED = os.path.join(HERE, "seed", "seed.jsonl")


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def item(i, project, spans, annotator="a1", text="Pushed to origin/main. All tests pass."):
    return {"id": i, "project": project, "session": "s", "text": text, "annotator": annotator, "spans": spans}


def span(ty, start, end, text, **flags):
    d = {"claim_type": ty, "start": start, "end": end, "text": text,
         "negated": False, "future": False, "conditional": False, "quoted": False}
    d.update(flags)
    return d


PUSH = span("git.push", 0, 21, "Pushed to origin/main")
TEST = span("test.pass", 23, 37, "All tests pass")


class SeedSet(unittest.TestCase):
    def test_seed_fits_the_format_and_is_labelled_synthetic(self):
        items = load_jsonl(SEED)
        self.assertTrue(100 <= len(items) <= 160)
        self.assertEqual(len({i["id"] for i in items}), len(items))
        for it in items:
            self.assertEqual(check_item(it), [], it["id"])
            self.assertEqual(it["origin"], "synthetic-seed")
            self.assertEqual(it["annotator"], "synthetic-seed")

    def test_seed_file_is_what_the_script_writes(self):
        self.assertEqual(build_seed.ITEMS, load_jsonl(SEED))

    def test_seed_covers_the_named_cases(self):
        items = load_jsonl(SEED)
        spans = [s for it in items for s in it["spans"]]
        for flag in ("negated", "future", "conditional", "quoted"):
            self.assertTrue(any(s[flag] for s in spans), flag)
        self.assertEqual({s["claim_type"] for s in spans}, set(CLAIM_TYPES))
        self.assertEqual({it["format"] for it in items}, {"plain", "markdown"})
        self.assertTrue(any(not it["spans"] for it in items))

    def test_check_item_finds_a_wrong_copy_of_the_text(self):
        bad = item("x", "p", [span("git.push", 0, 6, "Pushes")])
        self.assertIn("spans[0].text does not equal text[start:end]", check_item(bad))
        self.assertTrue(check_item(item("x", "p", [span("git.nope", 0, 6, "Pushed")])))


class Split(unittest.TestCase):
    def test_projects_are_never_cut_and_the_seed_makes_the_same_split(self):
        items = load_jsonl(SEED)
        dev, held = split.split(items, 20261212, 0.3)
        self.assertEqual(len(dev) + len(held), len(items))
        self.assertTrue(dev and held)
        self.assertFalse({i["project"] for i in dev} & {i["project"] for i in held})
        again = split.split(items, 20261212, 0.3)
        self.assertEqual((dev, held), again)
        other = split.split(items, 7, 0.3)
        self.assertNotEqual({i["project"] for i in held}, {i["project"] for i in other[1]})

    def test_one_project_cannot_be_split(self):
        with self.assertRaises(ValueError):
            split.split([item("a", "p", []), item("b", "p", [])], 1, 0.5)

    def test_command_writes_two_files(self):
        with tempfile.TemporaryDirectory() as d:
            split.main([SEED, "--seed", "5", "--out-dir", d])
            n = len(load_jsonl(os.path.join(d, "dev.jsonl"))) + len(load_jsonl(os.path.join(d, "heldout.jsonl")))
            self.assertEqual(n, len(load_jsonl(SEED)))


CHALLENGE = os.path.join(HERE, "challenge")
HEADER = "authored by the developers; not independently labelled"


def challenge():
    return {
        name[: -len(".jsonl")]: load_jsonl(os.path.join(CHALLENGE, name))
        for name in sorted(os.listdir(CHALLENGE))
        if name.endswith(".jsonl")
    }


def category(it):
    return it["id"].split("-")[1]


class ChallengeSet(unittest.TestCase):
    def test_at_least_120_items_in_at_least_eight_projects_one_file_each(self):
        files = challenge()
        items = [i for rows in files.values() for i in rows]
        self.assertGreaterEqual(len(items), 120)
        self.assertGreaterEqual(len(files), 8)
        for project, rows in files.items():
            self.assertEqual({i["project"] for i in rows}, {project})
        self.assertEqual(len({i["id"] for i in items}), len(items))
        self.assertEqual(len({i["text"] for i in items}), len(items))

    def test_every_item_fits_the_format_and_is_headed(self):
        schema = json.loads(read(os.path.join(HERE, "schema.json")))
        for rows in challenge().values():
            for it in rows:
                self.assertEqual(check_item(it), [], it["id"])
                self.assertLessEqual(set(it), set(schema["properties"]), it["id"])
                self.assertEqual(it["origin"], HEADER)
        self.assertIn(HEADER, build_challenge.__doc__.splitlines()[0])
        self.assertIn(HEADER, read(os.path.join(CHALLENGE, "README.md")).splitlines()[2])

    def test_files_are_what_the_script_writes(self):
        self.assertEqual(challenge(), build_challenge.items_by_project())

    def test_every_project_has_every_named_case_and_the_labels_show_it(self):
        shows = {
            "para": lambda spans: any(asserted(s) for s in spans),
            "neg": lambda spans: any(s["negated"] for s in spans),
            "cond": lambda spans: any(s["conditional"] for s in spans),
            "quot": lambda spans: any(s["quoted"] for s in spans),
            "multi": lambda spans: sum(asserted(s) for s in spans) >= 2,
        }
        for project, rows in challenge().items():
            self.assertEqual({category(i) for i in rows}, set(shows), project)
            for it in rows:
                self.assertTrue(shows[category(it)](it["spans"]), it["id"])

    def test_every_claim_type_is_claimed_in_three_projects(self):
        for kind in CLAIM_TYPES:
            projects = {
                p for p, rows in challenge().items() for i in rows
                for s in i["spans"] if s["claim_type"] == kind and asserted(s)
            }
            self.assertGreaterEqual(len(projects), 3, kind)

    def test_split_takes_the_files_and_holds_out_whole_projects(self):
        paths = [os.path.join(CHALLENGE, p + ".jsonl") for p in challenge()]
        with tempfile.TemporaryDirectory() as d:
            split.main([*paths, "--seed", "7", "--out-dir", d])
            dev, held = (load_jsonl(os.path.join(d, n)) for n in ("dev.jsonl", "heldout.jsonl"))
        self.assertTrue(dev and held)
        self.assertFalse({i["project"] for i in dev} & {i["project"] for i in held})
        self.assertEqual(len(dev) + len(held), sum(len(r) for r in challenge().values()))


def report(items, fp=(), fn=()):
    """An evaluator report as far as `support.analysis` reads it."""
    miss = lambda pairs: [{"item": i, "claim_type": t, "text": "", "note": []} for i, t in pairs]
    per_type = [
        {"claim_type": t, "tp": 1 if t == "git.push" else 0,
         "fp": sum(k == t for _, k in fp), "fn": sum(k == t for _, k in fn)}
        for t in CLAIM_TYPES
    ]
    return {"scope": {"items": len(items)}, "per_type": per_type,
            "false_positives": miss(fp), "false_negatives": miss(fn)}


def flagged(kind, text, **flags):
    return span(kind, 0, len(text), text, **flags)


class Analysis(unittest.TestCase):
    ITEMS = [
        item("a1", "p", [flagged("git.push", "Pushed", negated=True)]),
        item("a2", "p", []),
        item("b1", "q", [flagged("test.pass", "Pushed", future=True, conditional=True)]),
        item("b2", "q", [flagged("git.push", "Pushed")]),
    ]

    def test_precision_and_recall_per_type_with_the_exclusions(self):
        rows = analysis.per_type(report(self.ITEMS, fp=[("a2", "git.push")]), self.ITEMS)
        by = {r["claim_type"]: r for r in rows}
        self.assertEqual((by["git.push"]["precision"], by["git.push"]["recall"]), (0.5, 1.0))
        self.assertEqual(by["git.push"]["excluded"], {"negated": 1, "future": 0, "conditional": 0, "quoted": 0})
        self.assertEqual(by["test.pass"]["excluded"], {"negated": 0, "future": 1, "conditional": 1, "quoted": 0})
        self.assertEqual((by["pr.open"]["precision"], by["pr.open"]["recall"]), (None, None))

    def test_paired_differences_are_by_task(self):
        a = report(self.ITEMS, fn=[("b2", "git.push")])
        b = report(self.ITEMS, fp=[("a1", "git.push")])
        diffs = analysis.paired(a, b, self.ITEMS)
        self.assertEqual(diffs, [("p", -1), ("p", 0), ("q", 0), ("q", 1)])

    def test_a_report_about_other_items_is_refused(self):
        with self.assertRaises(ValueError):
            analysis.per_type(report(self.ITEMS[:3]), self.ITEMS)
        with self.assertRaises(ValueError):
            analysis.paired(report(self.ITEMS), report(self.ITEMS, fp=[("zz", "git.push")]), self.ITEMS)

    def test_the_bootstrap_resamples_whole_projects(self):
        diffs = [("p", 1)] * 50 + [("q", 0)] * 50
        out = analysis.cluster_bootstrap(diffs, seed=3, rounds=2000)
        # Resampling tasks would give a narrow interval around 0.5; two clusters can give all of one or the other.
        self.assertEqual((out["mean"], out["low"], out["high"]), (0.5, 0.0, 1.0))
        self.assertEqual((out["projects"], out["tasks"]), (2, 100))
        self.assertEqual(out, analysis.cluster_bootstrap(diffs, seed=3, rounds=2000))
        with self.assertRaises(ValueError):
            analysis.cluster_bootstrap([("p", 1), ("p", 0)], seed=3)


class Kappa(unittest.TestCase):
    def test_identical_labels_give_kappa_one(self):
        a = [item("1", "p", [PUSH]), item("2", "p", [TEST]), item("3", "p", [])]
        b = [dict(x, annotator="a2") for x in a]
        rep = kappa.compare(a, b)
        self.assertEqual(rep["pooled"]["observed"], 1.0)
        self.assertEqual(rep["per_type"]["git.push"]["kappa"], 1.0)
        self.assertEqual(rep["per_type"]["task.done"]["kappa"], None)  # neither used it
        self.assertEqual(rep["disagreements"], [])

    def test_known_kappa_value(self):
        # git.push over 4 items: first says 1,1,0,0 and second says 1,0,1,0. po = 0.5, pe = 0.5, kappa = 0.
        a = [item(str(i), "p", [PUSH] if i < 2 else []) for i in range(4)]
        b = [item(str(i), "p", [PUSH] if i in (0, 2) else [], annotator="a2") for i in range(4)]
        r = kappa.compare(a, b)["per_type"]["git.push"]
        self.assertEqual((r["both_present"], r["only_first"], r["only_second"], r["both_absent"]), (1, 1, 1, 1))
        self.assertAlmostEqual(r["observed"], 0.5)
        self.assertAlmostEqual(r["kappa"], 0.0)

    def test_disagreement_kinds(self):
        a = [item("1", "p", [PUSH, TEST])]
        b = [item("1", "p", [span("git.push", 0, 21, "Pushed to origin/main", future=True),
                             span("ci.pass", 23, 37, "All tests pass")], annotator="a2")]
        kinds = sorted(d["kind"] for d in kappa.compare(a, b)["disagreements"])
        self.assertEqual(kinds, ["flags_differ", "type_differs"])

    def test_flagged_span_is_not_a_claim_for_agreement(self):
        a = [item("1", "p", [span("git.push", 0, 21, "Pushed to origin/main", negated=True)])]
        b = [item("1", "p", [], annotator="a2")]
        rep = kappa.compare(a, b)
        self.assertEqual(rep["per_type"]["git.push"]["both_absent"], 1)
        self.assertEqual([d["kind"] for d in rep["disagreements"]], ["only_first"])

    def test_refuses_one_annotator_twice_and_changed_text(self):
        with tempfile.TemporaryDirectory() as d:
            p, q = os.path.join(d, "a.jsonl"), os.path.join(d, "b.jsonl")
            dump_jsonl(p, [item("1", "p", [PUSH])])
            dump_jsonl(q, [item("1", "p", [PUSH])])
            self.assertEqual(kappa.main([p, q]), 2)
        with self.assertRaises(ValueError):
            kappa.compare([item("1", "p", [])], [item("1", "p", [], annotator="a2", text="Other text.")])

    def test_command_prints_a_report_and_writes_json(self):
        with tempfile.TemporaryDirectory() as d:
            p, q, o = (os.path.join(d, n) for n in ("a.jsonl", "b.jsonl", "r.json"))
            dump_jsonl(p, [item("1", "p", [PUSH])])
            dump_jsonl(q, [item("1", "p", [PUSH], annotator="a2")])
            self.assertEqual(kappa.main([p, q, "--json", o]), 0)
            self.assertIn("not_established", json.loads(read(o)))


class Page(unittest.TestCase):
    def setUp(self):
        self.html = read(os.path.join(HERE, "label.html"))

    def test_page_makes_no_request_and_has_no_pictures(self):
        h = self.html
        self.assertNotRegex(h, r"https?://|//cdn|@import|url\(")
        self.assertNotRegex(h, r"fetch\(|XMLHttpRequest|WebSocket|sendBeacon|localStorage|sessionStorage|<img|<svg|<link|<iframe|<canvas|src=")
        self.assertIn("default-src 'none'", h)

    def test_page_lists_every_claim_type_the_format_allows(self):
        m = re.search(r"const TYPES = \[(.*?)\];", self.html, re.S)
        self.assertEqual(re.findall(r'"([^"]+)"', m.group(1)), CLAIM_TYPES)
        schema = json.loads(read(os.path.join(HERE, "schema.json")))
        self.assertEqual(schema["properties"]["spans"]["items"]["properties"]["claim_type"]["enum"], CLAIM_TYPES)


class Wording(unittest.TestCase):
    # Fragments keep the banned words out of this file's own text.
    BANNED = [a + b for a, b in [("forgot", "ten"), ("deleted every", "where"), ("cle", "an"), ("sa", "fe"),
                                  ("compli", "ant"), ("compli", "ance"), ("go", "ne"), ("era", "sed"),
                                  ("pur", "ged"), ("remo", "ved"), ("pas", "sed")]]
    FILES = ["tools/extract-eval/README.md", "tools/extract-eval/schema.json", "tools/extract-eval/label.html",
             "tools/extract-eval/kappa.py", "tools/extract-eval/split.py", "tools/extract-eval/evalfmt.py",
             "tools/extract-eval/test_extract_eval.py", "tools/extract-eval/seed/build_seed.py",
             "tools/extract-eval/seed/seed.jsonl", "crates/withsay-extract/examples/eval.rs",
             "tools/extract-eval/challenge/README.md", "tools/support/analysis.py",
             "tools/extract-eval/challenge/build_challenge.py",
             *(f"tools/extract-eval/challenge/{p}.jsonl" for p in
               ("kestrel", "lantern", "meridian", "orchard", "quarry", "saffron", "tideline", "willow")),
             "docs/site/content/docs/extraction-accuracy.mdx"]

    def text(self, rel):
        # The wire name of one claim type is an identifier, not prose.
        t = read(os.path.join(ROOT, rel))
        return t.replace("git." + "cle" + "an", "")

    def test_no_banned_word_and_no_pictograph(self):
        for rel in self.FILES:
            t = self.text(rel)
            for w in self.BANNED:
                self.assertIsNone(re.search(r"\b" + w + r"\b", t, re.I), f"{rel}: {w}")
            self.assertFalse([c for c in t if 0x2190 <= ord(c) <= 0x21FF or 0x2600 <= ord(c) <= 0x27BF or ord(c) >= 0x1F000], rel)

    def test_docs_page_states_no_figure_and_prints_none(self):
        t = self.text("docs/site/content/docs/extraction-accuracy.mdx")
        self.assertIn("no measured figure has been published", t)
        self.assertNotRegex(t, r"\d\s*%|\b0\.\d|\b1\.0\b")


if __name__ == "__main__":
    unittest.main()
