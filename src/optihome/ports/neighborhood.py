"""Port interface for optional qualitative neighborhood assessment (Feature 4 seam)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from optihome.domain import (
    AssessmentDiagnostics,
    Candidate,
    NeighborhoodAssessment,
    SearchCriteria,
)


class NeighborhoodAssessmentError(RuntimeError):
    """Raised when a qualitative neighborhood assessment provider fails."""

    def __init__(
        self,
        message: str,
        *,
        diagnostics: AssessmentDiagnostics | None = None,
    ) -> None:
        super().__init__(message)
        self.diagnostics = diagnostics


@dataclass(frozen=True, slots=True)
class NeighborhoodAssessmentResult:
    """Qualitative neighborhood assessment paired with cache and model diagnostics."""

    assessment: NeighborhoodAssessment | None
    diagnostics: AssessmentDiagnostics


class NeighborhoodAssessor(Protocol):
    """Extension port for producing a qualitative neighborhood assessment for a selected Candidate."""

    def assess(
        self,
        candidate: Candidate,
        *,
        criteria: SearchCriteria,
    ) -> NeighborhoodAssessment | None:
        """Return a qualitative neighborhood assessment for ``candidate``, or ``None``."""
        ...


@runtime_checkable
class DiagnosticNeighborhoodAssessor(Protocol):
    """Extended ``NeighborhoodAssessor`` seam exposing cache hit/miss and model diagnostics."""

    def assess_with_diagnostics(
        self,
        candidate: Candidate,
        *,
        criteria: SearchCriteria,
    ) -> NeighborhoodAssessmentResult:
        """Return both the neighborhood assessment and diagnostic metadata."""
        ...
