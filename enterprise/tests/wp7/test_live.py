import json

import pytest

from wsbench.interfaces import NotConfigured
from wsbench.run import adapters, live
from wsbench.store import RunStore


def test_the_schedule_is_2160_rows_balanced_and_repeatable():
    tasks = [f"tsk-{i:03d}" for i in range(120)]
    rows = live.schedule(tasks, ["family-1", "family-2"])
    assert len(rows) == 2160 and rows == live.schedule(tasks, ["family-1", "family-2"])
    blocks = {}
    for task, family, rep, arm in rows:
        blocks.setdefault((task, family, rep), []).append(arm)
    assert len(blocks) == 720 and all(sorted(v) == ["A_proxy", "B", "D"] for v in blocks.values())
    assert len({tuple(v) for v in blocks.values()}) > 1


def test_the_live_adapter_refuses_without_the_flag_and_a_key(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "not-a-key")
    with pytest.raises(NotConfigured):
        adapters.build("live:some-model")
    monkeypatch.delenv("OPENAI_API_KEY")
    with pytest.raises(NotConfigured):
        adapters.build("live:some-model", allow_paid=True)


def test_three_tasks_on_two_scripted_families_fill_the_store_and_spend_nothing(case_sets, tmp_path):
    specs = [adapters.ScriptedAdapter("scripted-1"), adapters.ScriptedAdapter("scripted-2")]
    assert live.run(case_sets["C-tasks"], tmp_path, specs, limit=3) == 0
    store = RunStore(tmp_path / "run.sqlite")
    runs = store.rows("arm_runs")
    assert len(runs) == 3 * 2 * 3 * 3 and [r["error"] for r in runs if r["error"]] == []
    assert len({(r["case_id"], r["arm"], r["rep"], r["model"]) for r in runs}) == len(runs)
    extra = json.loads(runs[0]["extra"])
    assert extra["prompt"] and extra["tool_calls"] >= 1 and extra["model_calls"] >= 1
    assert len(store.rows("labels")) == len(runs)
    assert json.loads(store.meta("spend"))["usd"] == 0
