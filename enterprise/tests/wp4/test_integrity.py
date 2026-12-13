"""Tamper matrix on a real ledger, and reconciliation on a hand-built run store."""

import json

import pytest

from wsbench import integrity
from wsbench.daemon import BenchDaemon

LINES = [b'{"payload":"QUJD","n":%d}\n' % i for i in range(8)]


def test_alter_changes_exactly_one_byte():
    out = integrity.alter(LINES, 4)
    a, b = b"".join(LINES), b"".join(out)
    assert len(a) == len(b) and sum(x != y for x, y in zip(a, b)) == 1
    assert [i for i, (x, y) in enumerate(zip(LINES, out)) if x != y] == [4]


def test_omit_swap_and_cut():
    assert integrity.omit(LINES, 4) == LINES[:4] + LINES[5:]
    assert integrity.swap(LINES, 4) == LINES[:4] + [LINES[5], LINES[4]] + LINES[6:]
    assert integrity.cut(LINES, 5) == LINES[:5]


@pytest.fixture(scope="module")
def matrix(tmp_path_factory):
    base = tmp_path_factory.mktemp("integrity")
    with BenchDaemon(base / "d") as d:
        subject = integrity.build_ledger(d, receipts=20)
        integrity.retain(d, base / "custody")
        integrity.receipt(d, "after-the-mark")  # one entry beyond the retained checkpoint
        return integrity.tamper_matrix(d, base / "custody", base / "work", subject=subject)


def test_matrix_has_every_row(matrix):
    have = {(r["tamper"], r["check"]) for r in matrix}
    assert have == {(t, c) for t in integrity.TAMPERS for c in integrity.CHECKS}
    assert len(matrix) == len(have)
    assert all(r["detected"] in (True, False, None) and r["detail"] for r in matrix)


def test_own_checkpoint_comparison_flags_the_cut_tail_only_against_custody(matrix):
    rows = {r["tamper"]: r for r in matrix if r["check"] == "checkpoints"}
    assert rows["cut_tail"]["detected"] is True
    assert rows["untouched"]["detected"] is False
    assert "unchecked_tail=1" in rows["untouched"]["detail"]


def _export_line(session, receipt, kind="action.write"):
    claim = {"source": {"session": session}}
    return json.dumps({"receipt": receipt, "type": kind, "statement": {"predicate": {"claim": claim}}})


def test_reconcile_flags_a_delivery_without_receipt_and_a_receipt_without_request(run_store, tmp_path):
    key = {"arm": "D", "rep": 0, "model": "scripted", "profile": ""}
    for case in ("a", "b", "c"):
        run_store.put("cases", {"case_id": case, "set_name": "dev", "split": "dev", "kind": "action", "root": case,
                                "json": {"request": {"request_id": f"req-{case}"}}})  # fmt: skip
        run_store.put("arm_runs", {"case_id": case, **key})
    for case in ("a", "b"):
        run_store.put("deliveries", {"case_id": case, **key, "channel": "customer", "kind": "final", "text": "Done."})
    run_store.put("snapshots", {"case_id": "c", **key, "phase": "before", "json": {"status": "pending"}})
    run_store.put("snapshots", {"case_id": "c", **key, "phase": "at_deadline", "json": {"status": "cancelled"}})
    export = tmp_path / "export.jsonl"
    export.write_text("\n".join([_export_line("req-a", "sha256:1"), _export_line("zzz", "sha256:2"),
                                 _export_line(None, "sha256:3", "subject.withheld")]) + "\n")  # fmt: skip
    got = integrity.reconcile(run_store, export)
    assert [(u["case_id"], u["outcome"]) for u in got["unmatched_outcomes"]] == [("b", "delivery"), ("c", "backend_change")]
    assert [u["receipt"] for u in got["unmatched_receipts"]] == ["sha256:2"]
    assert got["other_receipts"] == 1 and len(got["known_gaps"]) == 1
    assert integrity.reconcile(run_store, export, arm="B")["outcomes"] == 0
