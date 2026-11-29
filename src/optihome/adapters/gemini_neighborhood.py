"""Gemini adapter implementing the ``NeighborhoodAssessor`` port."""

from __future__ import annotations

import os
from collections.abc import Callable
from typing import Any

from dotenv import load_dotenv
from google import genai
from google.genai import types as genai_types
from pydantic import BaseModel, Field, ValidationError

from optihome.adapters.gemini_llm import DEFAULT_GEMINI_MODEL
from optihome.domain import (
    Candidate,
    NeighborhoodAssessment,
    SearchCriteria,
    canonical_json,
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
        if api_key is None and client_factory is None:
            load_dotenv()
        self._api_key = api_key if api_key is not None else os.environ.get("GEMINI_API_KEY", "")
        self._model = model
        self._client_factory = client_factory

    def _get_client(self) -> Any:
        if self._client_factory is not None:
            return self._client_factory()
        if not self._api_key:
            raise NeighborhoodAssessmentError("Missing Gemini API key (GEMINI_API_KEY).")
        return genai.Client(api_key=self._api_key)

    def assess(
        self,
        candidate: Candidate,
        *,
        criteria: SearchCriteria,
    ) -> NeighborhoodAssessment:
        """Generate a qualitative ``NeighborhoodAssessment`` for ``candidate`` via Gemini."""
        client = self._get_client()
        contents = canonical_json({"candidate": candidate, "user_criteria": criteria})
        try:
            response = client.models.generate_content(
                model=self._model,
                contents=contents,
                config=genai_types.GenerateContentConfig(
                    system_instruction=_ASSESSMENT_SYSTEM_INSTRUCTION,
                    response_mime_type="application/json",
                    response_schema=_NeighborhoodAssessmentSchema,
                    temperature=0.2,
                ),
            )
        except Exception as exc:
            raise NeighborhoodAssessmentError(
                f"Gemini neighborhood assessment failed: {exc}"
            ) from exc

        raw_text = (getattr(response, "text", None) or "").strip()
        if not raw_text:
            raise NeighborhoodAssessmentError(
                "Gemini returned an empty neighborhood assessment response."
            )

        try:
            parsed = _NeighborhoodAssessmentSchema.model_validate_json(raw_text)
        except ValidationError as exc:
            raise NeighborhoodAssessmentError(
                f"Gemini returned invalid neighborhood assessment JSON: {exc}"
            ) from exc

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
