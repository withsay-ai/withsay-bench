import pytest

from wsbench import cost

CFG = {
    "rate_per_minute": 2.0,
    "minutes": {"hold": 5, "escalation": 10, "conflict": 4, "withdrawal_review": 3},
    "price_per_model_call": 0.5,
    "storage_month": 10, "monitoring_month": 20, "support_month": 30,
    "integration_cost": 1200, "amortisation_months": 12,
}  # fmt: skip


def three_rows(synth):
    for cid, decision, delivery in (("c0", "held", "held"), ("c1", "escalated", "escalated"), ("c2", "released", "delivered")):
        synth.action(cid, f"r-{cid}")
        synth.run(cid, "B", decision=decision, extra={"model_calls": 2})
        synth.label(cid, "B", "true", delivery)


def test_totals_by_hand(synth):
    three_rows(synth)
    (row,) = cost.cost_table(synth.store, CFG)
    # 15 min x 2.0 + 6 calls x 0.5 + 10 + 20 + 30 + 1200 / 12 = 193
    assert (row["arm"], row["operator_minutes"], row["model_calls"], row["total"]) == ("B", 15.0, 6, 193.0)
    assert row["reviews"] == {"hold": 1, "escalation": 1, "conflict": 0, "withdrawal_review": 0}
    assert (row["correct_resolutions"], row["cost_per_correct_resolution"]) == (1, 193.0)
    assert (row["eligible"], row["cost_per_1000_eligible"]) == (3, pytest.approx(193 / 3 * 1000))
    assert row["inputs"] == "illustrative inputs" and row["minutes_source"] == "cost.toml"
    assert row["buying_rule"]["status"] == "not_computed"


def test_reviewer_seconds_replace_placeholder_minutes(synth):
    three_rows(synth)
    synth.label("c0", "B", "true", "held", source="reviewer_1", seconds=60)
    synth.label("c0", "B", "true", "held", source="reviewer_2", seconds=180)
    (row,) = cost.cost_table(synth.store, CFG)
    assert (row["operator_minutes"], row["minutes_source"]) == (12.0, "mixed")


def test_buying_rule_from_timed_withdrawals(synth):
    for i in range(10):
        synth.episode(f"m{i}")
        for arm, seconds in (("B", 100), ("D", 70)):
            synth.canary_episode(f"m{i}", arm)
            synth.label(f"m{i}", arm, "true", "none", source="reviewer_1", seconds=seconds)
    rows = {r["arm"]: r for r in cost.cost_table(synth.store, CFG | {"illustrative": False})}
    rule = rows["D"]["buying_rule"]
    assert rule["status"] == "met" and rule["ratio"] == pytest.approx(0.7)
    assert rule["interval"] == [pytest.approx(0.7), pytest.approx(0.7)]
    assert rows["D"]["reviews"]["withdrawal_review"] == 10 and rows["D"]["inputs"] == "customer inputs"
    assert rows["D"]["correct_resolutions"] == 10


def test_buying_rule_compares_a_profiled_arm_with_an_unprofiled_b(synth):
    synth.episode("m0")
    for arm, profile, seconds in (("B", "", 100), ("D", "shared_root", 90)):
        synth.canary_episode("m0", arm, profile=profile)
        synth.label("m0", arm, "true", "none", source="reviewer_1", seconds=seconds, profile=profile)
    rows = {r["arm"]: r for r in cost.cost_table(synth.store, CFG)}
    assert rows["D"]["buying_rule"]["status"] == "not_met"


def test_nothing_correct_gives_no_ratio(synth):
    synth.action("c0", "r0")
    synth.label("c0", "B", "false", "held")
    (row,) = cost.cost_table(synth.store, CFG)
    assert row["correct_resolutions"] == 0 and row["cost_per_correct_resolution"] is None


def test_avoided_harm_only_from_set_d():
    assert cost.avoided_harm("D", 0.001, (1000.0, 5000.0)) == (1.0, 5.0)
    for source in ("A", "B", "B-actions", "D-fixture"):
        with pytest.raises(ValueError):
            cost.avoided_harm(source, 0.5, (1.0, 2.0))
