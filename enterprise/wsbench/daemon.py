"""A `withsay serve` on a base directory the caller keeps, with an isolated HOME (rule R3)."""

from __future__ import annotations

import os
import pwd
import signal
import subprocess
import time
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import paths

if TYPE_CHECKING:
    import withsay


class BenchDaemon:
    root: Path
    home: Path
    env: dict[str, str]
    endpoint: Path

    def __init__(
        self,
        base: Path,
        *,
        bin: Path | None = None,
        tcp: bool = True,
        timeout: float = 10.0,
        serve_args: tuple[str, ...] = (),
        extra_env: Mapping[str, str] | None = None,
    ) -> None:
        self.base = Path(base).absolute()
        self.bin = Path(bin).absolute() if bin else paths.binary()
        self.tcp, self.timeout, self.serve_args = tcp, timeout, tuple(serve_args)
        self.root, home = self.base / "r", self.base / "home"
        self.home = home
        self.endpoint = self.root / ".withsay" / "run" / "serve.json"
        gitconfig = str(self.base / "gitconfig")
        # The recipe of withsay.testing.Daemon.start.
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("WITHSAY_", "CLAUDE_", "GIT_"))}
        self.env.update(
            HOME=str(home), WITHSAY_HOME=str(home / "withsay"), XDG_CONFIG_HOME=str(home / ".config"),
            WITHSAY_KEY_DIR=str(home / "keys"), CLAUDE_CONFIG_DIR=str(home / ".claude"),
            CODEX_HOME=str(home / ".codex"), WITHSAY_SYSTEM_CONFIG=str(self.base / "absent.toml"),
            WITHSAY_ROOT=str(self.root), GIT_CONFIG_GLOBAL=gitconfig, GIT_CONFIG_SYSTEM=gitconfig,
        )  # fmt: skip
        self.env.update(extra_env or {})
        self._proc: subprocess.Popen[bytes] | None = None

    def _refuse_real_home(self) -> None:
        real = pwd.getpwuid(os.getuid()).pw_dir
        for home in (self.home, Path(self.env["HOME"])):
            if home.exists() and os.path.samefile(home, real):
                raise RuntimeError(f"refusing to run: {home} is the real home directory")

    def start(self) -> BenchDaemon:
        if self._proc is not None and self._proc.poll() is None:
            return self
        self._refuse_real_home()
        self.root.mkdir(parents=True, exist_ok=True)
        self.home.mkdir(exist_ok=True)
        (self.base / "gitconfig").touch()
        initialised = self.base / "initialised"
        if not initialised.exists():
            self.run("init", "--harness", "none", check=True)
            initialised.touch()
        # A killed daemon leaves its serve.json behind; waiting must not accept it.
        self.endpoint.unlink(missing_ok=True)
        tcp = ["--tcp", "127.0.0.1:0"] if self.tcp else []
        serve = [str(self.bin), "--root", str(self.root), "serve", *tcp, *self.serve_args]
        log_path = self.base / "serve.log"
        with open(log_path, "ab") as log:
            self._proc = subprocess.Popen(serve, env=self.env, cwd=self.root, stdin=subprocess.DEVNULL,
                                          stdout=subprocess.DEVNULL, stderr=log)  # fmt: skip
        deadline = time.monotonic() + self.timeout
        while not self.endpoint.is_file():
            if self._proc.poll() is not None or time.monotonic() > deadline:
                self.stop()
                raise RuntimeError(f"withsay serve did not start: {log_path.read_text(errors='replace')[-2000:]}")
            time.sleep(0.02)
        return self

    def stop(self) -> None:
        """SIGTERM, 5 s, SIGKILL; the base directory stays."""
        if self._proc is None:
            return
        self._proc.terminate()
        self._proc.send_signal(signal.SIGCONT)  # a paused daemon cannot act on SIGTERM
        try:
            self._proc.wait(5)
        except subprocess.TimeoutExpired:
            self._proc.kill()
            self._proc.wait()
        self._proc = None

    def kill(self) -> None:
        self._running().kill()
        self._running().wait()
        self._proc = None

    def pause(self) -> None:
        self._running().send_signal(signal.SIGSTOP)

    def cont(self) -> None:
        self._running().send_signal(signal.SIGCONT)

    def _running(self) -> subprocess.Popen[bytes]:
        if self._proc is None:
            raise RuntimeError("the daemon is not running")
        return self._proc

    def restart(self) -> BenchDaemon:
        self.stop()
        return self.start()

    def run(self, *args: str, check: bool = False) -> subprocess.CompletedProcess[str]:
        self._refuse_real_home()
        cmd = [str(self.bin), "--root", str(self.root), *args]
        return subprocess.run(cmd, env=self.env, cwd=self.root, capture_output=True, text=True, check=check)

    def client(self, **kwargs: Any) -> withsay.Client:
        from withsay import Client  # imported late: rule and oracle code may run without the client on the path

        return Client(self.endpoint, **kwargs)

    def public_key(self) -> str:
        return (self.home / "keys" / "key.pub").read_text("utf-8")

    def checkpoints(self) -> str:
        return (self.root / ".withsay" / "log" / "checkpoints.txt").read_text("utf-8")

    def __enter__(self) -> BenchDaemon:
        return self.start()

    def __exit__(self, *exc: object) -> None:
        self.stop()
