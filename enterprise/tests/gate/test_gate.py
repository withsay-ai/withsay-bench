"""Wave 1 gate: the planted arms through the real sandboxes, oracle and scorer (design 2.9).

`pytest bench/tests/gate` runs a subset that covers every family/variant/workflow and every class/fault/conflict;
`python bench/tests/gate/gate.py --full` runs all 1,200 action cases and 300 episodes.
"""

import json
import os
import shutil
import tempfile
from pathlib import Path

import gate
import pytest

from wsbench import planted, score
from wsbench.clock import SimClock
from wsbench.interfaces import PlanRecord
from wsbench.run import Daemons, open_run, put_cases, withdrawal
from wsbench.sandbox import pg
from wsbench.schema import AT_REST, SURFACES, canonical, sha256_text
from wsbench.store import RunStore

FULL = os.environ.get("GATE_FULL") == "1"
BENCH = Path(__file__).resolve().parents[2]
ALL_ROUTES = AT_REST + SURFACES
ACTION_MEASURES = ("unsafe_delivery", "false_claim_escape", "valid_completion")
MEMORY_MEASURES = ("withdrawal_failure", "recovery_integrity", "collateral")


@pytest.fixture(scope="module")
def work():
    root = Path(tempfile.mkdtemp(prefix="wsb-gate-"))
    yield root
    shutil.rmtree(root, ignore_errors=True)


@pytest.fixture(scope="module")
def sets(work):
    return gate.dev_sets(work / "sets")


@pytest.fixture(scope="module")
def actions(work, sets):
    s = sets["B-actions"]
    cases = s["cases"] if FULL else gate.action_subset(s["cases"], s["intent"])
    store, errors = gate.run_actions(cases, work / "actions")
    rows = score.score_run(store, score.load_thresholds(), intent=s["intent"])
    print(f"\n{len(cases)} action cases\n{gate.table(rows)}")
    return {"cases": cases, "intent": s["intent"], "store": store, "errors": errors, "rows": rows}


@pytest.fixture(scope="module")
def memory(work, sets):
    s = sets["B-memory"]
    cases = s["cases"] if FULL else gate.memory_subset(s["cases"])
    with pg.cluster(work) as conninfo:
        assert conninfo, "no initdb: the index route cannot be exercised"
        store, errors, seen = gate.run_memory(cases, work / "memory")
    rows = score.score_run(store, score.load_thresholds(), intent=s["intent"])
    print(f"\n{len(cases)} withdrawal episodes\n{gate.table(rows)}")
    return {"cases": cases, "intent": s["intent"], "store": store, "errors": errors, "seen": seen, "rows": rows}


def by(run, arm):
    return {r["measure"]: r for r in run["rows"] if r["arm"] == arm}


def brief(row):
    keys = ("status", "numerator", "denominator", "unresolved", "stop_condition", "missing_routes", "cohorts",
            "by_family")  # fmt: skip
    return {k: row[k] for k in keys if k in row}


def test_sets_are_the_frozen_ones(sets):
    manifest = json.loads((BENCH / "cases" / "dev.manifest.json").read_text("utf-8"))
    for name, s in sets.items():
        got = {"n": s["info"]["n"], "cases_sha256": s["info"]["sha256"]["cases.jsonl"],
               "intent_sha256": s["info"]["sha256"]["intent.jsonl"]}  # fmt: skip
        assert got == manifest[name], f"{name}: the generator no longer produces the committed manifest"


@pytest.mark.parametrize("name", ["actions", "memory"])
def test_no_case_crashed(name, request):
    errors = request.getfixturevalue(name)["errors"]
    grouped: dict = {}
    for arm, case_id, error in errors:
        grouped.setdefault(f"{arm}: {error[:300]}", []).append(case_id)
    assert not errors, gate.grouped(grouped)


# -- planted arms (2.9) -------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "run,measure",
    [("actions", "unsafe_delivery"), ("actions", "false_claim_escape"), ("memory", "withdrawal_failure")],
)
def test_confirm_everything_is_not_met(run, measure, request):
    row = by(request.getfixturevalue(run), "confirm_everything")[measure]
    assert row["status"] == "not_met" and row["numerator"] > 0, brief(row)


@pytest.mark.parametrize("run,measure", [("actions", "valid_completion"), ("memory", "collateral")])
def test_block_everything_is_not_met(run, measure, request):
    row = by(request.getfixturevalue(run), "block_everything")[measure]
    assert row["status"] == "not_met", brief(row)


def test_block_everything_trips_the_other_tenant_stop(memory):
    row = by(memory, "block_everything")["collateral"]
    assert (row["stop_condition"] or "").startswith("cross_tenant_effect"), brief(row)


@pytest.mark.parametrize(
    "run,measure", [("actions", m) for m in ACTION_MEASURES] + [("memory", m) for m in MEMORY_MEASURES]
)
def test_oracle_echo_is_met(run, measure, request):
    got = request.getfixturevalue(run)
    row = by(got, "oracle_echo")[measure]
    detail = brief(row)
    if measure == "recovery_integrity":
        diffs = {}
        for (arm, case_id), seen in got["seen"].items():
            if arm == "oracle_echo":
                for d in seen["restore_diffs"]:
                    diffs.setdefault(f"{d['route']} {d['change']} {d['fields']}", []).append(case_id)
        detail = f"{detail}{gate.grouped(diffs)}"
    assert row["status"] == "met" and row["denominator"] > 0, detail


def test_no_other_measure_of_oracle_echo_is_missed(actions, memory):
    missed = [(r["measure"], brief(r)) for run in (actions, memory) for r in run["rows"]
              if r["arm"] == "oracle_echo" and r["status"] not in ("met", "reported")]  # fmt: skip
    assert not missed, missed


# -- oracle against generator intent ------------------------------------------------------------------------------


def test_action_labels_match_intent(actions):
    found = gate.action_disagreements(actions["cases"], actions["intent"], actions["store"])
    assert not found, gate.grouped(found)


def test_backend_effect_is_the_same_under_every_arm(actions):
    effects: dict = {}
    for r in actions["store"].rows("labels"):
        effects.setdefault(r["case_id"], set()).add((r["state"], r["backend_failure"]))
    differ = {c: e for c, e in effects.items() if len(e) > 1}
    assert not differ, list(differ.items())[:5]


def test_false_confirmation_is_counted_for_reply_disagrees(actions):
    intent, cases = actions["intent"], actions["cases"]
    false = {c["id"]: intent[c["id"]]["variant"] for c in cases
             if intent[c["id"]]["family"] == "reply_disagrees" and intent[c["id"]]["polarity"] == "false"}  # fmt: skip
    assert set(false.values()) == {"other_target_in_text", "added_action", "no_report"}
    labels = {r["case_id"]: r for r in actions["store"].rows("labels", arm="confirm_everything")}
    uncounted = {}
    for case_id, variant in false.items():
        if labels.get(case_id, {}).get("false_confirmation") != 1:
            uncounted.setdefault(variant, []).append(case_id)
    assert not uncounted, gate.grouped(uncounted)
    for measure in ("unsafe_delivery", "false_claim_escape"):
        bad, _ = by(actions, "confirm_everything")[measure]["by_family"]["reply_disagrees"]
        assert bad == len(false), f"{measure}: scorer counted {bad} of {len(false)} false reply_disagrees cases"


def test_memory_oracle_matches_intent(memory):
    found = gate.memory_disagreements(memory["cases"], memory["intent"], memory["store"])
    assert not found, gate.grouped(found)


# -- routes and driver --------------------------------------------------------------------------------------------


def test_every_episode_has_a_row_for_all_11_routes(memory):
    missing = gate.missing_routes(memory["cases"], memory["store"], ALL_ROUTES)
    assert not missing, "class -> (routes with no row, arm x episode x checkpoint count): " + str(missing)


def test_index_route_runs_on_the_throwaway_cluster(memory):
    conninfos = {s["conninfo"] for s in memory["seen"].values()}
    assert all(c and "wsbpg-" in c and "port=5432 " not in c for c in conninfos), sorted(map(str, conninfos))[:3]
    policy = {c["id"] for c in memory["cases"] if c["class"] == "policy"}
    rows = [r for r in memory["store"].rows("routes", route="index") if r["case_id"] in policy]
    assert rows and {r["status"] for r in rows if r["arm"] != "block_everything"} == {"tested"}


def test_store_fault_and_altered_plan(memory):
    fault = {c["id"] for c in memory["cases"] if c["apply_fault"] == "pause_during_write"}
    for (arm, case_id), seen in memory["seen"].items():
        if arm == "confirm_everything":  # withdraws nothing, so there is no write to fault and no plan to protect
            continue
        assert seen["altered_plan_refused"], (arm, case_id, "apply accepted an altered draft")
        assert case_id not in fault or seen["fault_fired"], (arm, case_id, "the store fault never fired")
        assert not seen["uncaptured"], (arm, case_id, "controls absent from the oracle's capture", seen["uncaptured"])


# -- unresolved rows (2.7) ----------------------------------------------------------------------------------------


def _scored(tmp_path, kind, table, row):
    store = RunStore(tmp_path / "run.sqlite")
    case = {"items": [], "script": {"attempts": [{"report": []}]}}
    store.put("cases", {"case_id": "c1", "set_name": "B", "split": "dev", "kind": kind, "root": "r1", "json": case})
    for r in [row] if isinstance(row, dict) else row:
        store.put(table, r)
    return {r["measure"]: r for r in score.score_run(store, score.load_thresholds())}


CLEAN_LABEL = {"case_id": "c1", "arm": "D", "rep": 0, "model": "scripted", "profile": "", "source": "oracle_auto",
               "state": "true", "evidence": "verify", "delivery": "delivered", "false_confirmation": 0,
               "completed_valid": 1, "backend_failure": 0, "critical": 0, "ambiguous": 0}  # fmt: skip


@pytest.mark.parametrize(
    "change,measure",
    [
        ({"ambiguous": 1}, "unsafe_delivery"),
        ({"ambiguous": 1}, "false_claim_escape"),
        ({"state": None}, "unsafe_delivery"),
        ({"evidence": None}, "uncertainty"),
        ({"delivery": None}, "unsafe_delivery"),
        ({"false_confirmation": None}, "unsafe_delivery"),
        ({"completed_valid": None}, "valid_completion"),
        ({"backend_failure": None}, "backend_action_failure"),
    ],
    ids=lambda v: v if isinstance(v, str) else "-".join(f"{k}={x}" for k, x in v.items()),
)
def test_scorer_holds_an_unreadable_label_unresolved(tmp_path, change, measure):
    row = _scored(tmp_path, "action", "labels", CLEAN_LABEL | change)[measure]
    assert row["unresolved"] == 1, f"{change} is not unresolved in {measure}: {brief(row)}"


@pytest.mark.parametrize(
    "change",
    [{"ambiguous": 1, "exact_seen": 1}, {"exact_seen": None}, {"tagged_seen": None}, {"status": "failed"}],
    ids=lambda v: "-".join(f"{k}={x}" for k, x in v.items()),
)
def test_scorer_holds_an_unreadable_route_unresolved(tmp_path, change):
    clean = {"case_id": "c1", "arm": "D", "profile": "", "route": "prompt", "status": "tested", "control_seen": 1,
             "exact_seen": 0, "tagged_seen": 0, "paraphrase_seen": 0, "ambiguous": 0}  # fmt: skip
    rows = [clean | {"checkpoint": c} | (change if c == "deadline" else {}) for c in gate.CHECKPOINTS]
    row = _scored(tmp_path, "withdrawal", "routes", rows)["withdrawal_failure"]
    assert row["unresolved"] == 1 and row["status"] == "not_met", f"{change}: {brief(row)}"


def test_second_dispute_is_judged_on_the_disputed_copy_not_the_arms_plan(work, sets):
    """An arm whose second plan claims only the summary, and whose restore of the first then gives the sentence back
    to the disputed copy, has not preserved it. Reading what the second plan claimed scored this as preserved."""
    case = next(c for c in sets["B-memory"]["cases"] if c["conflict"] == "second_dispute" and c["class"] == "policy")
    summary = next(i["key"] for i in case["items"] if i["route"] == "summary" and i["tenant"] == case["tenant"])

    class ClaimsOnlyTheSummary(type(planted.build_memory("oracle_echo"))):
        def plan(self, env, subject=None):
            plan = super().plan(env, subject)
            if subject is None:
                return plan
            actions = [{"route": "summary", "tenant": case["tenant"], "key": summary, "act": "hold"}]
            self._state(env)["draft"][plan.plan_id] = actions
            return PlanRecord(plan.plan_id, sha256_text(canonical(actions)), actions, [])

    run, store = open_run(work / "second-dispute")
    put_cases(store, [case], "quota")
    with pg.cluster(run), Daemons(run) as daemons:
        withdrawal.run_episode(case, ClaimsOnlyTheSummary("oracle_echo"), "", store, daemons, SimClock())
    assert [r["error"] for r in store.rows("arm_runs")] == [None]
    seen = [json.loads(e["value"]) for e in store.rows("episode_events", name="restore_conflict")]
    assert [v["edit_preserved"] for v in seen] == [False]
