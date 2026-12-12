"""Module entry point for ``python -m optihome.benchmarks``."""

from __future__ import annotations

import sys

from optihome.benchmarks.cli import main

if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
