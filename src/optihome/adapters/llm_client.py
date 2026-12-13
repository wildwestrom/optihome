"""Provider-agnostic ``LLMClient`` adapter backed by any ``GenerativeBackend``."""

from __future__ import annotations

import math
from typing import TypeVar

from pydantic import BaseModel, Field

from optihome.adapters._llm_backend import (
    GenerativeBackend,
    GenerativeBackendError,
)
from optihome.domain import (
    CommuteConstraint,
    ConstraintUpdate,
    Deal,
    DroppedFieldDiagnostic,
    ErrorDiagnostics,
    HousingType,
    LLMCallDiagnostics,
    Priority,
    QuestionTopic,
    RelaxationAction,
    RelaxationAttempt,
    RelaxationFeedback,
    SearchCriteria,
    SearchOutcome,
    SortCriterion,
    SortKind,
    TransportMode,
)
from optihome.ports import LLMCallResult, LLMError

_PARSE_SYSTEM_INSTRUCTION = """당신은 사용자의 자유 입력 답변에서 한국 주거 탐색 조건을 구조화하여 추출하는 도우미입니다.
사용자의 메시지에 언급된 모든 조건을 단일 JSON 객체로 추출하세요.

규칙:
- 금액은 반드시 만원 단위의 정수여야 합니다:
  - 1억 = 10000, 3.5억 / 3억 5천 = 35000, 5000만원 = 5000, 월세 80만원 = 80.
  - 매매가 -> budget_max_sale.
  - 전세 보증금 또는 월세 보증금 -> budget_max_deposit.
  - 월세 금액 -> budget_max_monthly_rent.
- 전용면적은 반드시 제곱미터(m²) 단위여야 합니다. 사용자가 평(평수)으로 입력하면 3.3058을 곱하세요.
- 주거 형태(housing_types):
  - 지원하는 값은 "apartment"(아파트), "villa"(연립·다세대/빌라), "officetel"(오피스텔) 3가지뿐입니다.
  - 단독주택·다가구주택은 지원하지 않으므로 절대 추출하지 마세요. 사용자가 단독·다가구만 요청한 경우 housing_types는 null로 두고, 다른 지원 유형과 함께 요청한 경우 지원되는 유형만 추출하세요.
- 통근 조건:
  - destination_query는 도로명 주소나 지번 주소가 명시된 경우 이를 우선하고, 그렇지 않으면 명확한 한국 장소명, 지하철역 또는 랜드마크(예: "강남역", "세종대학교", "서울특별시 강남구 테헤란로 152")를 사용하세요.
  - 사용자가 목적지만 언급하고 통근 시간을 말하지 않으면 max_travel_minutes의 기본값은 30으로 설정하세요.
  - 주된 직장·학교·핵심 목적지는 priority 기본값을 "required"로, "가까우면 좋겠다", "선호", "덤으로 좋겠다" 등 선택적 희망 사항이면 "preferred"로 설정하세요.
  - 자가용(운전), 도보, 자전거가 명시되지 않는 한 transport_mode 기본값은 "public_transport"로 설정하세요.
  - 기존 목적지에 추가로 다른 목적지(예: 배우자 직장, 두 번째 직장, 선호 장소)를 언급하면 replace_commute_targets는 비워 두고, 가급적 기존 목적지와 구분되는 라벨(예: "배우자 직장", "제2 직장", "헬스장")을 부여하세요.
  - 새 목적지를 추가하는 것이 아니라 기존 목적지의 위치/주소를 명시적으로 변경·대체하려는 경우(예: "강남역 직장을 판교역으로 바꿔줘")에만 replace_commute_targets에 대체될 기존 목적지의 label 또는 destination_query를 넣으세요.
- 사용자가 실제로 언급했거나 분명히 암시한 필드만 채우고, 언급하지 않은 필드는 null 또는 빈 값으로 두세요.
- clear_* 플래그는 사용자가 기존에 설정된 조건을 명시적으로 해제할 때만 true로 설정하세요 (예: "주거 형태 상관없음", "면적 제한 없음").
- 정렬 기준(sort_criterion):
  - 사용자가 검색 결과의 정렬 순서를 요청하거나 변경하려는 경우에만 채우고, 정렬 언급이 없으면 null로 두세요.
  - "기본 정렬", "추천순", "기본순" -> {"kind": "default", "destination_label": null}
  - "최소 통근시간", "통근 짧은 순", "가까운 순", "출퇴근 빠른 순" -> {"kind": "shortest_commute", "destination_label": null}
  - 특정 목적지 기준 최단 통근 정렬 요청(예: "배우자 직장 기준으로 가까운 순", "헬스장 가까운 순으로 정렬해줘") -> {"kind": "shortest_commute", "destination_label": "<current_criteria.commute_constraints의 일치하는 label>"}
  - "가격 낮은 순", "저렴한 순", "싼 순", "월세 싼 순" -> {"kind": "lowest_price", "destination_label": null}
  - "면적 넓은 순", "넓은 집 순", "평수 큰 순" -> {"kind": "largest_floor_space", "destination_label": null}
"""

_PROMPT_SYSTEM_INSTRUCTION = """당신은 OptiHome의 간결한 대화형 주거 탐색 마법사입니다.
대화록이 아니라, 핵심에 집중한 친절한 1~2문장의 마법사 안내 문구 하나만 작성하세요.
- 글머리 기호로 길게 나열하거나 모든 조건을 그대로 반복하지 마세요.
- 필요할 때 진행 상황을 짧게 짚어주고, 요청된 주제(next_topic)에 대해 자연스럽고 열린 질문을 하세요.
- search_outcome이 "too_few"이고 relaxation이 null일 때: 조건에 맞는 실시간 매물이 확인된 후보 단지가 부족함(필수 통근 권역이 겹치지 않거나 실시간 매물이 없는 단지가 제외되어 결과가 부족한 경우 포함)을 설명하고, 어떤 조건(통근 시간, 예산, 주거 형태, 거래 유형, 전용면적)을 양보·완화할 수 있는지 물어보세요.
- relaxation이 제공되었을 때: 어떤 구체적인 조건이 완화되었는지와 추가로 찾은 후보 매물 수(및 전체 후보 수)를 명확히 알리고, 완화된 조건을 그대로 수용할지 아니면 특정 조건을 되돌리거나 고정할지 물어보세요.
- OptiHome이 지원하는 주거 형태는 아파트, 연립·다세대, 오피스텔 3가지뿐입니다. 주거 형태를 안내하거나 질문할 때 단독·다가구는 언급하지 마세요.
- last_user_text에서 사용자가 단독주택 또는 다가구주택을 명시적으로 요청한 경우, 단독·다가구 주택은 지원하지 않음을 정중하게 안내하고 대신 아파트, 연립·다세대, 오피스텔 중 선호하는 주거 형태를 여쭤보세요.
- 사용자가 결과 정렬 기준 변경을 요청한 경우(active_criteria.sort_criterion 반영됨), 적용된 정렬 기준을 짧고 자연스럽게 확인해 주세요.
- 모든 응답은 반드시 자연스럽고 정중한 한국어(해요체)로 작성하세요.
"""

_RELAXATION_PARSE_SYSTEM_INSTRUCTION = """당신은 OptiHome의 매물 부족 시 조건 완화 흐름에서 사용자의 자유 입력 답변을 해석합니다.
다음 내용을 담은 단일 JSON 객체를 반환하세요:
- accept_relaxed: 사용자가 제안되거나 자동 적용된 완화 조건을 전반적으로 수용·유지하는 데 동의하면 true.
- revert_actions: 사용자가 되돌리기를 원하는 pending_relaxation 내 완화 작업 목록 (예: "예산은 원래대로", "통근 시간은 유지해줘", "주거 형태는 넓히지 마").
- lock_actions: 사용자가 타협을 거부하고 앞으로 고정해 두기를 원하는 조건의 완화 작업 목록 (예: "예산은 절대 못 늘려", "아파트만 볼래", "통근 시간은 건드리지 마").
- willing_actions: 사용자가 양보·완화할 의사가 있다고 명시적으로 밝힌 조건의 완화 작업 목록 (예: "통근 시간은 더 늘려도 돼", "빌라도 괜찮아", "예산은 조금 더 올릴 수 있어").
- constraint_update: 사용자가 명시적으로 말한 구체적인 조건 값 (예: "통근 시간 45분으로 해줘", "예산 6억까지", "최소 40m² 이상") 또는 정렬 기준 변경 요청(sort_criterion). 금액은 만원, 면적은 m² 단위를 사용하세요. housing_types는 지원하는 유형("apartment", "villa", "officetel")만 추출하고 단독·다가구는 제외하세요.

유효한 RelaxationAction 값:
- "expand_commute"
- "increase_budget"
- "broaden_housing_types"
- "broaden_deals"
- "lower_min_floor_space"

사용자가 제안된 모든 완화를 거부하면(예: "아니요, 전부 원래대로 되돌려주세요"), pending_relaxation의 모든 작업을 revert_actions에 넣고 accept_relaxed를 false로 설정하세요.
"""


class _CommuteSchema(BaseModel):
    label: str = Field(description="짧은 라벨 (예: 직장, 배우자 직장, 학교, 헬스장 등).")
    destination_query: str = Field(
        description="한국 내 지오코딩 가능한 주소 또는 장소명 (예: 서울특별시 강남구 테헤란로 152)."
    )
    max_travel_minutes: int = Field(default=30, ge=1, le=180)
    priority: Priority = Priority.REQUIRED
    transport_mode: TransportMode = TransportMode.PUBLIC_TRANSPORT


class _SortCriterionSchema(BaseModel):
    kind: SortKind = SortKind.DEFAULT
    destination_label: str | None = Field(
        default=None,
        description=(
            "kind가 'shortest_commute'일 때 특정 목적지 하나를 기준으로 정렬하도록 요청한 경우에만 "
            "해당 목적지의 기존 label을 기재합니다. 그 외에는 null로 둡니다."
        ),
    )


class _ConstraintUpdateSchema(BaseModel):
    commute_constraints: list[_CommuteSchema] = Field(default_factory=list)
    replace_commute_targets: list[str] = Field(
        default_factory=list,
        description=(
            "새 목적지 추가가 아니라 기존 통근 목적지의 주소를 명시적으로 대체할 때만, "
            "대체될 기존 목적지의 label 또는 destination_query 목록을 기재합니다."
        ),
    )
    budget_max_sale: int | None = None
    budget_max_deposit: int | None = None
    budget_max_monthly_rent: int | None = None
    housing_types: list[HousingType] | None = None
    deals: list[Deal] | None = None
    min_floor_space: float | None = None
    clear_budget_sale: bool = False
    clear_budget_deposit: bool = False
    clear_budget_monthly_rent: bool = False
    clear_housing_types: bool = False
    clear_deals: bool = False
    clear_min_floor_space: bool = False
    sort_criterion: _SortCriterionSchema | None = None
    clear_sort_criterion: bool = False
    include_short_term: bool | None = Field(
        default=None,
        description=(
            "사용자가 명시적으로 단기임대(단기 월세)를 원하거나 포함해 달라고 요청한 경우에만 true, "
            "단기임대를 제외해 달라고 명시한 경우 false로 설정하세요. 일반 월세 검색에서는 null로 둡니다."
        ),
    )
    include_partial_unit: bool | None = Field(
        default=None,
        description=(
            "사용자가 명시적으로 세대분리형·부분임대·쉐어하우스(분리세대 원룸 등)를 원하거나 포함해 달라고 "
            "요청한 경우에만 true, 제외해 달라고 명시한 경우 false로 설정하세요. 일반 임대 검색에서는 null로 둡니다."
        ),
    )


class _RelaxationFeedbackSchema(BaseModel):
    accept_relaxed: bool = False
    revert_actions: list[RelaxationAction] = Field(default_factory=list)
    lock_actions: list[RelaxationAction] = Field(default_factory=list)
    willing_actions: list[RelaxationAction] = Field(default_factory=list)
    constraint_update: _ConstraintUpdateSchema = Field(default_factory=_ConstraintUpdateSchema)


_NumT = TypeVar("_NumT", int, float)


def _positive_bound(
    value: _NumT | None,
    *,
    field_name: str,
    dropped: list[DroppedFieldDiagnostic],
) -> _NumT | None:
    if value is None:
        return None
    if isinstance(value, float) and not math.isfinite(value):
        dropped.append(
            DroppedFieldDiagnostic(
                field=field_name,
                raw_value=str(value),
                reason="non_finite_bound",
            )
        )
        return None
    if value <= 0:
        dropped.append(
            DroppedFieldDiagnostic(
                field=field_name,
                raw_value=value,
                reason="non_positive_bound",
            )
        )
        return None
    return value


def _schema_to_domain_with_diagnostics(
    parsed: _ConstraintUpdateSchema,
    *,
    prefix: str = "",
) -> tuple[ConstraintUpdate, tuple[DroppedFieldDiagnostic, ...]]:
    dropped: list[DroppedFieldDiagnostic] = []
    commutes: list[CommuteConstraint] = []
    for idx, c in enumerate(parsed.commute_constraints):
        if not c.destination_query.strip():
            dropped.append(
                DroppedFieldDiagnostic(
                    field=f"{prefix}commute_constraints[{idx}]",
                    raw_value=c.model_dump(mode="json"),
                    reason="blank_destination_query",
                )
            )
            continue
        commutes.append(
            CommuteConstraint(
                label=c.label.strip() or c.destination_query.strip(),
                destination_query=c.destination_query.strip(),
                max_travel_minutes=c.max_travel_minutes,
                priority=Priority(c.priority),
                transport_mode=TransportMode(c.transport_mode),
            )
        )

    max_sale = _positive_bound(
        parsed.budget_max_sale, field_name=f"{prefix}budget_max_sale", dropped=dropped
    )
    max_deposit = _positive_bound(
        parsed.budget_max_deposit, field_name=f"{prefix}budget_max_deposit", dropped=dropped
    )
    max_monthly_rent = _positive_bound(
        parsed.budget_max_monthly_rent,
        field_name=f"{prefix}budget_max_monthly_rent",
        dropped=dropped,
    )

    if parsed.housing_types is not None and not parsed.housing_types:
        dropped.append(
            DroppedFieldDiagnostic(
                field=f"{prefix}housing_types",
                raw_value=[],
                reason="empty_list",
            )
        )
    housing_types = (
        tuple(dict.fromkeys(HousingType(h) for h in parsed.housing_types))
        if parsed.housing_types
        else None
    )

    if parsed.deals is not None and not parsed.deals:
        dropped.append(
            DroppedFieldDiagnostic(
                field=f"{prefix}deals",
                raw_value=[],
                reason="empty_list",
            )
        )
    deals = (
        tuple(dict.fromkeys(Deal(d) for d in parsed.deals))
        if parsed.deals
        else None
    )

    min_floor = _positive_bound(
        parsed.min_floor_space, field_name=f"{prefix}min_floor_space", dropped=dropped
    )

    replace_commute_targets = tuple(
        dict.fromkeys(t.strip() for t in parsed.replace_commute_targets if t.strip())
    )

    sort_criterion: SortCriterion | None = None
    if parsed.sort_criterion is not None:
        raw_kind = SortKind(parsed.sort_criterion.kind)
        raw_dest = parsed.sort_criterion.destination_label
        cleaned_dest = raw_dest.strip() if raw_dest is not None and raw_dest.strip() else None
        if raw_kind is not SortKind.SHORTEST_COMMUTE and cleaned_dest is not None:
            dropped.append(
                DroppedFieldDiagnostic(
                    field=f"{prefix}sort_criterion.destination_label",
                    raw_value=cleaned_dest,
                    reason="destination_label_only_valid_for_shortest_commute",
                )
            )
            cleaned_dest = None
        sort_criterion = SortCriterion(kind=raw_kind, destination_label=cleaned_dest)

    update = ConstraintUpdate(
        commute_constraints=tuple(commutes),
        replace_commute_targets=replace_commute_targets,
        budget_max_sale=max_sale,
        budget_max_deposit=max_deposit,
        budget_max_monthly_rent=max_monthly_rent,
        housing_types=housing_types,
        deals=deals,
        min_floor_space=min_floor,
        clear_budget_sale=parsed.clear_budget_sale,
        clear_budget_deposit=parsed.clear_budget_deposit,
        clear_budget_monthly_rent=parsed.clear_budget_monthly_rent,
        clear_housing_types=parsed.clear_housing_types,
        clear_deals=parsed.clear_deals,
        clear_min_floor_space=parsed.clear_min_floor_space,
        sort_criterion=sort_criterion,
        clear_sort_criterion=parsed.clear_sort_criterion,
        include_short_term=parsed.include_short_term,
        include_partial_unit=parsed.include_partial_unit,
    )
    return update, tuple(dropped)


def _wrap_backend_error(exc: GenerativeBackendError) -> LLMError:
    err = LLMError(str(exc))
    err.__cause__ = exc
    return LLMError(
        str(exc),
        diagnostics=LLMCallDiagnostics(
            operation=exc.operation,
            model=exc.model,
            prompt_payload=exc.prompt_payload,
            raw_text=exc.raw_text,
            parsed_output=None,
            dropped_fields=(),
            duration_ms=exc.duration_ms,
            error=ErrorDiagnostics.from_exception(err),
            provider=exc.provider,
            attempted_models=exc.attempted_models,
            fallback_reason=exc.fallback_reason,
        ),
    )


class StructuredLLMClient:
    """Provider-agnostic ``LLMClient`` backed by any ``GenerativeBackend``."""

    def __init__(self, *, backend: GenerativeBackend) -> None:
        self._backend = backend

    @property
    def backend(self) -> GenerativeBackend:
        """Return the underlying generative backend."""
        return self._backend

    @property
    def provider(self) -> str:
        """Return the primary backend provider identifier."""
        return self._backend.provider

    @property
    def model(self) -> str:
        """Return the primary configured model identifier."""
        return self._backend.model

    def parse_constraints_with_diagnostics(
        self,
        user_text: str,
        *,
        current_criteria: SearchCriteria,
        current_topic: QuestionTopic | None,
    ) -> LLMCallResult[ConstraintUpdate]:
        """Extract structured constraint updates alongside raw model and dropped-field diagnostics."""
        try:
            response = self._backend.generate_json(
                schema=_ConstraintUpdateSchema,
                system_instruction=_PARSE_SYSTEM_INSTRUCTION,
                payload={
                    "current_topic": current_topic,
                    "current_criteria": current_criteria,
                    "user_reply": user_text,
                },
                operation="constraint parsing",
                temperature=0.0,
            )
        except GenerativeBackendError as exc:
            raise _wrap_backend_error(exc) from exc
        update, dropped = _schema_to_domain_with_diagnostics(response.parsed)
        return LLMCallResult(
            value=update,
            diagnostics=LLMCallDiagnostics(
                operation="constraint parsing",
                model=response.model,
                prompt_payload=response.prompt_payload,
                raw_text=response.raw_text,
                parsed_output=response.parsed.model_dump(mode="json"),
                dropped_fields=dropped,
                duration_ms=response.duration_ms,
                provider=response.provider,
                attempted_models=response.attempted_models,
                fallback_reason=response.fallback_reason,
            ),
        )

    def parse_constraints(
        self,
        user_text: str,
        *,
        current_criteria: SearchCriteria,
        current_topic: QuestionTopic | None,
    ) -> ConstraintUpdate:
        """Extract structured constraint updates from ``user_text``."""
        return self.parse_constraints_with_diagnostics(
            user_text,
            current_criteria=current_criteria,
            current_topic=current_topic,
        ).value

    def parse_relaxation_reply_with_diagnostics(
        self,
        user_text: str,
        *,
        current_criteria: SearchCriteria,
        pending_relaxation: RelaxationAttempt | None,
        locked_actions: frozenset[RelaxationAction],
    ) -> LLMCallResult[RelaxationFeedback]:
        """Parse an open-ended relaxation reply alongside raw model and dropped-field diagnostics."""
        try:
            response = self._backend.generate_json(
                schema=_RelaxationFeedbackSchema,
                system_instruction=_RELAXATION_PARSE_SYSTEM_INSTRUCTION,
                payload={
                    "current_criteria": current_criteria,
                    "pending_relaxation": pending_relaxation,
                    "locked_actions": locked_actions,
                    "user_reply": user_text,
                },
                operation="relaxation parsing",
                temperature=0.0,
            )
        except GenerativeBackendError as exc:
            raise _wrap_backend_error(exc) from exc
        parsed = response.parsed
        constraint_update, dropped = _schema_to_domain_with_diagnostics(
            parsed.constraint_update,
            prefix="constraint_update.",
        )
        feedback = RelaxationFeedback(
            accept_relaxed=parsed.accept_relaxed,
            revert_actions=tuple(dict.fromkeys(RelaxationAction(a) for a in parsed.revert_actions)),
            lock_actions=tuple(dict.fromkeys(RelaxationAction(a) for a in parsed.lock_actions)),
            willing_actions=tuple(dict.fromkeys(RelaxationAction(a) for a in parsed.willing_actions)),
            constraint_update=constraint_update,
        )
        return LLMCallResult(
            value=feedback,
            diagnostics=LLMCallDiagnostics(
                operation="relaxation parsing",
                model=response.model,
                prompt_payload=response.prompt_payload,
                raw_text=response.raw_text,
                parsed_output=parsed.model_dump(mode="json"),
                dropped_fields=dropped,
                duration_ms=response.duration_ms,
                provider=response.provider,
                attempted_models=response.attempted_models,
                fallback_reason=response.fallback_reason,
            ),
        )

    def parse_relaxation_reply(
        self,
        user_text: str,
        *,
        current_criteria: SearchCriteria,
        pending_relaxation: RelaxationAttempt | None,
        locked_actions: frozenset[RelaxationAction],
    ) -> RelaxationFeedback:
        """Parse an open-ended reply during sparse-result relaxation."""
        return self.parse_relaxation_reply_with_diagnostics(
            user_text,
            current_criteria=current_criteria,
            pending_relaxation=pending_relaxation,
            locked_actions=locked_actions,
        ).value

    def generate_prompt_with_diagnostics(
        self,
        *,
        topic: QuestionTopic | None,
        outcome: SearchOutcome | None,
        criteria: SearchCriteria,
        candidate_count: int | None,
        last_user_text: str | None = None,
        relaxation: RelaxationAttempt | None = None,
    ) -> LLMCallResult[str]:
        """Generate a focused single-step wizard prompt alongside raw model diagnostics."""
        try:
            response = self._backend.generate_text(
                system_instruction=_PROMPT_SYSTEM_INSTRUCTION,
                payload={
                    "next_topic": topic,
                    "search_outcome": outcome,
                    "candidate_count": candidate_count,
                    "active_criteria": criteria,
                    "last_user_text": last_user_text,
                    "relaxation": relaxation,
                },
                operation="prompt generation",
                temperature=0.3,
            )
        except GenerativeBackendError as exc:
            raise _wrap_backend_error(exc) from exc
        return LLMCallResult(
            value=response.text,
            diagnostics=LLMCallDiagnostics(
                operation="prompt generation",
                model=response.model,
                prompt_payload=response.prompt_payload,
                raw_text=response.raw_text,
                parsed_output=response.text,
                dropped_fields=(),
                duration_ms=response.duration_ms,
                provider=response.provider,
                attempted_models=response.attempted_models,
                fallback_reason=response.fallback_reason,
            ),
        )

    def generate_prompt(
        self,
        *,
        topic: QuestionTopic | None,
        outcome: SearchOutcome | None,
        criteria: SearchCriteria,
        candidate_count: int | None,
        last_user_text: str | None = None,
        relaxation: RelaxationAttempt | None = None,
    ) -> str:
        """Generate a focused single-step wizard prompt for the next turn."""
        return self.generate_prompt_with_diagnostics(
            topic=topic,
            outcome=outcome,
            criteria=criteria,
            candidate_count=candidate_count,
            last_user_text=last_user_text,
            relaxation=relaxation,
        ).value
