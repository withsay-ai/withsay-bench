"""A throwaway PostgreSQL cluster (R5): its own directory and socket, no TCP, deleted on exit."""

import os
import random
import shutil
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path

_active: str | None = None


def initdb() -> str | None:
    found = shutil.which("initdb")
    if found:
        return found
    candidates = [*Path("/opt/homebrew/opt").glob("postgresql*/bin/initdb"), *Path("/usr/lib/postgresql").glob("*/bin/initdb")]
    return str(sorted(candidates)[-1]) if candidates else None


@contextmanager
def cluster(work: Path):
    """Yield a conninfo string, or None when initdb is absent. Inside another `cluster` it yields that one.

    `work` is not used for the files: macOS caps a socket path near 104 bytes, and run directories are long, so
    data and socket live in a short `mkdtemp` directory.
    """
    global _active
    if _active is not None:
        yield _active
        return
    exe = initdb()
    if exe is None:
        yield None
        return
    pg_ctl = str(Path(exe).with_name("pg_ctl"))
    home = Path(tempfile.mkdtemp(prefix="wsbpg-"))
    data, log = home / "data", home / "log"
    env = os.environ | {"LC_ALL": "C"}  # without it macOS postgres refuses to start in some locales
    port = random.SystemRandom().randint(20_000, 60_000)  # names the socket file; 5432 is out of range

    def run(*args: str) -> None:
        done = subprocess.run(args, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120)
        if done.returncode:
            tail = log.read_text("utf-8", "replace")[-2000:] if log.is_file() else ""
            raise RuntimeError(f"{Path(args[0]).name} failed: {done.stderr}{tail}")

    try:
        run(exe, "-D", str(data), "-U", "bench", "-A", "trust", "-E", "UTF8", "--no-locale")
        options = f"-c listen_addresses='' -c unix_socket_directories='{home}' -c port={port} -c fsync=off"
        try:
            run(pg_ctl, "-D", str(data), "-l", str(log), "-o", options, "-w", "start")
            _active = f"host={home} port={port} user=bench dbname=postgres"
            yield _active
        finally:
            _active = None
            subprocess.run([pg_ctl, "-D", str(data), "-m", "immediate", "-w", "stop"], env=env, capture_output=True,
                           timeout=60)  # fmt: skip
    finally:
        shutil.rmtree(home, ignore_errors=True)
