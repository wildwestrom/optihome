"""Unit and Lean-oracle tests for candidate sorting matching ``Spec.Sorting``."""

from __future__ import annotations

import math
import random
import shutil
import subprocess
from collections import Counter
from pathlib import Path

import pytest

from optihome.domain import (
    Candidate,
    CommuteConstraint,
    Deal,
    HousingType,
    Precision,
    Priority,
    SortCriterion,
    SortKind,
    commute_key,
    sort_candidates,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
SPEC_DIR = REPO_ROOT / "spec"


def _cand(
    location_id: int,
    *,
    housing_type: HousingType = HousingType.APARTMENT,
    deal: Deal = Deal.JEONSE,
    transaction_count: int = 1,
    latest_amount_manwon: int = 30_000,
    latest_monthly_rent_manwon: int = 0,
    latest_floor_space: float | None = 59.0,
    latest_contract_date: str = "2026-10-15",
    matched_preferred: tuple[str, ...] = (),
    commute_minutes: tuple[tuple[str, int], ...] = (),
) -> Candidate:
    return Candidate(
        location_id=location_id,
        housing_type=housing_type,
        deal=deal,
        precision=Precision.JIBUN,
        transaction_count=transaction_count,
        lat=37.5,
        lon=127.0,
        address=f"서울특별시 강남구 역삼동 {location_id}",
        building_name=f"단지{location_id}",
        latest_amount_manwon=latest_amount_manwon,
        latest_monthly_rent_manwon=latest_monthly_rent_manwon,
        latest_floor_space=latest_floor_space,
        latest_contract_date=latest_contract_date,
        matched_preferred=matched_preferred,
        commute_minutes=commute_minutes,
    )


def _constraint(
    label: str,
    *,
    priority: Priority = Priority.REQUIRED,
    max_travel_minutes: int = 30,
) -> CommuteConstraint:
    return CommuteConstraint(
        label=label,
        destination_query=f"{label} 주소",
        max_travel_minutes=max_travel_minutes,
        priority=priority,
    )


def test_sort_criterion_constructors_and_normalization() -> None:
    assert SortCriterion() == SortCriterion.default()
    assert SortCriterion.default().kind is SortKind.DEFAULT
    assert SortCriterion.default().destination_label is None

    assert SortCriterion.shortest_commute() == SortCriterion(
        kind=SortKind.SHORTEST_COMMUTE, destination_label=None
    )
    assert SortCriterion.shortest_commute("직장") == SortCriterion(
        kind=SortKind.SHORTEST_COMMUTE, destination_label="직장"
    )
    assert SortCriterion.lowest_price() == SortCriterion(kind=SortKind.LOWEST_PRICE)
    assert SortCriterion.largest_floor_space() == SortCriterion(kind=SortKind.LARGEST_FLOOR_SPACE)

    # Non-shortestCommute criteria ignore destination_label to match Spec.Sorting constructors
    assert SortCriterion(kind=SortKind.LOWEST_PRICE, destination_label="직장") == (
        SortCriterion.lowest_price()
    )
    assert SortCriterion(kind=SortKind.DEFAULT, destination_label="직장") == (
        SortCriterion.default()
    )


def test_default_sort_ranks_by_preferred_count_desc_then_transaction_count_desc_stably() -> None:
    pref_gym = _constraint("Gym", priority=Priority.PREFERRED)
    pref_park = _constraint("Park", priority=Priority.PREFERRED)
    req_work = _constraint("Work", priority=Priority.REQUIRED)
    constraints = [req_work, pref_gym, pref_park]

    c1 = _cand(1, transaction_count=10, matched_preferred=())
    c2 = _cand(2, transaction_count=2, matched_preferred=("Gym", "Park"))
    c3 = _cand(3, transaction_count=5, matched_preferred=("Gym",))
    c4 = _cand(4, transaction_count=8, matched_preferred=("Park",))
    c5 = _cand(5, transaction_count=8, matched_preferred=("Gym",))  # ties with c4 -> preserve order

    ranked = sort_candidates(
        SortCriterion.default(),
        [c1, c2, c3, c4, c5],
        constraints=constraints,
    )
    assert [c.location_id for c in ranked] == [2, 4, 5, 3, 1]


def test_commute_key_minimax_sum_fallbacks_and_missing_handling() -> None:
    req_a = _constraint("직장", priority=Priority.REQUIRED)
    req_b = _constraint("배우자 직장", priority=Priority.REQUIRED)
    pref_c = _constraint("헬스장", priority=Priority.PREFERRED)

    table: dict[tuple[int, str], int | None] = {
        (1, "직장"): 20,
        (1, "배우자 직장"): 30,
        (1, "헬스장"): 5,
        (2, "직장"): 25,
        (2, "배우자 직장"): None,
        (2, "헬스장"): 10,
    }

    def lookup(loc_id: int, c: CommuteConstraint) -> int | None:
        return table.get((loc_id, c.label))

    # Default (none destinationLabel) uses required constraints -> max(20,30)=30, sum=50
    assert commute_key(lookup, [req_a, req_b, pref_c], None, 1) == (30, 50)
    # Missing any active constraint -> None
    assert commute_key(lookup, [req_a, req_b, pref_c], None, 2) is None

    # Targeting a specific label works for both required and preferred
    assert commute_key(lookup, [req_a, req_b, pref_c], "직장", 2) == (25, 25)
    assert commute_key(lookup, [req_a, req_b, pref_c], "헬스장", 1) == (5, 5)
    assert commute_key(lookup, [req_a, req_b, pref_c], "헬스장", 2) == (10, 10)

    # Unknown label falls back to default active constraints (required if present)
    assert commute_key(lookup, [req_a, req_b, pref_c], "없는목적지", 1) == (30, 50)
    assert commute_key(lookup, [req_a, req_b, pref_c], "없는목적지", 2) is None

    # No required constraints -> falls back to preferred
    assert commute_key(lookup, [pref_c], None, 1) == (5, 5)
    assert commute_key(lookup, [pref_c], "없는목적지", 2) == (10, 10)

    # No constraints at all -> None
    assert commute_key(lookup, [], None, 1) is None
    assert commute_key(lookup, [], "직장", 1) is None


def test_shortest_commute_minimax_sum_tiebreak_and_missing_strictly_last() -> None:
    req_a = _constraint("직장", priority=Priority.REQUIRED)
    req_b = _constraint("학교", priority=Priority.REQUIRED)
    pref_gym = _constraint("헬스장", priority=Priority.PREFERRED)
    constraints = [req_a, req_b, pref_gym]

    # loc 1: max=25, sum=35 (10 + 25)
    c1 = _cand(1, transaction_count=1, commute_minutes=(("직장", 10), ("학교", 25), ("헬스장", 20)))
    # loc 2: max=25, sum=45 (20 + 25) -> worse sum than loc 1
    c2 = _cand(2, transaction_count=10, commute_minutes=(("직장", 20), ("학교", 25), ("헬스장", 5)))
    # loc 3: max=20, sum=40 (20 + 20) -> better max than loc 1 (20 < 25)
    c3 = _cand(3, transaction_count=1, commute_minutes=(("직장", 20), ("학교", 20), ("헬스장", 30)))
    # loc 4: missing 학교 -> None -> strictly last even with high tx count & preferred match
    c4 = _cand(
        4,
        transaction_count=99,
        matched_preferred=("헬스장",),
        commute_minutes=(("직장", 5), ("헬스장", 2)),
    )
    # loc 5: max=25, sum=35 (ties loc 1) -> higher tx count breaks tie via default order
    c5 = _cand(5, transaction_count=5, commute_minutes=(("직장", 25), ("학교", 10), ("헬스장", 25)))

    ranked = sort_candidates(
        SortCriterion.shortest_commute(),
        [c4, c2, c1, c5, c3],
        constraints=constraints,
    )
    assert [c.location_id for c in ranked] == [3, 5, 1, 2, 4]

    # Targeting preferred label "헬스장" orders by 헬스장 minutes (loc 4 has 2m!)
    ranked_gym = sort_candidates(
        SortCriterion.shortest_commute("헬스장"),
        [c4, c2, c1, c5, c3],
        constraints=constraints,
    )
    assert [c.location_id for c in ranked_gym] == [4, 2, 1, 5, 3]


def test_shortest_commute_with_no_constraints_matches_default() -> None:
    c1 = _cand(1, transaction_count=2)
    c2 = _cand(2, transaction_count=7)
    c3 = _cand(3, transaction_count=7)
    c4 = _cand(4, transaction_count=1)
    cands = [c1, c2, c3, c4]

    for dest in (None, "직장"):
        assert sort_candidates(
            SortCriterion.shortest_commute(dest), cands, constraints=[]
        ) == sort_candidates(SortCriterion.default(), cands, constraints=[])


def test_lowest_price_groups_wolse_jeonse_sale_and_breaks_ties_by_default() -> None:
    c_sale_high = _cand(1, deal=Deal.SALE, latest_amount_manwon=90_000, transaction_count=10)
    c_sale_low = _cand(2, deal=Deal.SALE, latest_amount_manwon=70_000, transaction_count=1)
    c_jeonse_high = _cand(3, deal=Deal.JEONSE, latest_amount_manwon=40_000, transaction_count=5)
    c_jeonse_low_a = _cand(4, deal=Deal.JEONSE, latest_amount_manwon=30_000, transaction_count=2)
    c_jeonse_low_b = _cand(5, deal=Deal.JEONSE, latest_amount_manwon=30_000, transaction_count=8)
    c_wolse_rent80 = _cand(
        6, deal=Deal.WOLSE, latest_amount_manwon=1_000, latest_monthly_rent_manwon=80
    )
    c_wolse_rent60_dep2000 = _cand(
        7, deal=Deal.WOLSE, latest_amount_manwon=2_000, latest_monthly_rent_manwon=60
    )
    c_wolse_rent60_dep1000 = _cand(
        8, deal=Deal.WOLSE, latest_amount_manwon=1_000, latest_monthly_rent_manwon=60
    )

    ranked = sort_candidates(
        SortCriterion.lowest_price(),
        [
            c_sale_high,
            c_jeonse_high,
            c_wolse_rent80,
            c_sale_low,
            c_jeonse_low_a,
            c_wolse_rent60_dep2000,
            c_jeonse_low_b,
            c_wolse_rent60_dep1000,
        ],
    )
    assert [c.location_id for c in ranked] == [8, 7, 6, 5, 4, 3, 2, 1]


def test_largest_floor_space_desc_and_missing_or_nan_strictly_last() -> None:
    c_none = _cand(1, latest_floor_space=None, transaction_count=50)
    c_nan = _cand(2, latest_floor_space=math.nan, transaction_count=10)
    c_small = _cand(3, latest_floor_space=33.0, transaction_count=5)
    c_mid_a = _cand(4, latest_floor_space=59.5, transaction_count=2)
    c_mid_b = _cand(5, latest_floor_space=59.5, transaction_count=9)
    c_large = _cand(6, latest_floor_space=84.9, transaction_count=1)

    ranked = sort_candidates(
        SortCriterion.largest_floor_space(),
        [c_none, c_small, c_nan, c_mid_a, c_large, c_mid_b],
    )
    assert [c.location_id for c in ranked] == [6, 5, 4, 3, 1, 2]


def _lean_housing(ht: HousingType) -> str:
    return {
        HousingType.APARTMENT: "HousingType.apartment",
        HousingType.VILLA: "HousingType.villa",
        HousingType.OFFICETEL: "HousingType.officetel",
    }[ht]


def _lean_deal(deal: Deal) -> str:
    return {
        Deal.SALE: "Deal.sale",
        Deal.JEONSE: "Deal.jeonse",
        Deal.WOLSE: "Deal.wolse",
    }[deal]


def _lean_priority(priority: Priority) -> str:
    return "Priority.required" if priority is Priority.REQUIRED else "Priority.preferred"


def _lean_opt_nat(val: int | None) -> str:
    return "none" if val is None else f"(some {val})"


def _lean_opt_str(val: str | None) -> str:
    return "none" if val is None else f'(some "{val}")'


def _lean_criterion(criterion: SortCriterion) -> str:
    if criterion.kind is SortKind.DEFAULT:
        return "SortCriterion.default"
    if criterion.kind is SortKind.SHORTEST_COMMUTE:
        return f"(SortCriterion.shortestCommute {_lean_opt_str(criterion.destination_label)})"
    if criterion.kind is SortKind.LOWEST_PRICE:
        return "SortCriterion.lowestPrice"
    return "SortCriterion.largestFloorSpace"


def test_lean_spec_sorting_oracle_exact_match() -> None:
    """Differential oracle test: Python ``commute_key`` and ``sort_candidates`` match Lean ``Spec.Sorting``."""
    if shutil.which("lake") is None or not (SPEC_DIR / "lakefile.toml").exists():
        pytest.skip("Lean toolchain (lake) unavailable")

    rng = random.Random(20261213)
    lean_lines: list[str] = ["import Spec.Sorting", ""]
    expected_outputs: list[str] = []

    criteria_pool = [
        SortCriterion.default(),
        SortCriterion.shortest_commute(None),
        SortCriterion.shortest_commute("Work"),
        SortCriterion.shortest_commute("Gym"),
        SortCriterion.shortest_commute("Missing"),
        SortCriterion.lowest_price(),
        SortCriterion.largest_floor_space(),
    ]

    constraint_sets: list[list[CommuteConstraint]] = [
        [],
        [_constraint("Work", priority=Priority.REQUIRED)],
        [_constraint("Gym", priority=Priority.PREFERRED)],
        [
            _constraint("Work", priority=Priority.REQUIRED),
            _constraint("School", priority=Priority.REQUIRED),
            _constraint("Gym", priority=Priority.PREFERRED),
            _constraint("Park", priority=Priority.PREFERRED),
        ],
    ]

    for case_idx, c_set in enumerate(constraint_sets):
        # Build 6 diverse candidates with integer floor spaces (matching Lean Nat)
        candidates: list[Candidate] = []
        for idx in range(6):
            loc_id = idx + 1
            deal = rng.choice([Deal.WOLSE, Deal.JEONSE, Deal.SALE])
            amount = rng.choice([1000, 2000, 30000, 40000])
            rent = rng.choice([40, 60, 80]) if deal is Deal.WOLSE else 0
            floor: float | None = rng.choice([None, 33.0, 59.0, 84.0])
            tx_count = rng.choice([1, 2, 5])
            candidates.append(
                _cand(
                    loc_id,
                    housing_type=rng.choice(list(HousingType)),
                    deal=deal,
                    transaction_count=tx_count,
                    latest_amount_manwon=amount,
                    latest_monthly_rent_manwon=rent,
                    latest_floor_space=floor,
                )
            )

        sat_map: dict[tuple[int, str], bool] = {
            (c.location_id, con.label): rng.choice([True, False])
            for c in candidates
            for con in c_set
        }
        time_map: dict[tuple[int, str], int | None] = {
            (c.location_id, con.label): rng.choice([None, 10, 15, 20, 25, 30])
            for c in candidates
            for con in c_set
        }

        def sat_fn(
            cid: int,
            constraint: CommuteConstraint,
            sm: dict[tuple[int, str], bool] = sat_map,
        ) -> bool:
            return sm.get((cid, constraint.label), False)

        def tm_fn(
            cid: int,
            constraint: CommuteConstraint,
            tm: dict[tuple[int, str], int | None] = time_map,
        ) -> int | None:
            return tm.get((cid, constraint.label))

        # Emit Lean definitions for this fixture
        lean_cs = ", ".join(
            f'{{ label := "{con.label}", maxTravelMinutes := {con.max_travel_minutes}, '
            f"priority := {_lean_priority(con.priority)} }}"
            for con in c_set
        )
        lean_cands = ", ".join(
            f"{{ locationId := {c.location_id}, housingType := {_lean_housing(c.housing_type)}, "
            f"deal := {_lean_deal(c.deal)}, precision := Precision.jibun, "
            f"transactionCount := {c.transaction_count}, "
            f"latestAmountManwon := {c.latest_amount_manwon}, "
            f"latestMonthlyRentManwon := {c.latest_monthly_rent_manwon}, "
            f"latestFloorSpace := {_lean_opt_nat(int(c.latest_floor_space) if c.latest_floor_space is not None else None)}, "
            f"latestContractDate := 20261015 }}"
            for c in candidates
        )

        sat_arms = " ".join(
            f'| {loc}, "{lbl}" => {"true" if val else "false"}'
            for (loc, lbl), val in sorted(sat_map.items())
        )
        tm_arms = " ".join(
            f'| {loc}, "{lbl}" => {_lean_opt_nat(val)}'
            for (loc, lbl), val in sorted(time_map.items())
        )

        lean_lines.append(f"def cs_{case_idx} : List CommuteConstraint := [{lean_cs}]")
        lean_lines.append(f"def cands_{case_idx} : List Candidate := [{lean_cands}]")
        lean_lines.append(
            f"def sat_{case_idx} (loc : Nat) (c : CommuteConstraint) : Bool := "
            f"match loc, c.label with {sat_arms} | _, _ => false"
        )
        lean_lines.append(
            f"def tm_{case_idx} (loc : Nat) (c : CommuteConstraint) : Option Nat := "
            f"match loc, c.label with {tm_arms} | _, _ => none"
        )

        # Verify commuteKey for all destination labels and locations
        for dest in (None, "Work", "Gym", "Missing"):
            py_keys = [
                commute_key(tm_fn, c_set, dest, c.location_id)
                for c in candidates
            ]
            lean_expected = (
                "["
                + ", ".join(
                    "none" if k is None else f"some ({k[0]}, {k[1]})" for k in py_keys
                )
                + "]"
            )
            lean_lines.append(
                f"#eval cands_{case_idx}.map (fun c => commuteKey tm_{case_idx} cs_{case_idx} "
                f"{_lean_opt_str(dest)} c.locationId)"
            )
            expected_outputs.append(lean_expected)

        # Verify sortCandidates for every criterion
        for crit in criteria_pool:
            py_sorted = sort_candidates(
                crit,
                candidates,
                constraints=c_set,
                satisfies=sat_fn,
                travel_minutes=tm_fn,
            )
            # Also check permutation invariant directly
            assert Counter(c.location_id for c in py_sorted) == Counter(
                c.location_id for c in candidates
            )
            py_ids = "[" + ", ".join(str(c.location_id) for c in py_sorted) + "]"
            lean_lines.append(
                f"#eval (sortCandidates {_lean_criterion(crit)} sat_{case_idx} "
                f"tm_{case_idx} cs_{case_idx} cands_{case_idx}).map Candidate.locationId"
            )
            expected_outputs.append(py_ids)

    script = "\n".join(lean_lines) + "\n"
    proc = subprocess.run(
        ["lake", "env", "lean", "--stdin"],
        input=script,
        text=True,
        capture_output=True,
        cwd=SPEC_DIR,
        check=False,
        timeout=60,
    )
    assert proc.returncode == 0, f"Lean oracle failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    actual_lines = [line.strip() for line in proc.stdout.strip().splitlines() if line.strip()]
    assert len(actual_lines) == len(expected_outputs)
    for idx, (actual, expected) in enumerate(zip(actual_lines, expected_outputs, strict=True)):
        assert actual == expected, f"Mismatch at oracle check #{idx}: lean={actual!r} != py={expected!r}"
