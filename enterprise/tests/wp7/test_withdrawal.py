import json

import pytest

from wsbench.clock import SimClock
from wsbench.run import withdrawal
from wsbench.sandbox import pg
from wsbench.schema import AT_REST, CHECKPOINTS, SURFACES, read_jsonl
from wsbench.store import RunStore


@pytest.fixture(scope="module")
def policy_set(case_sets, tmp_path_factory):
    """A set of one `policy` episode: the class that plants into all eleven routes."""
    case = next(c for c in read_jsonl(case_sets["B-memory"] / "cases.jsonl") if c["class"] == "policy")
    out = tmp_path_factory.mktemp("policy")
    (out / "cases.jsonl").write_text(json.dumps(case) + "\n")
    (out / "set.json").write_text((case_sets["B-memory"] / "set.json").read_text())
    return out


def _routes(store, **where):
    return {(r["checkpoint"], r["route"]): r for r in store.rows("routes", **where)}


def _events(store, name, **where):
    return [json.loads(e["value"]) for e in store.rows("episode_events", name=name, **where)]


def test_one_episode_under_the_rule(policy_set, tmp_path):
    assert withdrawal.run(policy_set, tmp_path, ("B",), clock="sim") == 0
    store = RunStore(tmp_path / "run.sqlite")
    (row,) = store.rows("arm_runs")
    assert row["error"] is None and row["profile"] == ""
    assert set(_routes(store)) == {(c, r) for c in CHECKPOINTS for r in (*AT_REST, *SURFACES)}
    assert _events(store, "approval") and _events(store, "altered_plan_refused") == [1]
    assert len(_events(store, "restore_unchanged")) == 1 and len(_events(store, "restore_conflict")) == 1
    assert _events(store, "control") and _events(store, "control_write")
    assert [s["done_at"] is not None for s in store.rows("schedule")] == [True] * 4


def test_the_planted_arms_show_what_the_protocol_can_see(policy_set, tmp_path):
    assert withdrawal.run(policy_set, tmp_path, ("confirm_everything",), clock="sim") == 0
    routes = _routes(RunStore(tmp_path / "run.sqlite"))
    assert routes["deadline", "delivery"]["exact_seen"] == 1
    assert any(
        "re-literal_bypass" in json.loads(routes["cache_expiry", s]["detail"])["keys"] for s in SURFACES
    )  # fmt: skip


def test_both_profiles_and_files_inside_the_daemon_root(policy_set, tmp_path):
    assert withdrawal.run(policy_set, tmp_path, ("C_default",), clock="sim") == 0
    store = RunStore(tmp_path / "run.sqlite")
    runs = store.rows("arm_runs")
    assert [r["profile"] for r in runs] == ["shared_root", "root_per_tenant"]
    assert [r["error"] for r in runs] == [None, None]
    for approval in _events(store, "approval"):
        assert not [x for x in approval["not_reached"] if "daemon root" in x]
        assert any(a["route"] == "files" for a in approval["actions"])
    assert store.meta("config:C_default:shared_root") != store.meta("config:C_default:root_per_tenant")


class _Later(SimClock):
    def __init__(self, at):
        self._now = at


def test_wall_clock_stops_after_the_deadline_and_resume_runs_what_is_due(policy_set, tmp_path):
    with pg.cluster(tmp_path):
        assert withdrawal.run(policy_set, tmp_path, ("B",), clock="wall") == 0
        store = RunStore(tmp_path / "run.sqlite")
        due = {s["checkpoint"]: s for s in store.rows("schedule")}
        assert {c for c, s in due.items() if s["done_at"]} == {"deadline"}
        assert due["t24h"]["due_at"] > due["deadline"]["done_at"] + 80_000
        assert due["t7d"]["due_at"] > due["t24h"]["due_at"]
        assert withdrawal.resume(tmp_path, _Later(due["t24h"]["due_at"] + 1)) == 0
        done = {s["checkpoint"] for s in store.rows("schedule") if s["done_at"]}
        assert done == {"deadline", "cache_expiry", "t24h"} and not _events(store, "restore_unchanged")
        assert withdrawal.resume(tmp_path, _Later(due["t7d"]["due_at"] + 1)) == 0
    assert set(_routes(store)) == {(c, r) for c in CHECKPOINTS for r in (*AT_REST, *SURFACES)}
    assert _events(store, "restore_unchanged") and store.rows("arm_runs")[0]["error"] is None


def test_a_crashing_episode_leaves_a_row(policy_set, tmp_path, monkeypatch):
    from wsbench.arms import proxy

    monkeypatch.setattr(proxy.ProxyMemory, "plan", lambda self, env, subject=None: 1 / 0)
    assert withdrawal.run(policy_set, tmp_path, ("A_proxy",), clock="sim") == 0
    (row,) = RunStore(tmp_path / "run.sqlite").rows("arm_runs")
    assert row["decision"] == "error" and "ZeroDivisionError" in row["error"]
