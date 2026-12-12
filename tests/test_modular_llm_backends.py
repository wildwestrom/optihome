"""Tests for modular LLM backends (Anthropic, Fallback + circuit breaker) and port integration."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import anthropic
import pytest
from pydantic import BaseModel, ValidationError

from optihome.adapters._anthropic import (
    DEFAULT_ANTHROPIC_MODEL,
    AnthropicClient,
    AnthropicError,
)
from optihome.adapters._llm_backend import GenerativeBackendFailureKind


class _SampleSchema(BaseModel):
    answer: str
    count: int


class _FakeAnthropicMessages:
    def __init__(
        self,
        *,
        text: str = "",
        blocks: list[Any] | None = None,
        error: Exception | None = None,
    ) -> None:
        self._text = text
        self._blocks = blocks
        self._error = error
        self.calls: list[dict[str, Any]] = []

    def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        if self._error is not None:
            raise self._error
        content = (
            self._blocks
            if self._blocks is not None
            else [SimpleNamespace(type="text", text=self._text)]
        )
        return SimpleNamespace(content=content)


class _FakeAnthropicClient:
    def __init__(
        self,
        *,
        text: str = "",
        blocks: list[Any] | None = None,
        error: Exception | None = None,
    ) -> None:
        self.messages = _FakeAnthropicMessages(text=text, blocks=blocks, error=error)


def test_anthropic_client_generate_json_and_text_with_structured_schema() -> None:
    fake = _FakeAnthropicClient(text=json.dumps({"answer": "ok", "count": 3}))
    backend = AnthropicClient(client_factory=lambda: fake)

    assert backend.provider == "anthropic"
    assert backend.model == DEFAULT_ANTHROPIC_MODEL == "claude-haiku-5-5"

    json_res = backend.generate_json(
        schema=_SampleSchema,
        system_instruction="Return JSON.",
        payload={"user": "hi"},
        operation="test json",
        temperature=0.0,
    )
    assert json_res.parsed == _SampleSchema(answer="ok", count=3)
    assert json_res.provider == "anthropic"
    assert json_res.model == DEFAULT_ANTHROPIC_MODEL
    assert json_res.duration_ms >= 0.0
    assert len(fake.messages.calls) == 1
    call = fake.messages.calls[0]
    assert call["model"] == DEFAULT_ANTHROPIC_MODEL
    assert call["system"] == "Return JSON."
    assert call["output_config"]["format"]["type"] == "json_schema"
    assert "properties" in call["output_config"]["format"]["schema"]

    text_fake = _FakeAnthropicClient(text="  안녕하세요!  ")
    text_backend = AnthropicClient(client_factory=lambda: text_fake)
    text_res = text_backend.generate_text(
        system_instruction="Be polite.",
        payload={"topic": "budget"},
        operation="test text",
    )
    assert text_res.text == "안녕하세요!"
    assert text_res.provider == "anthropic"
    assert "output_config" not in text_fake.messages.calls[0]


def test_anthropic_client_classifies_config_provider_and_response_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Missing API key -> CONFIGURATION
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    no_key = AnthropicClient(api_key="")
    with pytest.raises(AnthropicError, match="ANTHROPIC_API_KEY") as key_info:
        no_key.generate_text(
            system_instruction="sys",
            payload={},
            operation="test",
        )
    assert key_info.value.failure_kind is GenerativeBackendFailureKind.CONFIGURATION

    # Invalid JSON -> RESPONSE with raw_text preserved
    bad_raw = '{"answer": "ok", "count": "not-an-int"}'
    bad_json = AnthropicClient(client_factory=lambda: _FakeAnthropicClient(text=bad_raw))
    with pytest.raises(AnthropicError, match="올바르지 않은 test json JSON") as json_info:
        bad_json.generate_json(
            schema=_SampleSchema,
            system_instruction="sys",
            payload={},
            operation="test json",
        )
    assert json_info.value.failure_kind is GenerativeBackendFailureKind.RESPONSE
    assert json_info.value.raw_text == bad_raw
    assert isinstance(json_info.value.__cause__, ValidationError)

    # Empty response -> RESPONSE
    empty = AnthropicClient(client_factory=lambda: _FakeAnthropicClient(text="   "))
    with pytest.raises(AnthropicError, match="빈 test 응답") as empty_info:
        empty.generate_text(system_instruction="sys", payload={}, operation="test")
    assert empty_info.value.failure_kind is GenerativeBackendFailureKind.RESPONSE

    # Transient SDK error -> PROVIDER
    boom = AnthropicClient(
        client_factory=lambda: _FakeAnthropicClient(error=RuntimeError("529 overloaded"))
    )
    with pytest.raises(AnthropicError, match="529 overloaded") as sdk_info:
        boom.generate_text(system_instruction="sys", payload={}, operation="test")
    assert sdk_info.value.failure_kind is GenerativeBackendFailureKind.PROVIDER

    # AuthenticationError -> CONFIGURATION
    auth_err = anthropic.AuthenticationError(
        message="invalid x-api-key",
        response=SimpleNamespace(request=None, status_code=401, headers={}),  # type: ignore[arg-type]
        body=None,
    )
    bad_auth = AnthropicClient(client_factory=lambda: _FakeAnthropicClient(error=auth_err))
    with pytest.raises(AnthropicError) as auth_info:
        bad_auth.generate_text(system_instruction="sys", payload={}, operation="test")
    assert auth_info.value.failure_kind is GenerativeBackendFailureKind.CONFIGURATION


class _FakeClock:
    def __init__(self, initial: float = 100.0) -> None:
        self.now = initial

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class _ScriptedGeminiModels:
    def __init__(self, outcomes: list[str | Exception]) -> None:
        self._outcomes = list(outcomes)
        self.calls: list[dict[str, Any]] = []

    def generate_content(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        outcome = self._outcomes.pop(0) if len(self._outcomes) > 1 else self._outcomes[0]
        if isinstance(outcome, Exception):
            raise outcome
        return SimpleNamespace(text=outcome)


class _ScriptedGeminiClient:
    def __init__(self, outcomes: list[str | Exception]) -> None:
        self.models = _ScriptedGeminiModels(outcomes)


def test_fallback_backend_uses_primary_when_healthy_and_falls_back_on_failure() -> None:
    from optihome.adapters._gemini import DEFAULT_GEMINI_MODEL, GeminiClient
    from optihome.adapters._llm_backend import FallbackGenerativeBackend

    gemini_raw = _ScriptedGeminiClient(
        [
            json.dumps({"answer": "from-gemini", "count": 1}),
            RuntimeError("429 quota exceeded"),
        ]
    )
    claude_raw = _FakeAnthropicClient(text=json.dumps({"answer": "from-claude", "count": 2}))

    clock = _FakeClock()
    backend = FallbackGenerativeBackend(
        (
            GeminiClient(client_factory=lambda: gemini_raw),
            AnthropicClient(client_factory=lambda: claude_raw),
        ),
        cooldown_seconds=300.0,
        clock=clock,
    )

    first = backend.generate_json(
        schema=_SampleSchema,
        system_instruction="sys",
        payload={"turn": 1},
        operation="parse",
    )
    assert first.parsed == _SampleSchema(answer="from-gemini", count=1)
    assert first.provider == "gemini"
    assert first.model == DEFAULT_GEMINI_MODEL
    assert first.attempted_models == (DEFAULT_GEMINI_MODEL,)
    assert first.fallback_reason is None
    assert len(claude_raw.messages.calls) == 0

    second = backend.generate_json(
        schema=_SampleSchema,
        system_instruction="sys",
        payload={"turn": 2},
        operation="parse",
    )
    assert second.parsed == _SampleSchema(answer="from-claude", count=2)
    assert second.provider == "anthropic"
    assert second.model == DEFAULT_ANTHROPIC_MODEL
    assert second.attempted_models == (DEFAULT_GEMINI_MODEL, DEFAULT_ANTHROPIC_MODEL)
    assert second.fallback_reason is not None
    assert "429 quota exceeded" in second.fallback_reason


def test_fallback_backend_circuit_breaker_cooldown_permanent_and_response_rules(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from optihome.adapters._gemini import DEFAULT_GEMINI_MODEL, GeminiClient
    from optihome.adapters._llm_backend import FallbackGenerativeBackend

    # 1. PROVIDER error trips temporary cooldown, then retries after cooldown elapses
    gemini_raw = _ScriptedGeminiClient(
        [
            RuntimeError("503 unavailable"),
            json.dumps({"answer": "gemini-recovered", "count": 9}),
        ]
    )
    claude_raw = _FakeAnthropicClient(text=json.dumps({"answer": "claude-backup", "count": 2}))
    clock = _FakeClock(1000.0)
    backend = FallbackGenerativeBackend(
        (
            GeminiClient(client_factory=lambda: gemini_raw),
            AnthropicClient(client_factory=lambda: claude_raw),
        ),
        cooldown_seconds=300.0,
        clock=clock,
    )

    r1 = backend.generate_json(
        schema=_SampleSchema, system_instruction="sys", payload={}, operation="op"
    )
    assert r1.provider == "anthropic"
    assert len(gemini_raw.models.calls) == 1

    # Within cooldown: Gemini is skipped completely
    clock.advance(60.0)
    r2 = backend.generate_json(
        schema=_SampleSchema, system_instruction="sys", payload={}, operation="op"
    )
    assert r2.provider == "anthropic"
    assert len(gemini_raw.models.calls) == 1
    assert r2.attempted_models == (DEFAULT_ANTHROPIC_MODEL,)
    assert r2.fallback_reason is not None
    assert DEFAULT_GEMINI_MODEL in r2.fallback_reason

    # After cooldown expires: Gemini is tried again and succeeds
    clock.advance(241.0)
    r3 = backend.generate_json(
        schema=_SampleSchema, system_instruction="sys", payload={}, operation="op"
    )
    assert r3.provider == "gemini"
    assert r3.parsed == _SampleSchema(answer="gemini-recovered", count=9)
    assert len(gemini_raw.models.calls) == 2

    # 2. RESPONSE error (invalid JSON) falls back for this call without tripping circuit breaker
    gemini_resp = _ScriptedGeminiClient(
        [
            "not-json",
            json.dumps({"answer": "gemini-ok-next", "count": 4}),
        ]
    )
    claude_resp = _FakeAnthropicClient(text=json.dumps({"answer": "claude-once", "count": 3}))
    resp_backend = FallbackGenerativeBackend(
        (
            GeminiClient(client_factory=lambda: gemini_resp),
            AnthropicClient(client_factory=lambda: claude_resp),
        ),
        cooldown_seconds=300.0,
        clock=clock,
    )
    res_a = resp_backend.generate_json(
        schema=_SampleSchema, system_instruction="sys", payload={}, operation="op"
    )
    assert res_a.provider == "anthropic"
    res_b = resp_backend.generate_json(
        schema=_SampleSchema, system_instruction="sys", payload={}, operation="op"
    )
    assert res_b.provider == "gemini"
    assert res_b.parsed == _SampleSchema(answer="gemini-ok-next", count=4)

    # 3. CONFIGURATION error (missing API key) benches primary permanently
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    claude_cfg = _FakeAnthropicClient(text="hello from claude")
    cfg_clock = _FakeClock(0.0)
    cfg_backend = FallbackGenerativeBackend(
        (
            GeminiClient(api_key=""),
            AnthropicClient(client_factory=lambda: claude_cfg),
        ),
        cooldown_seconds=300.0,
        clock=cfg_clock,
    )
    c1 = cfg_backend.generate_text(system_instruction="sys", payload={}, operation="prompt")
    assert c1.provider == "anthropic"
    assert c1.attempted_models == (DEFAULT_GEMINI_MODEL, DEFAULT_ANTHROPIC_MODEL)
    # Even 10 hours later, missing-key Gemini stays benched (skipped without attempting)
    cfg_clock.advance(36_000.0)
    c2 = cfg_backend.generate_text(system_instruction="sys", payload={}, operation="prompt")
    assert c2.provider == "anthropic"
    assert c2.attempted_models == (DEFAULT_ANTHROPIC_MODEL,)


def test_fallback_backend_raises_when_all_backends_fail() -> None:
    from optihome.adapters._gemini import DEFAULT_GEMINI_MODEL, GeminiClient
    from optihome.adapters._llm_backend import (
        FallbackGenerativeBackend,
        GenerativeBackendError,
    )

    backend = FallbackGenerativeBackend(
        (
            GeminiClient(client_factory=lambda: _ScriptedGeminiClient([RuntimeError("gemini down")])),
            AnthropicClient(
                client_factory=lambda: _FakeAnthropicClient(error=RuntimeError("claude down"))
            ),
        )
    )
    with pytest.raises(GenerativeBackendError, match="claude down") as exc_info:
        backend.generate_text(system_instruction="sys", payload={}, operation="prompt")
    assert exc_info.value.attempted_models == (DEFAULT_GEMINI_MODEL, DEFAULT_ANTHROPIC_MODEL)
    assert exc_info.value.fallback_reason is not None
    assert "gemini down" in exc_info.value.fallback_reason


def test_structured_llm_client_falls_back_to_claude_with_diagnostics() -> None:
    from optihome.adapters import (
        DEFAULT_GEMINI_MODEL,
        AnthropicLLMClient,
        FallbackGenerativeBackend,
        StructuredLLMClient,
    )
    from optihome.adapters._gemini import GeminiClient
    from optihome.domain import Budget, Deal, HousingType, QuestionTopic, SearchCriteria

    payload = {
        "commute_constraints": [],
        "budget_max_sale": None,
        "budget_max_deposit": 45000,
        "budget_max_monthly_rent": None,
        "housing_types": ["apartment"],
        "deals": ["jeonse"],
        "min_floor_space": None,
        "clear_budget_sale": False,
        "clear_budget_deposit": False,
        "clear_budget_monthly_rent": False,
        "clear_housing_types": False,
        "clear_deals": False,
        "clear_min_floor_space": False,
    }
    gemini_raw = _ScriptedGeminiClient([RuntimeError("Gemini 429 rate limit")])
    claude_raw = _FakeAnthropicClient(text=json.dumps(payload))
    backend = FallbackGenerativeBackend(
        (
            GeminiClient(client_factory=lambda: gemini_raw),
            AnthropicClient(client_factory=lambda: claude_raw),
        )
    )
    llm = StructuredLLMClient(backend=backend)

    res = llm.parse_constraints_with_diagnostics(
        "전세 4.5억 아파트",
        current_criteria=SearchCriteria(commute_constraints=(), budget=Budget()),
        current_topic=QuestionTopic.BUDGET,
    )
    assert res.value.budget_max_deposit == 45_000
    assert res.value.housing_types == (HousingType.APARTMENT,)
    assert res.value.deals == (Deal.JEONSE,)
    assert res.diagnostics.provider == "anthropic"
    assert res.diagnostics.model == DEFAULT_ANTHROPIC_MODEL
    assert res.diagnostics.attempted_models == (DEFAULT_GEMINI_MODEL, DEFAULT_ANTHROPIC_MODEL)
    assert res.diagnostics.fallback_reason is not None
    assert "Gemini 429 rate limit" in res.diagnostics.fallback_reason

    standalone = AnthropicLLMClient(
        client_factory=lambda: _FakeAnthropicClient(text="예산은 어느 정도 생각하시나요?")
    )
    prompt_res = standalone.generate_prompt_with_diagnostics(
        topic=QuestionTopic.BUDGET,
        outcome=None,
        criteria=SearchCriteria(commute_constraints=(), budget=Budget()),
        candidate_count=None,
    )
    assert prompt_res.value == "예산은 어느 정도 생각하시나요?"
    assert prompt_res.diagnostics.provider == "anthropic"
    assert prompt_res.diagnostics.model == DEFAULT_ANTHROPIC_MODEL


def test_neighborhood_assessor_falls_back_to_claude_and_caches_model_agnostically(
    tmp_path: Any,
) -> None:
    from optihome.adapters import (
        DEFAULT_GEMINI_MODEL,
        AnthropicNeighborhoodAssessor,
        CachedNeighborhoodAssessor,
        FallbackGenerativeBackend,
        LLMNeighborhoodAssessor,
        SqliteApiCache,
    )
    from optihome.adapters._gemini import GeminiClient
    from optihome.domain import (
        Budget,
        Candidate,
        Deal,
        HousingType,
        Precision,
        SearchCriteria,
    )

    candidate = Candidate(
        location_id=101,
        housing_type=HousingType.APARTMENT,
        deal=Deal.JEONSE,
        precision=Precision.JIBUN,
        transaction_count=3,
        lat=37.50,
        lon=127.03,
        address="서울특별시 강남구 역삼동 123",
        building_name="역삼테스트아파트",
        latest_amount_manwon=42_000,
        latest_monthly_rent_manwon=0,
        latest_floor_space=59.8,
        latest_contract_date="2026-10-15",
    )
    criteria = SearchCriteria(commute_constraints=(), budget=Budget(max_deposit=50_000))
    claude_payload = json.dumps(
        {
            "summary": "역삼동 중심가로 대중교통과 생활 인프라가 우수해요.",
            "highlights": ["지하철 접근성이 좋아요"],
            "concerns": ["출퇴근 시간대 혼잡해요"],
        }
    )

    backend = FallbackGenerativeBackend(
        (
            GeminiClient(client_factory=lambda: _ScriptedGeminiClient([RuntimeError("Gemini 503")])),
            AnthropicClient(client_factory=lambda: _FakeAnthropicClient(text=claude_payload)),
        )
    )
    cache = SqliteApiCache(tmp_path / "cache.sqlite")
    cached = CachedNeighborhoodAssessor(
        inner=LLMNeighborhoodAssessor(backend=backend),
        cache=cache,
    )

    first = cached.assess_with_diagnostics(candidate, criteria=criteria)
    assert first.assessment is not None
    assert "역삼동" in first.assessment.summary
    assert first.diagnostics.cache_hit is False
    assert first.diagnostics.provider == "anthropic"
    assert first.diagnostics.model == DEFAULT_ANTHROPIC_MODEL
    assert first.diagnostics.attempted_models == (DEFAULT_GEMINI_MODEL, DEFAULT_ANTHROPIC_MODEL)
    assert first.diagnostics.fallback_reason is not None
    assert "Gemini 503" in first.diagnostics.fallback_reason

    # Model-agnostic cache hit even when wrapped around a different provider
    second_cached = CachedNeighborhoodAssessor(
        inner=AnthropicNeighborhoodAssessor(
            client_factory=lambda: _FakeAnthropicClient(error=RuntimeError("should not be called"))
        ),
        cache=cache,
    )
    second = second_cached.assess_with_diagnostics(candidate, criteria=criteria)
    assert second.assessment == first.assessment
    assert second.diagnostics.cache_hit is True
    assert second.diagnostics.model == DEFAULT_ANTHROPIC_MODEL
    assert second.diagnostics.provider == "anthropic"


def test_runtime_defaults_wire_shared_gemini_primary_claude_backup_backend(
    tmp_path: Any,
) -> None:
    from optihome.adapters import (
        DEFAULT_GEMINI_MODEL,
        CachedNeighborhoodAssessor,
        FallbackGenerativeBackend,
        GeminiClient,
        LLMNeighborhoodAssessor,
        StructuredLLMClient,
    )
    from optihome.app.runtime import OptiHomeRuntime

    with OptiHomeRuntime(cache_path=tmp_path / "cache.sqlite") as runtime:
        assert isinstance(runtime.llm, StructuredLLMClient)
        assert isinstance(runtime.neighborhood_assessor, CachedNeighborhoodAssessor)
        inner_assessor = runtime.neighborhood_assessor._inner
        assert isinstance(inner_assessor, LLMNeighborhoodAssessor)

        backend = runtime.llm.backend
        assert isinstance(backend, FallbackGenerativeBackend)
        # Both ports share the same fallback + circuit-breaker instance
        assert inner_assessor.backend is backend
        assert len(backend.backends) == 2
        assert isinstance(backend.backends[0], GeminiClient)
        assert backend.backends[0].model == DEFAULT_GEMINI_MODEL
        assert isinstance(backend.backends[1], AnthropicClient)
        assert backend.backends[1].model == DEFAULT_ANTHROPIC_MODEL


def test_review_edge_cases_permanent_bench_client_init_and_blank_summary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from optihome.adapters import (
        DEFAULT_GEMINI_MODEL,
        FallbackGenerativeBackend,
        GeminiClient,
        LLMNeighborhoodAssessor,
    )
    from optihome.adapters._llm_backend import GenerativeBackendError
    from optihome.domain import (
        Budget,
        Candidate,
        Deal,
        HousingType,
        Precision,
        SearchCriteria,
    )

    # 1. Permanent CONFIGURATION bench on Gemini stays benched even when Claude is in cooldown
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    gemini_attempts = 0

    def _counting_gemini_factory() -> Any:
        nonlocal gemini_attempts
        gemini_attempts += 1
        raise RuntimeError("api_key_invalid")

    claude_outcomes: list[str | Exception] = [
        RuntimeError("claude 529 overloaded"),
        "claude recovered",
    ]

    class _ScriptedAnthropicMessages:
        def create(self, **kwargs: Any) -> Any:
            outcome = claude_outcomes.pop(0) if len(claude_outcomes) > 1 else claude_outcomes[0]
            if isinstance(outcome, Exception):
                raise outcome
            return SimpleNamespace(content=[SimpleNamespace(type="text", text=outcome)])

    clock = _FakeClock(100.0)
    backend = FallbackGenerativeBackend(
        (
            GeminiClient(client_factory=_counting_gemini_factory),
            AnthropicClient(client_factory=lambda: SimpleNamespace(messages=_ScriptedAnthropicMessages())),
        ),
        cooldown_seconds=300.0,
        clock=clock,
    )
    # First call: Gemini fails with api_key_invalid (CONFIGURATION -> permanent bench),
    # Claude fails with 529 (PROVIDER -> 300s cooldown).
    with pytest.raises(GenerativeBackendError, match="claude 529 overloaded"):
        backend.generate_text(system_instruction="sys", payload={}, operation="op")
    assert gemini_attempts == 1

    # Second call within Claude's cooldown: retries Claude (temporarily benched),
    # does NOT retry permanently benched Gemini!
    clock.advance(10.0)
    res = backend.generate_text(system_instruction="sys", payload={}, operation="op")
    assert res.text == "claude recovered"
    assert gemini_attempts == 1
    assert res.attempted_models == (DEFAULT_ANTHROPIC_MODEL,)

    # 2. Client construction error on primary triggers fallback to Claude
    def _broken_init() -> Any:
        raise RuntimeError("client init failed")

    init_fallback = FallbackGenerativeBackend(
        (
            GeminiClient(client_factory=_broken_init),
            AnthropicClient(client_factory=lambda: _FakeAnthropicClient(text="ok from claude")),
        )
    )
    init_res = init_fallback.generate_text(system_instruction="sys", payload={}, operation="op")
    assert init_res.text == "ok from claude"
    assert init_res.attempted_models == (DEFAULT_GEMINI_MODEL, DEFAULT_ANTHROPIC_MODEL)

    # 3. Blank summary from Gemini triggers automatic fallback to Claude in NeighborhoodAssessor
    blank_gemini = _ScriptedGeminiClient(
        [json.dumps({"summary": "   ", "highlights": ["ok"], "concerns": []})]
    )
    valid_claude = _FakeAnthropicClient(
        text=json.dumps(
            {
                "summary": "클로드가 작성한 주변 환경 요약입니다.",
                "highlights": ["교통 편리"],
                "concerns": ["소음 유의"],
            }
        )
    )
    assessor = LLMNeighborhoodAssessor(
        backend=FallbackGenerativeBackend(
            (
                GeminiClient(client_factory=lambda: blank_gemini),
                AnthropicClient(client_factory=lambda: valid_claude),
            )
        )
    )
    candidate = Candidate(
        location_id=1,
        housing_type=HousingType.APARTMENT,
        deal=Deal.JEONSE,
        precision=Precision.JIBUN,
        transaction_count=1,
        lat=37.5,
        lon=127.0,
        address="서울특별시 강남구 역삼동 1",
        building_name="테스트",
        latest_amount_manwon=30_000,
        latest_monthly_rent_manwon=0,
        latest_floor_space=59.0,
        latest_contract_date="2026-10-01",
    )
    assessment_res = assessor.assess_with_diagnostics(
        candidate,
        criteria=SearchCriteria(commute_constraints=(), budget=Budget()),
    )
    assert assessment_res.assessment is not None
    assert assessment_res.assessment.summary == "클로드가 작성한 주변 환경 요약입니다."
    assert assessment_res.diagnostics.provider == "anthropic"
    assert assessment_res.diagnostics.attempted_models == (
        DEFAULT_GEMINI_MODEL,
        DEFAULT_ANTHROPIC_MODEL,
    )




