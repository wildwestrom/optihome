"""Gemini adapter implementing the ``LLMClient`` port."""

from __future__ import annotations

import math
from collections.abc import Callable
from typing import Any, TypeVar

from pydantic import BaseModel, Field

from optihome.adapters._gemini import DEFAULT_GEMINI_MODEL, GeminiClient, GeminiError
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
    TransportMode,
)
from optihome.ports import LLMCallResult, LLMError

_PARSE_SYSTEM_INSTRUCTION = """You extract structured South Korean housing search constraints from a user's free-text reply.
Extract EVERY constraint mentioned in the user's message in a single JSON object.

Rules:
- Monetary values MUST be integers in manwon (만원, 10,000 KRW):
  - 1억 = 10000, 3.5억 / 3억 5천 = 35000, 5000만원 = 5000, 월세 80만원 = 80.
  - Sale purchase price -> budget_max_sale.
  - Jeonse deposit or Wolse deposit (보증금) -> budget_max_deposit.
  - Wolse monthly rent (월세) -> budget_max_monthly_rent.
- Floor space MUST be in square meters (m²). If the user gives pyeong (평), multiply by 3.3058.
- Commute constraints:
  - destination_query should prefer a Korean road or jibun address when explicitly provided, or a clear Seoul/Korean place name, subway station, or landmark (e.g., "Gangnam Station", "세종대학교", "서울특별시 강남구 테헤란로 152").
  - Default max_travel_minutes to 30 if the user mentions a destination without specifying a commute time.
  - Default priority to "required" for primary workplace/school/main destination, and "preferred" when the user says "nice to be near", "preferred", or "bonus".
  - Default transport_mode to "public_transport" unless driving, walking, or cycling is stated.
- Only populate fields that the user actually mentioned or clearly implied; leave unmentioned fields null/empty.
- Only set clear_* flags to true when the user explicitly removes a previously set constraint (e.g., "any housing type", "no size limit").
"""

_PROMPT_SYSTEM_INSTRUCTION = """You are OptiHome's concise guided housing-search wizard.
Write ONE focused, friendly, 1-2 sentence wizard prompt card (not a chat transcript).
- Do not list bulleted essays or repeat all constraints verbatim.
- Acknowledge progress briefly when helpful and ask a clear open-ended question for the requested topic.
- When search_outcome is "too_few" and relaxation is null: explain that results are sparse (including 0 results when required commutes do not overlap) and ask what areas the user is willing to compromise on (commute time, budget, housing type, deal type, or floor space).
- When relaxation is provided: clearly report which specific constraints were eased and how many additional candidates were found (plus the new total), and ask whether the user wants to accept the eased constraints or revert/lock specific constraints.
- Match the user's language (English or Korean) based on their last message; default to English if none.
"""

_RELAXATION_PARSE_SYSTEM_INSTRUCTION = """You interpret a user's open-ended reply during OptiHome's sparse-results constraint relaxation flow.
Return a single JSON object capturing:
- accept_relaxed: true if the user agrees to accept/keep the proposed or auto-applied relaxed constraints overall.
- revert_actions: relaxation actions from pending_relaxation that the user wants to undo/revert (e.g., "revert budget", "keep original commute", "don't broaden housing types").
- lock_actions: relaxation actions representing constraints the user refuses to compromise on / wants kept locked going forward (e.g., "budget is firm", "only apartments", "don't touch commute time").
- willing_actions: relaxation actions the user explicitly says they are willing to compromise on (e.g., "I can commute longer", "villas are fine too", "I can stretch my budget").
- constraint_update: any explicit concrete constraint values the user states (e.g., "make commute 45 minutes", "budget up to 6억", "at least 40m²"), using manwon for money and m² for area.

Valid RelaxationAction values:
- "expand_commute"
- "increase_budget"
- "broaden_housing_types"
- "broaden_deals"
- "lower_min_floor_space"

If the user rejects all proposed relaxations (e.g., "no, revert everything"), list all actions from pending_relaxation in revert_actions and set accept_relaxed to false.
"""


class _CommuteSchema(BaseModel):
    label: str = Field(description="Short label such as Work, Partner's Work, School, or Gym.")
    destination_query: str = Field(
        description="Geocodable address or place name in Korea (e.g. 서울특별시 강남구 테헤란로 152)."
    )
    max_travel_minutes: int = Field(default=30, ge=1, le=180)
    priority: Priority = Priority.REQUIRED
    transport_mode: TransportMode = TransportMode.PUBLIC_TRANSPORT


class _ConstraintUpdateSchema(BaseModel):
    commute_constraints: list[_CommuteSchema] = Field(default_factory=list)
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

    update = ConstraintUpdate(
        commute_constraints=tuple(commutes),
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
    )
    return update, tuple(dropped)


def _with_llm_diagnostics(exc: LLMError) -> LLMError:
    if exc.diagnostics is not None:
        return exc
    cause = exc.__cause__
    if not isinstance(cause, GeminiError):
        return exc
    return LLMError(
        str(exc),
        diagnostics=LLMCallDiagnostics(
            operation=cause.operation,
            model=cause.model,
            prompt_payload=cause.prompt_payload,
            raw_text=cause.raw_text,
            parsed_output=None,
            dropped_fields=(),
            duration_ms=cause.duration_ms,
            error=ErrorDiagnostics.from_exception(exc),
        ),
    )


class GeminiLLMClient:
    """``LLMClient`` backed by Google Gemini (``google-genai``)."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        model: str = DEFAULT_GEMINI_MODEL,
        client_factory: Callable[[], Any] | None = None,
    ) -> None:
        self._gemini = GeminiClient(
            api_key=api_key,
            model=model,
            client_factory=client_factory,
            error_factory=LLMError,
        )

    @property
    def model(self) -> str:
        """Return the configured Gemini model identifier."""
        return self._gemini.model

    def parse_constraints_with_diagnostics(
        self,
        user_text: str,
        *,
        current_criteria: SearchCriteria,
        current_topic: QuestionTopic | None,
    ) -> LLMCallResult[ConstraintUpdate]:
        """Extract structured constraint updates alongside raw model and dropped-field diagnostics."""
        try:
            response = self._gemini.generate_json(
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
        except LLMError as exc:
            raise _with_llm_diagnostics(exc) from exc.__cause__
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
            ),
        )

    def parse_constraints(
        self,
        user_text: str,
        *,
        current_criteria: SearchCriteria,
        current_topic: QuestionTopic | None,
    ) -> ConstraintUpdate:
        """Extract structured constraint updates from ``user_text`` using Gemini."""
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
            response = self._gemini.generate_json(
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
        except LLMError as exc:
            raise _with_llm_diagnostics(exc) from exc.__cause__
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
        """Parse an open-ended reply during sparse-result relaxation via Gemini."""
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
            response = self._gemini.generate_text(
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
        except LLMError as exc:
            raise _with_llm_diagnostics(exc) from exc.__cause__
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
        """Generate a focused single-step wizard prompt for the next turn via Gemini."""
        return self.generate_prompt_with_diagnostics(
            topic=topic,
            outcome=outcome,
            criteria=criteria,
            candidate_count=candidate_count,
            last_user_text=last_user_text,
            relaxation=relaxation,
        ).value
