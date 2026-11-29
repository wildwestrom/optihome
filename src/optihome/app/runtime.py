"""Single runtime composition module wiring OptiHome adapters, shared cache, and run lifecycle."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from types import TracebackType
from typing import Protocol, Self, TypeVar

from optihome.adapters import (
    DEFAULT_CACHE_PATH,
    CachedGeocoder,
    CachedIsochroneProvider,
    CachedNeighborhoodAssessor,
    FallbackGeocoder,
    GeminiLLMClient,
    GeminiNeighborhoodAssessor,
    HousingDBRepository,
    JevClassifier,
    NaverGeocoder,
    SqliteApiCache,
    TravelTimeGeocoder,
    TravelTimeIsochroneProvider,
)
from optihome.app._diagnostics import call_assessor
from optihome.app.relaxation import BackgroundRelaxationRunner
from optihome.app.search import SearchService
from optihome.app.wizard import WizardController, WizardState, generate_run_id
from optihome.domain import (
    AssessmentDiagnostics,
    CandidateInspection,
    CandidateKey,
    ClassifierCallDiagnostics,
    ErrorDiagnostics,
    LLMCallDiagnostics,
    NeighborhoodAssessmentState,
    NeighborhoodAssessmentStatus,
    RunContext,
    TurnDiagnostics,
)
from optihome.ports import (
    ClassificationError,
    Classifier,
    Geocoder,
    GeocodingError,
    HousingRepository,
    IsochroneError,
    IsochroneProvider,
    LLMClient,
    LLMError,
    NeighborhoodAssessmentError,
    NeighborhoodAssessor,
)


class _CacheBacked(Protocol):
    @property
    def cache(self) -> SqliteApiCache: ...


_RawT = TypeVar("_RawT")
_CachedT = TypeVar("_CachedT", bound=_CacheBacked)


def _bind_shared_cache(
    adapter: _RawT,
    *,
    cached_type: type[_CachedT],
    wrap: Callable[[_RawT, SqliteApiCache], _CachedT],
    shared_cache: SqliteApiCache,
) -> _CachedT:
    if isinstance(adapter, cached_type):
        if adapter.cache is not shared_cache:
            raise ValueError(
                f"{cached_type.__name__} must use the runtime's shared SqliteApiCache instance."
            )
        return adapter
    return wrap(adapter, shared_cache)


class OptiHomeRuntime:
    """Deep runtime composition module for OptiHome search, wizard, and neighborhood evaluation.

    Consolidates all concrete adapter construction, a single shared ``SqliteApiCache``
    instance across cached external ports, session ``run_id`` lifecycle (including
    reset on "Start over"), and background relaxation worker pool shutdown behind one
    interface usable by both Streamlit and headless integration tests.
    """

    def __init__(
        self,
        *,
        cache_path: str | Path | None = None,
        api_cache: SqliteApiCache | None = None,
        housing_db_path: str | Path | None = None,
        geocoder: Geocoder | None = None,
        isochrone_provider: IsochroneProvider | None = None,
        housing_repo: HousingRepository | None = None,
        llm: LLMClient | None = None,
        classifier: Classifier | None = None,
        neighborhood_assessor: NeighborhoodAssessor | None = None,
        max_relaxation_workers: int = 2,
        max_relaxation_steps: int = 2,
    ) -> None:
        self._api_cache = (
            api_cache
            if api_cache is not None
            else SqliteApiCache(cache_path if cache_path is not None else DEFAULT_CACHE_PATH)
        )

        raw_geocoder: Geocoder = (
            geocoder
            if geocoder is not None
            else FallbackGeocoder((NaverGeocoder(), TravelTimeGeocoder()))
        )
        self._geocoder: Geocoder = _bind_shared_cache(
            raw_geocoder,
            cached_type=CachedGeocoder,
            wrap=lambda inner, cache: CachedGeocoder(inner=inner, cache=cache),
            shared_cache=self._api_cache,
        )

        raw_isochrone: IsochroneProvider = (
            isochrone_provider
            if isochrone_provider is not None
            else TravelTimeIsochroneProvider()
        )
        self._isochrone_provider: IsochroneProvider = _bind_shared_cache(
            raw_isochrone,
            cached_type=CachedIsochroneProvider,
            wrap=lambda inner, cache: CachedIsochroneProvider(inner=inner, cache=cache),
            shared_cache=self._api_cache,
        )

        self._housing_repo: HousingRepository = (
            housing_repo
            if housing_repo is not None
            else HousingDBRepository(db_path=housing_db_path)
        )
        self._llm: LLMClient = llm if llm is not None else GeminiLLMClient()
        self._classifier: Classifier = classifier if classifier is not None else JevClassifier()

        raw_assessor: NeighborhoodAssessor = (
            neighborhood_assessor
            if neighborhood_assessor is not None
            else GeminiNeighborhoodAssessor()
        )
        self._neighborhood_assessor: NeighborhoodAssessor = _bind_shared_cache(
            raw_assessor,
            cached_type=CachedNeighborhoodAssessor,
            wrap=lambda inner, cache: CachedNeighborhoodAssessor(inner=inner, cache=cache),
            shared_cache=self._api_cache,
        )

        self._search_service = SearchService(
            geocoder=self._geocoder,
            isochrone_provider=self._isochrone_provider,
            housing_repo=self._housing_repo,
        )
        self._relaxation_runner = BackgroundRelaxationRunner(
            search_service=self._search_service,
            classifier=self._classifier,
            max_workers=max_relaxation_workers,
            max_steps=max_relaxation_steps,
        )
        self._wizard_controller = WizardController(
            search_service=self._search_service,
            llm=self._llm,
            classifier=self._classifier,
            relaxation_runner=self._relaxation_runner,
        )

    @property
    def api_cache(self) -> SqliteApiCache:
        """Return the single SQLite API cache shared across cached adapters."""
        return self._api_cache

    @property
    def geocoder(self) -> Geocoder:
        """Return the wired (cached) geocoder port."""
        return self._geocoder

    @property
    def isochrone_provider(self) -> IsochroneProvider:
        """Return the wired (cached) isochrone provider port."""
        return self._isochrone_provider

    @property
    def housing_repo(self) -> HousingRepository:
        """Return the wired housing transaction repository port."""
        return self._housing_repo

    @property
    def llm(self) -> LLMClient:
        """Return the wired LLM client port."""
        return self._llm

    @property
    def classifier(self) -> Classifier:
        """Return the wired classifier port."""
        return self._classifier

    @property
    def search_service(self) -> SearchService:
        """Return the wired ``Candidate`` search service."""
        return self._search_service

    @property
    def relaxation_runner(self) -> BackgroundRelaxationRunner:
        """Return the background constraint-relaxation runner."""
        return self._relaxation_runner

    @property
    def wizard_controller(self) -> WizardController:
        """Return the wired guided wizard controller."""
        return self._wizard_controller

    @property
    def neighborhood_assessor(self) -> NeighborhoodAssessor:
        """Return the wired (cached) qualitative neighborhood assessor."""
        return self._neighborhood_assessor

    def initial_state(self, *, run_id: str | None = None) -> WizardState:
        """Create the initial ``WizardState`` for a fresh session run."""
        return WizardController.initial_state(run_id=run_id)

    def reset_session(self, state: WizardState | None = None) -> WizardState:
        """Cancel any active relaxation on ``state`` and start a fresh session with a new ``run_id``."""
        if state is not None:
            self._wizard_controller.cancel_relaxation(state)
        new_id = generate_run_id()
        while state is not None and new_id == state.run_id:
            new_id = generate_run_id()
        return self.initial_state(run_id=new_id)

    def handle_reply(self, state: WizardState, user_text: str) -> WizardState:
        """Process one user reply within the current wizard session."""
        return self._wizard_controller.handle_reply(state, user_text)

    def capture_reply_error(self, state: WizardState, exc: BaseException) -> WizardState:
        """Preserve full exception type and traceback before formatting a UI error message."""
        run_context = RunContext(run_id=state.run_id, step_number=state.step_number)
        error_diag = ErrorDiagnostics.from_exception(exc, run_context=run_context)
        llm_calls: tuple[LLMCallDiagnostics, ...] = ()
        classifier_calls: tuple[ClassifierCallDiagnostics, ...] = ()
        if isinstance(exc, LLMError) and exc.diagnostics is not None:
            llm_calls = (replace(exc.diagnostics, error=error_diag),)
        elif isinstance(exc, ClassificationError) and exc.diagnostics is not None:
            classifier_calls = (replace(exc.diagnostics, error=error_diag),)

        turn_diag = (
            TurnDiagnostics(
                run_id=run_context.run_id,
                step_number=run_context.step_number,
                llm_calls=llm_calls,
                classifier_calls=classifier_calls,
            )
            if (llm_calls or classifier_calls)
            else state.turn_diagnostics
        )
        return replace(
            state,
            error_message=f"Could not process reply: {exc}",
            error_diagnostics=error_diag,
            turn_diagnostics=turn_diag,
        )

    def submit_reply(self, state: WizardState, user_text: str) -> WizardState:
        """Process a UI reply, preserving ``ErrorDiagnostics`` on recoverable failures."""
        try:
            return self.handle_reply(state, user_text)
        except (
            LLMError,
            ClassificationError,
            GeocodingError,
            IsochroneError,
            FileNotFoundError,
            ValueError,
        ) as exc:
            return self.capture_reply_error(state, exc)

    def poll_relaxation(self, state: WizardState) -> WizardState:
        """Poll any in-flight background relaxation job for ``state``."""
        return self._wizard_controller.poll_relaxation(state)

    def select_candidate(
        self,
        state: WizardState,
        selected_key: CandidateKey | None,
    ) -> WizardState:
        """Select a ``Candidate`` for inspection or clear the current selection."""
        return self._wizard_controller.select_candidate(state, selected_key)

    def inspect_candidate(self, state: WizardState) -> CandidateInspection | None:
        """Build the user-driven ``CandidateInspection`` view for the selected candidate."""
        return self._wizard_controller.inspect_candidate(state)

    def assess_neighborhood(self, state: WizardState) -> WizardState:
        """Produce a qualitative neighborhood assessment for the currently selected candidate."""
        candidate = WizardController.selected_candidate(state)
        if candidate is None:
            raise ValueError("No candidate is currently selected for neighborhood assessment.")

        run_context = RunContext(run_id=state.run_id, step_number=state.step_number)
        try:
            res = call_assessor(
                self._neighborhood_assessor,
                candidate,
                criteria=state.criteria,
                run_context=run_context,
            )
        except NeighborhoodAssessmentError as exc:
            error_diag = ErrorDiagnostics.from_exception(exc, run_context=run_context)
            next_assessment = NeighborhoodAssessmentState(
                status=NeighborhoodAssessmentStatus.FAILED,
                error=str(exc).strip() or type(exc).__name__,
            )
            assessment_diag = (
                replace(
                    exc.diagnostics,
                    outcome=NeighborhoodAssessmentStatus.FAILED,
                    error=error_diag,
                    run_id=run_context.run_id,
                    step_number=run_context.step_number,
                )
                if exc.diagnostics is not None
                else AssessmentDiagnostics(
                    cache_hit=False,
                    outcome=NeighborhoodAssessmentStatus.FAILED,
                    error=error_diag,
                    run_id=run_context.run_id,
                    step_number=run_context.step_number,
                )
            )
            return replace(
                state,
                neighborhood_assessment=next_assessment,
                assessment_diagnostics=assessment_diag,
                error_diagnostics=error_diag,
            )

        if res.assessment is None:
            next_assessment = NeighborhoodAssessmentState(
                status=NeighborhoodAssessmentStatus.UNAVAILABLE,
            )
        else:
            next_assessment = NeighborhoodAssessmentState(
                status=NeighborhoodAssessmentStatus.READY,
                assessment=res.assessment,
            )

        return replace(
            state,
            neighborhood_assessment=next_assessment,
            assessment_diagnostics=res.diagnostics,
            error_diagnostics=None,
        )

    def shutdown(self, *, wait: bool = True) -> None:
        """Cancel active relaxation jobs and close the background relaxation worker pool."""
        self._relaxation_runner.shutdown(wait=wait)

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        self.shutdown(wait=True)
