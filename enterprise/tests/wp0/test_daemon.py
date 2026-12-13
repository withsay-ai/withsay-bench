import os
import pwd
import time
from pathlib import Path

import pytest
from withsay import WithsayUnavailable

from wsbench.daemon import BenchDaemon

REAL_HOME = Path(pwd.getpwuid(os.getuid()).pw_dir)


def _mtimes():
    return {n: (REAL_HOME / n).stat().st_mtime_ns if (REAL_HOME / n).exists() else None for n in (".withsay", ".claude")}


@pytest.fixture(autouse=True)
def real_home_untouched():
    before = _mtimes()
    yield
    assert _mtimes() == before


def _verify(d):
    import json

    return json.loads(d.run("verify", "--json", check=True).stdout)


def test_start_health_and_files(daemon):
    assert daemon.root.name == "r" and daemon.home.name == "home"
    with daemon.client(timeout=5) as c:
        assert "evidence_levels" in c.health()["capabilities"]
    assert daemon.public_key().strip()
    assert isinstance(daemon.checkpoints(), str)


def test_kill_then_start_keeps_the_ledger(daemon):
    with daemon.client(timeout=5) as c:
        c.witness(text="I created the file notes.txt.", trace={"calls": []})
        before = c.health()
    assert before["ledger_size"] > 0
    daemon.kill()
    daemon.start()
    with daemon.client(timeout=5) as c:
        after = c.health()
    assert (after["origin"], after["ledger_size"]) == (before["origin"], before["ledger_size"])
    assert _verify(daemon)["ok"] is True
    daemon.restart()
    with daemon.client(timeout=5) as c:
        assert c.health()["origin"] == before["origin"]


def test_pause_times_out_and_cont_recovers(daemon):
    daemon.pause()
    started = time.monotonic()
    with daemon.client(timeout=1) as c, pytest.raises(WithsayUnavailable):
        c.health()
    assert time.monotonic() - started < 4
    daemon.cont()
    with daemon.client(timeout=5) as c:
        assert c.health()["version"]


def test_stop_while_paused_keeps_base(tmp_path):
    d = BenchDaemon(tmp_path).start()
    d.pause()
    d.stop()
    assert (d.root / ".withsay").is_dir() and (d.home / "keys" / "key.pub").is_file()


def test_long_base_path_starts(tmp_path):
    # Run directories are deeper than a unix socket path may be.
    with BenchDaemon(tmp_path / ("x" * 100) / ("y" * 100)) as d, d.client(timeout=5) as c:
        assert c.health()["version"]


def test_env_is_isolated(tmp_path, monkeypatch):
    for name in ("WITHSAY_SERVE", "CLAUDE_CODE_X", "GIT_DIR"):
        monkeypatch.setenv(name, "leak")
    d = BenchDaemon(tmp_path, extra_env={"BENCH_EXTRA": "1"})
    assert not {"WITHSAY_SERVE", "CLAUDE_CODE_X", "GIT_DIR"} & set(d.env)
    assert d.env["BENCH_EXTRA"] == "1"
    for name in ("HOME", "WITHSAY_HOME", "XDG_CONFIG_HOME", "WITHSAY_KEY_DIR", "CLAUDE_CONFIG_DIR", "CODEX_HOME",
                 "WITHSAY_SYSTEM_CONFIG", "WITHSAY_ROOT", "GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM"):  # fmt: skip
        assert Path(d.env[name]).is_relative_to(tmp_path), name


def test_refuses_the_real_home(tmp_path):
    base = tmp_path / "base"
    base.mkdir()
    (base / "home").symlink_to(REAL_HOME)
    for d in (BenchDaemon(base), BenchDaemon(tmp_path / "other", extra_env={"HOME": str(REAL_HOME)})):
        with pytest.raises(RuntimeError, match="real home"):
            d.start()
        with pytest.raises(RuntimeError, match="real home"):
            d.run("uninstall")
        assert not d.root.exists()
