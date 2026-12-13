"""Tests for canonical domain serialization across domain types and adapters."""

from __future__ import annotations

import json
import math
from types import SimpleNamespace
from typing import Any, Self

import pytest

from optihome.adapters import (
    GeminiLLMClient,
    GeminiNeighborhoodAssessor,
    JevClassifier,
    normalize_neighborhood_key,
)
from optihome.domain import (
    Budget,
    Candidate,
    CommuteConstraint,
    Deal,
    GeoPoint,
    HousingType,
    Precision,
    Priority,
    QuestionTopic,
    RelaxationAction,
    RelaxationAttempt,
    RelaxationMode,
    ResolvedCommuteConstraint,
    SearchCriteria,
    SearchOutcome,
    SearchResult,
    SortCriterion,
    SortKind,
    TransportMode,
    canonical_json,
    deserialize_search_criteria,
    precision_caveat,
    serialize_domain,
)
from optihome.domain.models import GeocodedLocation


def test_serialize_domain_handles_all_domain_enums_and_primitives() -> None:
    enums = [
        (Priority.REQUIRED, "required"),
        (Priority.PREFERRED, "preferred"),
        (HousingType.APARTMENT, "apartment"),
        (Deal.JEONSE, "jeonse"),
        (Precision.ROAD_ADDR, "road_addr"),
        (SearchOutcome.TOO_FEW, "too_few"),
        (RelaxationAction.EXPAND_COMMUTE, "expand_commute"),
        (RelaxationMode.AUTO_APPLY, "auto_apply"),
        (TransportMode.PUBLIC_TRANSPORT, "public_transport"),
        (QuestionTopic.BUDGET, "budget"),
    ]
    for enum_val, expected in enums:
        assert serialize_domain(enum_val) == expected

    assert serialize_domain(None) is None
    assert serialize_domain(True) is True
    assert type(serialize_domain(True)) is bool
    assert serialize_domain(42) == 42
    assert type(serialize_domain(42)) is int
    assert serialize_domain(-0.0) == 0.0
    assert math.copysign(1.0, serialize_domain(-0.0)) == 1.0
    assert serialize_domain("강남역") == "강남역"


def test_serialize_domain_sorts_sets_and_rejects_invalid_values() -> None:
    actions = frozenset(
        {
            RelaxationAction.INCREASE_BUDGET,
            RelaxationAction.EXPAND_COMMUTE,
        }
    )
    assert serialize_domain(actions) == ["expand_commute", "increase_budget"]

    mapping_with_enum_keys = {
        QuestionTopic.FLOOR_SPACE: 0.25,
        QuestionTopic.BUDGET: 0.75,
    }
    serialized = serialize_domain(mapping_with_enum_keys)
    assert serialized == {"budget": 0.75, "floor_space": 0.25}
    assert list(serialized.keys()) == ["budget", "floor_space"]

    for bad_float in (float("nan"), float("inf"), float("-inf")):
        with pytest.raises(ValueError, match="non-finite"):
            serialize_domain(bad_float)

    for bad_value in (object(), b"raw-bytes", bytearray(b"abc"), memoryview(b"xyz")):
        with pytest.raises(TypeError, match="Unsupported"):
            serialize_domain(bad_value)

    with pytest.raises(TypeError, match="keys"):
        serialize_domain({123: "bad-key"})


def test_canonical_json_is_deterministic_utf8_compact() -> None:
    a = {"b": 1, "a": {"이름": "강남", "actions": frozenset({RelaxationAction.BROADEN_DEALS})}}
    b = {"a": {"actions": {RelaxationAction.BROADEN_DEALS}, "이름": "강남"}, "b": 1}

    encoded_a = canonical_json(a)
    encoded_b = canonical_json(b)
    assert encoded_a == encoded_b
    assert encoded_a == '{"a":{"actions":["broaden_deals"],"이름":"강남"},"b":1}'
    assert json.loads(encoded_a) == {"a": {"actions": ["broaden_deals"], "이름": "강남"}, "b": 1}


def test_serialize_budget_commute_constraint_and_geo_point() -> None:
    budget = Budget(max_sale=90_000, max_deposit=45_000, max_monthly_rent=None)
    assert serialize_domain(budget) == {
        "max_sale_manwon": 90_000,
        "max_deposit_manwon": 45_000,
        "max_monthly_rent_manwon": None,
    }

    commute = CommuteConstraint(
        label="Work",
        destination_query="Gangnam Station",
        max_travel_minutes=30,
        priority=Priority.REQUIRED,
        transport_mode=TransportMode.PUBLIC_TRANSPORT,
    )
    assert serialize_domain(commute) == {
        "label": "Work",
        "destination_query": "Gangnam Station",
        "max_travel_minutes": 30,
        "priority": "required",
        "transport_mode": "public_transport",
    }

    pt = GeoPoint(lat=37.5000263, lon=127.0365456)
    assert serialize_domain(pt) == {"lat": 37.500026, "lon": 127.036546}


def test_serialize_search_criteria_preserves_none_vs_empty_and_rejects_inf() -> None:
    work = CommuteConstraint(
        label="Work",
        destination_query="Gangnam Station",
        max_travel_minutes=30,
        priority=Priority.REQUIRED,
        transport_mode=TransportMode.PUBLIC_TRANSPORT,
    )
    gym = CommuteConstraint(
        label="Gym",
        destination_query="Sejong University",
        max_travel_minutes=15,
        priority=Priority.PREFERRED,
        transport_mode=TransportMode.WALKING,
    )

    unbounded = SearchCriteria(
        commute_constraints=(work, gym),
        budget=Budget(),
        housing_types=None,
        deals=(),
        min_floor_space=math.nan,
    )
    serialized = serialize_domain(unbounded)
    assert serialized["housing_types"] is None
    assert serialized["deals"] == []
    assert serialized["min_floor_space_m2"] is None
    assert [c["label"] for c in serialized["commute_constraints"]] == ["Work", "Gym"]

    c1 = SearchCriteria(
        commute_constraints=(work, gym),
        budget=Budget(max_deposit=50_000),
        housing_types=(HousingType.VILLA, HousingType.APARTMENT, HousingType.VILLA),
        deals=(Deal.WOLSE, Deal.JEONSE),
        min_floor_space=59.546,
    )
    c2 = SearchCriteria(
        commute_constraints=(work, gym),
        budget=Budget(max_deposit=50_000),
        housing_types=(HousingType.APARTMENT, HousingType.VILLA),
        deals=(Deal.JEONSE, Deal.WOLSE),
        min_floor_space=59.546,
    )
    assert serialize_domain(c1)["housing_types"] == ["apartment", "villa"]
    assert serialize_domain(c1)["deals"] == ["jeonse", "wolse"]
    assert serialize_domain(c1) == serialize_domain(c2)
    assert canonical_json(c1) == canonical_json(c2)

    with pytest.raises(ValueError, match="non-finite"):
        serialize_domain(
            SearchCriteria(commute_constraints=(), budget=Budget(), min_floor_space=float("inf"))
        )


def test_serialize_candidate_and_relaxation_attempt() -> None:
    candidate = Candidate(
        location_id=101,
        housing_type=HousingType.APARTMENT,
        deal=Deal.JEONSE,
        precision=Precision.DONG,
        transaction_count=4,
        lat=37.5000263,
        lon=127.0365456,
        address="서울특별시 강남구 역삼동 123",
        building_name=None,
        latest_amount_manwon=42_000,
        latest_monthly_rent_manwon=0,
        latest_floor_space=59.845,
        latest_contract_date="2026-10-15",
        matched_preferred=("Gym", "Park"),
        commute_minutes=(("Work", 18), ("Gym", 9)),
    )
    assert serialize_domain(candidate) == {
        "location_id": 101,
        "housing_type": "apartment",
        "deal": "jeonse",
        "geocoding_precision": "dong",
        "precision_caveat": precision_caveat(Precision.DONG),
        "transaction_count": 4,
        "lat": 37.500026,
        "lon": 127.036546,
        "address": "서울특별시 강남구 역삼동 123",
        "building_name": None,
        "latest_amount_manwon": 42_000,
        "latest_monthly_rent_manwon": 0,
        "latest_floor_space_m2": 59.845,
        "latest_contract_date": "2026-10-15",
        "matched_preferred_commutes": ["Gym", "Park"],
        "commute_minutes": {"Gym": 9, "Work": 18},
    }

    exact = Candidate(
        location_id=102,
        housing_type=HousingType.VILLA,
        deal=Deal.SALE,
        precision=Precision.JIBUN,
        transaction_count=1,
        latest_floor_space=math.nan,
    )
    assert serialize_domain(exact)["precision_caveat"] is None
    assert serialize_domain(exact)["latest_floor_space_m2"] is None

    commute = CommuteConstraint(
        label="Work",
        destination_query="Gangnam Station",
        max_travel_minutes=30,
        priority=Priority.REQUIRED,
    )
    orig_criteria = SearchCriteria(commute_constraints=(commute,), budget=Budget(max_deposit=30_000))
    relaxed_criteria = SearchCriteria(
        commute_constraints=(
            CommuteConstraint(
                label="Work",
                destination_query="Gangnam Station",
                max_travel_minutes=45,
                priority=Priority.REQUIRED,
            ),
        ),
        budget=Budget(max_deposit=30_000),
    )
    search_result = SearchResult(
        resolved_constraints=(
            ResolvedCommuteConstraint(
                constraint=commute,
                destination=GeocodedLocation(query="Gangnam Station", lat=37.4979, lon=127.0276),
                isochrone_geojson={
                    "type": "Polygon",
                    "coordinates": [[[127.0, 37.5], [127.1, 37.5], [127.1, 37.6], [127.0, 37.5]]],
                },
            ),
        ),
        required_intersection_geojson={"type": "Polygon", "coordinates": [[[127.0, 37.5]]]},
        candidates=[candidate],
        outcome=SearchOutcome.TOO_FEW,
        total_matching_transactions=2,
    )
    attempt = RelaxationAttempt(
        original_criteria=orig_criteria,
        relaxed_criteria=relaxed_criteria,
        actions_applied=(RelaxationAction.EXPAND_COMMUTE,),
        descriptions=("Expanded required commute time (Work: 30m → 45m)",),
        mode=RelaxationMode.AUTO_APPLY,
        result=search_result,
        original_count=0,
        additional_candidates=1,
    )
    serialized_attempt = serialize_domain(attempt)
    assert serialized_attempt == {
        "mode": "auto_apply",
        "actions_applied": ["expand_commute"],
        "descriptions": ["Expanded required commute time (Work: 30m → 45m)"],
        "original_count": 0,
        "new_count": 1,
        "additional_candidates": 1,
        "outcome": "too_few",
        "original_criteria": serialize_domain(orig_criteria),
        "relaxed_criteria": serialize_domain(relaxed_criteria),
    }
    assert "coordinates" not in canonical_json(attempt)


def test_all_adapters_and_cache_key_share_canonical_schema() -> None:
    candidate = Candidate(
        location_id=101,
        housing_type=HousingType.APARTMENT,
        deal=Deal.JEONSE,
        precision=Precision.ROAD_ADDR,
        transaction_count=3,
        lat=37.501,
        lon=127.036,
        address="서울특별시 강남구 테헤란로 152",
        building_name="강남파이낸스센터",
        latest_amount_manwon=45_000,
        latest_monthly_rent_manwon=0,
        latest_floor_space=59.8,
        latest_contract_date="2026-10-15",
        matched_preferred=("Gym",),
    )
    criteria = SearchCriteria(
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
        budget=Budget(max_sale=100_000, max_deposit=50_000, max_monthly_rent=120),
        housing_types=(HousingType.VILLA, HousingType.APARTMENT),
        deals=(Deal.WOLSE, Deal.JEONSE),
        min_floor_space=55.0,
    )

    class _FakeModels:
        def __init__(self, text: str) -> None:
            self._text = text
            self.calls: list[dict[str, Any]] = []

        def generate_content(self, **kwargs: Any) -> Any:
            self.calls.append(kwargs)
            return SimpleNamespace(text=self._text)

    class _FakeGemini:
        def __init__(self, text: str) -> None:
            self.models = _FakeModels(text)

    class _FakeJev:
        def __init__(self) -> None:
            self.calls: list[dict[str, Any]] = []

        def __enter__(self) -> Self:
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def system_one(self, *, state: Any, questions: Any, model: str | None = None) -> Any:
            self.calls.append({"state": state, "questions": questions, "model": model})
            return SimpleNamespace(
                choices={
                    "next_topic": SimpleNamespace(
                        choice="budget", confidence=0.9, probabilities={"budget": 0.9}
                    )
                }
            )

    llm_client = _FakeGemini("What is your budget?")
    GeminiLLMClient(client_factory=lambda: llm_client).generate_prompt(
        topic=QuestionTopic.BUDGET,
        outcome=SearchOutcome.TOO_MANY,
        criteria=criteria,
        candidate_count=15,
        last_user_text="hello",
    )
    llm_sent = json.loads(llm_client.models.calls[0]["contents"])

    assessor_client = _FakeGemini(
        json.dumps({"summary": "Good area.", "highlights": ["Transit"], "concerns": ["Noise"]})
    )
    GeminiNeighborhoodAssessor(client_factory=lambda: assessor_client).assess(
        candidate,
        criteria=criteria,
    )
    assessor_sent = json.loads(assessor_client.models.calls[0]["contents"])

    jev_client = _FakeJev()
    JevClassifier(client_factory=lambda: jev_client).choose_next_topic(
        available_topics=[QuestionTopic.BUDGET],
        criteria=criteria,
        candidate_count=15,
        last_user_text="hello",
    )
    jev_state = jev_client.calls[0]["state"]

    cache_payload = json.loads(normalize_neighborhood_key(candidate, criteria))

    expected_criteria = serialize_domain(criteria)
    assert llm_sent["active_criteria"] == expected_criteria
    assert assessor_sent["user_criteria"] == expected_criteria
    assert jev_state["criteria"] == expected_criteria
    assert assessor_sent["candidate"] == serialize_domain(candidate)
    assert cache_payload["criteria"]["budget"] == expected_criteria["budget"]
    assert cache_payload["criteria"]["housing_types"] == expected_criteria["housing_types"]
    assert cache_payload["criteria"]["deals"] == expected_criteria["deals"]
    assert set(cache_payload["candidate"].keys()) <= set(assessor_sent["candidate"].keys())


def test_serialize_and_deserialize_sort_criterion_backward_compatible() -> None:
    crit = SortCriterion.shortest_commute("직장")
    assert serialize_domain(SortKind.SHORTEST_COMMUTE) == "shortest_commute"
    assert serialize_domain(crit) == {"kind": "shortest_commute", "destination_label": "직장"}

    sc = SearchCriteria(
        commute_constraints=(
            CommuteConstraint(
                label="직장",
                destination_query="강남역",
                max_travel_minutes=30,
                priority=Priority.REQUIRED,
            ),
        ),
        budget=Budget(max_deposit=50_000),
        sort_criterion=crit,
    )
    encoded = serialize_domain(sc)
    assert encoded["sort_criterion"] == {"kind": "shortest_commute", "destination_label": "직장"}
    assert deserialize_search_criteria(encoded) == sc

    # Legacy serialized criteria without sort_criterion defaults to SortCriterion.default()
    legacy = dict(encoded)
    legacy.pop("sort_criterion")
    restored_legacy = deserialize_search_criteria(legacy)
    assert restored_legacy.sort_criterion == SortCriterion.default()

    # Neighborhood cache key ignores sort_criterion changes
    cand = Candidate(
        location_id=1,
        housing_type=HousingType.APARTMENT,
        deal=Deal.JEONSE,
        precision=Precision.JIBUN,
        transaction_count=1,
    )
    sc_default = SearchCriteria(
        commute_constraints=sc.commute_constraints,
        budget=sc.budget,
        sort_criterion=SortCriterion.default(),
    )
    assert normalize_neighborhood_key(cand, sc) == normalize_neighborhood_key(cand, sc_default)
