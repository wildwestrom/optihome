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
    canonical_json,
    classify_outcome,
    classify_verified_outcome,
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
    assert LIVE_SCAN_CAP == 10
    assert MIN_CANDIDATES == 3
    assert MAX_CANDIDATES == 10
    assert LiveCheckStatus.LIVE.value == "live"
    assert LiveCheckStatus.NO_LISTINGS.value == "no_listings"
    assert LiveCheckStatus.LOOKUP_FAILED.value == "lookup_failed"


def test_verify_live_listings_stops_at_min_candidates_and_preserves_order() -> None:
    candidates = [_cand(i) for i in range(1, 16)]
    status_by_id = {
        1: LiveCheckStatus.NO_LISTINGS,
        2: LiveCheckStatus.LIVE,
        3: LiveCheckStatus.LOOKUP_FAILED,
        4: LiveCheckStatus.LIVE,
        5: LiveCheckStatus.NO_LISTINGS,
        6: LiveCheckStatus.LIVE,
        7: LiveCheckStatus.LIVE,  # must NOT be scanned because 3 live already found
    }
    checked_ids: list[int] = []

    def check(cand: Candidate) -> LiveCheckStatus:
        checked_ids.append(cand.location_id)
        return status_by_id.get(cand.location_id, LiveCheckStatus.LIVE)

    result = verify_live_listings(check, candidates)

    assert checked_ids == [1, 2, 3, 4, 5, 6]
    assert [c.location_id for c in result.verified] == [2, 4, 6]
    assert [c.location_id for c in result.unverified] == [3]
    assert [c.location_id for c in result.unchecked] == list(range(7, 16))
    assert result.scanned_count == 6
    assert result.scanned_count <= LIVE_SCAN_CAP
    assert len(result.verified) == MIN_CANDIDATES
    assert result.scanned_count + len(result.unchecked) == len(candidates)
    assert [c.location_id for c in result.remaining_pool] == [2, 4, 6, 3, *range(7, 16)]
    # Remaining pool = 3 + 1 + 9 = 13 > MAX_CANDIDATES (10) -> TOO_MANY
    assert classify_verified_outcome(result) is SearchOutcome.TOO_MANY


def test_verify_live_listings_never_exceeds_scan_cap_and_counts_lookup_failed_toward_cap() -> None:
    candidates = [_cand(i) for i in range(1, 21)]
    # First 10: 2 LIVE, 5 LOOKUP_FAILED, 3 NO_LISTINGS -> hits cap 10 with only 2 verified
    status_by_id = {
        1: LiveCheckStatus.LIVE,
        2: LiveCheckStatus.LOOKUP_FAILED,
        3: LiveCheckStatus.NO_LISTINGS,
        4: LiveCheckStatus.LOOKUP_FAILED,
        5: LiveCheckStatus.LOOKUP_FAILED,
        6: LiveCheckStatus.LIVE,
        7: LiveCheckStatus.NO_LISTINGS,
        8: LiveCheckStatus.LOOKUP_FAILED,
        9: LiveCheckStatus.NO_LISTINGS,
        10: LiveCheckStatus.LOOKUP_FAILED,
    }
    checked_ids: list[int] = []

    def check(cand: Candidate) -> LiveCheckStatus:
        checked_ids.append(cand.location_id)
        return status_by_id.get(cand.location_id, LiveCheckStatus.LIVE)

    result = verify_live_listings(check, candidates)

    assert checked_ids == list(range(1, 11))
    assert result.scanned_count == LIVE_SCAN_CAP
    assert [c.location_id for c in result.verified] == [1, 6]
    assert [c.location_id for c in result.unverified] == [2, 4, 5, 8, 10]
    assert [c.location_id for c in result.unchecked] == list(range(11, 21))
    # Even though remaining pool is 2 + 5 + 10 = 17, verified < 3 -> TOO_FEW
    assert classify_verified_outcome(result) is SearchOutcome.TOO_FEW


def test_verify_live_listings_all_lookup_failed_never_counts_toward_min_candidates() -> None:
    candidates = [_cand(i) for i in range(1, 13)]
    result = verify_live_listings(lambda _: LiveCheckStatus.LOOKUP_FAILED, candidates)

    assert result.verified == ()
    assert [c.location_id for c in result.unverified] == list(range(1, 11))
    assert [c.location_id for c in result.unchecked] == [11, 12]
    assert result.scanned_count == 10
    assert classify_verified_outcome(result) is SearchOutcome.TOO_FEW


def test_verify_live_listings_exhaustion_with_shortfall_and_zero_bounds() -> None:
    candidates = [_cand(1), _cand(2)]
    shortfall = verify_live_listings(lambda _: LiveCheckStatus.LIVE, candidates)
    assert [c.location_id for c in shortfall.verified] == [1, 2]
    assert shortfall.unverified == ()
    assert shortfall.unchecked == ()
    assert shortfall.scanned_count == 2
    assert classify_verified_outcome(shortfall) is SearchOutcome.TOO_FEW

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

    zero_min = verify_live_listings(forbidden, candidates, min_candidates=0)
    assert not called
    assert zero_min.scanned_count == 0
    assert [c.location_id for c in zero_min.unchecked] == [1, 2]

    with pytest.raises(ValueError, match="min_candidates"):
        verify_live_listings(forbidden, candidates, min_candidates=-1)
    with pytest.raises(ValueError, match="scan_cap"):
        verify_live_listings(forbidden, candidates, scan_cap=-1)
    with pytest.raises(ValueError, match="scanned_count"):
        LiveVerificationResult(scanned_count=-1)


def test_classify_verified_outcome_bands_and_serialization() -> None:
    # 3 verified, 0 unverified, 2 unchecked -> remaining 5 in [3, 10] -> TARGET_REACHED
    target_res = LiveVerificationResult(
        verified=(_cand(1), _cand(2), _cand(3)),
        unverified=(),
        unchecked=(_cand(4), _cand(5)),
        scanned_count=4,
    )
    assert classify_verified_outcome(target_res) is SearchOutcome.TARGET_REACHED

    # 3 verified, 1 unverified, 7 unchecked -> remaining 11 > 10 -> TOO_MANY
    many_res = LiveVerificationResult(
        verified=(_cand(1), _cand(2), _cand(3)),
        unverified=(_cand(4),),
        unchecked=tuple(_cand(i) for i in range(5, 12)),
        scanned_count=5,
    )
    assert classify_verified_outcome(many_res) is SearchOutcome.TOO_MANY

    # 2 verified, 2 unverified, 20 unchecked -> verified < 3 -> TOO_FEW
    few_res = LiveVerificationResult(
        verified=(_cand(1), _cand(2)),
        unverified=(_cand(3), _cand(4)),
        unchecked=tuple(_cand(i) for i in range(5, 25)),
        scanned_count=10,
    )
    assert classify_verified_outcome(few_res) is SearchOutcome.TOO_FEW

    # Canonical serialization support
    assert serialize_domain(LiveCheckStatus.LOOKUP_FAILED) == "lookup_failed"
    serialized = serialize_domain(target_res)
    assert serialized["scanned_count"] == 4
    assert [c["location_id"] for c in serialized["verified"]] == [1, 2, 3]
    assert [c["location_id"] for c in serialized["unchecked"]] == [4, 5]
    assert canonical_json(target_res)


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


def test_lean_spec_live_verification_oracle_exact_match() -> None:
    """Differential oracle test: Python ``verify_live_listings`` & ``classify_verified_outcome`` match ``Spec.LiveVerification``."""
    if shutil.which("lake") is None or not (SPEC_DIR / "lakefile.toml").exists():
        pytest.skip("Lean toolchain (lake) unavailable")

    rng = random.Random(20261213)
    lean_lines: list[str] = ["import Spec.LiveVerification", ""]
    expected_outputs: list[str] = []

    cases: list[tuple[int, int, int, int]] = [
        # (n_candidates, minC, maxC, scanCap)
        (0, 3, 10, 10),
        (2, 3, 10, 10),
        (5, 3, 10, 10),
        (12, 3, 10, 10),
        (16, 3, 10, 10),
        (16, 3, 8, 6),
        (8, 0, 5, 10),
        (8, 3, 5, 0),
        (14, 4, 10, 10),
    ]

    for case_idx, (n_cands, min_c, max_c, scan_cap) in enumerate(cases):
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
            min_candidates=min_c,
            scan_cap=scan_cap,
        )
        py_outcome = classify_verified_outcome(
            py_res,
            min_candidates=min_c,
            max_candidates=max_c,
        )

        # Verify all Lean theorems directly on Python outputs as well
        assert py_res.scanned_count <= scan_cap
        assert len(py_res.verified) <= min_c
        assert all(status_map[c.location_id] is LiveCheckStatus.LIVE for c in py_res.verified)
        assert all(
            status_map[c.location_id] is LiveCheckStatus.LOOKUP_FAILED for c in py_res.unverified
        )
        if len(py_res.verified) < min_c:
            assert py_res.scanned_count == scan_cap or py_res.unchecked == ()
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
            f"verifyLiveListings check_{case_idx} {min_c} {scan_cap} cands_{case_idx}"
        )
        lean_lines.append(
            f"#eval (res_{case_idx}.verified.map Candidate.locationId, "
            f"res_{case_idx}.unverified.map Candidate.locationId, "
            f"res_{case_idx}.unchecked.map Candidate.locationId, "
            f"res_{case_idx}.scannedCount, "
            f"classifyVerifiedOutcome {min_c} {max_c} res_{case_idx})"
        )

        v_str = "[" + ", ".join(str(c.location_id) for c in py_res.verified) + "]"
        u_str = "[" + ", ".join(str(c.location_id) for c in py_res.unverified) + "]"
        k_str = "[" + ", ".join(str(c.location_id) for c in py_res.unchecked) + "]"
        expected_outputs.append(
            f"({v_str}, {u_str}, {k_str}, {py_res.scanned_count}, {_lean_outcome(py_outcome)})"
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
