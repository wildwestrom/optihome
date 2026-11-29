"""Tests for shared internal adapter plumbing (_env, _traveltime, _gemini) and centralized env loading."""

from __future__ import annotations

import ast
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import dotenv
import pytest
from pydantic import BaseModel, ValidationError

from optihome.domain import Budget, QuestionTopic, SearchCriteria
from optihome.ports import ClassificationError, GeocodingError, IsochroneError, LLMError


def _spy_env_loads(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    from optihome.adapters import _env

    calls: list[int] = []

    def _spy_load_env() -> None:
        calls.append(1)

    monkeypatch.setattr(_env, "load_adapter_env", _spy_load_env)
    return calls


def test_resolve_env_value_loads_dotenv_lazily_only_when_explicit_is_none(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from optihome.adapters import _env

    dotenv_file = tmp_path / ".env"
    dotenv_file.write_text("OPTIHOME_TEST_KEY=from-dotenv\n", encoding="utf-8")

    calls = 0

    def _fake_load_dotenv() -> bool:
        nonlocal calls
        calls += 1
        return dotenv.load_dotenv(dotenv_path=dotenv_file)

    monkeypatch.setattr(_env, "load_dotenv", _fake_load_dotenv)
    monkeypatch.delenv("OPTIHOME_TEST_KEY", raising=False)

    # Explicit empty string or value short-circuits without calling load_dotenv
    assert _env.resolve_env_value("OPTIHOME_TEST_KEY", "") == ""
    assert _env.resolve_env_value("OPTIHOME_TEST_KEY", "explicit-secret") == "explicit-secret"
    assert calls == 0

    # Existing process env wins over .env (override=False)
    monkeypatch.setenv("OPTIHOME_TEST_KEY", "from-process-env")
    assert _env.resolve_env_value("OPTIHOME_TEST_KEY") == "from-process-env"
    assert calls == 1

    # When missing from process env, .env is lazily loaded
    monkeypatch.delenv("OPTIHOME_TEST_KEY", raising=False)
    assert _env.resolve_env_value("OPTIHOME_TEST_KEY") == "from-dotenv"
    assert calls == 2

    # Missing everywhere returns empty string
    monkeypatch.delenv("OPTIHOME_MISSING_KEY", raising=False)
    assert _env.resolve_env_value("OPTIHOME_MISSING_KEY") == ""
    assert calls == 3

    # Multi-key resolution triggers load_dotenv at most once
    monkeypatch.delenv("OPTIHOME_SECOND_KEY", raising=False)
    monkeypatch.setenv("OPTIHOME_TEST_KEY", "first-env")
    first, second = _env.resolve_env_values(
        ("OPTIHOME_TEST_KEY", None),
        ("OPTIHOME_SECOND_KEY", None),
    )
    assert (first, second) == ("first-env", "")
    assert calls == 4

    # All-explicit multi-key resolution skips load_dotenv completely
    assert _env.resolve_env_values(("OPTIHOME_TEST_KEY", "a"), ("OPTIHOME_SECOND_KEY", "b")) == (
        "a",
        "b",
    )
    assert calls == 4


def test_get_traveltime_client_uses_factory_or_loads_env_and_wraps_missing_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from optihome.adapters._traveltime import (
        TravelTimeClientError,
        get_traveltime_client,
    )

    env_calls = _spy_env_loads(monkeypatch)

    injected = object()
    builder_calls = 0

    def _fake_builder() -> object:
        nonlocal builder_calls
        builder_calls += 1
        return object()

    # Injected client_factory skips env loading and default builder
    assert (
        get_traveltime_client(
            client_factory=lambda: injected,
            client_builder=_fake_builder,
        )
        is injected
    )
    assert len(env_calls) == 0
    assert builder_calls == 0

    # Without factory, loads env lazily and invokes client_builder
    built = get_traveltime_client(client_builder=_fake_builder)
    assert built is not None
    assert len(env_calls) == 1
    assert builder_calls == 1

    # Missing credential KeyError wraps in TravelTimeClientError by default or custom error_factory
    def _missing_key_builder() -> object:
        raise KeyError("TRAVELTIME_APP_ID")

    with pytest.raises(TravelTimeClientError, match="TRAVELTIME_APP_ID"):
        get_traveltime_client(client_builder=_missing_key_builder)

    with pytest.raises(GeocodingError, match="TRAVELTIME_APP_ID"):
        get_traveltime_client(
            error_factory=GeocodingError,
            client_builder=_missing_key_builder,
        )

    with pytest.raises(IsochroneError, match="TRAVELTIME_APP_ID"):
        get_traveltime_client(
            error_factory=IsochroneError,
            client_builder=_missing_key_builder,
        )


def test_response_to_dict_handles_models_dicts_and_invalid_structures() -> None:
    from optihome.adapters._traveltime import TravelTimeClientError, response_to_dict

    class _Model:
        def __init__(self, payload: Any) -> None:
            self._payload = payload

        def model_dump(self) -> Any:
            return self._payload

    assert response_to_dict({"a": 1}, label="Feature") == {"a": 1}
    assert response_to_dict(_Model({"features": []}), label="FeatureCollection") == {
        "features": []
    }
    assert response_to_dict([("k", "v")], label="PairList") == {"k": "v"}

    with pytest.raises(TravelTimeClientError, match="Feature"):
        response_to_dict(12345, label="Feature")

    with pytest.raises(IsochroneError, match="FeatureCollection"):
        response_to_dict(_Model(["not-a-dict"]), label="FeatureCollection", error_factory=IsochroneError)


class _TestSchema(BaseModel):
    count: int
    label: str


class _FakeClock:
    def __init__(self, ticks: list[float]) -> None:
        self._ticks = iter(ticks)

    def __call__(self) -> float:
        return next(self._ticks)


class _FakeGeminiModels:
    def __init__(
        self,
        *,
        response: Any = None,
        error: Exception | None = None,
    ) -> None:
        self._response = response
        self._error = error
        self.calls: list[dict[str, Any]] = []

    def generate_content(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        if self._error is not None:
            raise self._error
        return self._response


class _FakeGeminiClient:
    def __init__(self, *, response: Any = None, error: Exception | None = None) -> None:
        self.models = _FakeGeminiModels(response=response, error=error)


def test_gemini_client_captures_raw_text_model_and_latency() -> None:
    from optihome.adapters._gemini import (
        DEFAULT_GEMINI_MODEL,
        GeminiClient,
        GeminiJsonResponse,
        GeminiTextResponse,
    )

    raw_json = '  {"count": 3, "label": "gangnam"} \n'
    fake_client = _FakeGeminiClient(response=SimpleNamespace(text=raw_json))
    client = GeminiClient(
        client_factory=lambda: fake_client,
        clock=_FakeClock([10.0, 10.125]),
    )

    assert client.model == DEFAULT_GEMINI_MODEL

    json_res = client.generate_json(
        schema=_TestSchema,
        system_instruction="Extract test JSON.",
        payload={"b": 2, "a": 1},
        operation="test extraction",
        temperature=0.0,
    )
    assert isinstance(json_res, GeminiJsonResponse)
    assert json_res.parsed == _TestSchema(count=3, label="gangnam")
    assert json_res.raw_text == raw_json
    assert json_res.model == DEFAULT_GEMINI_MODEL
    assert json_res.duration_ms == pytest.approx(125.0)

    call = fake_client.models.calls[0]
    assert call["model"] == DEFAULT_GEMINI_MODEL
    assert call["contents"] == '{"a":1,"b":2}'
    assert call["config"].response_mime_type == "application/json"
    assert call["config"].response_schema is _TestSchema
    assert call["config"].temperature == 0.0

    # Plain-text invocation with custom model
    text_fake = _FakeGeminiClient(response=SimpleNamespace(text="  Hello wizard!  "))
    text_client = GeminiClient(
        model="gemini-custom-test",
        client_factory=lambda: text_fake,
        clock=_FakeClock([1.0, 1.05]),
    )
    text_res = text_client.generate_text(
        system_instruction="Write a prompt.",
        payload={"step": 1},
        operation="prompt generation",
        temperature=0.3,
    )
    assert isinstance(text_res, GeminiTextResponse)
    assert text_res.text == "Hello wizard!"
    assert text_res.raw_text == "  Hello wizard!  "
    assert text_res.model == "gemini-custom-test"
    assert text_res.duration_ms == pytest.approx(50.0)


def test_gemini_client_wraps_validation_empty_and_sdk_errors_with_raw_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from optihome.adapters._gemini import GeminiClient, GeminiError

    # 1. Schema-mismatch JSON preserves raw_text and ValidationError cause through error_factory
    bad_schema_raw = '{"count": "not-an-int", "label": "ok"}'
    schema_err_client = GeminiClient(
        client_factory=lambda: _FakeGeminiClient(response=SimpleNamespace(text=bad_schema_raw)),
        error_factory=LLMError,
        clock=_FakeClock([5.0, 5.042]),
    )
    with pytest.raises(LLMError, match="invalid test parse JSON") as exc_info:
        schema_err_client.generate_json(
            schema=_TestSchema,
            system_instruction="Extract",
            payload={"x": 1},
            operation="test parse",
        )
    cause = exc_info.value.__cause__
    assert isinstance(cause, GeminiError)
    assert cause.raw_text == bad_schema_raw
    assert cause.duration_ms == pytest.approx(42.0)
    assert cause.operation == "test parse"
    assert isinstance(cause.__cause__, ValidationError)

    # 2. Default error_factory raises GeminiError directly on empty/whitespace response
    whitespace_client = GeminiClient(
        client_factory=lambda: _FakeGeminiClient(response=SimpleNamespace(text="   ")),
        clock=_FakeClock([2.0, 2.01]),
    )
    with pytest.raises(GeminiError, match="empty test parse") as empty_info:
        whitespace_client.generate_json(
            schema=_TestSchema,
            system_instruction="Extract",
            payload={},
            operation="test parse",
        )
    assert empty_info.value.raw_text == "   "
    assert empty_info.value.duration_ms == pytest.approx(10.0)

    # 3. Throwing response.text property is wrapped as SDK failure
    class _ThrowingResponse:
        @property
        def text(self) -> str:
            raise ValueError("blocked by safety")

    throwing_client = GeminiClient(
        client_factory=lambda: _FakeGeminiClient(response=_ThrowingResponse()),
        error_factory=LLMError,
        clock=_FakeClock([3.0, 3.02]),
    )
    with pytest.raises(LLMError, match="blocked by safety") as throw_info:
        throwing_client.generate_text(
            system_instruction="Prompt",
            payload={},
            operation="prompt generation",
        )
    assert isinstance(throw_info.value.__cause__, GeminiError)
    assert throw_info.value.__cause__.duration_ms == pytest.approx(20.0)
    assert isinstance(throw_info.value.__cause__.__cause__, ValueError)

    # 4. Lazy env loading: explicit empty api_key never triggers load_adapter_env; None does
    env_calls = _spy_env_loads(monkeypatch)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    explicit_empty = GeminiClient(api_key="", error_factory=LLMError)
    with pytest.raises(LLMError, match="GEMINI_API_KEY"):
        explicit_empty.generate_text(system_instruction="Prompt", payload={}, operation="prompt")
    assert len(env_calls) == 0

    lazy_missing = GeminiClient(error_factory=LLMError)
    assert len(env_calls) == 0  # __init__ does not load .env eagerly
    with pytest.raises(LLMError, match="GEMINI_API_KEY"):
        lazy_missing.generate_text(system_instruction="Prompt", payload={}, operation="prompt")
    assert len(env_calls) == 1


def test_gemini_adapters_have_no_cross_import() -> None:
    neighborhood_path = (
        Path(__file__).resolve().parents[1]
        / "src"
        / "optihome"
        / "adapters"
        / "gemini_neighborhood.py"
    )
    tree = ast.parse(neighborhood_path.read_text(encoding="utf-8"))
    imported_modules: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported_modules.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported_modules.append(node.module)

    assert not any("gemini_llm" in mod for mod in imported_modules)


def test_jev_and_naver_adapters_use_centralized_lazy_env_loading(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from optihome.adapters.jev_classifier import JevClassifier
    from optihome.adapters.naver_geocoder import NaverGeocoder

    env_calls = _spy_env_loads(monkeypatch)
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    monkeypatch.delenv("X-NCP-APIGW-API-KEY-ID", raising=False)
    monkeypatch.delenv("X-NCP-APIGW-API-KEY", raising=False)

    # Instantiation does not trigger env loading eagerly
    jev = JevClassifier()
    naver = NaverGeocoder()
    assert len(env_calls) == 0

    # Blank Naver query short-circuits before env loading
    assert naver.geocode("   ") is None
    assert len(env_calls) == 0

    with pytest.raises(ClassificationError, match="TYPESAFE_API_KEY"):
        jev.choose_next_topic(
            available_topics=[QuestionTopic.BUDGET],
            criteria=SearchCriteria(commute_constraints=(), budget=Budget()),
            candidate_count=10,
        )
    assert len(env_calls) == 1

    # Naver loads .env at most once even though it reads two credential variables
    with pytest.raises(GeocodingError, match="X-NCP-APIGW-API-KEY"):
        naver.geocode("서울특별시 강남구 테헤란로 152")
    assert len(env_calls) == 2


def test_only_env_module_imports_load_dotenv_across_optihome_src() -> None:
    src_root = Path(__file__).resolve().parents[1] / "src" / "optihome"
    dotenv_files: list[str] = []
    for py_file in sorted(src_root.rglob("*.py")):
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Import)
                and any(alias.name == "dotenv" for alias in node.names)
            ) or (isinstance(node, ast.ImportFrom) and node.module == "dotenv"):
                dotenv_files.append(str(py_file.relative_to(src_root)))

    assert dotenv_files == ["adapters/_env.py"]
