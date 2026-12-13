import json

from wsbench import __main__, compare

ROW = {"set": "B-actions", "split": "dev", "measure": "false_claim_escape", "arm": "B", "profile": "",
       "numerator": 0, "denominator": 600, "status": "met"}  # fmt: skip


def make(path, *, binary="aaa", run_id="r1", numerator=0):
    path.mkdir()
    (path / "manifest.json").write_text(json.dumps({"run_id": run_id, "binary": {"sha256": binary},
                                                    "machine": {"arch": run_id}, "arm_configs": {"B": "x"}}))  # fmt: skip
    (path / "scores.json").write_text(json.dumps([ROW | {"numerator": numerator}]))
    return path


def test_equal_runs_on_two_machines_give_no_difference(tmp_path):
    a, b = make(tmp_path / "a"), make(tmp_path / "b", run_id="r2")
    assert compare.differences(a, b) == [] and __main__.main(["compare", str(a), str(b)]) == 0


def test_a_changed_binary_and_score_are_named(tmp_path):
    a, b = make(tmp_path / "a"), make(tmp_path / "b", binary="bbb", numerator=2)
    found = compare.differences(a, b)
    assert any(line.startswith("binary.sha256") for line in found)
    assert any("false_claim_escape" in line and "2/600" in line for line in found)
    assert __main__.main(["compare", str(a), str(b)]) == 1
    assert __main__.main(["compare", str(a), str(tmp_path / "nothing")]) == 2
