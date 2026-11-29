"""Gemini Flash adapter implementing the ``LLMClient`` port."""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from typing import Any

from dotenv import load_dotenv
from google import genai
from google.genai import types as genai_types
from pydantic import BaseModel, Field, ValidationError

from optihome.domain import (
    CommuteConstraint,
    ConstraintUpdate,
    Deal,
    HousingType,
    Priority,
    QuestionTopic,
    SearchCriteria,
    SearchOutcome,
    TransportMode,
)
from optihome.ports import LLMError

DEFAULT_GEMINI_MODEL: str = "gemini-3.8-flash"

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
  - destination_query should be a geocodable Korean road or jibun address or well-known Seoul/Korean place name.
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
- Match the user's language (English or Korean) based on their last message; default to English if none.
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


def _serialize_criteria(criteria: SearchCriteria) -> dict[str, Any]:
    return {
        "commute_constraints": [
            {
                "label": c.label,
                "destination_query": c.destination_query,
                "max_travel_minutes": c.max_travel_minutes,
                "priority": c.priority.value,
                "transport_mode": c.transport_mode.value,
            }
            for c in criteria.commute_constraints
        ],
        "budget": {
            "max_sale_manwon": criteria.budget.max_sale,
            "max_deposit_manwon": criteria.budget.max_deposit,
            "max_monthly_rent_manwon": criteria.budget.max_monthly_rent,
        },
        "housing_types": [h.value for h in criteria.housing_types]
        if criteria.housing_types is not None
        else None,
        "deals": [d.value for d in criteria.deals] if criteria.deals is not None else None,
        "min_floor_space_m2": criteria.min_floor_space,
    }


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
    """``LLMClient`` backed by Google Gemini Flash (``google-genai``)."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        model: str = DEFAULT_GEMINI_MODEL,
        client_factory: Callable[[], Any] | None = None,
    ) -> None:
        if api_key is None and client_factory is None:
            load_dotenv()
        self._api_key = api_key if api_key is not None else os.environ.get("GEMINI_API_KEY", "")
        self._model = model
        self._client_factory = client_factory

    def _get_client(self) -> Any:
        if self._client_factory is not None:
            return self._client_factory()
        if not self._api_key:
            raise LLMError("Missing Gemini API key (GEMINI_API_KEY).")
        return genai.Client(api_key=self._api_key)

    def parse_constraints(
        self,
        user_text: str,
        *,
        current_criteria: SearchCriteria,
        current_topic: QuestionTopic | None,
    ) -> ConstraintUpdate:
        """Extract structured constraint updates from ``user_text`` using Gemini Flash."""
        client = self._get_client()
        context = {
            "current_topic": current_topic.value if current_topic is not None else None,
            "current_criteria": _serialize_criteria(current_criteria),
            "user_reply": user_text,
        }
        try:
            response = client.models.generate_content(
                model=self._model,
                contents=json.dumps(context, ensure_ascii=False),
                config=genai_types.GenerateContentConfig(
                    system_instruction=_PARSE_SYSTEM_INSTRUCTION,
                    response_mime_type="application/json",
                    response_schema=_ConstraintUpdateSchema,
                    temperature=0.0,
                ),
            )
        except Exception as exc:
            raise LLMError(f"Gemini constraint parsing failed: {exc}") from exc

        raw_text = (getattr(response, "text", None) or "").strip()
        if not raw_text:
            raise LLMError("Gemini returned an empty constraint parsing response.")

        try:
            parsed = _ConstraintUpdateSchema.model_validate_json(raw_text)
        except ValidationError as exc:
            raise LLMError(f"Gemini returned invalid constraint JSON: {exc}") from exc

        return _schema_to_domain(parsed)

    def generate_prompt(
        self,
        *,
        topic: QuestionTopic | None,
        outcome: SearchOutcome | None,
        criteria: SearchCriteria,
        candidate_count: int | None,
        last_user_text: str | None = None,
    ) -> str:
        """Generate a focused single-step wizard prompt for the next turn via Gemini Flash."""
        client = self._get_client()
        payload = {
            "next_topic": topic.value if topic is not None else None,
            "search_outcome": outcome.value if outcome is not None else None,
            "candidate_count": candidate_count,
            "active_criteria": _serialize_criteria(criteria),
            "last_user_text": last_user_text,
        }
        try:
            response = client.models.generate_content(
                model=self._model,
                contents=json.dumps(payload, ensure_ascii=False),
                config=genai_types.GenerateContentConfig(
                    system_instruction=_PROMPT_SYSTEM_INSTRUCTION,
                    temperature=0.3,
                ),
            )
        except Exception as exc:
            raise LLMError(f"Gemini prompt generation failed: {exc}") from exc

        text = (getattr(response, "text", None) or "").strip()
        if not text:
            raise LLMError("Gemini returned an empty wizard prompt.")
        return text
