"""Gemini adapter implementing the ``NeighborhoodAssessor`` port."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from pydantic import BaseModel, Field

from optihome.adapters._gemini import DEFAULT_GEMINI_MODEL, GeminiClient
from optihome.domain import (
    Candidate,
    NeighborhoodAssessment,
    SearchCriteria,
)
from optihome.ports import NeighborhoodAssessmentError

_ASSESSMENT_SYSTEM_INSTRUCTION = """You are OptiHome's South Korean neighborhood and housing trade-off analyst.
Given a selected housing candidate and the user's active search criteria, produce a concise, grounded qualitative neighborhood assessment in JSON.

Rules:
- Focus on practical neighborhood livability, transit/commute convenience relative to the user's destinations, daily amenities, residential atmosphere, and key trade-offs against the user's budget, housing type, deal type, and floor space preferences.
- Keep `summary` to 2-3 clear sentences.
- Provide 2-4 concise, specific `highlights` and 1-3 concise, honest `concerns`.
- If `precision_caveat` is non-null, acknowledge that the location is geocoded at an approximate level (dong or road) and avoid claiming exact building-level micro-details.
- Do not fabricate exact statistics, crime rates, or guaranteed future price movements.
- Write clear, helpful English (mentioning Korean district/dong/building names naturally where useful).
"""


class _NeighborhoodAssessmentSchema(BaseModel):
    summary: str = Field(
        description=(
            "Concise 2-3 sentence qualitative overview of the neighborhood and how "
            "this candidate fits the user's priorities."
        )
    )
    highlights: list[str] = Field(
        default_factory=list,
        description="2-4 concise neighborhood strengths or advantages for the user's criteria.",
    )
    concerns: list[str] = Field(
        default_factory=list,
        description="1-3 concise trade-offs, caveats, or potential drawbacks.",
    )


class GeminiNeighborhoodAssessor:
    """``NeighborhoodAssessor`` backed by Google Gemini (``google-genai``)."""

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
            error_factory=NeighborhoodAssessmentError,
        )

    def assess(
        self,
        candidate: Candidate,
        *,
        criteria: SearchCriteria,
    ) -> NeighborhoodAssessment:
        """Generate a qualitative ``NeighborhoodAssessment`` for ``candidate`` via Gemini."""
        response = self._gemini.generate_json(
            schema=_NeighborhoodAssessmentSchema,
            system_instruction=_ASSESSMENT_SYSTEM_INSTRUCTION,
            payload={"candidate": candidate, "user_criteria": criteria},
            operation="neighborhood assessment",
            temperature=0.2,
        )
        parsed = response.parsed
        summary = parsed.summary.strip()
        if not summary:
            raise NeighborhoodAssessmentError(
                "Gemini returned a neighborhood assessment with an empty summary."
            )

        highlights = tuple(item.strip() for item in parsed.highlights if item.strip())
        concerns = tuple(item.strip() for item in parsed.concerns if item.strip())
        return NeighborhoodAssessment(
            summary=summary,
            highlights=highlights,
            concerns=concerns,
        )
