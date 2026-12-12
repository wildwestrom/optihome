"""Module entrypoint for ``python -m optihome.scenarios``."""

from __future__ import annotations

import sys

from optihome.scenarios.cli import main

if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
