"""Exploratory Markdown summary and matplotlib PNG chart generator from benchmark JSONL."""

from __future__ import annotations

import math
import statistics
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from optihome.benchmarks.models import BenchmarkOperation, ModelKind, TrialRecord
from optihome.benchmarks.pricing import ModelPricing, estimate_cost_usd
from optihome.benchmarks.runner import load_trials_jsonl


@dataclass(frozen=True, slots=True)
class ReportArtifacts:
    """Paths produced by ``generate_report``."""

    markdown_path: Path
    chart_paths: tuple[Path, ...]


@dataclass(frozen=True, slots=True)
class _ModelSummary:
    label: str
    model_id: str
    kind: ModelKind
    total_trials: int
    ok_trials: int
    error_trials: int
    valid_rate: float
    p50_ms: float | None
    p95_ms: float | None
    mean_ms: float | None
    max_ms: float | None
    avg_input_tokens: float | None
    avg_output_tokens: float | None
    cost_per_1k_usd: float | None
    consistency_rate: float | None
    mean_confidence: float | None


def _percentile(values: Sequence[float], pct: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    k = (len(ordered) - 1) * (pct / 100.0)
    lo = math.floor(k)
    hi = math.ceil(k)
    if lo == hi:
        return ordered[lo]
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (k - lo)


def _decision_signature(record: TrialRecord) -> str | None:
    if record.status != "ok":
        return None
    if record.operation is BenchmarkOperation.CHOOSE_NEXT_TOPIC:
        return record.selected_topic
    if record.selected_action is not None and record.selected_mode is not None:
        return f"{record.selected_action}:{record.selected_mode}"
    return None


def _record_confidences(record: TrialRecord) -> list[float]:
    if not record.choices:
        return []
    vals: list[float] = []
    for entry in record.choices.values():
        conf = entry.get("confidence")
        if isinstance(conf, (int, float)) and not isinstance(conf, bool) and math.isfinite(float(conf)):
            vals.append(float(conf))
    return vals


def _effective_cost_usd(
    record: TrialRecord,
    pricing: Mapping[str, ModelPricing] | None,
) -> float | None:
    if pricing is not None:
        return estimate_cost_usd(
            record.model_id,
            record.input_tokens,
            record.output_tokens,
            pricing_table=pricing,
        )
    if record.estimated_cost_usd is not None:
        return record.estimated_cost_usd
    return estimate_cost_usd(record.model_id, record.input_tokens, record.output_tokens)


def _compute_consistency(records: Sequence[TrialRecord]) -> float | None:
    by_case: dict[str, list[str]] = defaultdict(list)
    for rec in records:
        sig = _decision_signature(rec)
        if sig is not None:
            by_case[rec.case_id].append(sig)
    multi = [sigs for sigs in by_case.values() if len(sigs) >= 2]
    if not multi:
        return None
    unanimous = sum(1 for sigs in multi if len(set(sigs)) == 1)
    return unanimous / len(multi)


def _summarize_model(
    records: Sequence[TrialRecord],
    pricing: Mapping[str, ModelPricing] | None,
) -> _ModelSummary:
    first = records[0]
    ok = [r for r in records if r.status == "ok"]
    latencies = [r.duration_ms for r in ok]
    in_tokens = [float(r.input_tokens) for r in ok if r.input_tokens is not None]
    out_tokens = [float(r.output_tokens) for r in ok if r.output_tokens is not None]
    costs = [c for r in ok if (c := _effective_cost_usd(r, pricing)) is not None]
    confidences = [c for r in ok for c in _record_confidences(r)]

    return _ModelSummary(
        label=first.model_label,
        model_id=first.model_id,
        kind=first.model_kind,
        total_trials=len(records),
        ok_trials=len(ok),
        error_trials=len(records) - len(ok),
        valid_rate=(len(ok) / len(records)) if records else 0.0,
        p50_ms=_percentile(latencies, 50.0),
        p95_ms=_percentile(latencies, 95.0),
        mean_ms=statistics.fmean(latencies) if latencies else None,
        max_ms=max(latencies) if latencies else None,
        avg_input_tokens=statistics.fmean(in_tokens) if in_tokens else None,
        avg_output_tokens=statistics.fmean(out_tokens) if out_tokens else None,
        cost_per_1k_usd=(statistics.fmean(costs) * 1000.0) if costs else None,
        consistency_rate=_compute_consistency(records),
        mean_confidence=statistics.fmean(confidences) if confidences else None,
    )


def _majority_decisions_by_model(
    records: Sequence[TrialRecord],
    operation: BenchmarkOperation | None = None,
) -> dict[str, dict[str, str]]:
    grouped: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    for rec in records:
        if operation is not None and rec.operation is not operation:
            continue
        sig = _decision_signature(rec)
        if sig is not None:
            grouped[rec.model_label][rec.case_id].append(sig)
    majority: dict[str, dict[str, str]] = {}
    for model_label, cases in grouped.items():
        majority[model_label] = {}
        for case_id, sigs in cases.items():
            counts = Counter(sigs)
            majority[model_label][case_id] = counts.most_common(1)[0][0]
    return majority


def _pairwise_agreement(
    labels: Sequence[str],
    majority: Mapping[str, Mapping[str, str]],
) -> list[list[float | None]]:
    matrix: list[list[float | None]] = []
    for a in labels:
        row: list[float | None] = []
        a_map = majority.get(a, {})
        for b in labels:
            b_map = majority.get(b, {})
            shared = set(a_map) & set(b_map)
            if not shared:
                row.append(None)
            else:
                agree = sum(1 for cid in shared if a_map[cid] == b_map[cid])
                row.append(agree / len(shared))
        matrix.append(row)
    return matrix


def _fmt_num(val: float | None, digits: int = 1, suffix: str = "") -> str:
    if val is None:
        return "-"
    return f"{val:.{digits}f}{suffix}"


def _fmt_pct(val: float | None) -> str:
    if val is None:
        return "-"
    return f"{val * 100.0:.1f}%"


def _fmt_usd(val: float | None) -> str:
    if val is None:
        return "-"
    return f"${val:.4f}"


def _render_charts(
    *,
    summaries: Sequence[_ModelSummary],
    records: Sequence[TrialRecord],
    labels: Sequence[str],
    agreement_matrix: Sequence[Sequence[float | None]],
    charts_dir: Path,
) -> tuple[Path, ...]:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    charts_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []

    color_map = {
        ModelKind.DECISION: "#1f77b4",
        ModelKind.LLM: "#d62728",
    }
    colors = [color_map[s.kind] for s in summaries]
    x_pos = list(range(len(summaries)))
    x_labels = [s.label for s in summaries]

    # 1. Latency comparison (p50 & p95)
    p50s = [s.p50_ms or 0.0 for s in summaries]
    p95s = [s.p95_ms or 0.0 for s in summaries]
    fig, ax = plt.subplots(figsize=(9, 4.8))
    width = 0.36
    ax.bar([x - width / 2 for x in x_pos], p50s, width=width, label="p50 (ms)", color=colors, alpha=0.9)
    ax.bar([x + width / 2 for x in x_pos], p95s, width=width, label="p95 (ms)", color=colors, alpha=0.45)
    ax.set_xticks(x_pos)
    ax.set_xticklabels(x_labels, rotation=15, ha="right")
    ax.set_ylabel("Latency (ms)")
    ax.set_title("Decision Models vs. LLMs: Latency (p50 & p95)")
    ax.legend()
    ax.grid(axis="y", linestyle="--", alpha=0.4)
    fig.tight_layout()
    latency_path = charts_dir / "latency_comparison.png"
    fig.savefig(latency_path, dpi=160)
    plt.close(fig)
    written.append(latency_path)

    # 2. Cost per 1,000 decisions
    costs_1k = [s.cost_per_1k_usd or 0.0 for s in summaries]
    fig, ax = plt.subplots(figsize=(9, 4.8))
    bars = ax.bar(x_pos, costs_1k, color=colors, alpha=0.88)
    for bar, val in zip(bars, costs_1k, strict=True):
        ax.text(
            bar.get_x() + bar.get_width() / 2,
            val,
            f"${val:.4f}",
            ha="center",
            va="bottom",
            fontsize=8,
        )
    ax.set_xticks(x_pos)
    ax.set_xticklabels(x_labels, rotation=15, ha="right")
    ax.set_ylabel("Estimated Cost (USD per 1,000 decisions)")
    ax.set_title("Decision Models vs. LLMs: Cost per 1,000 Decisions")
    ax.grid(axis="y", linestyle="--", alpha=0.4)
    fig.tight_layout()
    cost_path = charts_dir / "cost_per_1k.png"
    fig.savefig(cost_path, dpi=160)
    plt.close(fig)
    written.append(cost_path)

    # 3. Cost vs. Latency scatter plot
    fig, ax = plt.subplots(figsize=(8.5, 5.0))
    for s in summaries:
        if s.p50_ms is None or s.cost_per_1k_usd is None:
            continue
        ax.scatter(
            s.p50_ms,
            s.cost_per_1k_usd,
            s=110,
            color=color_map[s.kind],
            label=s.kind.value,
            edgecolors="black",
            linewidths=0.6,
        )
        ax.annotate(
            s.label,
            (s.p50_ms, s.cost_per_1k_usd),
            textcoords="offset points",
            xytext=(6, 6),
            fontsize=9,
        )
    ax.set_xlabel("Median Latency p50 (ms)")
    ax.set_ylabel("Estimated Cost (USD per 1,000 decisions)")
    ax.set_title("Cost vs. Latency Frontier (Bottom-Left = Faster & Cheaper)")
    ax.grid(True, linestyle="--", alpha=0.4)
    fig.tight_layout()
    scatter_path = charts_dir / "cost_vs_latency.png"
    fig.savefig(scatter_path, dpi=160)
    plt.close(fig)
    written.append(scatter_path)

    # 4. Valid rate & repeat consistency
    valid_pcts = [s.valid_rate * 100.0 for s in summaries]
    cons_pcts = [(s.consistency_rate * 100.0) if s.consistency_rate is not None else 0.0 for s in summaries]
    fig, ax = plt.subplots(figsize=(9, 4.8))
    ax.bar([x - width / 2 for x in x_pos], valid_pcts, width=width, label="Valid Rate (%)", color="#2ca02c", alpha=0.85)
    ax.bar([x + width / 2 for x in x_pos], cons_pcts, width=width, label="Repeat Consistency (%)", color="#ff7f0e", alpha=0.85)
    ax.set_ylim(0, 108)
    ax.set_xticks(x_pos)
    ax.set_xticklabels(x_labels, rotation=15, ha="right")
    ax.set_ylabel("Percentage (%)")
    ax.set_title("Reliability & Repeat-Run Consistency")
    ax.legend()
    ax.grid(axis="y", linestyle="--", alpha=0.4)
    fig.tight_layout()
    rel_path = charts_dir / "validity_and_consistency.png"
    fig.savefig(rel_path, dpi=160)
    plt.close(fig)
    written.append(rel_path)

    # 5. Pairwise inter-model agreement heatmap
    if len(labels) >= 2:
        grid = [[(v * 100.0 if v is not None else float("nan")) for v in row] for row in agreement_matrix]
        fig, ax = plt.subplots(figsize=(7.2, 6.0))
        im = ax.imshow(grid, vmin=0.0, vmax=100.0, cmap="YlGnBu")
        ax.set_xticks(range(len(labels)))
        ax.set_yticks(range(len(labels)))
        ax.set_xticklabels(labels, rotation=20, ha="right")
        ax.set_yticklabels(labels)
        for i, row in enumerate(agreement_matrix):
            for j, cell_val in enumerate(row):
                txt = f"{cell_val * 100.0:.0f}%" if cell_val is not None else "-"
                ax.text(j, i, txt, ha="center", va="center", color="black", fontsize=9)
        ax.set_title("Pairwise Inter-Model Agreement (%)")
        fig.colorbar(im, ax=ax, fraction=0.046, pad=0.04)
        fig.tight_layout()
        heatmap_path = charts_dir / "agreement_heatmap.png"
        fig.savefig(heatmap_path, dpi=160)
        plt.close(fig)
        written.append(heatmap_path)

    # 6. Decision model confidence distribution (if any confidence values exist)
    conf_by_model: dict[str, list[float]] = defaultdict(list)
    for rec in records:
        if rec.status == "ok":
            for c in _record_confidences(rec):
                conf_by_model[rec.model_label].append(c)
    if conf_by_model:
        conf_labels = [lbl for lbl in labels if lbl in conf_by_model]
        fig, ax = plt.subplots(figsize=(8.5, 4.6))
        ax.boxplot([conf_by_model[lbl] for lbl in conf_labels], tick_labels=conf_labels)
        ax.set_ylim(-0.02, 1.05)
        ax.set_ylabel("Confidence Margin (top1 - top2)")
        ax.set_title("Decision Model Confidence Distribution")
        ax.grid(axis="y", linestyle="--", alpha=0.4)
        fig.tight_layout()
        conf_path = charts_dir / "confidence_distribution.png"
        fig.savefig(conf_path, dpi=160)
        plt.close(fig)
        written.append(conf_path)

    # 7. Choice distributions per operation
    ops_with_data = [
        op
        for op in (BenchmarkOperation.CHOOSE_NEXT_TOPIC, BenchmarkOperation.CHOOSE_RELAXATION)
        if any(r.operation is op and r.status == "ok" for r in records)
    ]
    if ops_with_data:
        fig, axes = plt.subplots(1, len(ops_with_data), figsize=(7.0 * len(ops_with_data), 5.0))
        axes_list = [axes] if len(ops_with_data) == 1 else list(axes)
        for ax, op in zip(axes_list, ops_with_data, strict=True):
            op_ok = [r for r in records if r.operation is op and r.status == "ok"]
            all_choices = sorted(
                {sig for r in op_ok if (sig := _decision_signature(r)) is not None}
            )
            bottoms = [0.0] * len(labels)
            for choice_name in all_choices:
                shares: list[float] = []
                for lbl in labels:
                    lbl_sigs = [
                        sig
                        for r in op_ok
                        if r.model_label == lbl and (sig := _decision_signature(r)) is not None
                    ]
                    share = (
                        (sum(1 for s in lbl_sigs if s == choice_name) / len(lbl_sigs) * 100.0)
                        if lbl_sigs
                        else 0.0
                    )
                    shares.append(share)
                ax.bar(x_pos, shares, bottom=bottoms, label=choice_name, width=0.58)
                bottoms = [b + s for b, s in zip(bottoms, shares, strict=True)]
            ax.set_xticks(x_pos)
            ax.set_xticklabels(labels, rotation=15, ha="right")
            ax.set_ylim(0, 105)
            ax.set_ylabel("Share of Decisions (%)")
            ax.set_title(f"Choice Distribution: {op.value}")
            ax.legend(fontsize=7, loc="upper right")
            ax.grid(axis="y", linestyle="--", alpha=0.4)
        fig.tight_layout()
        dist_path = charts_dir / "choice_distributions.png"
        fig.savefig(dist_path, dpi=160)
        plt.close(fig)
        written.append(dist_path)

    return tuple(written)


def generate_report(
    *,
    trials_path: str | Path,
    output_dir: str | Path,
    pricing: Mapping[str, ModelPricing] | None = None,
) -> ReportArtifacts:
    """Generate an exploratory Markdown report and PNG charts from a trials JSONL file."""
    records = load_trials_jsonl(trials_path)
    if not records:
        raise ValueError(f"No trial records found in {trials_path}")

    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    by_model: dict[str, list[TrialRecord]] = defaultdict(list)
    for rec in records:
        by_model[rec.model_label].append(rec)

    # Sort decision models first, then LLMs, alphabetically within each group
    ordered_labels = sorted(
        by_model.keys(),
        key=lambda lbl: (0 if by_model[lbl][0].model_kind is ModelKind.DECISION else 1, lbl),
    )
    summaries = [_summarize_model(by_model[lbl], pricing) for lbl in ordered_labels]

    majority_all = _majority_decisions_by_model(records)
    agreement_all = _pairwise_agreement(ordered_labels, majority_all)

    chart_paths = _render_charts(
        summaries=summaries,
        records=records,
        labels=ordered_labels,
        agreement_matrix=agreement_all,
        charts_dir=out_dir / "charts",
    )

    lines: list[str] = [
        "# Decision Models vs. Regular LLMs — Exploratory Benchmark Report",
        "",
        f"- **Source trials**: `{Path(trials_path).name}` ({len(records)} total trials)",
        f"- **Models**: {', '.join(ordered_labels)}",
        "",
        "## 1. Overall Summary (Latency, Cost, Reliability & Consistency)",
        "",
        "| Model | Kind | Trials | Valid | p50 (ms) | p95 (ms) | Mean (ms) | Avg In Tok | Avg Out Tok | Est. USD / 1,000 | Consistency | Mean Conf |",
        "| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for s in summaries:
        lines.append(
            f"| `{s.label}` (`{s.model_id}`) | {s.kind.value} | {s.total_trials} | "
            f"{_fmt_pct(s.valid_rate)} | {_fmt_num(s.p50_ms)} | {_fmt_num(s.p95_ms)} | "
            f"{_fmt_num(s.mean_ms)} | {_fmt_num(s.avg_input_tokens, 0)} | "
            f"{_fmt_num(s.avg_output_tokens, 0)} | {_fmt_usd(s.cost_per_1k_usd)} | "
            f"{_fmt_pct(s.consistency_rate)} | {_fmt_num(s.mean_confidence, 3)} |"
        )

    lines.extend(["", "## 2. Breakdown by Operation", ""])
    for op in (BenchmarkOperation.CHOOSE_NEXT_TOPIC, BenchmarkOperation.CHOOSE_RELAXATION):
        op_records = [r for r in records if r.operation is op]
        if not op_records:
            continue
        lines.extend(
            [
                f"### `{op.value}`",
                "",
                "| Model | Trials | Valid | p50 (ms) | p95 (ms) | Est. USD / 1,000 | Consistency |",
                "| :--- | ---: | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for lbl in ordered_labels:
            subset = [r for r in op_records if r.model_label == lbl]
            if not subset:
                continue
            sm = _summarize_model(subset, pricing)
            lines.append(
                f"| `{sm.label}` | {sm.total_trials} | {_fmt_pct(sm.valid_rate)} | "
                f"{_fmt_num(sm.p50_ms)} | {_fmt_num(sm.p95_ms)} | "
                f"{_fmt_usd(sm.cost_per_1k_usd)} | {_fmt_pct(sm.consistency_rate)} |"
            )
        lines.append("")

    lines.extend(["## 3. Inter-Model Pairwise Agreement (Majority Vote)", ""])
    header = "| Model | " + " | ".join(f"`{lbl}`" for lbl in ordered_labels) + " |"
    sep = "| :--- | " + " | ".join("---:" for _ in ordered_labels) + " |"
    lines.extend([header, sep])
    for lbl, row in zip(ordered_labels, agreement_all, strict=True):
        cells = " | ".join(_fmt_pct(v) for v in row)
        lines.append(f"| `{lbl}` | {cells} |")

    lines.extend(["", "## 4. Choice Distributions", ""])
    for op in (BenchmarkOperation.CHOOSE_NEXT_TOPIC, BenchmarkOperation.CHOOSE_RELAXATION):
        op_records = [r for r in records if r.operation is op and r.status == "ok"]
        if not op_records:
            continue
        lines.append(f"### `{op.value}`")
        lines.append("")
        for lbl in ordered_labels:
            sigs = [
                sig
                for r in op_records
                if r.model_label == lbl and (sig := _decision_signature(r)) is not None
            ]
            if not sigs:
                continue
            counts = Counter(sigs)
            summary_str = ", ".join(f"`{k}`: {v}" for k, v in counts.most_common())
            lines.append(f"- **`{lbl}`**: {summary_str}")
        lines.append("")

    errors = [r for r in records if r.status != "ok"]
    lines.extend([f"## 5. Errors & Failures ({len(errors)} total)", ""])
    if not errors:
        lines.append("No errors recorded.")
    else:
        lines.extend(
            [
                "| Model | Case ID | Op | Trial | Error Type | Message |",
                "| :--- | :--- | :--- | ---: | :--- | :--- |",
            ]
        )
        for err in errors[:20]:
            msg = (err.error_message or "").replace("\n", " ").replace("|", "/")[:140]
            lines.append(
                f"| `{err.model_label}` | `{err.case_id}` | `{err.operation.value}` | "
                f"{err.trial_index} | `{err.error_type or '-'}` | {msg} |"
            )

    lines.extend(["", "## 6. Charts", ""])
    for chart in chart_paths:
        rel = chart.relative_to(out_dir)
        lines.append(f"![{chart.stem}]({rel.as_posix()})")
        lines.append("")

    markdown_path = out_dir / "report.md"
    markdown_path.write_text("\n".join(lines), encoding="utf-8")
    return ReportArtifacts(markdown_path=markdown_path, chart_paths=chart_paths)
