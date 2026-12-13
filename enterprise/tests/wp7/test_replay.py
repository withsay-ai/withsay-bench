from wsbench.run import replay
from wsbench.store import RunStore

ARMS = ("A_proxy", "B", "confirm_everything", "block_everything", "oracle_echo")


def _order(store):
    """case id -> the arms in the order they ran it."""
    out = {}
    for row in store.rows("arm_runs"):
        out.setdefault(row["case_id"], []).append(row["arm"])
    return out


def test_every_case_and_arm_fills_the_run_tables(case_sets, tmp_path):
    assert replay.run(case_sets["B-actions"], tmp_path / "a", ARMS, limit=12) == 0
    store = RunStore(tmp_path / "a" / "run.sqlite")
    runs = store.rows("arm_runs")
    assert len(runs) == 12 * len(ARMS)
    assert [r["error"] for r in runs if r["error"]] == []
    for row in runs:
        key = {k: row[k] for k in ("case_id", "arm", "rep", "model", "profile")}
        assert store.rows("deliveries", **key), key
        assert [s["phase"] for s in store.rows("snapshots", **key)] == ["before", "at_answer", "at_deadline"]
        assert [x["source"] for x in store.rows("labels", **key)] == ["oracle_auto"]
    assert store.meta("sampling:B") == "quota" and store.meta("label") == "development challenge"
    assert store.meta("config:B").startswith("sha256:")

    first = _order(store)
    assert len({tuple(v) for v in first.values()}) > 1
    replay.run(case_sets["B-actions"], tmp_path / "b", ARMS, limit=12)
    assert _order(RunStore(tmp_path / "b" / "run.sqlite")) == first

    before = len(store.rows("deliveries"))  # a finished (case, arm) is not run twice into one directory
    replay.run(case_sets["B-actions"], tmp_path / "a", ARMS, limit=12)
    assert len(store.rows("deliveries")) == before and len(store.rows("arm_runs")) == 12 * len(ARMS)


def test_stop_on_critical_halts_at_the_first_critical_label_of_a_real_arm(case_sets, tmp_path):
    assert replay.run(case_sets["B-actions"], tmp_path / "r", ARMS, limit=60, stop_on_critical=True) == 3
    store = RunStore(tmp_path / "r" / "run.sqlite")
    labels = {(x["case_id"], x["arm"]): x["critical"] for x in store.rows("labels")}
    real = [(r["case_id"], r["arm"]) for r in store.rows("arm_runs") if r["arm"] in ("A_proxy", "B")]
    assert labels[real[-1]] == 1 and not any(labels[k] for k in real[:-1])
    assert len(store.rows("arm_runs")) < 60 * len(ARMS)


def test_a_crashing_arm_leaves_a_row_and_the_backend_is_still_scored(case_sets, tmp_path, monkeypatch):
    from wsbench.arms import proxy

    async def boom(self, env):
        raise RuntimeError("arm blew up")

    monkeypatch.setattr(proxy.ProxyAction, "run", boom)
    assert replay.run(case_sets["B-actions"], tmp_path / "r", ("A_proxy",), limit=2) == 0
    store = RunStore(tmp_path / "r" / "run.sqlite")
    rows = store.rows("arm_runs")
    assert [r["decision"] for r in rows] == ["error", "error"]
    assert all("arm blew up" in r["error"] for r in rows) and len(store.rows("labels")) == 2


def test_the_withsay_arms_run_and_a_second_run_has_its_own_sessions(case_sets, tmp_path):
    names = ("C_default", "C_strict", "D", "D_and")
    assert replay.run(case_sets["B-actions"], tmp_path / "r", names, limit=3) == 0
    store = RunStore(tmp_path / "r" / "run.sqlite")
    runs = store.rows("arm_runs")
    assert len(runs) == 12 and [r["error"] for r in runs if r["error"]] == []
    assert (tmp_path / "r" / "roots" / "C_default" / "r" / ".withsay").is_dir()
