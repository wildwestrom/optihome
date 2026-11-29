"""Port interface for optional qualitative neighborhood assessment (Feature 4 seam)."""

from __future__ import annotations

from typing import Protocol

from optihome.domain import Candidate, NeighborhoodAssessment, SearchCriteria


class NeighborhoodAssessmentError(RuntimeError):
    """Raised when a qualitative neighborhood assessment provider fails."""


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
