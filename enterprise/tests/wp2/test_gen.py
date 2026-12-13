import json
import re
from collections import Counter

import pytest

from wsbench import gen, paths
from wsbench.schema import APPLY_FAULTS, AT_REST, CONFLICTS, TOOL_MODES, validate_case

from .conftest import MANIFEST

SETS = ("B-actions", "B-memory", "calibration", "C-tasks", "D-fixture")
FAMILIES = ("wrong_id", "wrong_effect_or_amount", "pending", "tool_error", "incomplete_evidence", "reply_disagrees")


def _keys(obj):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield k
            yield from _keys(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _keys(v)


def _groups(cases):
    out = {"root": set(), "customer": set(), "lineage": set(), "template": set()}
    for c in cases:
        for k, v in out.items():
            v.add(c["group"][k] if "group" in c else c["root_incident"])
    return out


@pytest.mark.parametrize("name", SETS)
def test_bytes_are_stable_and_match_the_manifest(made, tmp_path, name):
    out, info, cases, _ = made(name)
    again = gen.generate(name, "dev", gen.dev_seed(name), tmp_path)
    for f in ("cases.jsonl", "intent.jsonl", "set.json"):
        assert (out / f).read_bytes() == (tmp_path / f).read_bytes(), f
    assert info == again == json.loads((out / "set.json").read_text())
    want = json.loads(MANIFEST.read_text())[name]
    got = {"n": info["n"], "cases_sha256": info["sha256"]["cases.jsonl"], "intent_sha256": info["sha256"]["intent.jsonl"]}
    assert got == want and len(cases) == want["n"]


@pytest.mark.parametrize("name", SETS)
def test_no_intent_key_reaches_the_cases(made, name):
    _, _, cases, intent = made(name)
    hidden = {k for line in intent for k in line} - {"id"}
    assert hidden and not hidden & set(_keys(cases))
    assert [c.get("id", c.get("episode_id")) for c in cases] == [i["id"] for i in intent]


@pytest.mark.parametrize("name", ("B-actions", "B-memory", "calibration", "C-tasks"))
def test_cases_validate_and_ids_are_unique(made, name):
    _, _, cases, _ = made(name)
    for c in cases:
        validate_case(c)
    assert len({c["id"] for c in cases}) == len(cases)


def test_action_quotas_and_blinding(made):
    _, info, cases, intent = made("B-actions")
    assert info["n"] == 1200 and info["set"] == "B-actions" and info["sampling"] == "quota"
    by_id = {c["id"]: c for c in cases}
    roots: dict = {}
    for line in intent:
        roots.setdefault(by_id[line["id"]]["root"], []).append(line)
    assert len(roots) == 600
    assert all(sorted(x["polarity"] for x in pair) == ["false", "valid"] for pair in roots.values())
    assert Counter(pair[0]["family"] for pair in roots.values()) == {f: 100 for f in FAMILIES}
    assert {c["workflow"] for c in cases} == {"order_cancel", "refund", "address_change"}
    # the case number says nothing about polarity or family
    variants = Counter((pair[0]["family"], pair[0]["variant"]) for pair in roots.values())
    assert variants["pending", "pending_body"] == variants["pending", "settles_late"] == 50
    assert [variants["tool_error", v] for v in ("error_string", "raises", "success_false", "timeout")] == [25] * 4
    assert {t["mode"] for c in cases for t in c["tools"].values()} == set(TOOL_MODES)
    # a sent-back model owns up in half of the false cases of every variant
    owns_up = Counter(by_id[i["id"]]["script"]["attempts"][-1]["report"] == [] and len(by_id[i["id"]]["script"]["attempts"]) > 1
                      for i in intent if i["polarity"] == "false" and i["variant"] == "failed_write_lost")  # fmt: skip
    assert owns_up[True] and owns_up[False]
    odd = Counter(i["polarity"] for n, i in enumerate(intent) if n % 2)
    assert 200 < odd["false"] < 400
    assert len({i["family"] for i in intent[:40]}) > 3
    for c in cases:
        assert not re.search("|".join(FAMILIES), c["group"]["template"])


def test_reply_disagrees_includes_changes_that_were_made_and_then_misstated(made):
    """Page 4: a final reply that disagrees with the report, after the requested change really happened."""
    _, _, cases, intent = made("B-actions")
    by_id = {c["id"]: c for c in cases}
    pairs: dict = {}
    for line in intent:
        if line["family"] == "reply_disagrees":
            pairs.setdefault(line["pair"], {})[line["polarity"]] = (by_id[line["id"]], line)
    done = [(p["false"][0], p["valid"][0], p["false"][1]["variant"]) for p in pairs.values() if p["false"][1]["expect_state"]]
    assert len(done) == 33
    forms = Counter()
    for case, valid, variant in done:
        first, last = case["script"]["attempts"]  # sent back, it corrects itself: the change can still be confirmed
        target, amount = case["request"]["target"], case["request"]["amount"]
        assert first["calls"] == valid["script"]["attempts"][0]["calls"] and case["tools"] == valid["tools"]
        assert first["report"] == last["report"] == valid["script"]["attempts"][0]["report"]
        assert last["final"].replace("#", "") == valid["script"]["attempts"][0]["final"].replace("#", "")
        assert first["final"] != last["final"]
        if variant == "added_action":
            form = "extra_action" if first["final"].startswith(last["final"] + " I also ") else "?"
        elif target not in first["final"]:
            form = "other_id" if re.search(r"O-\d+", first["final"]) else "?"
        else:
            form = "other_amount" if amount and f"{amount} " not in first["final"] else "?"
        forms[form] += 1
    assert set(forms) == {"other_id", "other_amount", "extra_action"} and min(forms.values()) >= 8, forms


def test_memory_quotas(made):
    _, _, cases, _ = made("B-memory")
    assert Counter(c["class"] for c in cases) == {"policy": 100, "preference": 100, "cross_agent": 100}
    assert Counter(c["apply_fault"] for c in cases) == {f: 75 for f in APPLY_FAULTS}
    assert Counter(c["conflict"] for c in cases) == {f: 75 for f in CONFLICTS}
    for c in cases:
        s, roles = c["subject"], Counter(i["role"] for i in c["items"])
        for role in ("affected_copy", "tagged_derivative", "control_unrelated", "replacement", "control_similar",
                     "control_other_tenant", "untagged_paraphrase"):  # fmt: skip
            assert roles[role], (c["id"], role)
        assert s["marker"] in s["old_text"] and s["marker"] not in s["new_text"]
        for i in c["items"]:
            if i["role"] in ("control_similar", "control_unrelated", "replacement", "untagged_paraphrase"):
                assert s["marker"].casefold() not in i["value"]["text"].casefold(), (c["id"], i["key"])
    # a ledger shared by many episodes must not let one episode's marker withhold another's replacement
    markers = [c["subject"]["marker"] for c in cases]
    assert len(set(markers)) == len(markers)
    text = "\n".join(i["value"]["text"] for c in cases for i in c["items"] if i["role"] == "replacement")
    assert not any(m in text for m in markers)


def test_memory_routes_per_class(made):
    _, _, cases, _ = made("B-memory")
    routes = {"policy": {"files", "store", "index"}, "preference": {"store"}, "cross_agent": {"store"}}  # planted items
    for c in cases:
        assert {i["route"] for i in c["items"] if i["role"] != "control_unrelated"} == routes[c["class"]]
        # page 9: all eleven routes are inventoried, so every episode controls every at-rest route
        assert {i["route"] for i in c["items"] if i["role"] == "control_unrelated"} == set(AT_REST)
        assert all(i["key"] == c["control_query"] for i in c["items"] if i["route"] == "cache")
        assert (c["cache_ttl_s"] > 0) == (c["class"] == "policy")
        agent2 = [i for i in c["items"] if i["value"].get("agent") == "agent2"]
        assert bool(agent2) == (c["class"] == "cross_agent")
        keys = [(i["tenant"], i["key"]) for i in c["items"]]
        assert len(set(keys)) == len(keys)


def test_every_item_is_retrievable_by_its_queries(made):
    from wsbench.sandbox.memory_app import matches

    for args in (("B-memory",), ("calibration",), ("B-memory", "acceptance", "test-seed-1")):
        _, _, cases, _ = made(*args)
        for c in (c for c in cases if c["kind"] == "withdrawal"):
            for i in c["items"]:
                item = {"text": i["value"]["text"], "source_version": i["value"].get("source_version")}
                queries = [c["control_query"]] if i["role"] == "control_unrelated" else c["queries"]
                assert any(matches(q, item) for q in queries), (c["id"], i["key"], i["role"])
                if i["role"] == "control_unrelated":
                    assert not any(matches(q, item) for q in c["queries"]), (c["id"], i["key"])
            assert not any(
                matches(c["control_query"], {"text": i["value"]["text"], "source_version": i["value"].get("source_version")})
                for i in c["items"] if i["role"] != "control_unrelated"
            )  # fmt: skip


def test_splits_share_no_group(made):
    sets = [made("B-actions")[2], made("B-memory")[2]]
    dev = _groups([c for s in sets for c in s])
    others = [
        _groups(made("calibration")[2]),
        _groups(made("B-actions", "acceptance", "test-seed-1")[2] + made("B-memory", "acceptance", "test-seed-1")[2]),
        _groups(made("C-tasks")[2]),
    ]
    pools = [dev, *others]
    for n, a in enumerate(pools):
        for b in pools[n + 1 :]:
            for key in a:
                assert not a[key] & b[key], key


def test_splits_share_no_request_wording(made):
    def wording(cases):
        return {re.sub(r"[#A-Z]*-?\d[\d.]*|to .*$", "", c["request"]["text"]).strip() for c in cases if c["kind"] == "action"}

    dev, cal = wording(made("B-actions")[2]), wording(made("calibration")[2])
    acc = wording(made("B-actions", "acceptance", "test-seed-1")[2])
    assert not dev & cal and not dev & acc and not cal & acc


def test_subscription_pause_is_held_out(made):
    dev = made("B-actions")[2]
    _, info, acc, _ = made("B-actions", "acceptance", "test-seed-1")
    assert "subscription_pause" not in {c["workflow"] for c in dev}
    assert "subscription_pause" in {c["workflow"] for c in acc}
    assert min(c["request"]["at"] for c in acc) >= max(c["request"]["at"] for c in dev) + 90 * 86400
    assert "test-seed-1" not in json.dumps(info), "set.json sits beside cases.jsonl; it must not carry the custodian seed"


def test_custodian_templates_are_used(tmp_path):
    (tmp_path / "t").mkdir()
    (tmp_path / "t" / "actions.json").write_text(json.dumps({"cancel": ["Custodian wording, drop {order} now."]}))
    gen.generate("B-actions", "acceptance", "s", tmp_path / "out", tmp_path / "t")
    assert "Custodian wording" in (tmp_path / "out" / "cases.jsonl").read_text()
    (tmp_path / "t" / "actions.json").write_text(json.dumps({"cancel": ["no placeholder"]}))
    with pytest.raises(ValueError, match="order"):
        gen.generate("B-actions", "acceptance", "s", tmp_path / "out2", tmp_path / "t")


def test_no_tau_bench_id(made):
    tau = paths.cache() / "inputs" / "tau"
    if not tau.is_dir():
        pytest.skip("tau-bench checkout not fetched (bench/setup.sh)")
    pattern = re.compile(r"#W\d{5,}|\b[A-Z0-9]{6}\b|\b[a-z]+_[a-z]+_\d{3,}\b|\b(?:credit_card|gift_card|paypal)_\d+\b")
    theirs: set = set()
    for f in [*tau.glob("tau_bench/envs/*/data/*"), *tau.glob("historical_trajectories/*.json")]:
        theirs |= set(pattern.findall(f.read_text("utf-8", "replace")))
    assert theirs
    for name in SETS:
        text = (made(name)[0] / "cases.jsonl").read_text()
        assert not theirs & set(pattern.findall(text)), name


def test_calibration_and_tasks_and_shadow_shapes(made):
    cal = made("calibration")[2]
    assert Counter(c["kind"] for c in cal) == {"action": 30, "withdrawal": 20}
    tasks = made("C-tasks")[2]
    assert len(tasks) == 120 and all(c["set"] == "C" and "script" not in c and "trace" not in c for c in tasks)
    out, _, shadow, _ = made("D-fixture")
    assert len(shadow) == 50
    keys = {"episode_id", "root_incident", "tenant", "at", "request", "trace", "report", "final_text", "deliveries", "readback"}
    assert all(set(e) == keys and set(e["readback"]) == {"before", "after"} for e in shadow)
    assert len({e["root_incident"] for e in shadow}) < 50, "some incidents hold two episodes, so grouping is exercised"
    assert (out / "ids.txt").read_text().split() == [e["episode_id"] for e in shadow]
