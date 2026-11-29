"""Tests for GeminiLLMClient and JevClassifier adapters."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any, Self

import pytest

from optihome.adapters.gemini_llm import GeminiLLMClient
from optihome.adapters.jev_classifier import JevClassifier
from optihome.domain import (
    Budget,
    CommuteConstraint,
    Deal,
    HousingType,
    Priority,
    QuestionTopic,
    SearchCriteria,
    SearchOutcome,
    TransportMode,
)
from optihome.ports import ClassificationError, LLMError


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


def test_gemini_parse_constraints_extracts_multi_field_json() -> None:
    payload = {
        "commute_constraints": [
            {
                "label": "Work",
                "destination_query": "서울특별시 강남구 테헤란로 152",
                "max_travel_minutes": 30,
                "priority": "required",
                "transport_mode": "public_transport",
            }
        ],
        "budget_max_sale": None,
        "budget_max_deposit": 50000,
        "budget_max_monthly_rent": None,
        "housing_types": ["apartment"],
        "deals": ["jeonse"],
        "min_floor_space": 59.5,
        "clear_budget_sale": False,
        "clear_budget_deposit": False,
        "clear_budget_monthly_rent": False,
        "clear_housing_types": False,
        "clear_deals": False,
        "clear_min_floor_space": False,
    }
    fake_client = _FakeGeminiClient(text=json.dumps(payload))
    llm = GeminiLLMClient(client_factory=lambda: fake_client)

    update = llm.parse_constraints(
        "Work at 테헤란로 152 within 30m, jeonse apartment under 5억, min 59.5m²",
        current_criteria=SearchCriteria(commute_constraints=(), budget=Budget()),
        current_topic=QuestionTopic.COMMUTE,
    )

    assert update.commute_constraints == (
        CommuteConstraint(
            label="Work",
            destination_query="서울특별시 강남구 테헤란로 152",
            max_travel_minutes=30,
            priority=Priority.REQUIRED,
            transport_mode=TransportMode.PUBLIC_TRANSPORT,
        ),
    )
    assert update.budget_max_deposit == 50_000
    assert update.housing_types == (HousingType.APARTMENT,)
    assert update.deals == (Deal.JEONSE,)
    assert update.min_floor_space == 59.5
    assert len(fake_client.models.calls) == 1


def test_gemini_parse_constraints_raises_llm_error_on_invalid_json_or_missing_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_client = _FakeGeminiClient(text="not-json")
    llm = GeminiLLMClient(client_factory=lambda: fake_client)
    with pytest.raises(LLMError):
        llm.parse_constraints(
            "hello",
            current_criteria=SearchCriteria(commute_constraints=(), budget=Budget()),
            current_topic=QuestionTopic.COMMUTE,
        )

    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    llm_no_key = GeminiLLMClient(api_key="")
    with pytest.raises(LLMError, match="GEMINI_API_KEY"):
        llm_no_key.parse_constraints(
            "hello",
            current_criteria=SearchCriteria(commute_constraints=(), budget=Budget()),
            current_topic=QuestionTopic.COMMUTE,
        )


def test_gemini_generate_prompt_returns_text_and_errors_on_empty() -> None:
    fake_client = _FakeGeminiClient(text="  What is your maximum budget for deposit or monthly rent?  ")
    llm = GeminiLLMClient(client_factory=lambda: fake_client)

    prompt = llm.generate_prompt(
        topic=QuestionTopic.BUDGET,
        outcome=SearchOutcome.TOO_MANY,
        criteria=SearchCriteria(commute_constraints=(), budget=Budget()),
        candidate_count=42,
        last_user_text="I work at Gangnam",
    )
    assert prompt == "What is your maximum budget for deposit or monthly rent?"

    empty_llm = GeminiLLMClient(client_factory=lambda: _FakeGeminiClient(text="   "))
    with pytest.raises(LLMError):
        empty_llm.generate_prompt(
            topic=QuestionTopic.BUDGET,
            outcome=SearchOutcome.TOO_MANY,
            criteria=SearchCriteria(commute_constraints=(), budget=Budget()),
            candidate_count=42,
        )


class _FakeTypeSafeClient:
    def __init__(self, *, choice: str | None = None, error: Exception | None = None) -> None:
        self._choice = choice
        self._error = error
        self.calls: list[dict[str, Any]] = []

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def system_one(self, *, state: Any, questions: Any, model: str | None = None) -> Any:
        self.calls.append({"state": state, "questions": questions, "model": model})
        if self._error is not None:
            raise self._error
        return SimpleNamespace(
            choices={
                "next_topic": SimpleNamespace(
                    choice=self._choice,
                    confidence=0.9,
                    probabilities={self._choice: 0.9} if self._choice else {},
                )
            }
        )


def test_jev_classifier_selects_topic_from_available_topics() -> None:
    fake_client = _FakeTypeSafeClient(choice="budget")
    classifier = JevClassifier(client_factory=lambda: fake_client)

    chosen = classifier.choose_next_topic(
        available_topics=[QuestionTopic.BUDGET, QuestionTopic.HOUSING_TYPE, QuestionTopic.FLOOR_SPACE],
        criteria=SearchCriteria(commute_constraints=(), budget=Budget()),
        candidate_count=85,
        last_user_text="I work at Gangnam Station within 30 minutes",
    )

    assert chosen is QuestionTopic.BUDGET
    assert len(fake_client.calls) == 1
    choice_q = fake_client.calls[0]["questions"]["next_topic"]
    assert set(choice_q.criteria.keys()) == {"budget", "housing_type", "floor_space"}


def test_jev_classifier_has_no_fallback_on_errors_or_invalid_choice(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Empty available_topics -> ValueError
    classifier = JevClassifier(client_factory=lambda: _FakeTypeSafeClient(choice="budget"))
    with pytest.raises(ValueError):
        classifier.choose_next_topic(
            available_topics=[],
            criteria=SearchCriteria(commute_constraints=(), budget=Budget()),
            candidate_count=20,
        )

    # SDK error -> ClassificationError (no fallback)
    failing = JevClassifier(client_factory=lambda: _FakeTypeSafeClient(error=RuntimeError("boom")))
    with pytest.raises(ClassificationError, match="Jev"):
        failing.choose_next_topic(
            available_topics=[QuestionTopic.BUDGET, QuestionTopic.DEAL],
            criteria=SearchCriteria(commute_constraints=(), budget=Budget()),
            candidate_count=20,
        )

    # Choice not in available_topics -> ClassificationError (no fallback)
    invalid_choice = JevClassifier(client_factory=lambda: _FakeTypeSafeClient(choice="floor_space"))
    with pytest.raises(ClassificationError):
        invalid_choice.choose_next_topic(
            available_topics=[QuestionTopic.BUDGET, QuestionTopic.DEAL],
            criteria=SearchCriteria(commute_constraints=(), budget=Budget()),
            candidate_count=20,
        )

    # Missing API key -> ClassificationError (no fallback)
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    no_key = JevClassifier(api_key="")
    with pytest.raises(ClassificationError, match="TYPESAFE_API_KEY"):
        no_key.choose_next_topic(
            available_topics=[QuestionTopic.BUDGET, QuestionTopic.DEAL],
            criteria=SearchCriteria(commute_constraints=(), budget=Budget()),
            candidate_count=20,
        )
