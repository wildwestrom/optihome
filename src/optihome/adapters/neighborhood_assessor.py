"""Provider-agnostic ``NeighborhoodAssessor`` adapter backed by any ``GenerativeBackend``."""

from __future__ import annotations

from collections.abc import Sequence

from pydantic import BaseModel, Field, field_validator

from optihome.adapters._llm_backend import (
    GenerativeBackend,
    GenerativeBackendError,
)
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

_ASSESSMENT_SYSTEM_INSTRUCTION = """당신은 OptiHome의 한국 주거지 및 주변 환경 분석가입니다.
선택된 후보 매물과 사용자의 현재 탐색 조건을 바탕으로, 근거 있는 간결한 정성적 주변 환경 분석을 JSON으로 작성하세요.

규칙:
- 실질적인 주거 편의성, 사용자의 목적지 기준 대중교통/통근 편의성, 생활 인프라, 주거 분위기, 그리고 사용자의 예산·주거 형태·거래 유형·전용면적 조건 대비 주요 장단점(트레이드오프)에 초점을 맞추세요.
- `summary`는 명확한 2~3문장으로 작성하세요.
- `highlights`는 간결하고 구체적인 장점 2~4개, `concerns`는 간결하고 솔직한 유의점/단점 1~3개로 작성하세요.
- `precision_caveat`이 null이 아닌 경우, 위치가 대략적인 수준(동 또는 도로명 단위)으로 지오코딩되었음을 명시하고 정확한 건물 단위의 세부 정보를 단정하지 마세요.
- 정확한 통계 수치, 범죄율, 향후 시세 상승 보장 등을 지어내지 마세요.
- 모든 자연어 출력(`summary`, `highlights`, `concerns`)은 이해하기 쉽고 정중한 한국어(해요체)로 작성하세요(구·동·단지명 등은 자연스럽게 포함).
"""


class _NeighborhoodAssessmentSchema(BaseModel):
    summary: str = Field(
        description=(
            "주변 환경과 이 후보 매물이 사용자의 우선순위에 얼마나 잘 맞는지 요약한 "
            "간결한 2~3문장의 정성적 개요 (자연스러운 한국어 해요체)."
        )
    )
    highlights: list[str] = Field(
        default_factory=list,
        description="사용자의 조건 기준으로 본 주변 환경의 간결한 장점 또는 강점 2~4가지 (자연스러운 한국어).",
    )
    concerns: list[str] = Field(
        default_factory=list,
        description="간결한 트레이드오프, 유의사항 또는 잠재적 단점 1~3가지 (자연스러운 한국어).",
    )

    @field_validator("summary")
    @classmethod
    def _validate_non_blank_summary(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("요약(summary)이 비어 있는 주변 환경 분석을 반환했습니다.")
        return cleaned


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


def _wrap_assessment_backend_error(
    exc: GenerativeBackendError,
) -> NeighborhoodAssessmentError:
    err = NeighborhoodAssessmentError(str(exc))
    err.__cause__ = exc
    return NeighborhoodAssessmentError(
        str(exc),
        diagnostics=AssessmentDiagnostics(
            cache_hit=False,
            outcome=NeighborhoodAssessmentStatus.FAILED,
            model=exc.model,
            raw_text=exc.raw_text,
            duration_ms=exc.duration_ms,
            error=ErrorDiagnostics.from_exception(err),
            provider=exc.provider,
            attempted_models=exc.attempted_models,
            fallback_reason=exc.fallback_reason,
        ),
    )


class LLMNeighborhoodAssessor:
    """Provider-agnostic ``NeighborhoodAssessor`` backed by any ``GenerativeBackend``."""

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

    def assess_with_diagnostics(
        self,
        candidate: Candidate,
        *,
        criteria: SearchCriteria,
    ) -> NeighborhoodAssessmentResult:
        """Generate a ``NeighborhoodAssessment`` alongside raw output and dropped-field diagnostics."""
        try:
            response = self._backend.generate_json(
                schema=_NeighborhoodAssessmentSchema,
                system_instruction=_ASSESSMENT_SYSTEM_INSTRUCTION,
                payload={"candidate": candidate, "user_criteria": criteria},
                operation="neighborhood assessment",
                temperature=0.2,
            )
        except GenerativeBackendError as exc:
            raise _wrap_assessment_backend_error(exc) from exc

        parsed = response.parsed
        dropped: list[DroppedFieldDiagnostic] = []
        highlights = _collect_non_blank(
            parsed.highlights, field_name="highlights", dropped=dropped
        )
        concerns = _collect_non_blank(parsed.concerns, field_name="concerns", dropped=dropped)

        assessment = NeighborhoodAssessment(
            summary=parsed.summary,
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
                provider=response.provider,
                attempted_models=response.attempted_models,
                fallback_reason=response.fallback_reason,
            ),
        )

    def assess(
        self,
        candidate: Candidate,
        *,
        criteria: SearchCriteria,
    ) -> NeighborhoodAssessment:
        """Generate a qualitative ``NeighborhoodAssessment`` for ``candidate``."""
        res = self.assess_with_diagnostics(candidate, criteria=criteria)
        assert res.assessment is not None
        return res.assessment
