"""Tests for GeminiLLMClient and JevClassifier adapters."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any, Self

import anthropic
import pytest
from _llm_wire_helpers import constraint_update_payload, relaxation_feedback_payload
from google.genai import _transformers as genai_transformers
from pydantic import ValidationError

from optihome.adapters.gemini_llm import GeminiLLMClient
from optihome.adapters.jev_classifier import JevClassifier
from optihome.domain import (
    Budget,
    CommuteConstraint,
    Deal,
    HousingType,
    Priority,
    QuestionTopic,
    RelaxationAction,
    RelaxationAttempt,
    RelaxationDecision,
    RelaxationMode,
    SearchCriteria,
    SearchOutcome,
    SearchResult,
    SortCriterion,
    TransportMode,
    serialize_domain,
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
    payload = constraint_update_payload(
        commute_constraints=[
            {
                "label": "Work",
                "destination_query": "서울특별시 강남구 테헤란로 152",
                "max_travel_minutes": 30,
                "priority": "required",
                "transport_mode": "public_transport",
            }
        ],
        budget_max_deposit=50000,
        housing_types=["apartment"],
        deals=["jeonse"],
        min_floor_space=59.5,
    )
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
    assert update.replace_commute_targets == ()
    assert len(fake_client.models.calls) == 1


def test_gemini_parse_constraints_extracts_replace_commute_targets_cleanly() -> None:
    payload = constraint_update_payload(
        commute_constraints=[
            {
                "label": "직장",
                "destination_query": "판교역",
                "max_travel_minutes": 35,
                "priority": "required",
                "transport_mode": "public_transport",
            }
        ],
        replace_commute_targets=[" 직장 ", "", "직장", "강남역"],
    )
    fake_client = _FakeGeminiClient(text=json.dumps(payload))
    llm = GeminiLLMClient(client_factory=lambda: fake_client)

    update = llm.parse_constraints(
        "강남역 직장을 판교역 35분으로 바꿔줘",
        current_criteria=SearchCriteria(commute_constraints=(), budget=Budget()),
        current_topic=QuestionTopic.COMMUTE,
    )

    assert update.replace_commute_targets == ("직장", "강남역")
    assert len(update.commute_constraints) == 1
    assert update.commute_constraints[0].destination_query == "판교역"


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
    def __init__(
        self,
        *,
        choice: str | None = None,
        choices_map: dict[str, str] | None = None,
        error: Exception | None = None,
    ) -> None:
        self._choice = choice
        self._choices_map = choices_map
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
        if self._choices_map is not None:
            return SimpleNamespace(
                choices={
                    key: SimpleNamespace(
                        choice=val,
                        confidence=0.9,
                        probabilities={val: 0.9},
                    )
                    for key, val in self._choices_map.items()
                }
            )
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
    criteria = SearchCriteria(
        commute_constraints=(
            CommuteConstraint(
                label="Work",
                destination_query="Gangnam Station",
                max_travel_minutes=30,
                priority=Priority.REQUIRED,
            ),
        ),
        budget=Budget(),
    )

    chosen = classifier.choose_next_topic(
        available_topics=[QuestionTopic.BUDGET, QuestionTopic.HOUSING_TYPE, QuestionTopic.FLOOR_SPACE],
        criteria=criteria,
        candidate_count=85,
        last_user_text="I work at Gangnam Station within 30 minutes",
    )

    assert chosen is QuestionTopic.BUDGET
    assert len(fake_client.calls) == 1
    assert fake_client.calls[0]["state"] == {
        "candidate_count": 85,
        "last_user_text": "I work at Gangnam Station within 30 minutes",
        "criteria": serialize_domain(criteria),
    }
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


def test_jev_classifier_chooses_relaxation_action_and_mode_without_fallback() -> None:
    fake_client = _FakeTypeSafeClient(
        choices_map={
            "relaxation_action": "expand_commute",
            "relaxation_mode": "auto_apply",
        }
    )
    classifier = JevClassifier(client_factory=lambda: fake_client)

    criteria = SearchCriteria(commute_constraints=(), budget=Budget(max_deposit=30_000))
    decision = classifier.choose_relaxation(
        available_actions=[
            RelaxationAction.EXPAND_COMMUTE,
            RelaxationAction.INCREASE_BUDGET,
        ],
        criteria=criteria,
        candidate_count=1,
        last_user_text="Only 10 minutes from Gangnam",
    )

    assert decision == RelaxationDecision(
        action=RelaxationAction.EXPAND_COMMUTE,
        mode=RelaxationMode.AUTO_APPLY,
    )
    assert len(fake_client.calls) == 1
    assert fake_client.calls[0]["state"] == {
        "candidate_count": 1,
        "last_user_text": "Only 10 minutes from Gangnam",
        "criteria": serialize_domain(criteria),
    }
    qs = fake_client.calls[0]["questions"]
    assert set(qs["relaxation_action"].criteria.keys()) == {"expand_commute", "increase_budget"}
    assert set(qs["relaxation_mode"].criteria.keys()) == {"propose", "auto_apply"}

    with pytest.raises(ValueError):
        classifier.choose_relaxation(
            available_actions=[],
            criteria=SearchCriteria(commute_constraints=(), budget=Budget()),
            candidate_count=0,
        )

    bad_action = JevClassifier(
        client_factory=lambda: _FakeTypeSafeClient(
            choices_map={"relaxation_action": "broaden_deals", "relaxation_mode": "propose"}
        )
    )
    with pytest.raises(ClassificationError):
        bad_action.choose_relaxation(
            available_actions=[RelaxationAction.EXPAND_COMMUTE],
            criteria=SearchCriteria(commute_constraints=(), budget=Budget()),
            candidate_count=0,
        )


def test_gemini_parse_relaxation_reply_and_prompt_with_relaxation() -> None:
    payload = relaxation_feedback_payload(
        accept_relaxed=False,
        revert_actions=["increase_budget"],
        lock_actions=["increase_budget"],
        willing_actions=["expand_commute"],
    )
    fake_client = _FakeGeminiClient(text=json.dumps(payload))
    llm = GeminiLLMClient(client_factory=lambda: fake_client)
    criteria = SearchCriteria(commute_constraints=(), budget=Budget(max_deposit=30_000))
    attempt = RelaxationAttempt(
        original_criteria=criteria,
        relaxed_criteria=SearchCriteria(commute_constraints=(), budget=Budget(max_deposit=36_000)),
        actions_applied=(RelaxationAction.EXPAND_COMMUTE, RelaxationAction.INCREASE_BUDGET),
        descriptions=("Expanded commute (+15m)", "Increased budget by 20%"),
        mode=RelaxationMode.AUTO_APPLY,
        result=SearchResult(
            resolved_constraints=(),
            required_intersection_geojson=None,
            candidates=[],
            outcome=SearchOutcome.TARGET_REACHED,
            total_matching_transactions=5,
        ),
        original_count=1,
        additional_candidates=4,
    )

    feedback = llm.parse_relaxation_reply(
        "Keep the longer commute, but revert my budget and lock it.",
        current_criteria=criteria,
        pending_relaxation=attempt,
        locked_actions=frozenset(),
    )

    assert feedback.accept_relaxed is False
    assert feedback.revert_actions == (RelaxationAction.INCREASE_BUDGET,)
    assert feedback.lock_actions == (RelaxationAction.INCREASE_BUDGET,)
    assert feedback.willing_actions == (RelaxationAction.EXPAND_COMMUTE,)

    prompt_client = _FakeGeminiClient(
        text="We expanded your commute and found 4 more candidates. Accept or revert?"
    )
    prompt_llm = GeminiLLMClient(client_factory=lambda: prompt_client)
    prompt = prompt_llm.generate_prompt(
        topic=None,
        outcome=SearchOutcome.TOO_FEW,
        criteria=criteria,
        candidate_count=5,
        last_user_text="only 10m",
        relaxation=attempt,
    )
    assert "4 more candidates" in prompt
    sent_payload = json.loads(prompt_client.models.calls[0]["contents"])
    assert sent_payload["relaxation"]["mode"] == "auto_apply"
    assert sent_payload["relaxation"]["additional_candidates"] == 4



def test_gemini_llm_captures_raw_text_before_schema_validation_error() -> None:
    from optihome.adapters._gemini import GeminiError

    bad_constraint_raw = '{"budget_max_deposit": "not-an-integer"}'
    bad_constraint_llm = GeminiLLMClient(
        client_factory=lambda: _FakeGeminiClient(text=bad_constraint_raw)
    )
    with pytest.raises(LLMError, match="올바르지 않은 constraint parsing JSON") as exc_info:
        bad_constraint_llm.parse_constraints(
            "deposit 5억",
            current_criteria=SearchCriteria(commute_constraints=(), budget=Budget()),
            current_topic=QuestionTopic.BUDGET,
        )
    assert isinstance(exc_info.value.__cause__, GeminiError)
    assert exc_info.value.__cause__.raw_text == bad_constraint_raw
    assert exc_info.value.__cause__.duration_ms >= 0.0
    assert isinstance(exc_info.value.__cause__.__cause__, ValidationError)

    bad_relax_raw = '{"revert_actions": ["nonexistent_action"]}'
    bad_relax_llm = GeminiLLMClient(
        client_factory=lambda: _FakeGeminiClient(text=bad_relax_raw)
    )
    with pytest.raises(LLMError, match="올바르지 않은 relaxation parsing JSON") as relax_info:
        bad_relax_llm.parse_relaxation_reply(
            "revert",
            current_criteria=SearchCriteria(commute_constraints=(), budget=Budget()),
            pending_relaxation=None,
            locked_actions=frozenset(),
        )
    assert isinstance(relax_info.value.__cause__, GeminiError)
    assert relax_info.value.__cause__.raw_text == bad_relax_raw
    assert isinstance(relax_info.value.__cause__.__cause__, ValidationError)


def test_llm_schema_and_prompts_exclude_detached_and_guide_user_politely() -> None:
    fake_parse = _FakeGeminiClient(text='{"housing_types": ["detached"]}')
    parse_llm = GeminiLLMClient(client_factory=lambda: fake_parse)
    with pytest.raises(LLMError):
        parse_llm.parse_constraints(
            "강남역 30분 이내 단독주택 찾아요",
            current_criteria=SearchCriteria(commute_constraints=(), budget=Budget()),
            current_topic=QuestionTopic.HOUSING_TYPE,
        )

    parse_config = fake_parse.models.calls[0]["config"]
    json_schema = parse_config.response_schema.model_json_schema()
    housing_enum = json_schema["$defs"]["HousingType"]["enum"]
    assert housing_enum == ["apartment", "villa", "officetel"]
    parse_instruction = str(parse_config.system_instruction)
    assert "apartment" in parse_instruction
    assert "villa" in parse_instruction
    assert "officetel" in parse_instruction
    assert "단독" in parse_instruction

    fake_prompt = _FakeGeminiClient(
        text="단독·다가구 주택은 지원하지 않아요. 아파트, 연립·다세대, 오피스텔 중 어떤 형태를 선호하시나요?"
    )
    prompt_llm = GeminiLLMClient(client_factory=lambda: fake_prompt)
    prompt_llm.generate_prompt(
        topic=QuestionTopic.HOUSING_TYPE,
        outcome=SearchOutcome.TOO_MANY,
        criteria=SearchCriteria(commute_constraints=(), budget=Budget()),
        candidate_count=20,
        last_user_text="단독주택으로 알아보고 있어요",
    )
    prompt_instruction = str(fake_prompt.models.calls[0]["config"].system_instruction)
    assert "단독" in prompt_instruction
    assert "지원" in prompt_instruction
    assert "아파트" in prompt_instruction
    assert "오피스텔" in prompt_instruction


def test_classifier_prompts_omit_detached_housing_type() -> None:
    fake_client = _FakeTypeSafeClient(
        choices_map={
            "next_topic": "housing_type",
            "relaxation_action": "broaden_housing_types",
            "relaxation_mode": "propose",
        }
    )
    classifier = JevClassifier(client_factory=lambda: fake_client)
    criteria = SearchCriteria(
        commute_constraints=(),
        budget=Budget(),
        housing_types=(HousingType.APARTMENT,),
    )

    classifier.choose_next_topic(
        available_topics=[QuestionTopic.HOUSING_TYPE, QuestionTopic.BUDGET],
        criteria=criteria,
        candidate_count=50,
    )
    topic_desc = fake_client.calls[0]["questions"]["next_topic"].criteria["housing_type"]
    assert "단독" not in topic_desc
    assert "다가구" not in topic_desc
    assert "아파트" in topic_desc
    assert "오피스텔" in topic_desc

    classifier.choose_relaxation(
        available_actions=[RelaxationAction.BROADEN_HOUSING_TYPES],
        criteria=criteria,
        candidate_count=1,
    )
    relax_desc = fake_client.calls[1]["questions"]["relaxation_action"].criteria[
        "broaden_housing_types"
    ]
    assert "단독" not in relax_desc
    assert "다가구" not in relax_desc
    assert "아파트" in relax_desc
    assert "오피스텔" in relax_desc


def test_llm_parse_constraints_extracts_sort_criterion_and_drops_invalid_dest_label() -> None:
    payload = constraint_update_payload(
        sort_criterion={
            "kind": "shortest_commute",
            "destination_label": "  배우자 직장  ",
        },
    )
    fake_client = _FakeGeminiClient(text=json.dumps(payload))
    llm = GeminiLLMClient(client_factory=lambda: fake_client)

    res = llm.parse_constraints_with_diagnostics(
        "배우자 직장 기준으로 최소 통근시간 순으로 정렬해주세요",
        current_criteria=SearchCriteria(commute_constraints=(), budget=Budget()),
        current_topic=None,
    )
    assert res.value.sort_criterion == SortCriterion.shortest_commute("배우자 직장")
    assert res.diagnostics.dropped_fields == ()

    # Non-shortest_commute with stray destination_label normalizes label to None and logs drop
    payload_bad = constraint_update_payload(
        sort_criterion={
            "kind": "lowest_price",
            "destination_label": "직장",
        },
    )
    fake_client_bad = _FakeGeminiClient(text=json.dumps(payload_bad))
    llm_bad = GeminiLLMClient(client_factory=lambda: fake_client_bad)
    res_bad = llm_bad.parse_constraints_with_diagnostics(
        "가격 낮은 순으로 정렬해줘",
        current_criteria=SearchCriteria(commute_constraints=(), budget=Budget()),
        current_topic=None,
    )
    assert res_bad.value.sort_criterion == SortCriterion.lowest_price()
    assert len(res_bad.diagnostics.dropped_fields) == 1
    assert res_bad.diagnostics.dropped_fields[0].field == "sort_criterion.destination_label"


def test_llm_wire_schemas_require_all_fields_on_gemini_and_anthropic() -> None:
    from optihome.adapters.llm_client import (
        _CommuteSchema,
        _ConstraintUpdateSchema,
        _RelaxationFeedbackSchema,
        _SortCriterionSchema,
    )
    from optihome.adapters.neighborhood_assessor import _NeighborhoodAssessmentSchema

    for schema_cls in (
        _CommuteSchema,
        _SortCriterionSchema,
        _ConstraintUpdateSchema,
        _RelaxationFeedbackSchema,
        _NeighborhoodAssessmentSchema,
    ):
        expected_fields = set(schema_cls.model_fields.keys())
        gemini_schema = genai_transformers.t_schema(None, schema_cls)
        anthropic_schema = anthropic.transform_schema(schema_cls)
        assert set(gemini_schema.required or ()) == expected_fields
        assert set(anthropic_schema.get("required") or ()) == expected_fields


def test_gemini_parse_constraints_rejects_partial_json_missing_required_fields() -> None:
    # Exact truncated/partial JSON observed when Gemini omitted optional fields.
    partial_raw = json.dumps(
        {
            "budget_max_deposit": 15000,
            "budget_max_monthly_rent": 40,
            "clear_budget_deposit": False,
            "clear_budget_monthly_rent": False,
            "clear_housing_types": False,
            "clear_min_floor_space": False,
            "clear_sort_criterion": False,
            "include_partial_unit": None,
        }
    )
    llm = GeminiLLMClient(client_factory=lambda: _FakeGeminiClient(text=partial_raw))
    with pytest.raises(LLMError):
        llm.parse_constraints(
            "직장 서울 동대문구 보문로 14 (자전거 25분 이내) / 반전세 희망, 보증금 최대 1억 5천만원 / 월세 40만원까지 / 유형: 오피스텔 / 전용 84m2 이상",
            current_criteria=SearchCriteria(commute_constraints=(), budget=Budget()),
            current_topic=QuestionTopic.COMMUTE,
        )
