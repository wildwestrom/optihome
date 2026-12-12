"""Fastino GLiDE decision model adapter implementing ``DiagnosticClassifier`` over HTTP."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from optihome.adapters import _env
from optihome.adapters._classifier_prompts import (
    NEXT_TOPIC_INSTRUCTIONS,
    RELAXATION_ACTION_DESCRIPTIONS,
    RELAXATION_ACTION_INSTRUCTIONS,
    RELAXATION_MODE_DESCRIPTIONS,
    RELAXATION_MODE_INSTRUCTIONS,
    TOPIC_DESCRIPTIONS,
    as_finite_float,
    as_optional_int,
    summarize_classifier_state,
)
from optihome.domain import (
    ClassificationChoiceDiagnostics,
    ClassifierCallDiagnostics,
    ErrorDiagnostics,
    QuestionTopic,
    RelaxationAction,
    RelaxationDecision,
    RelaxationMode,
    SearchCriteria,
)
from optihome.ports import (
    ClassificationError,
    RelaxationClassificationResult,
    TopicClassificationResult,
)

DEFAULT_FASTINO_MODEL: str = "fastino/GLiDE"
DEFAULT_FASTINO_URL: str = "https://api.fastino.ai/v1/systemone"
DEFAULT_FASTINO_TIMEOUT_SECONDS: float = 300.0
_RETRYABLE_STATUS_CODES: frozenset[int] = frozenset({425, 429, 503})

HttpPostFn = Callable[
    [str, dict[str, str], dict[str, Any], float],
    tuple[int, dict[str, str], str],
]


def _default_http_post(
    url: str,
    headers: dict[str, str],
    body: dict[str, Any],
    timeout: float,
) -> tuple[int, dict[str, str], str]:
    encoded = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=encoded, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = int(resp.status)
            resp_headers = {k: v for k, v in resp.headers.items()}
            text = resp.read().decode("utf-8", errors="replace")
            return status, resp_headers, text
    except urllib.error.HTTPError as exc:
        resp_headers = {k: v for k, v in exc.headers.items()} if exc.headers else {}
        text = exc.read().decode("utf-8", errors="replace") if exc.fp is not None else str(exc)
        return int(exc.code), resp_headers, text


def _parse_retry_after(headers: Mapping[str, str], default_seconds: float) -> float:
    for key, value in headers.items():
        if key.lower() == "retry-after":
            try:
                parsed = float(value.strip())
                if parsed >= 0.0:
                    return min(parsed, 60.0)
            except ValueError:
                pass
    return default_seconds


def _extract_choice_from_json(
    question_name: str,
    raw_answer: Any,
) -> tuple[str, ClassificationChoiceDiagnostics]:
    if not isinstance(raw_answer, Mapping):
        raise TypeError(f"Expected mapping for answer '{question_name}', got {type(raw_answer).__name__}.")
    raw_choice = raw_answer.get("choice")
    if not isinstance(raw_choice, str):
        raise TypeError(f"Missing string 'choice' in answer '{question_name}'.")
    confidence = as_finite_float(raw_answer.get("confidence"))
    raw_probs = raw_answer.get("probabilities")
    probabilities: dict[str, float] = {}
    if isinstance(raw_probs, Mapping):
        for key, val in raw_probs.items():
            parsed_prob = as_finite_float(val)
            if parsed_prob is not None:
                probabilities[str(key)] = parsed_prob
    return raw_choice, ClassificationChoiceDiagnostics(
        question=question_name,
        choice=raw_choice,
        confidence=confidence,
        probabilities=probabilities,
    )


def _extract_usage_from_json(payload: Mapping[str, Any]) -> tuple[int | None, int | None]:
    usage = payload.get("usage")
    if not isinstance(usage, Mapping):
        return None, None
    return (
        as_optional_int(usage.get("input_tokens")),
        as_optional_int(usage.get("output_tokens")),
    )


class FastinoGlideClassifier:
    """``DiagnosticClassifier`` backed by Fastino's hosted GLiDE decision model."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        model: str = DEFAULT_FASTINO_MODEL,
        endpoint_url: str = DEFAULT_FASTINO_URL,
        timeout_seconds: float = DEFAULT_FASTINO_TIMEOUT_SECONDS,
        max_retries: int = 3,
        http_post: HttpPostFn | None = None,
        clock: Callable[[], float] = time.perf_counter,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._explicit_api_key = api_key
        self._model = model
        self._endpoint_url = endpoint_url
        self._timeout_seconds = max(1.0, float(timeout_seconds))
        self._max_retries = max(0, int(max_retries))
        self._http_post: HttpPostFn = http_post if http_post is not None else _default_http_post
        self._clock = clock
        self._sleep = sleep

    @property
    def model(self) -> str:
        """Return the configured Fastino GLiDE model identifier."""
        return self._model

    def _resolve_api_key(self) -> str:
        api_key = _env.resolve_env_value("FASTINO_API_KEY", self._explicit_api_key)
        if not api_key:
            raise ClassificationError("Fastino API 키(FASTINO_API_KEY)가 설정되지 않았습니다.")
        return api_key

    def _classification_error(
        self,
        *,
        message: str,
        operation: str,
        state: dict[str, Any],
        duration_ms: float,
        exc: BaseException | None = None,
        choices: dict[str, ClassificationChoiceDiagnostics] | None = None,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
    ) -> ClassificationError:
        err_obj = exc if exc is not None else ClassificationError(message)
        diag = ClassifierCallDiagnostics(
            operation=operation,
            model=self._model,
            input_summary=state,
            choices=choices if choices is not None else {},
            duration_ms=duration_ms,
            error=ErrorDiagnostics.from_exception(err_obj),
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )
        return ClassificationError(message, diagnostics=diag)

    def _invoke_glide(
        self,
        *,
        operation: str,
        failure_label: str,
        state: dict[str, Any],
        questions: dict[str, dict[str, Any]],
    ) -> tuple[dict[str, Any], float]:
        start = self._clock()
        try:
            api_key = self._resolve_api_key()
        except ClassificationError as exc:
            duration_ms = max(0.0, (self._clock() - start) * 1000.0)
            raise self._classification_error(
                message=str(exc),
                operation=operation,
                state=state,
                duration_ms=duration_ms,
                exc=exc,
            ) from exc

        headers = {
            "X-API-Key": api_key,
            "Content-Type": "application/json",
        }
        body: dict[str, Any] = {
            "model": self._model,
            "state": state,
            "questions": questions,
        }

        last_error: Exception | None = None
        last_status: int | None = None
        last_body: str = ""

        for attempt in range(self._max_retries + 1):
            try:
                status, resp_headers, raw_text = self._http_post(
                    self._endpoint_url,
                    headers,
                    body,
                    self._timeout_seconds,
                )
            except Exception as exc:
                last_error = exc
                if attempt < self._max_retries:
                    self._sleep(min(2.0**attempt, 8.0))
                    continue
                duration_ms = max(0.0, (self._clock() - start) * 1000.0)
                raise self._classification_error(
                    message=f"Fastino GLiDE {failure_label} 요청에 실패했습니다: {exc}",
                    operation=operation,
                    state=state,
                    duration_ms=duration_ms,
                    exc=exc,
                ) from exc

            if 200 <= status < 300:
                duration_ms = max(0.0, (self._clock() - start) * 1000.0)
                try:
                    parsed = json.loads(raw_text)
                except json.JSONDecodeError as exc:
                    raise self._classification_error(
                        message=f"Fastino GLiDE가 올바르지 않은 JSON 응답을 반환했습니다: {exc}",
                        operation=operation,
                        state=state,
                        duration_ms=duration_ms,
                        exc=exc,
                    ) from exc
                if not isinstance(parsed, dict):
                    raise self._classification_error(
                        message="Fastino GLiDE가 JSON 객체가 아닌 응답을 반환했습니다.",
                        operation=operation,
                        state=state,
                        duration_ms=duration_ms,
                    )
                return parsed, duration_ms

            last_status = status
            last_body = raw_text
            if status in _RETRYABLE_STATUS_CODES and attempt < self._max_retries:
                backoff = _parse_retry_after(resp_headers, default_seconds=min(2.0**attempt, 8.0))
                self._sleep(backoff)
                continue
            break

        duration_ms = max(0.0, (self._clock() - start) * 1000.0)
        detail = f"HTTP {last_status}: {last_body[:300]}" if last_status is not None else str(last_error)
        raise self._classification_error(
            message=f"Fastino GLiDE {failure_label} 요청에 실패했습니다: {detail}",
            operation=operation,
            state=state,
            duration_ms=duration_ms,
            exc=last_error,
        )

    def choose_next_topic_with_diagnostics(
        self,
        *,
        available_topics: Sequence[QuestionTopic],
        criteria: SearchCriteria,
        candidate_count: int,
        last_user_text: str | None = None,
    ) -> TopicClassificationResult:
        """Select the best next topic alongside confidence and per-label probabilities."""
        if not available_topics:
            raise ValueError("available_topics must be non-empty.")

        criteria_map = {topic.value: TOPIC_DESCRIPTIONS[topic] for topic in available_topics}
        state = summarize_classifier_state(criteria, candidate_count, last_user_text)
        questions = {
            "next_topic": {
                "type": "choice",
                "instructions": NEXT_TOPIC_INSTRUCTIONS,
                "criteria": criteria_map,
            }
        }
        payload, duration_ms = self._invoke_glide(
            operation="choose_next_topic",
            failure_label="주제 분류",
            state=state,
            questions=questions,
        )
        input_tokens, output_tokens = _extract_usage_from_json(payload)

        try:
            answers = payload["answers"]
            if not isinstance(answers, Mapping):
                raise TypeError("answers must be a mapping")
            selected_value, choice_diag = _extract_choice_from_json(
                "next_topic",
                answers["next_topic"],
            )
        except (KeyError, TypeError) as exc:
            raise self._classification_error(
                message=f"Fastino GLiDE가 예상치 못한 응답 구조를 반환했습니다: {exc}",
                operation="choose_next_topic",
                state=state,
                duration_ms=duration_ms,
                exc=exc,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
            ) from exc

        choices = {"next_topic": choice_diag}
        allowed = {topic.value: topic for topic in available_topics}
        if selected_value not in allowed:
            raise self._classification_error(
                message=(
                    f"Fastino GLiDE가 허용된 주제 목록({sorted(allowed)})에 없는 "
                    f"주제 {selected_value!r}를 반환했습니다."
                ),
                operation="choose_next_topic",
                state=state,
                duration_ms=duration_ms,
                choices=choices,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
            )

        return TopicClassificationResult(
            topic=allowed[selected_value],
            diagnostics=ClassifierCallDiagnostics(
                operation="choose_next_topic",
                model=self._model,
                input_summary=state,
                choices=choices,
                duration_ms=duration_ms,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
            ),
        )

    def choose_next_topic(
        self,
        *,
        available_topics: Sequence[QuestionTopic],
        criteria: SearchCriteria,
        candidate_count: int,
        last_user_text: str | None = None,
    ) -> QuestionTopic:
        """Select the best next unanswered topic via Fastino GLiDE."""
        return self.choose_next_topic_with_diagnostics(
            available_topics=available_topics,
            criteria=criteria,
            candidate_count=candidate_count,
            last_user_text=last_user_text,
        ).topic

    def choose_relaxation_with_diagnostics(
        self,
        *,
        available_actions: Sequence[RelaxationAction],
        criteria: SearchCriteria,
        candidate_count: int,
        last_user_text: str | None = None,
    ) -> RelaxationClassificationResult:
        """Select the best ``RelaxationAction`` and ``RelaxationMode`` via Fastino GLiDE."""
        if not available_actions:
            raise ValueError("available_actions must be non-empty.")

        action_criteria = {
            action.value: RELAXATION_ACTION_DESCRIPTIONS[action] for action in available_actions
        }
        mode_criteria = {
            mode.value: RELAXATION_MODE_DESCRIPTIONS[mode] for mode in RelaxationMode
        }
        state = summarize_classifier_state(criteria, candidate_count, last_user_text)
        questions = {
            "relaxation_action": {
                "type": "choice",
                "instructions": RELAXATION_ACTION_INSTRUCTIONS,
                "criteria": action_criteria,
            },
            "relaxation_mode": {
                "type": "choice",
                "instructions": RELAXATION_MODE_INSTRUCTIONS,
                "criteria": mode_criteria,
            },
        }
        payload, duration_ms = self._invoke_glide(
            operation="choose_relaxation",
            failure_label="조건 완화 분류",
            state=state,
            questions=questions,
        )
        input_tokens, output_tokens = _extract_usage_from_json(payload)

        try:
            answers = payload["answers"]
            if not isinstance(answers, Mapping):
                raise TypeError("answers must be a mapping")
            selected_action, action_diag = _extract_choice_from_json(
                "relaxation_action",
                answers["relaxation_action"],
            )
            selected_mode, mode_diag = _extract_choice_from_json(
                "relaxation_mode",
                answers["relaxation_mode"],
            )
        except (KeyError, TypeError) as exc:
            raise self._classification_error(
                message=f"Fastino GLiDE가 예상치 못한 조건 완화 응답 구조를 반환했습니다: {exc}",
                operation="choose_relaxation",
                state=state,
                duration_ms=duration_ms,
                exc=exc,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
            ) from exc

        choices = {
            "relaxation_action": action_diag,
            "relaxation_mode": mode_diag,
        }
        allowed_actions = {action.value: action for action in available_actions}
        if selected_action not in allowed_actions:
            raise self._classification_error(
                message=(
                    f"Fastino GLiDE가 허용된 완화 작업 목록({sorted(allowed_actions)})에 없는 "
                    f"작업 {selected_action!r}를 반환했습니다."
                ),
                operation="choose_relaxation",
                state=state,
                duration_ms=duration_ms,
                choices=choices,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
            )

        allowed_modes = {mode.value: mode for mode in RelaxationMode}
        if selected_mode not in allowed_modes:
            raise self._classification_error(
                message=(
                    f"Fastino GLiDE가 유효한 완화 방식 목록({sorted(allowed_modes)})에 없는 "
                    f"방식 {selected_mode!r}를 반환했습니다."
                ),
                operation="choose_relaxation",
                state=state,
                duration_ms=duration_ms,
                choices=choices,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
            )

        return RelaxationClassificationResult(
            decision=RelaxationDecision(
                action=allowed_actions[selected_action],
                mode=allowed_modes[selected_mode],
            ),
            diagnostics=ClassifierCallDiagnostics(
                operation="choose_relaxation",
                model=self._model,
                input_summary=state,
                choices=choices,
                duration_ms=duration_ms,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
            ),
        )

    def choose_relaxation(
        self,
        *,
        available_actions: Sequence[RelaxationAction],
        criteria: SearchCriteria,
        candidate_count: int,
        last_user_text: str | None = None,
    ) -> RelaxationDecision:
        """Select the best ``RelaxationAction`` and ``RelaxationMode`` via Fastino GLiDE."""
        return self.choose_relaxation_with_diagnostics(
            available_actions=available_actions,
            criteria=criteria,
            candidate_count=candidate_count,
            last_user_text=last_user_text,
        ).decision
