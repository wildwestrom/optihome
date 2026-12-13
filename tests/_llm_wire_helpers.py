"""Helpers for constructing complete LLM wire-schema JSON payloads in unit tests."""

from __future__ import annotations

from typing import Any


def constraint_update_payload(**overrides: Any) -> dict[str, Any]:
    """Return a complete ``_ConstraintUpdateSchema`` dict with optional overrides."""
    base: dict[str, Any] = {
        "commute_constraints": [],
        "replace_commute_targets": [],
        "budget_max_sale": None,
        "budget_max_deposit": None,
        "budget_max_monthly_rent": None,
        "housing_types": None,
        "deals": None,
        "min_floor_space": None,
        "clear_budget_sale": False,
        "clear_budget_deposit": False,
        "clear_budget_monthly_rent": False,
        "clear_housing_types": False,
        "clear_deals": False,
        "clear_min_floor_space": False,
        "sort_criterion": None,
        "clear_sort_criterion": False,
        "include_short_term": None,
        "include_partial_unit": None,
    }
    base.update(overrides)
    return base


def relaxation_feedback_payload(**overrides: Any) -> dict[str, Any]:
    """Return a complete ``_RelaxationFeedbackSchema`` dict with optional overrides."""
    base: dict[str, Any] = {
        "accept_relaxed": False,
        "revert_actions": [],
        "lock_actions": [],
        "willing_actions": [],
        "constraint_update": constraint_update_payload(),
    }
    if "constraint_update" in overrides and isinstance(overrides["constraint_update"], dict):
        overrides = {
            **overrides,
            "constraint_update": constraint_update_payload(**overrides["constraint_update"]),
        }
    base.update(overrides)
    return base
