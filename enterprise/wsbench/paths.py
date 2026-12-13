import os
import secrets
import time
from pathlib import Path

BENCH = Path(__file__).resolve().parents[1]

def _repo() -> Path:
    """The withsay checkout that holds clients/python/src and spec/: $WITHSAY_REPO, else the nearest parent that has them."""
    if os.environ.get("WITHSAY_REPO"):
        return Path(os.environ["WITHSAY_REPO"]).resolve()
    for p in BENCH.parents:
        if (p / "clients" / "python" / "src").is_dir():
            return p
    return BENCH.parent


REPO = _repo()

_BINARIES = {"WITHSAY_BIN": "withsay-abd19c5", "WITHSAY_BIN_BASELINE": "withsay-wave0"}


def bench_home() -> Path:
    return Path(os.environ.get("BENCH_HOME") or BENCH)


def cache() -> Path:
    return bench_home() / ".cache"


def binary(var: str = "WITHSAY_BIN") -> Path:
    value = os.environ.get(var)
    if value and os.path.isfile(value):
        return Path(value).absolute()
    wanted = bench_home() / ".bin" / _BINARIES.get(var, "withsay")
    raise SystemExit(f"{var} is unset or names no file; run: export {var}={wanted}")


def new_run_dir(out: Path | None = None) -> Path:
    """`out`, else a fresh bench/out/<run_id>; an existing run directory is reused."""
    run = Path(out) if out else bench_home() / "out" / f"{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(3)}"
    run = run.absolute()
    for sub in ("work", "roots", "custody"):
        (run / sub).mkdir(parents=True, exist_ok=True)
    return run
