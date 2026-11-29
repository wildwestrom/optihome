"""Gemini adapter implementing the ``LLMClient`` port."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from pydantic import BaseModel, Field

from optihome.adapters._gemini import DEFAULT_GEMINI_MODEL, GeminiClient
from optihome.domain import (
    CommuteConstraint,
    ConstraintUpdate,
    Deal,
    HousingType,
    Priority,
    QuestionTopic,
    RelaxationAction,
    RelaxationAttempt,
    RelaxationFeedback,
    SearchCriteria,
    SearchOutcome,
    TransportMode,
)
from optihome.ports import LLMError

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


def _schema_to_domain(parsed: _ConstraintUpdateSchema) -> ConstraintUpdate:
    commutes = tuple(
        CommuteConstraint(
            label=c.label.strip() or c.destination_query.strip(),
            destination_query=c.destination_query.strip(),
            max_travel_minutes=c.max_travel_minutes,
            priority=Priority(c.priority),
            transport_mode=TransportMode(c.transport_mode),
        )
        for c in parsed.commute_constraints
        if c.destination_query.strip()
    )
    housing_types = (
        tuple(dict.fromkeys(HousingType(h) for h in parsed.housing_types))
        if parsed.housing_types
        else None
    )
    deals = (
        tuple(dict.fromkeys(Deal(d) for d in parsed.deals))
        if parsed.deals
        else None
    )
    return ConstraintUpdate(
        commute_constraints=commutes,
        budget_max_sale=parsed.budget_max_sale if (parsed.budget_max_sale or 0) > 0 else None,
        budget_max_deposit=parsed.budget_max_deposit
        if (parsed.budget_max_deposit or 0) > 0
        else None,
        budget_max_monthly_rent=parsed.budget_max_monthly_rent
        if (parsed.budget_max_monthly_rent or 0) > 0
        else None,
        housing_types=housing_types,
        deals=deals,
        min_floor_space=parsed.min_floor_space
        if (parsed.min_floor_space is not None and parsed.min_floor_space > 0)
        else None,
        clear_budget_sale=parsed.clear_budget_sale,
        clear_budget_deposit=parsed.clear_budget_deposit,
        clear_budget_monthly_rent=parsed.clear_budget_monthly_rent,
        clear_housing_types=parsed.clear_housing_types,
        clear_deals=parsed.clear_deals,
        clear_min_floor_space=parsed.clear_min_floor_space,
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

    def parse_constraints(
        self,
        user_text: str,
        *,
        current_criteria: SearchCriteria,
        current_topic: QuestionTopic | None,
    ) -> ConstraintUpdate:
        """Extract structured constraint updates from ``user_text`` using Gemini."""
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
        return _schema_to_domain(response.parsed)

    def parse_relaxation_reply(
        self,
        user_text: str,
        *,
        current_criteria: SearchCriteria,
        pending_relaxation: RelaxationAttempt | None,
        locked_actions: frozenset[RelaxationAction],
    ) -> RelaxationFeedback:
        """Parse an open-ended reply during sparse-result relaxation via Gemini."""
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
        parsed = response.parsed
        return RelaxationFeedback(
            accept_relaxed=parsed.accept_relaxed,
            revert_actions=tuple(dict.fromkeys(RelaxationAction(a) for a in parsed.revert_actions)),
            lock_actions=tuple(dict.fromkeys(RelaxationAction(a) for a in parsed.lock_actions)),
            willing_actions=tuple(dict.fromkeys(RelaxationAction(a) for a in parsed.willing_actions)),
            constraint_update=_schema_to_domain(parsed.constraint_update),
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
        return response.text
