"""Tests for GeminiNeighborhoodAssessor and CachedNeighborhoodAssessor."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import ValidationError

from optihome.adapters import (
    DEFAULT_GEMINI_MODEL,
    CachedNeighborhoodAssessor,
    GeminiNeighborhoodAssessor,
    SqliteApiCache,
    normalize_neighborhood_key,
)
from optihome.domain import (
    Budget,
    Candidate,
    CommuteConstraint,
    Deal,
    HousingType,
    NeighborhoodAssessment,
    Precision,
    Priority,
    SearchCriteria,
    TransportMode,
)
from optihome.ports import NeighborhoodAssessmentError


class _FakeGeminiModels:
    def __init__(self, *, text: str = "", error: Exception | None = None) -> None:
        self._text = text
        self._error = error
        self.calls: list[dict[str, Any]] = []

    def generate_content(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        if self._error is not None:
            raise self._error
        return SimpleNamespace(text=self._text)


class _FakeGeminiClient:
    def __init__(self, *, text: str = "", error: Exception | None = None) -> None:
        self.models = _FakeGeminiModels(text=text, error=error)


def _sample_candidate(
    *,
    location_id: int = 101,
    housing_type: HousingType = HousingType.APARTMENT,
    deal: Deal = Deal.JEONSE,
    precision: Precision = Precision.JIBUN,
    address: str = "서울특별시 강남구 역삼동 123",
    building_name: str | None = "역삼테스트아파트",
) -> Candidate:
    return Candidate(
        location_id=location_id,
        housing_type=housing_type,
        deal=deal,
        precision=precision,
        transaction_count=5,
        lat=37.501234,
        lon=127.036789,
        address=address,
        building_name=building_name,
        latest_amount_manwon=42_000,
        latest_monthly_rent_manwon=0,
        latest_floor_space=59.8,
        latest_contract_date="2026-10-15",
        matched_preferred=("Gym",),
    )


def _sample_criteria() -> SearchCriteria:
    return SearchCriteria(
        commute_constraints=(
            CommuteConstraint(
                label="Work",
                destination_query="서울특별시 강남구 테헤란로 152",
                max_travel_minutes=30,
                priority=Priority.REQUIRED,
                transport_mode=TransportMode.PUBLIC_TRANSPORT,
            ),
            CommuteConstraint(
                label="Gym",
                destination_query="강남역",
                max_travel_minutes=15,
                priority=Priority.PREFERRED,
                transport_mode=TransportMode.WALKING,
            ),
        ),
        budget=Budget(max_deposit=50_000),
        housing_types=(HousingType.APARTMENT,),
        deals=(Deal.JEONSE,),
        min_floor_space=55.0,
    )


def test_gemini_neighborhood_assessor_parses_structured_json_and_serializes_context() -> None:
    response_payload = {
        "summary": "  Yeoksam-dong offers strong transit links and urban conveniences.  ",
        "highlights": [
            "  Short transit commute to Teheran-ro offices ",
            "",
            "Dense dining, cafes, and neighborhood services",
        ],
        "concerns": [
            "  Peak-hour congestion around Gangnam Station ",
            "   ",
        ],
    }
    fake_client = _FakeGeminiClient(text=json.dumps(response_payload))
    assessor = GeminiNeighborhoodAssessor(client_factory=lambda: fake_client)

    candidate = _sample_candidate(precision=Precision.DONG)
    criteria = _sample_criteria()

    assessment = assessor.assess(candidate, criteria=criteria)

    assert assessment == NeighborhoodAssessment(
        summary="Yeoksam-dong offers strong transit links and urban conveniences.",
        highlights=(
            "Short transit commute to Teheran-ro offices",
            "Dense dining, cafes, and neighborhood services",
        ),
        concerns=("Peak-hour congestion around Gangnam Station",),
    )

    assert len(fake_client.models.calls) == 1
    call = fake_client.models.calls[0]
    assert call["model"] == DEFAULT_GEMINI_MODEL
    assert call["config"].response_mime_type == "application/json"

    sent = json.loads(call["contents"])
    assert sent["candidate"]["address"] == "서울특별시 강남구 역삼동 123"
    assert sent["candidate"]["building_name"] == "역삼테스트아파트"
    assert sent["candidate"]["housing_type"] == "apartment"
    assert sent["candidate"]["deal"] == "jeonse"
    assert sent["candidate"]["latest_amount_manwon"] == 42_000
    assert sent["candidate"]["latest_floor_space_m2"] == 59.8
    assert sent["candidate"]["geocoding_precision"] == "dong"
    assert sent["candidate"]["precision_caveat"] is not None
    assert "동 단위" in sent["candidate"]["precision_caveat"]
    assert sent["candidate"]["matched_preferred_commutes"] == ["Gym"]
    assert sent["user_criteria"]["budget"]["max_deposit_manwon"] == 50_000
    assert sent["user_criteria"]["housing_types"] == ["apartment"]
    assert sent["user_criteria"]["deals"] == ["jeonse"]
    assert sent["user_criteria"]["min_floor_space_m2"] == 55.0
    assert len(sent["user_criteria"]["commute_constraints"]) == 2


def test_gemini_neighborhood_assessor_omits_precision_caveat_for_exact_precision() -> None:
    fake_client = _FakeGeminiClient(
        text=json.dumps(
            {
                "summary": "Central residential complex with direct subway access.",
                "highlights": ["Walkable subway access"],
                "concerns": ["Higher jeonse deposit demand"],
            }
        )
    )
    assessor = GeminiNeighborhoodAssessor(client_factory=lambda: fake_client)
    assessor.assess(_sample_candidate(precision=Precision.JIBUN), criteria=_sample_criteria())

    sent = json.loads(fake_client.models.calls[0]["contents"])
    assert sent["candidate"]["precision_caveat"] is None


def test_gemini_neighborhood_assessor_wraps_errors_in_neighborhood_assessment_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    candidate = _sample_candidate()
    criteria = _sample_criteria()

    # Missing API key
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    no_key = GeminiNeighborhoodAssessor(api_key="")
    with pytest.raises(NeighborhoodAssessmentError, match="GEMINI_API_KEY"):
        no_key.assess(candidate, criteria=criteria)

    # Underlying SDK exception
    sdk_err = GeminiNeighborhoodAssessor(
        client_factory=lambda: _FakeGeminiClient(error=RuntimeError("quota exceeded"))
    )
    with pytest.raises(NeighborhoodAssessmentError, match="quota exceeded"):
        sdk_err.assess(candidate, criteria=criteria)

    # Empty response text
    empty_resp = GeminiNeighborhoodAssessor(
        client_factory=lambda: _FakeGeminiClient(text="   ")
    )
    with pytest.raises(NeighborhoodAssessmentError, match="빈 neighborhood assessment 응답"):
        empty_resp.assess(candidate, criteria=criteria)

    # Invalid JSON
    bad_json = GeminiNeighborhoodAssessor(
        client_factory=lambda: _FakeGeminiClient(text="not-valid-json")
    )
    with pytest.raises(
        NeighborhoodAssessmentError, match="올바르지 않은 neighborhood assessment JSON"
    ):
        bad_json.assess(candidate, criteria=criteria)

    # Blank summary
    blank_summary = GeminiNeighborhoodAssessor(
        client_factory=lambda: _FakeGeminiClient(
            text=json.dumps({"summary": "   ", "highlights": ["A"], "concerns": []})
        )
    )
    with pytest.raises(NeighborhoodAssessmentError, match=r"요약\(summary\)이 비어 있는"):
        blank_summary.assess(candidate, criteria=criteria)


class _CountingAssessor:
    def __init__(self, result: NeighborhoodAssessment | None) -> None:
        self.result = result
        self.calls: list[tuple[Candidate, SearchCriteria]] = []

    def assess(
        self,
        candidate: Candidate,
        *,
        criteria: SearchCriteria,
    ) -> NeighborhoodAssessment | None:
        self.calls.append((candidate, criteria))
        return self.result


def test_cached_neighborhood_assessor_persists_across_sqlite_instances(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "api_cache.sqlite"
    expected = NeighborhoodAssessment(
        summary="Well-connected residential block in Yeoksam-dong.",
        highlights=("Easy commute to Teheran-ro", "Abundant cafes and transit"),
        concerns=("Busy weekday traffic",),
    )
    candidate = _sample_candidate()
    criteria = _sample_criteria()

    inner1 = _CountingAssessor(expected)
    cached1 = CachedNeighborhoodAssessor(inner=inner1, cache=SqliteApiCache(db_path))

    first = cached1.assess(candidate, criteria=criteria)
    assert first == expected
    assert len(inner1.calls) == 1

    # New SqliteApiCache instance on the same file hits cache without invoking inner
    # Even when commute constraints are ordered differently or address whitespace differs
    reordered_criteria = SearchCriteria(
        commute_constraints=tuple(reversed(criteria.commute_constraints)),
        budget=criteria.budget,
        housing_types=criteria.housing_types,
        deals=criteria.deals,
        min_floor_space=criteria.min_floor_space,
    )
    spaced_candidate = _sample_candidate(address="  서울특별시   강남구 역삼동 123  ")
    assert normalize_neighborhood_key(candidate, criteria) == normalize_neighborhood_key(
        spaced_candidate, reordered_criteria
    )

    inner2 = _CountingAssessor(
        NeighborhoodAssessment(summary="Should not be returned", highlights=(), concerns=())
    )
    cached2 = CachedNeighborhoodAssessor(inner=inner2, cache=SqliteApiCache(db_path))
    second = cached2.assess(spaced_candidate, criteria=reordered_criteria)
    assert second == expected
    assert len(inner2.calls) == 0

    # Different criteria misses cache and calls inner
    different_criteria = SearchCriteria(
        commute_constraints=criteria.commute_constraints,
        budget=Budget(max_deposit=60_000),
    )
    third = cached2.assess(candidate, criteria=different_criteria)
    assert third == NeighborhoodAssessment(summary="Should not be returned")
    assert len(inner2.calls) == 1


def test_cached_neighborhood_assessor_does_not_cache_none(tmp_path: Path) -> None:
    db_path = tmp_path / "api_cache.sqlite"
    inner = _CountingAssessor(None)
    cached = CachedNeighborhoodAssessor(inner=inner, cache=SqliteApiCache(db_path))
    candidate = _sample_candidate()
    criteria = _sample_criteria()

    assert cached.assess(candidate, criteria=criteria) is None
    assert cached.assess(candidate, criteria=criteria) is None
    assert len(inner.calls) == 2



def test_gemini_neighborhood_assessor_preserves_raw_text_on_schema_validation_error() -> None:
    from optihome.adapters._gemini import GeminiError

    bad_raw = '{"summary": 123, "highlights": ["ok"], "concerns": []}'
    assessor = GeminiNeighborhoodAssessor(
        client_factory=lambda: _FakeGeminiClient(text=bad_raw)
    )
    with pytest.raises(
        NeighborhoodAssessmentError, match="올바르지 않은 neighborhood assessment JSON"
    ) as exc_info:
        assessor.assess(_sample_candidate(), criteria=_sample_criteria())

    assert isinstance(exc_info.value.__cause__, GeminiError)
    assert exc_info.value.__cause__.raw_text == bad_raw
    assert exc_info.value.__cause__.duration_ms >= 0.0
    assert isinstance(exc_info.value.__cause__.__cause__, ValidationError)
