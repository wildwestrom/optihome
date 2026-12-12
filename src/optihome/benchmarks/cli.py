"""Command-line entry point for generating, running, and reporting classifier benchmarks."""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from pathlib import Path

from optihome.benchmarks.cases import (
    generate_benchmark_cases,
    load_cases_jsonl,
    save_cases_jsonl,
)
from optihome.benchmarks.pricing import load_pricing_overrides
from optihome.benchmarks.registry import DEFAULT_MODEL_SPECS, resolve_model_specs
from optihome.benchmarks.report import generate_report
from optihome.benchmarks.runner import run_e2e_benchmark, run_isolated_benchmark
from optihome.scenarios import (
    SEOUL_LANDMARKS,
    WorkplacePool,
    generate_scenarios,
    load_or_build_workplace_index,
)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m optihome.benchmarks",
        description="Benchmark decision models (Jev, Liquid, Fastino GLiDE) vs. regular LLMs.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    gen = sub.add_parser("generate", help="Generate deterministic frozen benchmark cases JSONL.")
    gen.add_argument("--cases-per-op", type=int, default=50)
    gen.add_argument("--seed", type=int, default=42)
    gen.add_argument("--output", type=Path, default=Path(".cache/benchmarks/cases.jsonl"))
    gen.add_argument("--landmarks-only", action="store_true")

    run = sub.add_parser("run", help="Run isolated classifier benchmark over frozen cases.")
    run.add_argument("--cases", type=Path, default=Path(".cache/benchmarks/cases.jsonl"))
    run.add_argument("--output", type=Path, default=Path(".cache/benchmarks/trials.jsonl"))
    run.add_argument("--repeats", type=int, default=3)
    run.add_argument(
        "--models",
        type=str,
        default=None,
        help="Comma-separated model labels (default: all 5: "
        + ", ".join(s.label for s in DEFAULT_MODEL_SPECS)
        + ")",
    )
    run.add_argument(
        "--resume",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Resume from existing trials JSONL (use --no-resume to overwrite).",
    )
    run.add_argument("--pricing-file", type=Path, default=None)

    rep = sub.add_parser("report", help="Generate Markdown summary and PNG charts from trials JSONL.")
    rep.add_argument("--trials", type=Path, default=Path(".cache/benchmarks/trials.jsonl"))
    rep.add_argument("--output-dir", type=Path, default=Path(".cache/benchmarks/report"))
    rep.add_argument("--pricing-file", type=Path, default=None)

    e2e = sub.add_parser("e2e", help="Run optional end-to-end OptiHomeRuntime benchmark.")
    e2e.add_argument("--count", type=int, default=5)
    e2e.add_argument("--seed", type=int, default=42)
    e2e.add_argument("--output", type=Path, default=Path(".cache/benchmarks/e2e_trials.jsonl"))
    e2e.add_argument("--models", type=str, default=None)
    e2e.add_argument("--landmarks-only", action="store_true")

    return parser


def _resolve_pool(*, landmarks_only: bool) -> WorkplacePool:
    if landmarks_only:
        return WorkplacePool(juso_workplaces=(), landmarks=SEOUL_LANDMARKS)
    workplaces = load_or_build_workplace_index()
    return WorkplacePool(juso_workplaces=workplaces, landmarks=SEOUL_LANDMARKS)


def main(argv: Sequence[str] | None = None) -> int:
    """Execute the benchmarks CLI and return an exit status code."""
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.command == "generate":
        pool = _resolve_pool(landmarks_only=args.landmarks_only)
        cases = generate_benchmark_cases(
            cases_per_op=args.cases_per_op,
            seed=args.seed,
            workplace_pool=pool,
        )
        out = save_cases_jsonl(cases, args.output)
        print(f"Wrote {len(cases)} frozen benchmark cases to {out}")
        return 0

    if args.command == "run":
        cases = load_cases_jsonl(args.cases)
        labels = [m.strip() for m in args.models.split(",") if m.strip()] if args.models else None
        specs = resolve_model_specs(labels)
        pricing = load_pricing_overrides(args.pricing_file) if args.pricing_file else None

        def _progress(done: int, total: int, rec: object) -> None:
            del rec
            if done == total or done % 10 == 0:
                print(f"[{done}/{total}] completed")

        records = run_isolated_benchmark(
            cases,
            specs,
            repeats=args.repeats,
            output_path=args.output,
            resume=bool(args.resume),
            pricing=pricing,
            on_progress=_progress,
        )
        print(f"Total recorded trials in {args.output}: {len(records)}")
        return 0

    if args.command == "report":
        pricing = load_pricing_overrides(args.pricing_file) if args.pricing_file else None
        artifacts = generate_report(
            trials_path=args.trials,
            output_dir=args.output_dir,
            pricing=pricing,
        )
        print(f"Wrote report to {artifacts.markdown_path} with {len(artifacts.chart_paths)} charts")
        return 0

    if args.command == "e2e":
        pool = _resolve_pool(landmarks_only=args.landmarks_only)
        scenarios = generate_scenarios(count=args.count, seed=args.seed, workplace_pool=pool)
        labels = [m.strip() for m in args.models.split(",") if m.strip()] if args.models else None
        specs = resolve_model_specs(labels)
        records_e2e = run_e2e_benchmark(scenarios, specs, output_path=args.output)
        print(f"Wrote {len(records_e2e)} e2e records to {args.output}")
        return 0

    return 1
