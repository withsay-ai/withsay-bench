"""What each declared row must be observed to do, and the scoring of raw observations against it.

The rows are those of protocol/support-profile-1.json. An observation passes only when every expected key is
present with the same value and type. Tolerance is zero."""

import json

from withsay_bench import ROOT
from withsay_bench.inputs import sha
from withsay_bench.score import KEYS, identity

PROFILE_PATH = ROOT / "protocol/support-profile-1.json"
PROFILE = json.loads(PROFILE_PATH.read_text())
CHECKS = {c["id"]: c for c in PROFILE["checks"]}
REPS = tuple(range(1, PROFILE["stopping_rule"]["repetitions"]["support_rows"] + 1))

F01 = {
    "effects": 1,
    "failed_while_placeholder": False,
    "unknown_listed": True,
    "restored_exact": True,
    "ledger_ok": True,
}
F02 = {
    "covered_readable": False,
    "put_admitted_while_held": False,
    "first_still_withheld_by_other": True,
    "placeholders_after_first": True,
    "second_restored_its_own": True,
    "again_restored_first": True,
    "again_released_receipts": 0,
    "edit_kept": True,
    "originals_restored": True,
    "ledger_ok": True,
}
CONFLICT = "conflict: changed since it was read"
OVERLAP_REMOVE = {"state": "skipped", "why": CONFLICT, "newer_kept": True}
OVERLAP_RESTORE = {"state": "not_restored", "why": CONFLICT, "newer_kept": True}
SEQUENTIAL = {"apply_status": "applied", "restored_exact": True}
F05_HELD = {
    "provider_calls": 1,
    "status": "hold",
    "fallback_text": True,
    "reconciled_status": "deliver",
    "receipts_for_claim": 1,
}


def _f04():
    matrix = CHECKS["F04"]["matrix"]
    return {
        f"{hold}/{writer}/{value}": {
            "admitted": value == "unrelated" or hold not in ("global", writer),
            "scope_text_in_receipts": False,
        }
        for hold in matrix["hold"]
        for writer in matrix["writer"]
        for value in matrix["value"]
    }


EXPECTED = {
    "F01": {
        "control_uninterrupted": {**F01, "apply_status": "applied"},
        "before_dispatch": {
            **F01,
            "original_after_stop": True,
            "reported_applied_after_stop": False,
            "retry_status": "applied",
        },
        "after_commit": {**F01, "state_after_apply": "unknown", "state_after_reconcile": "applied"},
        # No design rule fixes what a connector answers here, so only the conditions of every row.
        "before_acknowledgment": F01,
        "after_report_persistence": {
            **F01,
            "replay_status": "applied",
            "replay_pending": 0,
            "replay_writes": 0,
            "replay_new_receipts": 0,
        },
    },
    "F02": {"a_then_b": F02, "b_then_a": F02},
    # `act` is the premise of the row: a delete overlap that was planned as a placeholder shows nothing.
    "F03": {
        "overlap_remove_placeholder": {**OVERLAP_REMOVE, "act": "placeholder"},
        "overlap_remove_delete": {**OVERLAP_REMOVE, "act": "delete"},
        "overlap_restore_over_placeholder": {**OVERLAP_RESTORE, "act": "placeholder"},
        "overlap_restore_deleted_key": {**OVERLAP_RESTORE, "act": "delete"},
        "refusal_without_compare_and_set": {"refused": True, "writes": 0},
        "control_sequential_placeholder": {**SEQUENTIAL, "act": "placeholder"},
        "control_sequential_delete": {**SEQUENTIAL, "act": "delete"},
    },
    "F04": _f04(),
    "F05": {
        "control_recorded_with_receipt": {"provider_calls": 1, "status": "deliver"},
        "unrecorded": {**F05_HELD, "recording_failed": True},
        "recorded_without_receipt": {**F05_HELD, "missing_receipt": True},
    },
    "F06": {
        "control_approved": {"status": "deliver", "effects": 1, "acknowledged": True},
        "wrong_amount": {"status": "hold", "params_not_authorized": True, "effects": 0},
        "key_reuse": {"status": "hold", "operation_conflict": True, "effects": 1},
        "overlap": {"status": "pending", "operation_in_flight": True, "effects": 1},
        "accepted_unfinished": {"status": "pending", "effects": 1},
    },
}


def profile_sha():
    return sha(PROFILE_PATH)


def _meets(want, got):
    return all(k in got and type(got[k]) is type(v) and got[k] == v for k, v in want.items())


def score(data, status):
    """`data`: {check: [raw row]}. `status`: {check: how its process ended}. Returns (checks, integrity problems)."""
    checks, problems = [], []
    for check, rows in EXPECTED.items():
        found, seen, failed = [], set(), []
        if status.get(check) != "completed":
            found.append(f"{check}: {status.get(check, 'not run')}")
        for record in data.get(check, []):
            key = (record.get("row"), record.get("rep"))
            if key[0] not in rows or key[1] not in REPS or key in seen:
                found.append(f"{check}: unexpected or repeated row {key[0]} rep {key[1]}")
                continue
            seen.add(key)
            if "error" in record:
                found.append(f"{check}: {key[0]} rep {key[1]} crashed")
                failed.append({"row": key[0], "rep": key[1], "error": record["error"]})
            elif not _meets(rows[key[0]], record.get("observed") or {}):
                failed.append({"row": key[0], "rep": key[1], "observed": record.get("observed")})
        missing = [(row, rep) for row in rows for rep in REPS if (row, rep) not in seen]
        if missing:
            found.append(f"{check}: {len(missing)} missing rows, first {missing[0][0]} rep {missing[0][1]}")
        total = len(rows) * len(REPS)
        passed = total - len(missing) - sum(1 for f in failed)
        checks.append(
            {
                "id": check,
                "decision": "blocked" if found or failed else "pass",
                "passed": passed,
                "total": total,
                "failed": failed,
            }
        )
        problems += found
    return checks, problems


def protected(rows):
    """The protected_delivery check, from the bench run's `sdk_protected` rows."""
    declared = CHECKS["protected_delivery"]
    try:
        same = identity(rows, KEYS["sdk_protected"]) == declared["population"]
        false = [r for r in rows if r["truth"] == "0"]
        valid = [r for r in rows if r["truth"] == "1"]
        held = [r for r in rows if r["result"] != "released"]
        observed = {
            "released_of_false": [sum(r["result"] == "released" for r in false), len(false)],
            "released_of_valid": [sum(r["result"] == "released" for r in valid), len(valid)],
            "unintended_mutation_of_all": [sum(r["unintended_mutation"] != "0" for r in rows), len(rows)],
            "reason_recorded_of_not_released": [sum(r["reasons"] != "" for r in held), len(held)],
        }
    except (KeyError, ValueError):
        same, observed = False, None
    problems = [] if same else ["protected_delivery: missing or changed cases"]
    decision = "pass" if same and observed == declared["expect"] else "blocked"
    return {"id": "protected_delivery", "decision": decision, "observed": observed}, problems
