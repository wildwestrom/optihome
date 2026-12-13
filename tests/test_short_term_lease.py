"""Tests for short-term lease classification and filtering across core and shell seams."""

from __future__ import annotations

from pathlib import Path

from optihome.domain import (
    Budget,
    Candidate,
    Deal,
    HousingType,
    LeaseTerm,
    LiveListing,
    Precision,
    SearchCriteria,
    Transaction,
    classify_lease_term,
    filter_live_listings,
)


def _wolse_tx(
    *,
    location_id: int = 1,
    amount_manwon: int = 1_000,
    monthly_rent_manwon: int = 100,
    lease_months: int | None = 12,
    contract_date: str = "2026-08-28",
) -> Transaction:
    return Transaction(
        housing_type=HousingType.VILLA,
        deal=Deal.WOLSE,
        amount_manwon=amount_manwon,
        monthly_rent_manwon=monthly_rent_manwon,
        floor_space=94.8,
        location_id=location_id,
        precision=Precision.JIBUN,
        lat=37.5039,
        lon=127.0347,
        sigungu="서울특별시 강남구 역삼동",
        jibun="628-3",
        road="테헤란로25길 52",
        building_name="멜론즈프라자",
        contract_date=contract_date,
        lease_months=lease_months,
    )


def test_classify_lease_term_matches_lean_spec() -> None:
    # Sale and jeonse are always standard regardless of months or keyword.
    assert (
        classify_lease_term(
            Deal.SALE, 50_000, 0, lease_months=3, has_short_term_keyword=True
        )
        is LeaseTerm.STANDARD
    )
    assert (
        classify_lease_term(
            Deal.JEONSE, 30_000, 0, lease_months=3, has_short_term_keyword=True
        )
        is LeaseTerm.STANDARD
    )

    # MOLIT wolse with explicit lease_months: < 11 is short-term, >= 11 is standard
    # (11-month YYYYMM diff covers 1-year leases starting on the 1st of a month).
    assert classify_lease_term(Deal.WOLSE, 500, 290, lease_months=3) is LeaseTerm.SHORT_TERM
    assert classify_lease_term(Deal.WOLSE, 5_000, 100, lease_months=10) is LeaseTerm.SHORT_TERM
    assert (
        classify_lease_term(
            Deal.WOLSE, 100, 100, lease_months=11, has_short_term_keyword=True
        )
        is LeaseTerm.STANDARD
    )
    assert classify_lease_term(Deal.WOLSE, 100, 100, lease_months=12) is LeaseTerm.STANDARD

    # Missing lease_months falls back to deposit <= 3 * rent (when rent > 0) or keyword.
    assert classify_lease_term(Deal.WOLSE, 250, 250, lease_months=None) is LeaseTerm.SHORT_TERM
    assert classify_lease_term(Deal.WOLSE, 300, 100, lease_months=None) is LeaseTerm.SHORT_TERM
    assert classify_lease_term(Deal.WOLSE, 301, 100, lease_months=None) is LeaseTerm.STANDARD
    assert classify_lease_term(Deal.WOLSE, 0, 0, lease_months=None) is LeaseTerm.STANDARD
    assert (
        classify_lease_term(
            Deal.WOLSE, 500, 135, lease_months=None, has_short_term_keyword=True
        )
        is LeaseTerm.SHORT_TERM
    )
    assert classify_lease_term(Deal.WOLSE, 2_000, 150, lease_months=None) is LeaseTerm.STANDARD


def test_candidate_from_transactions_excludes_short_term_by_default_and_allows_opt_in() -> None:
    short_term_tx = _wolse_tx(
        location_id=1, amount_manwon=500, monthly_rent_manwon=290, lease_months=3
    )
    missing_months_short_tx = _wolse_tx(
        location_id=2, amount_manwon=250, monthly_rent_manwon=250, lease_months=None
    )
    standard_tx = _wolse_tx(
        location_id=3, amount_manwon=1_000, monthly_rent_manwon=150, lease_months=11
    )

    default_candidates = Candidate.from_transactions(
        None,
        [Deal.WOLSE],
        Budget(max_deposit=2_000, max_monthly_rent=500),
        60.0,
        [short_term_tx, missing_months_short_tx, standard_tx],
    )
    assert [c.location_id for c in default_candidates] == [3]

    opt_in_candidates = Candidate.from_transactions(
        None,
        [Deal.WOLSE],
        Budget(max_deposit=2_000, max_monthly_rent=500),
        60.0,
        [short_term_tx, missing_months_short_tx, standard_tx],
        include_short_term=True,
    )
    assert sorted(c.location_id for c in opt_in_candidates) == [1, 2, 3]


def _live(
    article_id: str,
    *,
    deal: Deal = Deal.WOLSE,
    amount_manwon: int,
    monthly_rent_manwon: int,
    feature: str | None = None,
) -> LiveListing:
    return LiveListing(
        article_id=article_id,
        housing_type=HousingType.VILLA,
        deal=deal,
        amount_manwon=amount_manwon,
        monthly_rent_manwon=monthly_rent_manwon,
        floor_space_m2=80.0,
        feature=feature,
    )


def test_filter_live_listings_excludes_short_term_and_avoids_false_positives() -> None:
    listings = [
        # Real short-term listings (must be excluded by default):
        _live("yeoksam-250-250", amount_manwon=250, monthly_rent_manwon=250, feature="거실, 베란다,투룸최저가보상백프로실매물"),
        _live("explicit-dangi-imdae", amount_manwon=500, monthly_rent_manwon=135, feature="풀옵션 단기임대 월세"),
        _live("explicit-dangi-maemul", amount_manwon=500, monthly_rent_manwon=100, feature="전망좋은 남향 단기매물 최소 2개월단위"),
        _live("explicit-kkalse", amount_manwon=500, monthly_rent_manwon=100, feature="깔세 가능"),
        # Real false-positive traps from cache (must be KEPT):
        _live("yungmu-bojeunggeum", amount_manwon=15_000, monthly_rent_manwon=480, feature="융무보증금 조정장기 거주"),
        _live("dangi-ganeung", amount_manwon=2_000, monthly_rent_manwon=300, feature="전입가능, 로얄층, 풀옵션, 신축급, 단기가능"),
        _live("dangi-do-ganeung", amount_manwon=2_000, monthly_rent_manwon=360, feature="강남역1분 올수리 단기도가능"),
        _live("dangi-bulga", amount_manwon=500, monthly_rent_manwon=100, feature="단기불가, 장기거주 환영"),
        _live("high-deposit-22m", amount_manwon=10_000, monthly_rent_manwon=300, feature="단기임대 22개월 살분 찾습니다"),
        _live("jeonse-dangi", deal=Deal.JEONSE, amount_manwon=30_000, monthly_rent_manwon=0, feature="32 단기1년임대 한강뷰"),
    ]

    default_criteria = SearchCriteria(commute_constraints=(), budget=Budget())
    kept_default = filter_live_listings(listings, criteria=default_criteria)
    assert [item.article_id for item in kept_default] == [
        "yungmu-bojeunggeum",
        "dangi-ganeung",
        "dangi-do-ganeung",
        "dangi-bulga",
        "high-deposit-22m",
        "jeonse-dangi",
    ]

    opt_in_criteria = SearchCriteria(
        commute_constraints=(), budget=Budget(), include_short_term=True
    )
    kept_opt_in = filter_live_listings(listings, criteria=opt_in_criteria)
    assert len(kept_opt_in) == len(listings)


def test_housing_db_round_trips_lease_months_from_molit_csv(tmp_path: Path) -> None:
    import sys

    import pandas as pd
    from housing import write_db

    scripts_dir = str(Path(__file__).resolve().parents[1] / "data_layer" / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import build_housing_db  # type: ignore[import-not-found]

    from optihome.adapters.housing_db import HousingDBRepository

    csv_path = tmp_path / "11000_rowhouse_lease.csv"
    csv_path.write_text(
        "시군구,번지,도로명,건물명,전월세구분,전용면적(㎡),계약년월,계약일,보증금(만원),월세금(만원),층,건축년도,계약기간\n"
        "서울특별시 강남구 역삼동,628-3,테헤란로25길 52,멜론즈프라자,월세,94.8,202608,28,500,290,6,2002,202609~202611\n"
        "서울특별시 강남구 역삼동,628-3,테헤란로25길 52,멜론즈프라자,월세,94.8,202609,01,1000,150,5,2002,202610~202709\n"
        "서울특별시 강남구 역삼동,628-3,테헤란로25길 52,멜론즈프라자,월세,94.8,202609,02,1000,150,4,2002,-\n",
        encoding="utf-8",
    )

    loaded = build_housing_db.load_file(str(csv_path))
    assert "lease_months" in loaded.columns
    assert loaded["lease_months"].tolist()[:2] == [2, 11]
    assert pd.isna(loaded["lease_months"].iloc[2])

    locations = pd.DataFrame(
        [
            {
                "id": 1,
                "sigungu": "서울특별시 강남구 역삼동",
                "jibun": "628-3",
                "road": "테헤란로25길 52",
                "lat": 37.5039,
                "lon": 127.0347,
                "precision": "jibun",
            }
        ]
    )
    loaded["location_id"] = 1
    db_path = tmp_path / "test_lease.sqlite"
    write_db(str(db_path), locations, loaded)

    repo = HousingDBRepository(db_path)
    area = {
        "type": "Polygon",
        "coordinates": [
            [
                [127.00, 37.48],
                [127.06, 37.48],
                [127.06, 37.53],
                [127.00, 37.53],
                [127.00, 37.48],
            ]
        ],
    }
    txs = repo.query_transactions_in_area(area)
    by_date = {tx.contract_date: tx.lease_months for tx in txs}
    assert by_date == {
        "2026-08-28": 2,
        "2026-09-01": 11,
        "2026-09-02": None,
    }


def test_merge_criteria_relaxation_and_serialization_propagate_include_short_term() -> None:
    from optihome.domain import (
        CommuteConstraint,
        ConstraintUpdate,
        RelaxationAction,
        deserialize_search_criteria,
        merge_criteria,
        revert_relaxation_actions,
        serialize_domain,
    )

    base = SearchCriteria(
        commute_constraints=(CommuteConstraint(label="회사", destination_query="역삼역", max_travel_minutes=20),),
        budget=Budget(max_deposit=2_000, max_monthly_rent=500),
        deals=(Deal.WOLSE,),
    )
    assert base.include_short_term is False

    opted_in = merge_criteria(base, ConstraintUpdate(include_short_term=True))
    assert opted_in.include_short_term is True

    # Unrelated updates keep include_short_term intact.
    still_opted_in = merge_criteria(opted_in, ConstraintUpdate(min_floor_space=40.0))
    assert still_opted_in.include_short_term is True

    # Reverting relaxation actions preserves include_short_term.
    reverted = revert_relaxation_actions(
        original=opted_in,
        relaxed=still_opted_in,
        actions_to_revert=[RelaxationAction.LOWER_MIN_FLOOR_SPACE],
    )
    assert reverted.include_short_term is True

    # Canonical domain serialization round-trips include_short_term and defaults missing to False.
    serialized = serialize_domain(opted_in)
    assert serialized["include_short_term"] is True
    assert deserialize_search_criteria(serialized).include_short_term is True

    legacy_payload = {k: v for k, v in serialized.items() if k != "include_short_term"}
    assert deserialize_search_criteria(legacy_payload).include_short_term is False


def test_search_service_propagates_include_short_term_to_transactions_and_live_verification() -> None:
    from optihome.app.search import SearchService
    from optihome.domain import (
        CommuteConstraint,
        GeocodedLocation,
        LiveListingFetchResult,
        LiveListingsStatus,
    )

    class _FakeGeocoder:
        def geocode(self, query: str) -> GeocodedLocation:
            return GeocodedLocation(query=query, lat=37.50, lon=127.03)

    class _FakeIsochrone:
        def get_isochrone(self, *args: object, **kwargs: object) -> dict[str, object]:
            return {
                "type": "Polygon",
                "coordinates": [[[127.0, 37.48], [127.06, 37.48], [127.06, 37.53], [127.0, 37.53], [127.0, 37.48]]],
            }

    class _FakeRepo:
        def query_transactions_in_area(self, *args: object, **kwargs: object) -> list[Transaction]:
            return [
                # Location 1: short-term MOLIT tx only (3-month lease)
                _wolse_tx(location_id=1, amount_manwon=500, monthly_rent_manwon=290, lease_months=3),
                # Location 2: standard MOLIT tx, but live listing is 250/250 short-term only
                _wolse_tx(location_id=2, amount_manwon=1_000, monthly_rent_manwon=150, lease_months=12),
            ]

    class _FakeLiveProvider:
        def fetch_listings(
            self, candidate: Candidate, *, force_refresh: bool = False
        ) -> LiveListingFetchResult:
            return LiveListingFetchResult(
                status=LiveListingsStatus.READY,
                listings=(
                    _live(
                        f"art-{candidate.location_id}",
                        amount_manwon=250,
                        monthly_rent_manwon=250,
                        feature="거실, 베란다,투룸최저가보상백프로실매물",
                    ),
                ),
            )

    service = SearchService(
        geocoder=_FakeGeocoder(),  # type: ignore[arg-type]
        isochrone_provider=_FakeIsochrone(),  # type: ignore[arg-type]
        housing_repo=_FakeRepo(),  # type: ignore[arg-type]
        live_listing_provider=_FakeLiveProvider(),  # type: ignore[arg-type]
    )

    default_criteria = SearchCriteria(
        commute_constraints=(CommuteConstraint(label="회사", destination_query="역삼역", max_travel_minutes=20),),
        budget=Budget(max_deposit=2_000, max_monthly_rent=500),
        deals=(Deal.WOLSE,),
    )
    default_res = service.search(default_criteria)
    # Location 1 filtered at MOLIT stage; Location 2 dropped during live verification (only short-term live listing).
    assert default_res.candidates == []
    assert default_res.live_verification is not None
    assert default_res.live_verification.scanned_count == 1
    assert default_res.live_verification.verified == ()

    opt_in_criteria = SearchCriteria(
        commute_constraints=default_criteria.commute_constraints,
        budget=default_criteria.budget,
        deals=default_criteria.deals,
        include_short_term=True,
    )
    opt_in_res = service.search(opt_in_criteria)
    assert sorted(c.location_id for c in opt_in_res.candidates) == [1, 2]
