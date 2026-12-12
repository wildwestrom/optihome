"""Decision-model vs. regular-LLM benchmark harness, case generator, pricing, and reporting."""

from optihome.benchmarks.cases import (
    generate_benchmark_cases,
    load_cases_jsonl,
    save_cases_jsonl,
)
from optihome.benchmarks.models import (
    BENCHMARK_SCHEMA_VERSION,
    BenchmarkCase,
    BenchmarkOperation,
    E2ETrialRecord,
    ModelKind,
    ModelSpec,
    TrialRecord,
    case_from_dict,
    case_from_jsonl_line,
    case_to_dict,
    case_to_jsonl_line,
    trial_from_dict,
    trial_from_jsonl_line,
    trial_to_dict,
    trial_to_jsonl_line,
)
from optihome.benchmarks.pricing import (
    DEFAULT_MODEL_PRICING,
    ModelPricing,
    estimate_cost_usd,
    load_pricing_overrides,
)
from optihome.benchmarks.registry import (
    DEFAULT_MODEL_SPECS,
    build_classifier,
    resolve_model_specs,
)
from optihome.benchmarks.report import ReportArtifacts, generate_report
from optihome.benchmarks.runner import (
    load_trials_jsonl,
    run_e2e_benchmark,
    run_isolated_benchmark,
)

__all__ = [
    "BENCHMARK_SCHEMA_VERSION",
    "DEFAULT_MODEL_PRICING",
    "DEFAULT_MODEL_SPECS",
    "BenchmarkCase",
    "BenchmarkOperation",
    "E2ETrialRecord",
    "ModelKind",
    "ModelPricing",
    "ModelSpec",
    "ReportArtifacts",
    "TrialRecord",
    "build_classifier",
    "case_from_dict",
    "case_from_jsonl_line",
    "case_to_dict",
    "case_to_jsonl_line",
    "estimate_cost_usd",
    "generate_benchmark_cases",
    "generate_report",
    "load_cases_jsonl",
    "load_pricing_overrides",
    "load_trials_jsonl",
    "resolve_model_specs",
    "run_e2e_benchmark",
    "run_isolated_benchmark",
    "save_cases_jsonl",
    "trial_from_dict",
    "trial_from_jsonl_line",
    "trial_to_dict",
    "trial_to_jsonl_line",
]
