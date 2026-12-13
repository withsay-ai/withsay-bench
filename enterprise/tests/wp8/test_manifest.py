from wsbench import manifest, runcard


def test_digests_change_with_threshold_case_file_and_binary(tmp_path):
    thresholds, binary = tmp_path / "thresholds.toml", tmp_path / "withsay"
    cases = tmp_path / "run" / "sets" / "B-actions"
    cases.mkdir(parents=True)
    (cases / "set.json").write_text('{"set":"B-actions"}')
    (cases / "cases.jsonl").write_text("{}\n")
    thresholds.write_text("a = 1\n")
    binary.write_text("one")

    def build():
        data = manifest.build(tmp_path / "run", runcard.load(runcard.DEV_CARD), binary=binary, thresholds=thresholds)
        return data["thresholds_sha256"], data["sets"]["B-actions"]["cases_sha256"], data["binary"]["sha256"]

    first = build()
    assert all(first) and build() == first
    for i, path in enumerate((thresholds, cases / "cases.jsonl", binary)):
        before = build()
        path.write_text("changed")
        after = build()
        assert [a != b for a, b in zip(before, after)] == [j == i for j in range(3)]


def test_manifest_hash_sits_beside_it(tmp_path):
    path = manifest.write(tmp_path, {"signature": None})
    assert (tmp_path / "manifest.sha256").read_text().startswith(manifest.file_sha(path))
