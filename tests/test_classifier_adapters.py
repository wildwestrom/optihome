"""Tests for token usage plumbing and multi-provider DiagnosticClassifier adapters."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any, Self

import pytest

from optihome.adapters import (
    DEFAULT_FASTINO_MODEL,
    DEFAULT_LIQUID_MODEL,
    AnthropicClient,
    FastinoGlideClassifier,
    GeminiClient,
    JevClassifier,
    LiquidClassifier,
    LLMClassifier,
)
from optihome.domain import (
    Budget,
    CommuteConstraint,
    Deal,
    HousingType,
    Priority,
    QuestionTopic,
    RelaxationAction,
    RelaxationMode,
    SearchCriteria,
    TransportMode,
)
from optihome.ports import ClassificationError, DiagnosticClassifier


def _sample_criteria() -> SearchCriteria:
    return SearchCriteria(
        commute_constraints=(
            CommuteConstraint(
                label="직장",
                destination_query="서울특별시 강남구 테헤란로 152",
                max_travel_minutes=40,
                transport_mode=TransportMode.PUBLIC_TRANSPORT,
                priority=Priority.REQUIRED,
            ),
        ),
        deals=(Deal.JEONSE,),
        budget=Budget(max_deposit=50000),
        housing_types=(HousingType.APARTMENT,),
        min_floor_space=59.0,
    )


def test_gemini_and_anthropic_capture_token_usage() -> None:
    from pydantic import BaseModel

    class _DummySchema(BaseModel):
        value: str

    class _FakeGeminiSDK:
        class _Models:
            @staticmethod
            def generate_content(**kwargs: Any) -> Any:
                del kwargs
                return SimpleNamespace(
                    text='{"value": "ok"}',
                    usage_metadata=SimpleNamespace(
                        prompt_token_count=321,
                        candidates_token_count=19,
                    ),
                )

        models = _Models()

    class _FakeAnthropicSDK:
        class _Messages:
            @staticmethod
            def create(**kwargs: Any) -> Any:
                del kwargs
                return SimpleNamespace(
                    content=[SimpleNamespace(type="text", text='{"value": "ok"}')],
                    usage=SimpleNamespace(input_tokens=410, output_tokens=22),
                )

        messages = _Messages()

    g_client = GeminiClient(client_factory=lambda: _FakeGeminiSDK())
    g_resp = g_client.generate_json(
        schema=_DummySchema,
        system_instruction="sys",
        payload={"x": 1},
        operation="test",
    )
    assert g_resp.parsed.value == "ok"
    assert g_resp.input_tokens == 321
    assert g_resp.output_tokens == 19

    a_client = AnthropicClient(client_factory=lambda: _FakeAnthropicSDK())
    a_resp = a_client.generate_json(
        schema=_DummySchema,
        system_instruction="sys",
        payload={"x": 1},
        operation="test",
    )
    assert a_resp.parsed.value == "ok"
    assert a_resp.input_tokens == 410
    assert a_resp.output_tokens == 22


def test_liquid_and_jev_classifiers_capture_usage_and_defaults() -> None:
    calls: list[dict[str, Any]] = []

    class _FakeSystemOneClient:
        def __enter__(self) -> Self:
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def system_one(
            self,
            *,
            state: dict[str, Any],
            questions: dict[str, Any],
            model: str,
        ) -> Any:
            calls.append({"state": state, "questions": questions, "model": model})
            return SimpleNamespace(
                choices={
                    "next_topic": SimpleNamespace(
                        choice="budget",
                        confidence=0.82,
                        probabilities={"budget": 0.91, "deal": 0.09},
                    )
                },
                usage=SimpleNamespace(input_tokens=256, output_tokens=0),
            )

    liquid = LiquidClassifier(client_factory=lambda: _FakeSystemOneClient())
    assert isinstance(liquid, DiagnosticClassifier)
    assert liquid.model == DEFAULT_LIQUID_MODEL
    assert liquid.base_url == "https://api.liquid.ai/decisions"

    res = liquid.choose_next_topic_with_diagnostics(
        available_topics=(QuestionTopic.BUDGET, QuestionTopic.DEAL),
        criteria=_sample_criteria(),
        candidate_count=120,
        last_user_text="강남역 40분 이내",
    )
    assert res.topic is QuestionTopic.BUDGET
    assert res.diagnostics.model == DEFAULT_LIQUID_MODEL
    assert res.diagnostics.input_tokens == 256
    assert res.diagnostics.output_tokens == 0
    assert calls[0]["model"] == DEFAULT_LIQUID_MODEL

    jev = JevClassifier(client_factory=lambda: _FakeSystemOneClient())
    jev_res = jev.choose_next_topic_with_diagnostics(
        available_topics=(QuestionTopic.BUDGET, QuestionTopic.DEAL),
        criteria=_sample_criteria(),
        candidate_count=120,
    )
    assert jev_res.diagnostics.input_tokens == 256
    assert jev_res.diagnostics.output_tokens == 0


def test_fastino_glide_classifier_topic_relaxation_and_retries() -> None:
    requests_seen: list[dict[str, Any]] = []
    sleeps: list[float] = []
    attempt = {"count": 0}

    def _fake_http_post(
        url: str,
        headers: dict[str, str],
        body: dict[str, Any],
        timeout: float,
    ) -> tuple[int, dict[str, str], str]:
        requests_seen.append(
            {"url": url, "headers": headers, "body": body, "timeout": timeout}
        )
        attempt["count"] += 1
        if attempt["count"] == 1:
            return 429, {"Retry-After": "1.5"}, '{"error": "rate_limited"}'
        if "next_topic" in body["questions"]:
            payload = {
                "model": "glide",
                "usage": {"input_tokens": 180, "output_tokens": 0},
                "answers": {
                    "next_topic": {
                        "type": "choice",
                        "choice": "housing_type",
                        "confidence": 0.74,
                        "probabilities": {
                            "budget": 0.13,
                            "housing_type": 0.87,
                        },
                    }
                },
            }
        else:
            payload = {
                "model": "glide",
                "usage": {"input_tokens": 210, "output_tokens": 0},
                "answers": {
                    "relaxation_action": {
                        "type": "choice",
                        "choice": "expand_commute",
                        "confidence": 0.65,
                        "probabilities": {
                            "expand_commute": 0.80,
                            "increase_budget": 0.15,
                            "lower_min_floor_space": 0.05,
                        },
                    },
                    "relaxation_mode": {
                        "type": "choice",
                        "choice": "auto_apply",
                        "confidence": 0.60,
                        "probabilities": {
                            "auto_apply": 0.80,
                            "propose": 0.20,
                        },
                    },
                },
            }
        return 200, {}, json.dumps(payload)

    clf = FastinoGlideClassifier(
        api_key="test-fastino-key",
        http_post=_fake_http_post,
        sleep=sleeps.append,
    )
    assert isinstance(clf, DiagnosticClassifier)
    assert clf.model == DEFAULT_FASTINO_MODEL

    topic_res = clf.choose_next_topic_with_diagnostics(
        available_topics=(QuestionTopic.BUDGET, QuestionTopic.HOUSING_TYPE),
        criteria=_sample_criteria(),
        candidate_count=85,
        last_user_text="강남역 출근 40분",
    )
    assert topic_res.topic is QuestionTopic.HOUSING_TYPE
    assert topic_res.diagnostics.input_tokens == 180
    assert topic_res.diagnostics.output_tokens == 0
    assert topic_res.diagnostics.choices["next_topic"].confidence == pytest.approx(0.74)
    assert sleeps == [1.5]
    assert requests_seen[0]["headers"]["X-API-Key"] == "test-fastino-key"
    assert requests_seen[0]["body"]["model"] == DEFAULT_FASTINO_MODEL
    assert requests_seen[0]["timeout"] >= 300.0

    relax_res = clf.choose_relaxation_with_diagnostics(
        available_actions=(
            RelaxationAction.EXPAND_COMMUTE,
            RelaxationAction.INCREASE_BUDGET,
            RelaxationAction.LOWER_MIN_FLOOR_SPACE,
        ),
        criteria=_sample_criteria(),
        candidate_count=1,
        last_user_text="전세 5억 아파트",
    )
    assert relax_res.decision.action is RelaxationAction.EXPAND_COMMUTE
    assert relax_res.decision.mode is RelaxationMode.AUTO_APPLY
    assert relax_res.diagnostics.input_tokens == 210
    assert relax_res.diagnostics.output_tokens == 0


def test_fastino_glide_classifier_rejects_invalid_choice() -> None:
    def _bad_http_post(
        url: str,
        headers: dict[str, str],
        body: dict[str, Any],
        timeout: float,
    ) -> tuple[int, dict[str, str], str]:
        del url, headers, body, timeout
        return (
            200,
            {},
            json.dumps(
                {
                    "model": "glide",
                    "answers": {
                        "next_topic": {
                            "type": "choice",
                            "choice": "floor_space",
                            "confidence": 0.9,
                            "probabilities": {"floor_space": 0.95},
                        }
                    },
                }
            ),
        )

    clf = FastinoGlideClassifier(api_key="test-key", http_post=_bad_http_post)
    with pytest.raises(ClassificationError) as exc_info:
        clf.choose_next_topic_with_diagnostics(
            available_topics=(QuestionTopic.BUDGET, QuestionTopic.DEAL),
            criteria=_sample_criteria(),
            candidate_count=50,
        )
    assert exc_info.value.diagnostics is not None
    assert exc_info.value.diagnostics.error is not None


def test_llm_classifier_topic_relaxation_and_error_handling() -> None:
    seen_calls: list[dict[str, Any]] = []

    class _FakeGeminiSDK:
        class _Models:
            @staticmethod
            def generate_content(**kwargs: Any) -> Any:
                seen_calls.append(kwargs)
                contents = json.loads(kwargs["contents"])
                if "available_topics" in contents:
                    text = '{"next_topic": "budget"}'
                else:
                    text = '{"relaxation_action": "increase_budget", "relaxation_mode": "propose"}'
                return SimpleNamespace(
                    text=text,
                    usage_metadata=SimpleNamespace(
                        prompt_token_count=512,
                        candidates_token_count=14,
                    ),
                )

        models = _Models()

    backend = GeminiClient(model="gemini-4-hydrogen", client_factory=lambda: _FakeGeminiSDK())
    clf = LLMClassifier(backend=backend)
    assert isinstance(clf, DiagnosticClassifier)
    assert clf.model == "gemini-4-hydrogen"

    topic_res = clf.choose_next_topic_with_diagnostics(
        available_topics=(QuestionTopic.BUDGET, QuestionTopic.DEAL),
        criteria=_sample_criteria(),
        candidate_count=90,
        last_user_text="강남 30분",
    )
    assert topic_res.topic is QuestionTopic.BUDGET
    assert topic_res.diagnostics.input_tokens == 512
    assert topic_res.diagnostics.output_tokens == 14
    assert topic_res.diagnostics.choices["next_topic"].choice == "budget"
    assert topic_res.diagnostics.choices["next_topic"].confidence is None
    assert seen_calls[0]["config"].temperature == 0.0

    relax_res = clf.choose_relaxation_with_diagnostics(
        available_actions=(
            RelaxationAction.EXPAND_COMMUTE,
            RelaxationAction.INCREASE_BUDGET,
        ),
        criteria=_sample_criteria(),
        candidate_count=0,
        last_user_text="강남 20분 전세 3억",
    )
    assert relax_res.decision.action is RelaxationAction.INCREASE_BUDGET
    assert relax_res.decision.mode is RelaxationMode.PROPOSE
    assert relax_res.diagnostics.input_tokens == 512
    assert relax_res.diagnostics.output_tokens == 14

    # Out-of-allowed option raises ClassificationError with diagnostics
    class _InvalidOptionSDK:
        class _Models:
            @staticmethod
            def generate_content(**kwargs: Any) -> Any:
                del kwargs
                return SimpleNamespace(
                    text='{"next_topic": "floor_space"}',
                    usage_metadata=SimpleNamespace(
                        prompt_token_count=100,
                        candidates_token_count=10,
                    ),
                )

        models = _Models()

    bad_clf = LLMClassifier(backend=GeminiClient(client_factory=lambda: _InvalidOptionSDK()))
    with pytest.raises(ClassificationError) as exc_info:
        bad_clf.choose_next_topic_with_diagnostics(
            available_topics=(QuestionTopic.BUDGET, QuestionTopic.DEAL),
            criteria=_sample_criteria(),
            candidate_count=90,
        )
    assert exc_info.value.diagnostics is not None
    assert exc_info.value.diagnostics.error is not None
