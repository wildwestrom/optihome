"""Command-line entrypoint for generating Seoul housing-search scenario JSONL datasets."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from optihome.scenarios.models import ScenarioArchetype, scenario_to_jsonl_line
from optihome.scenarios.sampler import DEFAULT_ARCHETYPE_WEIGHTS, generate_scenarios
from optihome.scenarios.workplaces import (
    DEFAULT_JUSO_SEOUL_PATH,
    DEFAULT_WORKPLACE_CACHE_PATH,
    WorkplacePool,
)


def _parse_archetypes(raw: str | None) -> tuple[ScenarioArchetype, ...] | None:
    if not raw:
        return None
    parsed: list[ScenarioArchetype] = []
    for item in raw.split(","):
        cleaned = item.strip()
        if cleaned:
            parsed.append(ScenarioArchetype(cleaned))
    return tuple(parsed) or None


def build_parser() -> argparse.ArgumentParser:
    """Construct the argument parser for ``python -m optihome.scenarios``."""
    parser = argparse.ArgumentParser(
        prog="optihome.scenarios",
        description="Procedurally generate Seoul housing-search scenario prompts in JSONL format.",
    )
    parser.add_argument(
        "--count",
        type=int,
        default=500,
        help="Number of scenarios to generate (default: 500).",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=42,
        help="Random seed for deterministic generation (default: 42).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Output JSONL file path. Writes to stdout when omitted.",
    )
    parser.add_argument(
        "--archetypes",
        type=str,
        default=None,
        help=(
            "Comma-separated subset of archetypes to sample from "
            "(standard,partial,tight,broad,dual_income)."
        ),
    )
    parser.add_argument(
        "--partial-ratio",
        type=float,
        default=None,
        help="Override the sampling probability (0.0 to 1.0) of partial scenarios.",
    )
    parser.add_argument(
        "--id-prefix",
        type=str,
        default="seoul",
        help="Prefix for scenario IDs (default: seoul).",
    )
    parser.add_argument(
        "--juso-path",
        type=Path,
        default=DEFAULT_JUSO_SEOUL_PATH,
        help="Path to Juso match_build_seoul.txt.",
    )
    parser.add_argument(
        "--cache-path",
        type=Path,
        default=DEFAULT_WORKPLACE_CACHE_PATH,
        help="Path to cached Seoul workplace JSONL index.",
    )
    return parser


def _build_weights(partial_ratio: float | None) -> dict[ScenarioArchetype, float] | None:
    if partial_ratio is None:
        return None
    if not (0.0 <= partial_ratio <= 1.0):
        raise ValueError(f"--partial-ratio must be between 0.0 and 1.0, got {partial_ratio}")
    base = dict(DEFAULT_ARCHETYPE_WEIGHTS)
    other_total = sum(w for a, w in base.items() if a is not ScenarioArchetype.PARTIAL)
    rem = 1.0 - partial_ratio
    weights: dict[ScenarioArchetype, float] = {ScenarioArchetype.PARTIAL: partial_ratio}
    for arch, w in base.items():
        if arch is not ScenarioArchetype.PARTIAL:
            weights[arch] = (w / other_total) * rem if other_total > 0 else 0.0
    return weights


def main(argv: Sequence[str] | None = None) -> int:
    """Run the scenario generator CLI and return a POSIX exit status."""
    args = build_parser().parse_args(argv)
    archetypes = _parse_archetypes(args.archetypes)
    archetype_weights = _build_weights(args.partial_ratio)
    pool = WorkplacePool.from_default_sources(
        juso_file=args.juso_path,
        cache_path=args.cache_path,
    )
    scenarios = generate_scenarios(
        count=args.count,
        seed=args.seed,
        workplace_pool=pool,
        archetypes=archetypes,
        archetype_weights=archetype_weights,
        id_prefix=args.id_prefix,
    )

    lines = [scenario_to_jsonl_line(s) for s in scenarios]
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    else:
        for line in lines:
            sys.stdout.write(line + "\n")
    return 0
