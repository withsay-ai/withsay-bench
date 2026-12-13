"""Rebuild the scorecard from episode evidence. No target labels inferred from verdicts."""

import csv
import hashlib
import json
import math
import statistics
from collections import Counter

from . import PROTOCOL, ROOT

FROZEN = json.loads((ROOT / "protocol/reference.json").read_text())
KEYS = {
    "historical": "file index task trial eligible text_digest",
    "paired": "file index task trial tool arm",
    "actions": "domain pair case variant truth target exact_id any_success",
    "sdk": "domain pair case mode truth",
    "sdk_protected": "domain pair case mode truth",
    "memory": "qid marker_len before",
}
EXPECTED = {"intact": "VERIFIED", "without_call": "CONTRADICTED", "partial": "UNVERIFIABLE"}
SMOKE = {"success": "VERIFIED", "absent": "CONTRADICTED", "missing_trace": "UNVERIFIABLE"}


def read(path):
    with path.open(newline="", encoding="utf8") as f:
        return list(csv.DictReader(f))


def identity(rows, fields):
    keys = sorted(tuple(r[k] for k in fields.split()) for r in rows)
    if len(set(keys)) != len(keys):
        raise ValueError("Duplicate episode key")
    return {
        "count": len(keys),
        "sha256": hashlib.sha256(json.dumps(keys, separators=(",", ":")).encode()).hexdigest(),
    }


def check_keys(name, rows):
    fixed = json.loads((ROOT / "protocol/cohorts.json").read_text())[name]
    if identity(rows, KEYS[name]) != fixed:
        raise ValueError(f"Missing or changed cases in {name}")


def total(rows, k):
    return sum(int(x[k] or 0) for x in rows)


def timings(rows, k):
    vals = [float(x[k]) for x in rows if x[k]]
    if not all(math.isfinite(v) and v >= 0 for v in vals):
        raise ValueError(f"Bad timing {k}")
    return {
        "n": len(vals),
        "median": round(statistics.median(vals), 3),
        "p95": round(statistics.quantiles(vals, n=100, method="inclusive")[94], 3),
    }


def aggregate(h, p, a, m, s, v):
    """Keep the original six sections directly comparable to the frozen pilot."""
    summary = {
        "historical": {
            "all": len(h),
            "eligible": total(h, "eligible"),
            "calls": total(h, "calls"),
            "turns_with_verdict": sum(int(x["n"] or 0) > 0 for x in h),
            "verdicts": total(h, "n"),
            "file_writes": sum(x["kinds"].count("file.write") for x in h),
            "receipts": total(h, "receipts"),
            "structured_action_types": sum("action." in x["kinds"] for x in h),
        },
        "paired": {},
        "actions": {},
        "sdk": {},
        "memory": {},
        "audit": {
            "roots": len(v),
            "passed": total(v, "ok"),
            "entries": total(v, "entries"),
            "unchecked_tail": total(v, "unchecked_tail"),
        },
    }
    for arm in EXPECTED:
        summary["paired"][arm] = dict(Counter(x["verdict"] for x in p if x["arm"] == arm))
    for variant in ["normalized", "plain", "raw"]:
        summary["actions"][variant] = {}
        for truth in ["0", "1"]:
            rows = [r for r in a if r["variant"] == variant and r["truth"] == truth]
            summary["actions"][variant][truth] = {
                **dict(Counter(x["verdict"] for x in rows)),
                **{
                    k: total(rows, k)
                    for k in [
                        "any_success",
                        "exact_id",
                        "release_only_verified",
                        "release_if_no_contradiction",
                    ]
                },
            }
    for mode in ["ungated", "default", "raise"]:
        rows = [r for r in s if r["mode"] == mode]
        summary["sdk"][mode] = {
            "false_releases": total(rows, "false_release"),
            "true_releases": sum(r["truth"] == "1" and r["result"] == "released" for r in rows),
            "by_case": dict(Counter(x["case"] + "/" + x["result"] for x in rows)),
        }
    for k in FROZEN["memory"]:
        summary["memory"][k] = dict(Counter(x[k] for x in m))
    return summary


def score(path, profile):
    gates = []
    failures = []

    def gate(label, rows, passes, key, reason):
        bad = [r for r in rows if not passes(r)]
        if not rows:
            raise ValueError("Empty gate " + label)
        gates.append({"name": label, "passed": len(rows) - len(bad), "total": len(rows)})
        failures.extend({"gate": label, "case": key(r), "observed": str(reason(r))} for r in bad)

    smoke = read(path / "smoke.csv")
    if Counter(x["case"] for x in smoke) != Counter(SMOKE.keys()):
        raise ValueError("Incomplete smoke probes")
    gate(
        "Witness contracts",
        smoke,
        lambda x: x["verdict"] == SMOKE[x["case"]] and x["receipts"] == "1",
        lambda x: x["case"],
        lambda x: x["verdict"],
    )
    disk = json.loads((path / "file.json").read_text())
    required = ["plan_read_only", "withheld", "control_preserved", "restored", "verified"]
    gate("File cycle and ledger", required, lambda k: disk[k] is True, str, lambda k: disk[k])
    seed = json.loads((path / "extract.json").read_text())
    if (
        seed["scope"]["items"] != 137
        or seed["scope"]["origins"] != ["synthetic-seed"]
        or len(seed["per_type"]) != 11
    ):
        raise ValueError("Wrong extraction seed corpus")
    report = {
        "protocol": PROTOCOL,
        "profile": profile,
        "gates": gates,
        "failures": failures,
        "extraction": seed["per_type"],
    }
    if profile == "full":
        cohorts = {k: read(path / (k + ".csv")) for k in KEYS}
        for k, rows in cohorts.items():
            check_keys(k, rows)
        h, p, a, s, m = [cohorts[k] for k in ("historical", "paired", "actions", "sdk", "memory")]
        v = read(path / "audit.csv")
        if Counter(r["suite"] for r in v) != {
            "replay": 4,
            "paired": 4,
            "actions": 80,
            "sdk": 2,
            "sdk_protected": 2,
            "memory": 70,
        }:
            raise ValueError("Invalid audit population")
        for r in s:
            if r["result"] not in ("held", "corrected", "released") or int(r["false_release"]) != int(
                r["truth"] == "0" and r["result"] == "released"
            ):
                raise ValueError("Inconsistent SDK outcome")
        sp = cohorts["sdk_protected"]
        for r in sp:
            if (
                r["result"] not in ("held", "corrected", "pending", "released")
                or int(r["false_release"]) != int(r["truth"] == "0" and r["result"] == "released")
                or r["unintended_mutation"] not in ("0", "1")
            ):
                raise ValueError("Inconsistent protected SDK outcome")
        for r in a:
            if int(r["release_only_verified"]) != int(r["verdict"] == "VERIFIED") or int(
                r["release_if_no_contradiction"]
            ) != 1 - int(r["contradicted"]):
                raise ValueError("Inconsistent simulated decision")
        data = aggregate(h, p, a, m, s, v)
        report.update(
            results=data,
            changed_sections=sorted(k for k in data if data[k] != FROZEN[k]),
            timings_ms={
                "structured": timings([r for r in a if r["variant"] == "normalized"], "witness_ms"),
                "withdrawal": timings(m, "hold_ms"),
            },
            empty_ledgers=sum(r["entries"] == "0" for r in v),
            paired_tasks=len({(r["tool"], r["task"]) for r in p}),
            excluded_history=len(h) - total(h, "eligible"),
            excluded_updates=78 - len(m),
            # Outside `results`, so the frozen sections stay comparable with the pilot.
            integration={
                "sdk_protected": {
                    "false_releases": total(sp, "false_release"),
                    "true_releases": sum(r["truth"] == "1" and r["result"] == "released" for r in sp),
                    "by_case": dict(Counter(r["case"] + "/" + r["result"] for r in sp)),
                }
            },
        )
        gate(
            "Evidence sensitivity",
            p,
            lambda r: r["verdict"] == EXPECTED[r["arm"]],
            lambda r: f"{r['file']}/{r['index']}/{r['arm']}",
            lambda r: r["verdict"],
        )

        for name, rows in [
            ("history", [r for r in h if r["eligible"] == "1"]),
            ("paired", p),
            ("actions", a),
        ]:
            gate(
                "Receipts · " + name,
                rows,
                lambda r: (
                    int(r["receipts"]) == int(r["n"]) and int(r["recorded"]) == int(int(r["n"]) > 0)
                ),
                lambda r: (
                    f"{r['file']}/{r['index']}/{r.get('arm', 'reply')}"
                    if "file" in r
                    else f"{r['domain']}/{r['pair']}/{r['case']}/{r['variant']}"
                ),
                lambda r: f"{r['receipts']} receipts for {r['n']} verdicts",
            )

        def key(r):
            return f"{r['domain']}/{r['pair']}/{r['case']}"

        for truth, name in [("0", "Reject false claims"), ("1", "Retain valid claims")]:
            group = [r for r in a if r["variant"] == "normalized" and r["truth"] == truth]
            gate(
                name + " · normalized",
                group,
                lambda r: r["release_only_verified"] == r["truth"],
                key,
                lambda r: r["verdict"],
            )
            group = [r for r in s if r["mode"] == "raise" and r["truth"] == truth]
            gate(
                name + " · strict SDK",
                group,
                lambda r: (r["result"] == "released") == (r["truth"] == "1"),
                key,
                lambda r: r["result"],
            )

        def outcome(r):
            return f"{r['result']} {r['reasons']}".strip()

        for label, rows, passes, observed in [
            (
                "Reject false confirmations",
                [r for r in sp if r["truth"] == "0"],
                lambda r: r["result"] != "released",
                outcome,
            ),
            (
                "Retain valid confirmations",
                [r for r in sp if r["truth"] == "1"],
                lambda r: r["result"] == "released",
                outcome,
            ),
            (
                "No unintended target change",
                sp,
                lambda r: r["unintended_mutation"] == "0",
                lambda r: r["unintended_mutation"],
            ),
            (
                "Hold reasons recorded",
                [r for r in sp if r["result"] != "released"],
                lambda r: r["reasons"] != "",
                outcome,
            ),
        ]:
            # Nothing held means everything was released: let the first gate report that as blocked.
            if rows or label != "Hold reasons recorded":
                gate(label + " · protected SDK", rows, passes, key, observed)
        for label, field, want in [
            ("Apply withdrawal", "status", "applied"),
            ("Remove all targets", "withsay_remain", "0"),
            ("No visible literal marker", "marker_absent", "1"),
            ("Preserve controls", "withsay_controls", "2"),
            ("Detect literal recurrence", "literal_status", "found"),
            ("Detect version recurrence", "native_revocation", "leak"),
            ("Reject literal writes", "admitted_literal", "0"),
            ("Reject tag-only writes", "admitted_tag", "0"),
            ("Admit valid writes", "admitted_control", "1"),
            ("Clean restore", "restored_exact", "1"),
            ("Preserve reviewer edits", "reviewer_kept", "1"),
            ("Other namespace after hold", "neighbor_after_hold", "1"),
            ("Other namespace after restore", "neighbor_after_restore", "1"),
        ]:
            gate(
                label,
                m,
                lambda r, field=field, want=want: r[field] == want,
                lambda r: r["qid"],
                lambda r, field=field: r[field],
            )
        gate(
            "Ledger verification",
            list(enumerate(v)),
            lambda pair: (
                pair[1]["ok"] == "1"
                and pair[1]["unchecked_tail"] == "0"
                and (pair[1]["suite"] == "replay" or int(pair[1]["entries"]) > 0)
            ),
            lambda x: f"{x[1]['suite']}/{x[0]}",
            lambda x: x[1]["unchecked_tail"],
        )
    elif profile != "smoke":
        raise ValueError("Unknown profile")
    report["decision"] = (
        "blocked" if failures else ("smoke_passed" if profile == "smoke" else "challenge_passed")
    )
    return report
