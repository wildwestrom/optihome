"""Configurable per-1M-token pricing table and cost estimation for benchmarked models."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class ModelPricing:
    """API token pricing in USD per 1,000,000 tokens."""

    input_usd_per_1m: float
    output_usd_per_1m: float = 0.0


DEFAULT_MODEL_PRICING: dict[str, ModelPricing] = {
    "fastino/GLiDE": ModelPricing(input_usd_per_1m=0.040, output_usd_per_1m=0.0),
    "jev-latest": ModelPricing(input_usd_per_1m=0.042, output_usd_per_1m=0.0),
    "d1.3-ultra": ModelPricing(input_usd_per_1m=0.042, output_usd_per_1m=0.0),
    "claude-haiku-5-5": ModelPricing(input_usd_per_1m=0.100, output_usd_per_1m=0.50),
    "gemini-4-hydrogen": ModelPricing(input_usd_per_1m=1.500, output_usd_per_1m=7.50),
}


def load_pricing_overrides(path: str | Path) -> dict[str, ModelPricing]:
    """Load a JSON mapping of ``model_id -> {input_usd_per_1m, output_usd_per_1m}``."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(raw, Mapping):
        raise TypeError("Pricing override JSON must be an object keyed by model_id.")
    merged = dict(DEFAULT_MODEL_PRICING)
    for model_id, entry in raw.items():
        if not isinstance(entry, Mapping):
            raise TypeError(f"Pricing entry for {model_id!r} must be an object.")
        merged[str(model_id)] = ModelPricing(
            input_usd_per_1m=float(entry["input_usd_per_1m"]),
            output_usd_per_1m=float(entry.get("output_usd_per_1m", 0.0)),
        )
    return merged


def estimate_cost_usd(
    model_id: str,
    input_tokens: int | None,
    output_tokens: int | None,
    *,
    pricing_table: Mapping[str, ModelPricing] | None = None,
) -> float | None:
    """Compute estimated USD cost for one call, or ``None`` if pricing/tokens are unavailable."""
    table = pricing_table if pricing_table is not None else DEFAULT_MODEL_PRICING
    pricing = table.get(model_id)
    if pricing is None:
        return None
    if input_tokens is None and output_tokens is None:
        return None
    in_tok = max(0, input_tokens or 0)
    out_tok = max(0, output_tokens or 0)
    return (in_tok * pricing.input_usd_per_1m + out_tok * pricing.output_usd_per_1m) / 1_000_000.0
