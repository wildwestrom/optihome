"""Unit and Lean-oracle tests for live listing verification matching ``Spec.LiveVerification``."""

from __future__ import annotations

import random
import shutil
import subprocess
from pathlib import Path

import pytest

from optihome.domain import (
    LIVE_SCAN_CAP,
    MAX_CANDIDATES,
    MIN_CANDIDATES,
    Candidate,
    Deal,
    HousingType,
    LiveCheckStatus,
    LiveVerificationResult,
    Precision,
    SearchOutcome,
    apply_on_demand_live_check,
    canonical_json,
    classify_outcome,
    classify_verified_outcome,
    select_display_candidates,
    serialize_domain,
    verify_live_listings,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
SPEC_DIR = REPO_ROOT / "spec"


def _cand(location_id: int) -> Candidate:
    return Candidate(
        location_id=location_id,
        housing_type=HousingType.APARTMENT,
        deal=Deal.JEONSE,
        precision=Precision.JIBUN,
        transaction_count=1,
        lat=37.5,
        lon=127.0,
        address=f"서울특별시 강남구 역삼동 {location_id}",
        building_name=f"단지{location_id}",
        latest_amount_manwon=30_000,
        latest_monthly_rent_manwon=0,
        latest_floor_space=59.0,
        latest_contract_date="2026-10-15",
    )


def test_live_verification_constants_and_status_values() -> None:
    assert LIVE_SCAN_CAP == 50
    assert MIN_CANDIDATES == 3
    assert MAX_CANDIDATES == 10
    assert LiveCheckStatus.LIVE.value == "live"
    assert LiveCheckStatus.NO_LISTINGS.value == "no_listings"
    assert LiveCheckStatus.LOOKUP_FAILED.value == "lookup_failed"


def test_verify_live_listings_stops_at_target_verified_and_preserves_order() -> None:
    candidates = [_cand(i) for i in range(1, 20)]
    status_by_id = {
        1: LiveCheckStatus.NO_LISTINGS,
        2: LiveCheckStatus.LIVE,
        3: LiveCheckStatus.LOOKUP_FAILED,
        4: LiveCheckStatus.LIVE,
        5: LiveCheckStatus.NO_LISTINGS,
        6: LiveCheckStatus.LIVE,
        7: LiveCheckStatus.LIVE,
        8: LiveCheckStatus.LIVE,
        9: LiveCheckStatus.LIVE,
        10: LiveCheckStatus.LIVE,
        11: LiveCheckStatus.LIVE,
        12: LiveCheckStatus.LIVE,
        13: LiveCheckStatus.LIVE,
        14: LiveCheckStatus.LIVE,  # must NOT be scanned because 10 live already found
    }
    checked_ids: list[int] = []

    def check(cand: Candidate) -> LiveCheckStatus:
        checked_ids.append(cand.location_id)
        return status_by_id.get(cand.location_id, LiveCheckStatus.LIVE)

    result = verify_live_listings(check, candidates)

    assert checked_ids == list(range(1, 14))
    assert [c.location_id for c in result.verified] == [2, 4, 6, 7, 8, 9, 10, 11, 12, 13]
    assert [c.location_id for c in result.unverified] == [3]
    assert [c.location_id for c in result.unchecked] == list(range(14, 20))
    assert result.scanned_count == 13
    assert result.scanned_count <= LIVE_SCAN_CAP
    assert len(result.verified) == MAX_CANDIDATES
    assert result.scanned_count + len(result.unchecked) == len(candidates)
    assert [c.location_id for c in result.remaining_pool] == [
        2,
        4,
        6,
        7,
        8,
        9,
        10,
        11,
        12,
        13,
        3,
        *range(14, 20),
    ]
    # Remaining pool = 10 + 1 + 6 = 17 > MAX_CANDIDATES (10) -> TOO_MANY
    assert classify_verified_outcome(result) is SearchOutcome.TOO_MANY


def test_verify_live_listings_never_exceeds_scan_cap_and_counts_lookup_failed_toward_cap() -> None:
    candidates = [_cand(i) for i in range(1, 61)]
    # Only 2 LIVE in the first 50; rest LOOKUP_FAILED or NO_LISTINGS -> hits cap 50
    status_by_id: dict[int, LiveCheckStatus] = {
        1: LiveCheckStatus.LIVE,
        6: LiveCheckStatus.LIVE,
    }
    for i in range(1, 51):
        if i not in status_by_id:
            status_by_id[i] = (
                LiveCheckStatus.LOOKUP_FAILED if i % 2 == 0 else LiveCheckStatus.NO_LISTINGS
            )
    checked_ids: list[int] = []

    def check(cand: Candidate) -> LiveCheckStatus:
        checked_ids.append(cand.location_id)
        return status_by_id.get(cand.location_id, LiveCheckStatus.LIVE)

    result = verify_live_listings(check, candidates)

    assert checked_ids == list(range(1, 51))
    assert result.scanned_count == LIVE_SCAN_CAP
    assert [c.location_id for c in result.verified] == [1, 6]
    assert [c.location_id for c in result.unchecked] == list(range(51, 61))
    # Completed scan with verified < 3 -> TOO_FEW even though unchecked remain
    assert classify_verified_outcome(result, scan_complete=True) is SearchOutcome.TOO_FEW


def test_verify_live_listings_all_lookup_failed_never_counts_toward_target_verified() -> None:
    candidates = [_cand(i) for i in range(1, 55)]
    result = verify_live_listings(lambda _: LiveCheckStatus.LOOKUP_FAILED, candidates)

    assert result.verified == ()
    assert [c.location_id for c in result.unverified] == list(range(1, 51))
    assert [c.location_id for c in result.unchecked] == [51, 52, 53, 54]
    assert result.scanned_count == 50
    assert classify_verified_outcome(result, scan_complete=True) is SearchOutcome.TOO_FEW


def test_verify_live_listings_exhaustion_with_shortfall_and_zero_bounds() -> None:
    candidates = [_cand(1), _cand(2)]
    shortfall = verify_live_listings(lambda _: LiveCheckStatus.LIVE, candidates)
    assert [c.location_id for c in shortfall.verified] == [1, 2]
    assert shortfall.unverified == ()
    assert shortfall.unchecked == ()
    assert shortfall.scanned_count == 2
    assert classify_verified_outcome(shortfall, scan_complete=True) is SearchOutcome.TOO_FEW

    # scan_cap == 0 stops immediately without calling check
    called = False

    def forbidden(_: Candidate) -> LiveCheckStatus:
        nonlocal called
        called = True
        return LiveCheckStatus.LIVE

    zero_cap = verify_live_listings(forbidden, candidates, scan_cap=0)
    assert not called
    assert zero_cap.scanned_count == 0
    assert [c.location_id for c in zero_cap.unchecked] == [1, 2]

    zero_target = verify_live_listings(forbidden, candidates, target_verified=0)
    assert not called
    assert zero_target.scanned_count == 0
    assert [c.location_id for c in zero_target.unchecked] == [1, 2]

    with pytest.raises(ValueError, match="target_verified"):
        verify_live_listings(forbidden, candidates, target_verified=-1)
    with pytest.raises(ValueError, match="scan_cap"):
        verify_live_listings(forbidden, candidates, scan_cap=-1)
    with pytest.raises(ValueError, match="scanned_count"):
        LiveVerificationResult(scanned_count=-1)


def test_select_display_candidates_streaming_and_completed_backfill() -> None:
    res = LiveVerificationResult(
        verified=(_cand(1), _cand(2), _cand(3)),
        unverified=(_cand(4), _cand(5), _cand(6)),
        unchecked=(_cand(7), _cand(8)),
        scanned_count=6,
    )
    # While scanning: only confirmed verified candidates are returned
    streaming = select_display_candidates(res, display_limit=5, scan_complete=False)
    assert [c.location_id for c in streaming] == [1, 2, 3]

    # When complete with < display_limit verified: backfill with unverified up to display_limit
    completed = select_display_candidates(res, display_limit=5, scan_complete=True)
    assert [c.location_id for c in completed] == [1, 2, 3, 4, 5]

    # When complete with >= display_limit verified: no unverified backfill
    enough = select_display_candidates(res, display_limit=2, scan_complete=True)
    assert [c.location_id for c in enough] == [1, 2]


def test_classify_verified_outcome_defers_too_few_while_scanning() -> None:
    # Mid-scan snapshot: 1 verified, 0 unverified, 15 unchecked -> remaining 16 >= 3 -> TOO_MANY
    mid_scan_many = LiveVerificationResult(
        verified=(_cand(1),),
        unverified=(),
        unchecked=tuple(_cand(i) for i in range(2, 17)),
        scanned_count=1,
    )
    assert classify_verified_outcome(mid_scan_many, scan_complete=False) is SearchOutcome.TOO_MANY
    assert classify_verified_outcome(mid_scan_many, scan_complete=True) is SearchOutcome.TOO_FEW

    # Mid-scan snapshot: 1 verified, 4 unchecked -> remaining 5 in [3, 10] -> TARGET_REACHED
    mid_scan_target = LiveVerificationResult(
        verified=(_cand(1),),
        unverified=(),
        unchecked=tuple(_cand(i) for i in range(2, 6)),
        scanned_count=1,
    )
    assert (
        classify_verified_outcome(mid_scan_target, scan_complete=False)
        is SearchOutcome.TARGET_REACHED
    )

    # Mid-scan snapshot where total pool is already < 3 -> immediately TOO_FEW
    mid_scan_sparse = LiveVerificationResult(
        verified=(_cand(1),),
        unverified=(),
        unchecked=(_cand(2),),
        scanned_count=1,
    )
    assert classify_verified_outcome(mid_scan_sparse, scan_complete=False) is SearchOutcome.TOO_FEW

    # Completed scan with >= 3 verified uses remaining pool
    target_res = LiveVerificationResult(
        verified=(_cand(1), _cand(2), _cand(3)),
        unverified=(),
        unchecked=(_cand(4), _cand(5)),
        scanned_count=4,
    )
    assert classify_verified_outcome(target_res, scan_complete=True) is SearchOutcome.TARGET_REACHED

    # Canonical serialization support
    assert serialize_domain(LiveCheckStatus.LOOKUP_FAILED) == "lookup_failed"
    serialized = serialize_domain(target_res)
    assert serialized["scanned_count"] == 4
    assert [c["location_id"] for c in serialized["verified"]] == [1, 2, 3]
    assert [c["location_id"] for c in serialized["unchecked"]] == [4, 5]
    assert canonical_json(target_res)


def test_apply_on_demand_live_check_transitions() -> None:
    base = LiveVerificationResult(
        verified=(_cand(1),),
        unverified=(_cand(2),),
        unchecked=(_cand(3), _cand(4)),
        scanned_count=2,
    )

    # Promote unverified -> verified (scanned_count unchanged)
    promoted = apply_on_demand_live_check(base, _cand(2), LiveCheckStatus.LIVE)
    assert [c.location_id for c in promoted.verified] == [1, 2]
    assert promoted.unverified == ()
    assert [c.location_id for c in promoted.unchecked] == [3, 4]
    assert promoted.scanned_count == 2

    # Promote unchecked -> verified
    promoted_unchecked = apply_on_demand_live_check(base, _cand(3), LiveCheckStatus.LIVE)
    assert [c.location_id for c in promoted_unchecked.verified] == [1, 3]
    assert [c.location_id for c in promoted_unchecked.unchecked] == [4]
    assert promoted_unchecked.scanned_count == 2

    # Drop candidate on NO_LISTINGS from any tier
    dropped_unverified = apply_on_demand_live_check(base, _cand(2), LiveCheckStatus.NO_LISTINGS)
    assert [c.location_id for c in dropped_unverified.verified] == [1]
    assert dropped_unverified.unverified == ()
    assert [c.location_id for c in dropped_unverified.unchecked] == [3, 4]
    assert dropped_unverified.scanned_count == 2

    dropped_verified = apply_on_demand_live_check(base, _cand(1), LiveCheckStatus.NO_LISTINGS)
    assert dropped_verified.verified == ()
    assert dropped_verified.scanned_count == 2

    # Move unchecked -> unverified on LOOKUP_FAILED
    failed_unchecked = apply_on_demand_live_check(base, _cand(3), LiveCheckStatus.LOOKUP_FAILED)
    assert [c.location_id for c in failed_unchecked.unverified] == [2, 3]
    assert [c.location_id for c in failed_unchecked.unchecked] == [4]
    assert failed_unchecked.scanned_count == 2


def _lean_status(status: LiveCheckStatus) -> str:
    return {
        LiveCheckStatus.LIVE: "LiveCheckStatus.live",
        LiveCheckStatus.NO_LISTINGS: "LiveCheckStatus.noListings",
        LiveCheckStatus.LOOKUP_FAILED: "LiveCheckStatus.lookupFailed",
    }[status]


def _lean_outcome(outcome: SearchOutcome) -> str:
    return {
        SearchOutcome.TOO_FEW: "SearchOutcome.tooFew",
        SearchOutcome.TARGET_REACHED: "SearchOutcome.targetReached",
        SearchOutcome.TOO_MANY: "SearchOutcome.tooMany",
    }[outcome]


def _lean_bool(value: bool) -> str:
    return "true" if value else "false"


def test_lean_spec_live_verification_oracle_exact_match() -> None:
    """Differential oracle test: Python live verification rules match ``Spec.LiveVerification``."""
    if shutil.which("lake") is None or not (SPEC_DIR / "lakefile.toml").exists():
        pytest.skip("Lean toolchain (lake) unavailable")

    rng = random.Random(20261213)
    lean_lines: list[str] = ["import Spec.LiveVerification", ""]
    expected_outputs: list[str] = []

    cases: list[tuple[int, int, int, int, bool]] = [
        # (n_candidates, minC, maxC, scanCap, scanComplete)
        (0, 3, 10, 50, True),
        (2, 3, 10, 50, False),
        (5, 3, 10, 50, True),
        (12, 3, 10, 50, False),
        (16, 3, 10, 50, True),
        (16, 3, 8, 6, True),
        (16, 3, 8, 6, False),
        (8, 0, 5, 10, True),
        (8, 3, 5, 0, False),
        (14, 4, 10, 12, True),
    ]

    for case_idx, (n_cands, min_c, max_c, scan_cap, scan_complete) in enumerate(cases):
        candidates = [_cand(i) for i in range(1, n_cands + 1)]
        status_map: dict[int, LiveCheckStatus] = {
            c.location_id: rng.choice(list(LiveCheckStatus)) for c in candidates
        }

        def check_fn(
            cand: Candidate,
            sm: dict[int, LiveCheckStatus] = status_map,
        ) -> LiveCheckStatus:
            return sm[cand.location_id]

        py_res = verify_live_listings(
            check_fn,
            candidates,
            target_verified=max_c,
            scan_cap=scan_cap,
        )
        py_display = select_display_candidates(
            py_res,
            display_limit=max_c,
            scan_complete=scan_complete,
        )
        py_outcome = classify_verified_outcome(
            py_res,
            min_candidates=min_c,
            max_candidates=max_c,
            scan_complete=scan_complete,
        )

        # Verify Lean invariants directly on Python outputs as well
        assert py_res.scanned_count <= scan_cap
        assert len(py_res.verified) <= max_c
        assert len(py_display) <= max_c
        assert all(status_map[c.location_id] is LiveCheckStatus.LIVE for c in py_res.verified)
        assert all(
            status_map[c.location_id] is LiveCheckStatus.LOOKUP_FAILED for c in py_res.unverified
        )
        if scan_complete and len(py_res.verified) < min_c:
            assert py_outcome is SearchOutcome.TOO_FEW
        else:
            remaining = len(py_res.verified) + len(py_res.unverified) + len(py_res.unchecked)
            assert py_outcome is classify_outcome(
                remaining, min_candidates=min_c, max_candidates=max_c
            )
        assert py_res.scanned_count + len(py_res.unchecked) == len(candidates)
        assert len(py_res.remaining_pool) <= len(candidates)

        lean_cands = ", ".join(
            f"{{ locationId := {c.location_id}, housingType := HousingType.apartment, "
            f"deal := Deal.jeonse, precision := Precision.jibun, transactionCount := 1, "
            f"latestAmountManwon := 30000, latestMonthlyRentManwon := 0, "
            f"latestFloorSpace := some 59, latestContractDate := 20261015 }}"
            for c in candidates
        )
        status_arms = " ".join(
            f"| {loc} => {_lean_status(st)}" for loc, st in sorted(status_map.items())
        )

        lean_lines.append(f"def cands_{case_idx} : List Candidate := [{lean_cands}]")
        lean_lines.append(
            f"def check_{case_idx} (c : Candidate) : LiveCheckStatus := "
            f"match c.locationId with {status_arms} | _ => LiveCheckStatus.noListings"
        )
        lean_lines.append(
            f"def res_{case_idx} : LiveVerificationResult := "
            f"verifyLiveListings check_{case_idx} {max_c} {scan_cap} cands_{case_idx}"
        )
        lean_lines.append(
            f"#eval (res_{case_idx}.verified.map Candidate.locationId, "
            f"res_{case_idx}.unverified.map Candidate.locationId, "
            f"res_{case_idx}.unchecked.map Candidate.locationId, "
            f"res_{case_idx}.scannedCount, "
            f"(selectDisplayCandidates {max_c} {_lean_bool(scan_complete)} res_{case_idx}).map Candidate.locationId, "
            f"classifyVerifiedOutcome {min_c} {max_c} {_lean_bool(scan_complete)} res_{case_idx})"
        )

        v_str = "[" + ", ".join(str(c.location_id) for c in py_res.verified) + "]"
        u_str = "[" + ", ".join(str(c.location_id) for c in py_res.unverified) + "]"
        k_str = "[" + ", ".join(str(c.location_id) for c in py_res.unchecked) + "]"
        d_str = "[" + ", ".join(str(c.location_id) for c in py_display) + "]"
        expected_outputs.append(
            f"({v_str}, {u_str}, {k_str}, {py_res.scanned_count}, {d_str}, {_lean_outcome(py_outcome)})"
        )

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
