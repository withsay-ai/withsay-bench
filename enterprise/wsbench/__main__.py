"""`python -m wsbench <cmd> ...` runs `wsbench.cmd_<cmd>.main(argv)`. Packages add cmd_*.py; this file is frozen."""

import importlib
import pkgutil
import sys

import wsbench


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    commands = sorted(m.name[4:] for m in pkgutil.iter_modules(wsbench.__path__) if m.name.startswith("cmd_"))
    if not argv or argv[0] not in commands:
        print(f"usage: python -m wsbench <command> [args]\ncommands: {', '.join(commands) or '(none yet)'}", file=sys.stderr)
        return 64
    return importlib.import_module(f"wsbench.cmd_{argv[0]}").main(argv[1:])


if __name__ == "__main__":
    sys.exit(main())
