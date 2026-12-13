"""Unit tests for the isolated headless Playwright Naver Land adapter."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from optihome.adapters.naver_land import (
    BROWSER_EXECUTABLE_ENV_VAR,
    resolve_browser_executable,
)
from optihome.domain import Candidate, Deal, HousingType, Precision
from optihome.ports import LiveListingError


def test_resolve_browser_executable_prefers_env_var(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_browser = tmp_path / "custom-chromium"
    fake_browser.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    fake_browser.chmod(0o755)

    monkeypatch.setenv(BROWSER_EXECUTABLE_ENV_VAR, str(fake_browser))
    monkeypatch.setattr(
        "optihome.adapters.naver_land.browser.shutil.which",
        lambda _: "/usr/bin/helium",
    )

    assert resolve_browser_executable() == str(fake_browser)


def test_resolve_browser_executable_falls_back_to_helium_on_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv(BROWSER_EXECUTABLE_ENV_VAR, raising=False)
    monkeypatch.setattr(
        "optihome.adapters.naver_land.browser.shutil.which",
        lambda name: "/home/main/.guix-home/profile/bin/helium" if name == "helium" else None,
    )

    assert resolve_browser_executable() == "/home/main/.guix-home/profile/bin/helium"


def test_resolve_browser_executable_raises_when_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv(BROWSER_EXECUTABLE_ENV_VAR, raising=False)
    monkeypatch.setattr("optihome.adapters.naver_land.browser.shutil.which", lambda _: None)

    with pytest.raises(LiveListingError, match="OPTIHOME_BROWSER_EXECUTABLE"):
        resolve_browser_executable()


def test_resolve_browser_executable_raises_when_env_path_not_executable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    missing_path = tmp_path / "does-not-exist"
    monkeypatch.setenv(BROWSER_EXECUTABLE_ENV_VAR, str(missing_path))

    with pytest.raises(LiveListingError, match="OPTIHOME_BROWSER_EXECUTABLE"):
        resolve_browser_executable()

    non_exec = tmp_path / "not-executable"
    non_exec.write_text("plain file", encoding="utf-8")
    os.chmod(non_exec, 0o644)
    monkeypatch.setenv(BROWSER_EXECUTABLE_ENV_VAR, str(non_exec))

    with pytest.raises(LiveListingError, match="OPTIHOME_BROWSER_EXECUTABLE"):
        resolve_browser_executable()


def test_build_browser_launch_env_strips_nix_ld_library_path_for_non_nix_browser(
    tmp_path: Path,
) -> None:
    from optihome.adapters.naver_land.browser import build_browser_launch_env

    guix_browser = tmp_path / "helium"
    guix_browser.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    guix_browser.chmod(0o755)

    env = {
        "PATH": "/usr/bin",
        "LD_LIBRARY_PATH": (
            "/nix/store/abc-gcc-lib/lib:/nix/store/def-sqlite/lib:/etc/sane-libs"
        ),
    }
    sanitized = build_browser_launch_env(str(guix_browser), environ=env)
    assert sanitized["PATH"] == "/usr/bin"
    assert sanitized["LD_LIBRARY_PATH"] == "/etc/sane-libs"

    only_nix = {
        "PATH": "/usr/bin",
        "LD_LIBRARY_PATH": "/nix/store/abc-gcc-lib/lib:/nix/store/def-sqlite/lib",
    }
    sanitized_only_nix = build_browser_launch_env(str(guix_browser), environ=only_nix)
    assert "LD_LIBRARY_PATH" not in sanitized_only_nix

    nix_env = {
        "PATH": "/usr/bin",
        "LD_LIBRARY_PATH": "/nix/store/abc-gcc-lib/lib:/etc/sane-libs",
    }
    preserved = build_browser_launch_env("/nix/store/xyz-chromium/bin/chromium", environ=nix_env)
    assert preserved["LD_LIBRARY_PATH"] == nix_env["LD_LIBRARY_PATH"]


# ---------------------------------------------------------------------------
# Slice 2: Pure fin.land JSON response parser & complex matcher fixtures
# ---------------------------------------------------------------------------

_BOUNDED_COMPLEXES_FIXTURE = {
    "isSuccess": True,
    "detailCode": "success",
    "result": {
        "totalCount": 2,
        "hasNextPage": True,
        "lastInfo": [490, 65],
        "seed": "seed-abc",
        "list": [
            {
                "type": "COMPLEX",
                "complex": {
                    "complexInfo": {
                        "complexNumber": 490,
                        "name": "우성5차",
                        "type": "A01",
                        "address": {
                            "city": "서울시",
                            "division": "서초구",
                            "sector": "서초동",
                            "jibun": "1336",
                            "roadName": "사임당로 158",
                            "coordinates": {
                                "xCoordinate": 127.0268,
                                "yCoordinate": 37.4932,
                            },
                        },
                    },
                    "articleCountInfoDto": {
                        "dealCount": 30,
                        "leaseDepositCount": 20,
                        "leaseMonthlyCount": 15,
                    },
                },
            },
            {
                "type": "VILLA",
                "villa": {
                    "villaInfo": {
                        "complexNumber": 482480,
                        "name": "도시형(827-72)",
                        "type": "A06",
                        "address": {
                            "city": "서울시",
                            "division": "강남구",
                            "sector": "역삼동",
                            "jibun": "827-72",
                            "roadName": "강남대로78길 33-3",
                            "coordinates": {
                                "xCoordinate": 127.03192273,
                                "yCoordinate": 37.49578597,
                            },
                        },
                    },
                    "articleCountInfoDto": {
                        "dealCount": 0,
                        "leaseDepositCount": 1,
                        "leaseMonthlyCount": 2,
                    },
                },
            },
        ],
    },
}

_ARTICLE_LIST_FIXTURE = {
    "isSuccess": True,
    "detailCode": "success",
    "result": {
        "totalCount": 3,
        "hasNextPage": False,
        "lastInfo": [],
        "seed": "seed-1",
        "list": [
            {
                "representativeArticleInfo": {
                    "complexName": "우성5차",
                    "complexNumber": 490,
                    "articleNumber": "2665024044",
                    "articleName": "우성5차",
                    "dongName": "501",
                    "tradeType": "A1",
                    "realEstateType": "A01",
                    "priceInfo": {
                        "dealPrice": 2150000000,
                        "warrantyPrice": 0,
                        "rentPrice": 0,
                    },
                    "spaceInfo": {
                        "supplySpace": 79.88,
                        "exclusiveSpace": 59.93,
                    },
                    "articleDetail": {
                        "floorInfo": "12/15",
                        "articleFeatureDescription": "올수리 남향 급매",
                    },
                    "brokerInfo": {
                        "brokerageName": "서초우성공인중개사",
                    },
                },
            },
            {
                "representativeArticleInfo": {
                    "complexName": "우성5차",
                    "complexNumber": 490,
                    "articleNumber": "2665024099",
                    "articleName": "우성5차",
                    "dongName": "502",
                    "tradeType": "B1",
                    "realEstateType": "A01",
                    "priceInfo": {
                        "dealPrice": 0,
                        "warrantyPrice": 850000000,
                        "rentPrice": 0,
                    },
                    "spaceInfo": {
                        "supplySpace": 105.0,
                        "exclusiveSpace": 0,
                    },
                    "articleDetail": {
                        "floorInfo": "중/15",
                        "articleFeatureDescription": "전세자금대출 가능",
                    },
                    "brokerInfo": {
                        "brokerageName": "강남탑공인중개사",
                    },
                },
                "duplicatedArticleInfo": {
                    "articleInfoList": [
                        {
                            "complexName": "우성5차",
                            "complexNumber": 490,
                            "articleNumber": "2665024099",
                            "articleName": "우성5차",
                            "dongName": "502",
                            "tradeType": "B1",
                            "realEstateType": "A01",
                            "priceInfo": {
                                "dealPrice": 0,
                                "warrantyPrice": 850000000,
                                "rentPrice": 0,
                            },
                            "spaceInfo": {
                                "supplySpace": 105.0,
                                "exclusiveSpace": 0,
                            },
                            "articleDetail": {
                                "floorInfo": "중/15",
                                "articleFeatureDescription": "전세자금대출 가능",
                            },
                            "brokerInfo": {
                                "brokerageName": "강남탑공인중개사",
                            },
                        },
                        {
                            "complexName": "우성5차",
                            "complexNumber": 490,
                            "articleNumber": "2664872474",
                            "articleName": "우성5차",
                            "dongName": "501",
                            "tradeType": "B2",
                            "realEstateType": "A01",
                            "priceInfo": {
                                "dealPrice": 0,
                                "warrantyPrice": 20000000,
                                "rentPrice": 1300000,
                            },
                            "spaceInfo": {
                                "supplySpace": 44.9,
                                "exclusiveSpace": 31.26,
                            },
                            "articleDetail": {
                                "floorInfo": "6/15",
                                "articleFeatureDescription": "강남역 도보 5분",
                            },
                            "brokerInfo": {
                                "brokerageName": "강남뷰공인중개사사무소",
                            },
                        },
                    ],
                },
            },
        ],
    },
}


def test_parse_bounded_complexes_extracts_complex_and_villa_markers() -> None:
    from optihome.adapters.naver_land.parser import parse_bounded_complexes

    page = parse_bounded_complexes(_BOUNDED_COMPLEXES_FIXTURE)
    assert page is not None
    assert page.has_next is True
    assert page.last_info == [490, 65]
    assert page.seed == "seed-abc"
    assert len(page.markers) == 2

    apt, villa = page.markers
    assert apt.complex_id == "490"
    assert apt.name == "우성5차"
    assert apt.is_villa is False
    assert apt.lat == pytest.approx(37.4932)
    assert apt.lon == pytest.approx(127.0268)
    assert apt.total_article_count == 65
    assert "서초동" in apt.jibun_address
    assert "1336" in apt.jibun_address
    assert apt.road_address == "사임당로 158"

    assert villa.complex_id == "482480"
    assert villa.name == "도시형(827-72)"
    assert villa.is_villa is True
    assert villa.total_article_count == 3


def test_parse_bounded_complexes_returns_none_on_error_envelope() -> None:
    from optihome.adapters.naver_land.parser import parse_bounded_complexes

    assert parse_bounded_complexes({"isSuccess": False, "result": {"list": []}}) is None
    assert parse_bounded_complexes({"isSuccess": True, "detailCode": "RATE_LIMIT"}) is None
    assert parse_bounded_complexes({"isSuccess": True, "result": {}}) is None
    assert parse_bounded_complexes("not-a-dict") is None


def test_parse_article_list_normalizes_sale_jeonse_wolse_and_expands_groups() -> None:
    from optihome.adapters.naver_land.parser import parse_article_list

    page = parse_article_list(
        _ARTICLE_LIST_FIXTURE,
        housing_type=HousingType.APARTMENT,
        complex_id="490",
    )
    assert page is not None
    assert page.has_next is False
    assert len(page.listings) == 3

    sale, jeonse, wolse = page.listings
    assert sale.article_id == "2665024044"
    assert sale.housing_type is HousingType.APARTMENT
    assert sale.deal is Deal.SALE
    assert sale.amount_manwon == 215_000
    assert sale.monthly_rent_manwon == 0
    assert sale.floor_space_m2 == pytest.approx(59.93)
    assert sale.floor_info == "12/15"
    assert sale.building_name == "우성5차 501동"
    assert sale.complex_id == "490"
    assert sale.listing_url == "https://fin.land.naver.com/articles/2665024044"
    assert sale.broker_office == "서초우성공인중개사"
    assert sale.feature == "올수리 남향 급매"

    # JEONSE with exclusiveSpace=0 falls back to supplySpace=105.0
    assert jeonse.article_id == "2665024099"
    assert jeonse.deal is Deal.JEONSE
    assert jeonse.amount_manwon == 85_000
    assert jeonse.monthly_rent_manwon == 0
    assert jeonse.floor_space_m2 == pytest.approx(105.0)
    assert jeonse.listing_url == "https://fin.land.naver.com/articles/2665024099"

    # WOLSE converts both warrantyPrice and rentPrice from won to manwon
    assert wolse.article_id == "2664872474"
    assert wolse.deal is Deal.WOLSE
    assert wolse.amount_manwon == 2_000
    assert wolse.monthly_rent_manwon == 130
    assert wolse.floor_space_m2 == pytest.approx(31.26)
    assert wolse.floor_info == "6/15"
    assert wolse.broker_office == "강남뷰공인중개사사무소"


def _make_candidate(
    *,
    location_id: int = 1,
    housing_type: HousingType = HousingType.APARTMENT,
    deal: Deal = Deal.SALE,
    lat: float = 37.49325,
    lon: float = 127.02685,
    address: str = "서울특별시 서초구 서초동 1336",
    building_name: str | None = "우성5차아파트",
) -> Candidate:
    return Candidate(
        location_id=location_id,
        housing_type=housing_type,
        deal=deal,
        precision=Precision.JIBUN,
        transaction_count=3,
        lat=lat,
        lon=lon,
        address=address,
        building_name=building_name,
    )


def test_select_matching_complex_matches_apartment_villa_and_returns_none_when_far() -> None:
    from optihome.adapters.naver_land.parser import (
        parse_bounded_complexes,
        select_matching_complex,
    )

    parsed = parse_bounded_complexes(_BOUNDED_COMPLEXES_FIXTURE)
    assert parsed is not None

    apt_candidate = _make_candidate(
        location_id=1,
        housing_type=HousingType.APARTMENT,
        lat=37.49325,
        lon=127.02685,
        address="서울특별시 서초구 서초동 1336",
        building_name="우성5차아파트",
    )
    matched_apt = select_matching_complex(apt_candidate, parsed.markers)
    assert matched_apt is not None
    assert matched_apt.complex_id == "490"

    villa_candidate = _make_candidate(
        location_id=2,
        housing_type=HousingType.VILLA,
        deal=Deal.WOLSE,
        lat=37.4958,
        lon=127.0319,
        address="서울특별시 강남구 역삼동 827-72",
        building_name=None,
    )
    matched_villa = select_matching_complex(villa_candidate, parsed.markers)
    assert matched_villa is not None
    assert matched_villa.complex_id == "482480"

    unmatched_candidate = _make_candidate(
        location_id=3,
        housing_type=HousingType.APARTMENT,
        lat=37.55,
        lon=126.95,
        address="서울특별시 마포구 공덕동 100",
        building_name="전혀다른아파트",
    )
    assert select_matching_complex(unmatched_candidate, parsed.markers) is None

    # Nearby apartment with a completely different name & address must not false-match on proximity.
    nearby_different_apt = _make_candidate(
        location_id=4,
        housing_type=HousingType.APARTMENT,
        lat=37.49325,
        lon=127.02685,
        address="서울특별시 서초구 서초동 9999",
        building_name="완전다른단지",
    )
    assert select_matching_complex(nearby_different_apt, parsed.markers) is None


# ---------------------------------------------------------------------------
# Slice 3: NaverLandListingProvider orchestration, lifecycle, and live smoke
# ---------------------------------------------------------------------------


class _FakeFinTransport:
    def __init__(self, responses: list[tuple[int, object]]) -> None:
        self._responses = list(responses)
        self.calls: list[tuple[str, str, dict[str, object] | None]] = []
        self.closed = False

    def fetch_json(
        self,
        url: str,
        *,
        method: str = "GET",
        body: dict[str, object] | None = None,
    ) -> tuple[int, object]:
        self.calls.append((url, method, dict(body) if body is not None else None))
        if not self._responses:
            raise AssertionError(f"Unexpected extra transport call: {method} {url}")
        return self._responses.pop(0)

    def close(self) -> None:
        self.closed = True


def test_provider_implements_diagnostic_protocol_and_returns_unavailable_when_unmatched() -> None:
    from optihome.adapters.naver_land import NaverLandListingProvider
    from optihome.domain import LiveListingsStatus
    from optihome.ports import DiagnosticLiveListingProvider

    empty_bounded = {
        "isSuccess": True,
        "detailCode": "success",
        "result": {"totalCount": 0, "hasNextPage": False, "lastInfo": [], "seed": "", "list": []},
    }
    transport = _FakeFinTransport([(200, empty_bounded)])
    provider = NaverLandListingProvider(transport=transport, page_delay_s=0.0)

    assert isinstance(provider, DiagnosticLiveListingProvider)
    unmatched = _make_candidate(housing_type=HousingType.VILLA, building_name=None)
    assert provider.get_cached_listings(unmatched) is None

    lookup = provider.fetch_listings_with_diagnostics(unmatched)
    assert lookup.result.status is LiveListingsStatus.UNAVAILABLE
    assert lookup.result.listings == ()
    assert lookup.diagnostics.outcome is LiveListingsStatus.UNAVAILABLE
    assert lookup.diagnostics.cache_hit is False
    assert len(transport.calls) == 1


def test_provider_fetches_apartment_complex_with_cursor_pagination() -> None:
    from optihome.adapters.naver_land import NaverLandListingProvider
    from optihome.adapters.naver_land.contract import (
        FRONT_API_BOUNDED_COMPLEXES,
        FRONT_API_COMPLEX_ARTICLE_LIST,
    )
    from optihome.domain import LiveListingsStatus

    page1 = {
        "isSuccess": True,
        "detailCode": "success",
        "result": {
            "totalCount": 2,
            "hasNextPage": True,
            "lastInfo": ["cursor-1"],
            "seed": "seed-xyz",
            "list": [
                {
                    "representativeArticleInfo": {
                        "complexName": "우성5차",
                        "complexNumber": 490,
                        "articleNumber": "1001",
                        "articleName": "우성5차",
                        "dongName": "501",
                        "tradeType": "A1",
                        "priceInfo": {"dealPrice": 2000000000},
                        "spaceInfo": {"exclusiveSpace": 59.93},
                        "articleDetail": {"floorInfo": "10/15"},
                        "brokerInfo": {"brokerageName": "서초공인"},
                    }
                }
            ],
        },
    }
    page2 = {
        "isSuccess": True,
        "detailCode": "success",
        "result": {
            "totalCount": 2,
            "hasNextPage": False,
            "lastInfo": [],
            "seed": "seed-xyz",
            "list": [
                {
                    "representativeArticleInfo": {
                        "complexName": "우성5차",
                        "complexNumber": 490,
                        "articleNumber": "1002",
                        "articleName": "우성5차",
                        "dongName": "502",
                        "tradeType": "B2",
                        "priceInfo": {"warrantyPrice": 50000000, "rentPrice": 1800000},
                        "spaceInfo": {"exclusiveSpace": 84.5},
                        "articleDetail": {"floorInfo": "7/15"},
                        "brokerInfo": {"brokerageName": "강남공인"},
                    }
                }
            ],
        },
    }
    bounded_single_page = {
        **_BOUNDED_COMPLEXES_FIXTURE,
        "result": {
            **_BOUNDED_COMPLEXES_FIXTURE["result"],
            "hasNextPage": False,
            "lastInfo": [],
        },
    }
    transport = _FakeFinTransport(
        [(200, bounded_single_page), (200, page1), (200, page2)]
    )
    provider = NaverLandListingProvider(transport=transport, page_delay_s=0.0)
    candidate = _make_candidate(housing_type=HousingType.APARTMENT)

    lookup = provider.fetch_listings_with_diagnostics(candidate)

    assert lookup.result.status is LiveListingsStatus.READY
    assert [item.article_id for item in lookup.result.listings] == ["1001", "1002"]
    assert lookup.result.listings[0].deal is Deal.SALE
    assert lookup.result.listings[1].deal is Deal.WOLSE
    assert lookup.result.fetched_at is not None
    assert lookup.diagnostics.outcome is LiveListingsStatus.READY
    assert lookup.diagnostics.complex_id == "490"
    assert lookup.diagnostics.total_fetched_count == 2
    assert lookup.diagnostics.cache_hit is False

    assert transport.calls[0][0] == FRONT_API_BOUNDED_COMPLEXES
    bounded_filter = transport.calls[0][2]["filter"]  # type: ignore[index]
    assert bounded_filter["tradeTypes"] == ["A1", "B1", "B2"]  # type: ignore[index]
    assert bounded_filter["realEstateTypes"] == ["A01", "A04"]  # type: ignore[index]

    assert transport.calls[1][0] == FRONT_API_COMPLEX_ARTICLE_LIST
    assert transport.calls[2][0] == FRONT_API_COMPLEX_ARTICLE_LIST
    assert transport.calls[2][2]["lastInfo"] == ["cursor-1"]  # type: ignore[index]
    assert transport.calls[2][2]["seed"] == "seed-xyz"  # type: ignore[index]


def test_provider_fetches_villa_and_officetel_using_appropriate_endpoints() -> None:
    from optihome.adapters.naver_land import NaverLandListingProvider
    from optihome.adapters.naver_land.contract import (
        FRONT_API_COMPLEX_ARTICLE_LIST,
        FRONT_API_VILLA_ARTICLE_LIST,
    )
    from optihome.domain import LiveListingsStatus

    villa_bounded = {
        "isSuccess": True,
        "detailCode": "success",
        "result": {
            "totalCount": 1,
            "hasNextPage": False,
            "lastInfo": [],
            "seed": "",
            "list": [_BOUNDED_COMPLEXES_FIXTURE["result"]["list"][1]],
        },
    }
    villa_articles = {
        "isSuccess": True,
        "detailCode": "success",
        "result": {
            "totalCount": 1,
            "hasNextPage": False,
            "lastInfo": [],
            "seed": "",
            "list": [
                {
                    "representativeArticleInfo": {
                        "complexName": "도시형(827-72)",
                        "complexNumber": 482480,
                        "articleNumber": "2001",
                        "tradeType": "B2",
                        "priceInfo": {"warrantyPrice": 20000000, "rentPrice": 1300000},
                        "spaceInfo": {"exclusiveSpace": 31.26},
                        "articleDetail": {"floorInfo": "6/6"},
                        "brokerInfo": {"brokerageName": "강남뷰공인중개사사무소"},
                    }
                }
            ],
        },
    }
    villa_transport = _FakeFinTransport([(200, villa_bounded), (200, villa_articles)])
    villa_provider = NaverLandListingProvider(transport=villa_transport, page_delay_s=0.0)
    villa_candidate = _make_candidate(
        housing_type=HousingType.VILLA,
        deal=Deal.WOLSE,
        lat=37.4958,
        lon=127.0319,
        address="서울특별시 강남구 역삼동 827-72",
        building_name=None,
    )
    villa_lookup = villa_provider.fetch_listings_with_diagnostics(villa_candidate)
    assert villa_lookup.result.status is LiveListingsStatus.READY
    assert len(villa_lookup.result.listings) == 1
    assert villa_lookup.result.listings[0].housing_type is HousingType.VILLA
    assert villa_transport.calls[1][0] == FRONT_API_VILLA_ARTICLE_LIST

    officetel_bounded = {
        "isSuccess": True,
        "detailCode": "success",
        "result": {
            "totalCount": 1,
            "hasNextPage": False,
            "lastInfo": [],
            "seed": "",
            "list": [
                {
                    "type": "COMPLEX",
                    "complex": {
                        "complexInfo": {
                            "complexNumber": 105544,
                            "name": "강남역센트럴푸르지오시티",
                            "type": "A02",
                            "address": {
                                "city": "서울시",
                                "division": "강남구",
                                "sector": "역삼동",
                                "jibun": "825-18",
                                "roadName": "강남대로 364",
                                "coordinates": {
                                    "xCoordinate": 127.0289,
                                    "yCoordinate": 37.4962,
                                },
                            },
                        },
                        "articleCountInfoDto": {"dealCount": 10},
                    },
                }
            ],
        },
    }
    officetel_articles = {
        "isSuccess": True,
        "detailCode": "success",
        "result": {
            "totalCount": 1,
            "hasNextPage": False,
            "lastInfo": [],
            "seed": "",
            "list": [
                {
                    "representativeArticleInfo": {
                        "complexName": "강남역센트럴푸르지오시티",
                        "complexNumber": 105544,
                        "articleNumber": "3001",
                        "tradeType": "B1",
                        "priceInfo": {"warrantyPrice": 280000000},
                        "spaceInfo": {"exclusiveSpace": 24.61},
                        "articleDetail": {"floorInfo": "11/19"},
                        "brokerInfo": {"brokerageName": "센트럴공인"},
                    }
                }
            ],
        },
    }
    ot_transport = _FakeFinTransport([(200, officetel_bounded), (200, officetel_articles)])
    ot_provider = NaverLandListingProvider(transport=ot_transport, page_delay_s=0.0)
    ot_candidate = _make_candidate(
        housing_type=HousingType.OFFICETEL,
        deal=Deal.JEONSE,
        lat=37.4962,
        lon=127.0289,
        address="서울특별시 강남구 역삼동 825-18",
        building_name="강남역센트럴푸르지오시티",
    )
    ot_lookup = ot_provider.fetch_listings_with_diagnostics(ot_candidate)
    assert ot_lookup.result.status is LiveListingsStatus.READY
    assert ot_lookup.diagnostics.complex_id == "105544"
    assert ot_transport.calls[1][0] == FRONT_API_COMPLEX_ARTICLE_LIST


def test_provider_returns_unavailable_when_no_complex_matches_and_raises_on_http_error() -> None:
    from optihome.adapters.naver_land import NaverLandListingProvider
    from optihome.domain import LiveListingsStatus

    empty_bounded = {
        "isSuccess": True,
        "detailCode": "success",
        "result": {"totalCount": 0, "hasNextPage": False, "lastInfo": [], "seed": "", "list": []},
    }
    transport = _FakeFinTransport([(200, empty_bounded)])
    provider = NaverLandListingProvider(transport=transport, page_delay_s=0.0)
    lookup = provider.fetch_listings_with_diagnostics(_make_candidate())
    assert lookup.result.status is LiveListingsStatus.UNAVAILABLE
    assert lookup.diagnostics.outcome is LiveListingsStatus.UNAVAILABLE

    error_transport = _FakeFinTransport([(429, {"isSuccess": False})])
    error_provider = NaverLandListingProvider(transport=error_transport, page_delay_s=0.0)
    with pytest.raises(LiveListingError) as exc_info:
        error_provider.fetch_listings_with_diagnostics(_make_candidate())
    assert exc_info.value.diagnostics is not None
    assert exc_info.value.diagnostics.outcome is LiveListingsStatus.FAILED
    assert exc_info.value.diagnostics.error is not None


def test_provider_context_manager_closes_transport() -> None:
    from optihome.adapters.naver_land import NaverLandListingProvider

    transport = _FakeFinTransport([])
    with NaverLandListingProvider(transport=transport) as provider:
        assert transport.closed is False
        assert provider.get_cached_listings(_make_candidate()) is None
    assert transport.closed is True


def _make_thread_affine_playwright_module(
    *,
    fail_first_evaluate_with: Exception | None = None,
) -> tuple[object, dict[str, object]]:
    """Fake ``playwright.sync_api`` module that enforces Playwright's OS-thread affinity."""
    import json
    import threading
    from types import SimpleNamespace

    state: dict[str, object] = {
        "starts": 0,
        "stops": 0,
        "browser_closes": 0,
        "evaluate_threads": [],
        "start_threads": [],
        "stop_threads": [],
        "fail_once": fail_first_evaluate_with,
    }

    class _FakePage:
        def __init__(self, owner_thread: threading.Thread) -> None:
            self._owner = owner_thread
            self._closed = False

        def _assert_same_thread(self) -> None:
            if threading.current_thread() is not self._owner:
                if not self._owner.is_alive():
                    raise RuntimeError("Playwright connection closed")
                raise RuntimeError("Cannot switch to a different thread")

        def is_closed(self) -> bool:
            return self._closed

        def goto(self, url: str, *, wait_until: str = "load", timeout: int = 15_000) -> None:
            self._assert_same_thread()

        def evaluate(self, script: str, arg: list[object]) -> dict[str, object]:
            self._assert_same_thread()
            eval_threads = state["evaluate_threads"]
            assert isinstance(eval_threads, list)
            eval_threads.append(threading.current_thread())
            exc = state["fail_once"]
            if isinstance(exc, Exception):
                state["fail_once"] = None
                raise exc
            return {"status": 200, "body": json.dumps({"ok": True, "url": arg[0]})}

    class _FakeContext:
        def __init__(self, owner_thread: threading.Thread) -> None:
            self._owner = owner_thread

        def new_page(self) -> _FakePage:
            return _FakePage(self._owner)

    class _FakeBrowser:
        def __init__(self, owner_thread: threading.Thread) -> None:
            self._owner = owner_thread
            self._connected = True

        def is_connected(self) -> bool:
            return self._connected

        def new_context(self, **kwargs: object) -> _FakeContext:
            return _FakeContext(self._owner)

        def close(self) -> None:
            if threading.current_thread() is not self._owner:
                raise RuntimeError("Cannot close browser from a different thread")
            self._connected = False
            state["browser_closes"] = int(state["browser_closes"]) + 1  # type: ignore[arg-type]

    class _FakeChromium:
        def __init__(self, owner_thread: threading.Thread) -> None:
            self._owner = owner_thread

        def launch(self, **kwargs: object) -> _FakeBrowser:
            return _FakeBrowser(self._owner)

    class _FakePlaywright:
        def __init__(self, owner_thread: threading.Thread) -> None:
            self._owner = owner_thread
            self.chromium = _FakeChromium(owner_thread)

        def stop(self) -> None:
            if threading.current_thread() is not self._owner:
                raise RuntimeError("Cannot stop Playwright from a different thread")
            stop_threads = state["stop_threads"]
            assert isinstance(stop_threads, list)
            stop_threads.append(threading.current_thread())
            state["stops"] = int(state["stops"]) + 1  # type: ignore[arg-type]

    class _FakeSyncPlaywrightManager:
        def start(self) -> _FakePlaywright:
            owner = threading.current_thread()
            start_threads = state["start_threads"]
            assert isinstance(start_threads, list)
            start_threads.append(owner)
            state["starts"] = int(state["starts"]) + 1  # type: ignore[arg-type]
            return _FakePlaywright(owner)

    fake_module = SimpleNamespace(sync_playwright=lambda: _FakeSyncPlaywrightManager())
    return fake_module, state


def test_browser_session_stays_thread_affine_across_caller_threads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sys
    import threading

    from optihome.adapters.naver_land.browser import FinLandBrowserSession

    fake_sync_api, state = _make_thread_affine_playwright_module()
    monkeypatch.setitem(sys.modules, "playwright.sync_api", fake_sync_api)

    session = FinLandBrowserSession(executable_path="/usr/bin/helium")
    results: list[tuple[int, object]] = []
    errors: list[Exception] = []

    def worker(url: str) -> None:
        try:
            results.append(session.fetch_json(url))
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    # Thread 1 runs and exits (mirrors a finished Streamlit ScriptRunner rerun).
    t1 = threading.Thread(target=worker, args=("https://fin.land.naver.com/first",))
    t1.start()
    t1.join()

    # Thread 2 runs after Thread 1 has exited.
    t2 = threading.Thread(target=worker, args=("https://fin.land.naver.com/second",))
    t2.start()
    t2.join()

    # Close from a third (main) thread.
    session.close()

    assert errors == []
    assert len(results) == 2
    assert all(status == 200 for status, _ in results)
    assert state["starts"] == 1
    assert state["stops"] == 1
    assert state["browser_closes"] == 1
    # Every Playwright call happened on the same dedicated worker thread.
    assert len(set(state["evaluate_threads"])) == 1  # type: ignore[arg-type]
    assert state["start_threads"] == state["stop_threads"]


def test_browser_session_recovers_from_playwright_connection_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sys

    from optihome.adapters.naver_land.browser import FinLandBrowserSession

    fake_sync_api, state = _make_thread_affine_playwright_module(
        fail_first_evaluate_with=RuntimeError("Playwright connection closed"),
    )
    monkeypatch.setitem(sys.modules, "playwright.sync_api", fake_sync_api)

    with FinLandBrowserSession(executable_path="/usr/bin/helium") as session:
        status, payload = session.fetch_json("https://fin.land.naver.com/retry")

    assert status == 200
    assert payload == {"ok": True, "url": "https://fin.land.naver.com/retry"}
    assert state["starts"] == 2
    assert state["stops"] == 2


@pytest.mark.skipif(
    os.environ.get("OPTIHOME_LIVE_NAVER_LAND_TEST") != "1",
    reason="Opt-in live Naver Land smoke test (set OPTIHOME_LIVE_NAVER_LAND_TEST=1 to run).",
)
def test_live_naver_land_smoke_fetches_active_listings_with_helium() -> None:
    from optihome.adapters.naver_land import NaverLandListingProvider
    from optihome.domain import LiveListingsStatus

    candidate = _make_candidate(
        housing_type=HousingType.APARTMENT,
        lat=37.4932,
        lon=127.0268,
        address="서울특별시 서초구 서초동 1336",
        building_name="우성5차",
    )
    with NaverLandListingProvider() as provider:
        lookup = provider.fetch_listings_with_diagnostics(candidate)

    assert lookup.result.status is LiveListingsStatus.READY
    assert lookup.diagnostics.complex_id is not None
    assert len(lookup.result.listings) > 0
    assert all(
        listing.listing_url.startswith("https://fin.land.naver.com/articles/")
        for listing in lookup.result.listings
    )
