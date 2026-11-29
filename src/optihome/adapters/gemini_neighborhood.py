"""Gemini adapter implementing the ``NeighborhoodAssessor`` port."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from pydantic import BaseModel, Field

from optihome.adapters._gemini import DEFAULT_GEMINI_MODEL, GeminiClient, GeminiError
from optihome.domain import (
    AssessmentDiagnostics,
    Candidate,
    DroppedFieldDiagnostic,
    ErrorDiagnostics,
    NeighborhoodAssessment,
    NeighborhoodAssessmentStatus,
    SearchCriteria,
)
from optihome.ports import NeighborhoodAssessmentError, NeighborhoodAssessmentResult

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


def _collect_non_blank(
    items: Sequence[str],
    *,
    field_name: str,
    dropped: list[DroppedFieldDiagnostic],
) -> tuple[str, ...]:
    kept: list[str] = []
    for idx, item in enumerate(items):
        cleaned = item.strip()
        if cleaned:
            kept.append(cleaned)
        else:
            dropped.append(
                DroppedFieldDiagnostic(
                    field=f"{field_name}[{idx}]",
                    raw_value=item,
                    reason="blank_item",
                )
            )
    return tuple(kept)


def _with_assessment_diagnostics(
    exc: NeighborhoodAssessmentError,
) -> NeighborhoodAssessmentError:
    if exc.diagnostics is not None:
        return exc
    cause = exc.__cause__
    if not isinstance(cause, GeminiError):
        return exc
    return NeighborhoodAssessmentError(
        str(exc),
        diagnostics=AssessmentDiagnostics(
            cache_hit=False,
            outcome=NeighborhoodAssessmentStatus.FAILED,
            model=cause.model,
            raw_text=cause.raw_text,
            duration_ms=cause.duration_ms,
            error=ErrorDiagnostics.from_exception(exc),
        ),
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

    @property
    def model(self) -> str:
        """Return the configured Gemini model identifier."""
        return self._gemini.model

    def assess_with_diagnostics(
        self,
        candidate: Candidate,
        *,
        criteria: SearchCriteria,
    ) -> NeighborhoodAssessmentResult:
        """Generate a ``NeighborhoodAssessment`` alongside raw output and dropped-field diagnostics."""
        try:
            response = self._gemini.generate_json(
                schema=_NeighborhoodAssessmentSchema,
                system_instruction=_ASSESSMENT_SYSTEM_INSTRUCTION,
                payload={"candidate": candidate, "user_criteria": criteria},
                operation="neighborhood assessment",
                temperature=0.2,
            )
        except NeighborhoodAssessmentError as exc:
            raise _with_assessment_diagnostics(exc) from exc.__cause__
        parsed = response.parsed
        summary = parsed.summary.strip()
        if not summary:
            msg = "Gemini returned a neighborhood assessment with an empty summary."
            gemini_err = GeminiError(
                msg,
                model=response.model,
                operation="neighborhood assessment",
                duration_ms=response.duration_ms,
                raw_text=response.raw_text,
                prompt_payload=response.prompt_payload,
            )
            diag = AssessmentDiagnostics(
                cache_hit=False,
                outcome=NeighborhoodAssessmentStatus.FAILED,
                model=response.model,
                raw_text=response.raw_text,
                duration_ms=response.duration_ms,
                error=ErrorDiagnostics.from_exception(gemini_err),
            )
            raise NeighborhoodAssessmentError(msg, diagnostics=diag) from gemini_err

        dropped: list[DroppedFieldDiagnostic] = []
        highlights = _collect_non_blank(
            parsed.highlights, field_name="highlights", dropped=dropped
        )
        concerns = _collect_non_blank(parsed.concerns, field_name="concerns", dropped=dropped)

        assessment = NeighborhoodAssessment(
            summary=summary,
            highlights=highlights,
            concerns=concerns,
        )
        return NeighborhoodAssessmentResult(
            assessment=assessment,
            diagnostics=AssessmentDiagnostics(
                cache_hit=False,
                outcome=NeighborhoodAssessmentStatus.READY,
                model=response.model,
                raw_text=response.raw_text,
                dropped_fields=tuple(dropped),
                duration_ms=response.duration_ms,
            ),
        )

    def assess(
        self,
        candidate: Candidate,
        *,
        criteria: SearchCriteria,
    ) -> NeighborhoodAssessment:
        """Generate a qualitative ``NeighborhoodAssessment`` for ``candidate`` via Gemini."""
        res = self.assess_with_diagnostics(candidate, criteria=criteria)
        assert res.assessment is not None
        return res.assessment
