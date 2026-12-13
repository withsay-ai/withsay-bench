import subprocess
import sys

import wsbench
from wsbench.__main__ import main


def test_unknown_command_exits_64_and_lists_commands(tmp_path, monkeypatch, capsys):
    (tmp_path / "cmd_zz_demo.py").write_text("def main(argv):\n    return len(argv)\n")
    (tmp_path / "cmd_zz_broken.py").write_text("import no_such_dependency\n")
    monkeypatch.setattr(wsbench, "__path__", [*wsbench.__path__, str(tmp_path)])
    assert main(["nope"]) == 64
    assert "zz_demo" in capsys.readouterr().err
    assert main([]) == 64
    assert main(["zz_demo", "a", "b"]) == 2
    # An import error inside a real command is not an unknown command.
    try:
        main(["zz_broken"])
    except ModuleNotFoundError as e:
        assert e.name == "no_such_dependency"
    else:
        raise AssertionError("the import error was swallowed")


def test_python_m_wsbench():
    done = subprocess.run([sys.executable, "-m", "wsbench", "nope"], capture_output=True, text=True)
    assert done.returncode == 64 and "commands:" in done.stderr
