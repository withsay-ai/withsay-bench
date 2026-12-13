import json

from wsbench import cmd_gen, cmd_seal
from wsbench.schema import ARMS, sha256_text


def test_gen_and_seal(tmp_path, capsys):
    out, custody = tmp_path / "set", tmp_path / "custody"
    assert cmd_gen.main(["--set", "calibration", "--split", "dev", "--out", str(out)]) == 0
    intent = (out / "intent.jsonl").read_text("utf-8")
    assert cmd_seal.main([str(out), "--custody", str(custody), "--custodian", "c1"]) == 0
    assert not (out / "intent.jsonl").exists() and (custody / "intent.jsonl").read_text("utf-8") == intent
    seal = json.loads((out / "seal.json").read_text())
    assert seal["cases_sha256"] == sha256_text((out / "cases.jsonl").read_text("utf-8"))
    assert seal["intent_sha256"] == sha256_text(intent) and seal["custodian"] == "c1" and seal["sealed_at"]
    names = json.loads((custody / "arm_map.json").read_text())
    assert set(names) == {f"arm-{n}" for n in range(1, len(ARMS) + 1)} and sorted(names.values()) == sorted(ARMS)
    assert not (out / "arm_map.json").exists()
    assert cmd_seal.main([str(out), "--check", "--custody", str(custody)]) == 0
    assert cmd_seal.main([str(out), "--custody", str(custody)]) != 0, "a second seal must not replace the first"
    assert json.loads((out / "seal.json").read_text()) == seal
    with (out / "cases.jsonl").open("a") as f:
        f.write("{}\n")
    assert cmd_seal.main([str(out), "--check"]) != 0
    assert "cases.jsonl" in capsys.readouterr().err


def test_acceptance_needs_the_custodian_seed_file(tmp_path, capsys):
    assert cmd_gen.main(["--set", "B-actions", "--split", "acceptance", "--out", str(tmp_path)]) != 0
    seed = tmp_path / "seed"
    seed.write_text("a secret\n")
    assert cmd_gen.main(["--set", "B-actions", "--split", "acceptance", "--seed-file", str(seed), "--out", str(tmp_path / "s")]) == 0
    assert "a secret" not in (tmp_path / "s" / "set.json").read_text()
    assert cmd_gen.main(["--set", "B-actions", "--split", "dev", "--seed-file", str(seed), "--out", str(tmp_path / "d")]) != 0
