"""Single runtime composition module wiring OptiHome adapters, shared cache, and run lifecycle."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import replace
from pathlib import Path
from types import TracebackType
from typing import Protocol, Self, TypeVar

from optihome.adapters import (
    DEFAULT_CACHE_PATH,
    AnthropicClient,
    CachedGeocoder,
    CachedIsochroneProvider,
    CachedLiveListingProvider,
    CachedNeighborhoodAssessor,
    CachedTravelTimeProvider,
    FallbackGenerativeBackend,
    FallbackGeocoder,
    GeminiClient,
    GenerativeBackend,
    HousingDBRepository,
    JevClassifier,
    LLMNeighborhoodAssessor,
    NaverGeocoder,
    NaverLandListingProvider,
    SqliteApiCache,
    SqliteSessionStore,
    StructuredLLMClient,
    TravelTimeGeocoder,
    TravelTimeIsochroneProvider,
    TravelTimeTimeFilterProvider,
)
from optihome.app._diagnostics import (
    call_assessor,
    call_live_listing_provider,
    elapsed_ms,
)
from optihome.app.live_scan import BackgroundLiveScanRunner, LiveScanStatus
from optihome.app.relaxation import BackgroundRelaxationRunner
from optihome.app.run_logger import RunLogger, RunLogSink
from optihome.app.search import SearchService
from optihome.app.session import (
    SessionSerializationError,
    WizardSession,
    deserialize_wizard_state,
    generate_session_id,
    serialize_wizard_state,
)
from optihome.app.wizard import WizardController, WizardState, generate_run_id
from optihome.domain import (
    AssessmentDiagnostics,
    Candidate,
    CandidateInspection,
    CandidateKey,
    CandidateSelectionSource,
    ClassifierCallDiagnostics,
    ErrorDiagnostics,
    LiveCheckStatus,
    LiveListingDiagnostics,
    LiveListingFetchResult,
    LiveListingsState,
    LiveListingsStatus,
    LLMCallDiagnostics,
    NeighborhoodAssessmentState,
    NeighborhoodAssessmentStatus,
    RelaxationStatus,
    RunContext,
    SearchCriteria,
    SearchResult,
    SortCriterion,
    TurnDiagnostics,
    candidate_key,
    filter_live_listings,
)
from optihome.ports import (
    ClassificationError,
    Classifier,
    Geocoder,
    GeocodingError,
    HousingRepository,
    IsochroneError,
    IsochroneProvider,
    LiveListingError,
    LiveListingProvider,
    LLMClient,
    LLMError,
    NeighborhoodAssessmentError,
    NeighborhoodAssessor,
    SessionStore,
    SessionStoreError,
    TravelTimeProvider,
)


class _CacheBacked(Protocol):
    @property
    def cache(self) -> SqliteApiCache: ...


_RawT = TypeVar("_RawT")
_CachedT = TypeVar("_CachedT", bound=_CacheBacked)
_ReturnT = TypeVar("_ReturnT")

_RECOVERABLE_REPLY_ERRORS: tuple[type[Exception], ...] = (
    LLMError,
    ClassificationError,
    GeocodingError,
    IsochroneError,
    FileNotFoundError,
    ValueError,
)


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


def _live_listings_state_from_fetch(
    fetch: LiveListingFetchResult,
    *,
    criteria: SearchCriteria,
) -> LiveListingsState:
    if fetch.status is LiveListingsStatus.UNAVAILABLE:
        return LiveListingsState(
            status=LiveListingsStatus.UNAVAILABLE,
            listings=(),
            total_cached_count=0,
            fetched_at=fetch.fetched_at,
            cache_hit=fetch.cache_hit,
        )
    filtered = filter_live_listings(fetch.listings, criteria=criteria)
    return LiveListingsState(
        status=LiveListingsStatus.READY,
        listings=filtered,
        total_cached_count=len(fetch.listings),
        fetched_at=fetch.fetched_at,
        cache_hit=fetch.cache_hit,
    )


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
        session_db_path: str | Path | None = None,
        session_store: SessionStore | None = None,
        housing_db_path: str | Path | None = None,
        geocoder: Geocoder | None = None,
        isochrone_provider: IsochroneProvider | None = None,
        travel_time_provider: TravelTimeProvider | None = None,
        housing_repo: HousingRepository | None = None,
        llm_backend: GenerativeBackend | None = None,
        llm: LLMClient | None = None,
        classifier: Classifier | None = None,
        neighborhood_assessor: NeighborhoodAssessor | None = None,
        live_listing_provider: LiveListingProvider | None = None,
        max_relaxation_workers: int = 2,
        max_relaxation_steps: int = 2,
        log_dir: str | Path | None = None,
        log_sink: RunLogSink | None = None,
        run_logger: RunLogger | None = None,
        clock: Callable[[], float] = time.perf_counter,
    ) -> None:
        if run_logger is not None and (log_dir is not None or log_sink is not None):
            raise ValueError(
                "Pass either 'run_logger' or 'log_dir'/'log_sink' to OptiHomeRuntime, not both."
            )
        if session_store is not None and session_db_path is not None:
            raise ValueError(
                "Pass either 'session_store' or 'session_db_path' to OptiHomeRuntime, not both."
            )
        self._clock = clock
        self._run_logger = (
            run_logger
            if run_logger is not None
            else RunLogger(sink=log_sink, log_dir=log_dir)
        )
        self._runs_lock = threading.Lock()
        self._started_runs: set[str] = set()
        self._api_cache = (
            api_cache
            if api_cache is not None
            else SqliteApiCache(cache_path if cache_path is not None else DEFAULT_CACHE_PATH)
        )
        if session_store is not None:
            self._session_store: SessionStore = session_store
        elif session_db_path is not None:
            self._session_store = SqliteSessionStore(session_db_path)
        elif cache_path is not None or api_cache is not None:
            self._session_store = SqliteSessionStore(self._api_cache.db_path)
        else:
            self._session_store = SqliteSessionStore()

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

        raw_travel_time: TravelTimeProvider | None
        if travel_time_provider is not None:
            raw_travel_time = travel_time_provider
        elif isochrone_provider is None:
            raw_travel_time = TravelTimeTimeFilterProvider()
        else:
            raw_travel_time = None

        self._travel_time_provider: TravelTimeProvider | None = (
            _bind_shared_cache(
                raw_travel_time,
                cached_type=CachedTravelTimeProvider,
                wrap=lambda inner, cache: CachedTravelTimeProvider(inner=inner, cache=cache),
                shared_cache=self._api_cache,
            )
            if raw_travel_time is not None
            else None
        )

        self._housing_repo: HousingRepository = (
            housing_repo
            if housing_repo is not None
            else HousingDBRepository(db_path=housing_db_path)
        )
        if llm is None or neighborhood_assessor is None:
            shared_llm_backend: GenerativeBackend = (
                llm_backend
                if llm_backend is not None
                else FallbackGenerativeBackend((GeminiClient(), AnthropicClient()))
            )
            self._llm: LLMClient = (
                llm if llm is not None else StructuredLLMClient(backend=shared_llm_backend)
            )
            raw_assessor: NeighborhoodAssessor = (
                neighborhood_assessor
                if neighborhood_assessor is not None
                else LLMNeighborhoodAssessor(backend=shared_llm_backend)
            )
        else:
            self._llm = llm
            raw_assessor = neighborhood_assessor
        self._classifier: Classifier = classifier if classifier is not None else JevClassifier()
        self._neighborhood_assessor: NeighborhoodAssessor = _bind_shared_cache(
            raw_assessor,
            cached_type=CachedNeighborhoodAssessor,
            wrap=lambda inner, cache: CachedNeighborhoodAssessor(inner=inner, cache=cache),
            shared_cache=self._api_cache,
        )

        raw_live_listings: LiveListingProvider = (
            live_listing_provider
            if live_listing_provider is not None
            else NaverLandListingProvider()
        )
        self._live_listing_provider: LiveListingProvider = _bind_shared_cache(
            raw_live_listings,
            cached_type=CachedLiveListingProvider,
            wrap=lambda inner, cache: CachedLiveListingProvider(inner=inner, cache=cache),
            shared_cache=self._api_cache,
        )

        search_live_provider: LiveListingProvider | None = (
            self._live_listing_provider
            if (
                live_listing_provider is not None
                or (isochrone_provider is None and housing_repo is None)
            )
            else None
        )

        self._search_service = SearchService(
            geocoder=self._geocoder,
            isochrone_provider=self._isochrone_provider,
            housing_repo=self._housing_repo,
            travel_time_provider=self._travel_time_provider,
            live_listing_provider=search_live_provider,
            clock=self._clock,
            run_logger=self._run_logger,
        )
        self._relaxation_runner = BackgroundRelaxationRunner(
            search_service=self._search_service,
            classifier=self._classifier,
            max_workers=max_relaxation_workers,
            max_steps=max_relaxation_steps,
            clock=self._clock,
            run_logger=self._run_logger,
        )
        self._live_scan_runner: BackgroundLiveScanRunner | None = (
            BackgroundLiveScanRunner(
                provider=search_live_provider,
                clock=self._clock,
                run_logger=self._run_logger,
            )
            if search_live_provider is not None
            else None
        )
        self._wizard_controller = WizardController(
            search_service=self._search_service,
            llm=self._llm,
            classifier=self._classifier,
            relaxation_runner=self._relaxation_runner,
            live_scan_runner=self._live_scan_runner,
            run_logger=self._run_logger,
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
    def travel_time_provider(self) -> TravelTimeProvider | None:
        """Return the wired (cached) travel-time matrix provider port, if enabled."""
        return self._travel_time_provider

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

    @property
    def live_listing_provider(self) -> LiveListingProvider:
        """Return the wired (cached) live listing provider."""
        return self._live_listing_provider

    @property
    def run_logger(self) -> RunLogger:
        """Return the wired JSONL lifecycle and trace logger."""
        return self._run_logger

    @property
    def session_store(self) -> SessionStore:
        """Return the durable wizard session store."""
        return self._session_store

    @staticmethod
    def _mint_distinct_session_id(exclude: str | None = None) -> str:
        new_id = generate_session_id()
        while exclude is not None and new_id == exclude:
            new_id = generate_session_id()
        return new_id

    def load_session(self, session_id: str) -> WizardState | None:
        """Load and validate a persisted ``WizardState`` by ``session_id``, or return ``None``."""
        cleaned = session_id.strip()
        if not cleaned:
            return None
        try:
            raw = self._session_store.load(cleaned)
        except SessionStoreError:
            return None
        if raw is None:
            return None
        try:
            return deserialize_wizard_state(raw)
        except SessionSerializationError:
            return None

    def save_session(self, session_id: str, state: WizardState) -> None:
        """Persist serialized ``WizardState`` under ``session_id``."""
        self._session_store.save(session_id, serialize_wizard_state(state))

    def open_session(self, session_id: str | None = None) -> WizardSession:
        """Restore ``session_id`` from storage, or create and persist a fresh session on miss/corruption."""
        requested = session_id.strip() if session_id is not None else ""
        if requested:
            loaded = self.load_session(requested)
            if loaded is not None:
                resumed = self._wizard_controller.resume_live_scan_if_needed(loaded)
                return WizardSession(session_id=requested, state=resumed, restored=True)
        new_id = self._mint_distinct_session_id(requested or None)
        fresh_state = self.initial_state()
        self.save_session(new_id, fresh_state)
        return WizardSession(session_id=new_id, state=fresh_state, restored=False)

    def start_new_session(
        self,
        state: WizardState | None = None,
        *,
        previous_session_id: str | None = None,
    ) -> WizardSession:
        """Reset ``state``, mint a fresh ``session_id``, persist it, and return the new ``WizardSession``."""
        new_state = self.reset_session(state)
        new_id = self._mint_distinct_session_id(previous_session_id)
        self.save_session(new_id, new_state)
        return WizardSession(session_id=new_id, state=new_state, restored=False)

    def _log_run_started(
        self,
        state: WizardState,
        *,
        previous_run_id: str | None = None,
        only_if_unstarted: bool = False,
    ) -> None:
        with self._runs_lock:
            if only_if_unstarted and state.run_id in self._started_runs:
                return
            self._started_runs.add(state.run_id)
        payload: dict[str, object] = {
            "current_topic": state.current_topic,
            "initial_prompt": state.current_prompt,
            "criteria": state.criteria,
        }
        if previous_run_id is not None:
            payload["previous_run_id"] = previous_run_id
        self._run_logger.log(
            run_id=state.run_id,
            step=state.step_number,
            event="run_started",
            payload=payload,
            duration_ms=None,
        )

    def _ensure_run_started(self, state: WizardState) -> None:
        self._log_run_started(state, only_if_unstarted=True)

    def initial_state(self, *, run_id: str | None = None) -> WizardState:
        """Create the initial ``WizardState`` for a fresh session run."""
        state = WizardController.initial_state(run_id=run_id)
        self._log_run_started(state)
        return state

    def reset_session(self, state: WizardState | None = None) -> WizardState:
        """Cancel any active relaxation on ``state`` and start a fresh session with a new ``run_id``."""
        if state is not None:
            self._ensure_run_started(state)

            def _cancel_active_jobs() -> None:
                self._wizard_controller.cancel_relaxation(state)
                self._wizard_controller.cancel_live_scan(state)

            self._call_logged(
                state,
                "reset_session",
                _cancel_active_jobs,
            )
        new_id = generate_run_id()
        while state is not None and new_id == state.run_id:
            new_id = generate_run_id()
        new_state = WizardController.initial_state(run_id=new_id)
        if state is not None:
            self._run_logger.log(
                run_id=state.run_id,
                step=state.step_number,
                event="run_reset",
                payload={
                    "new_run_id": new_state.run_id,
                    "previous_step": state.step_number,
                    "had_running_relaxation": state.relaxation_status is RelaxationStatus.RUNNING,
                    "criteria": state.criteria,
                    "resolved_outcome": state.resolved_outcome,
                },
                duration_ms=None,
            )
            self._run_logger.close_run(state.run_id)
        self._log_run_started(
            new_state,
            previous_run_id=state.run_id if state is not None else None,
        )
        return new_state

    def _elapsed_ms(self, start: float) -> float:
        return elapsed_ms(start, self._clock)

    def _log_unhandled_exception(
        self,
        state: WizardState,
        exc: BaseException,
        *,
        operation: str,
        duration_ms: float | None = None,
        extra: Mapping[str, object] | None = None,
    ) -> None:
        run_context = RunContext(run_id=state.run_id, step_number=state.step_number)
        error_diag = ErrorDiagnostics.from_exception(exc, run_context=run_context)
        self._run_logger.log_error(
            run_id=state.run_id,
            step=state.step_number,
            error=error_diag,
            operation=operation,
            handled=False,
            duration_ms=duration_ms,
            extra=extra,
        )

    def _call_logged(
        self,
        state: WizardState,
        operation: str,
        fn: Callable[[], _ReturnT],
    ) -> _ReturnT:
        start = self._clock()
        try:
            return fn()
        except Exception as exc:
            self._ensure_run_started(state)
            self._log_unhandled_exception(
                state,
                exc,
                operation=operation,
                duration_ms=self._elapsed_ms(start),
            )
            raise

    def _log_turn_completed(
        self,
        *,
        pre_state: WizardState,
        next_state: WizardState,
        user_text: str,
        duration_ms: float,
    ) -> None:
        self._run_logger.log(
            run_id=next_state.run_id,
            step=pre_state.step_number,
            event="turn_completed",
            duration_ms=duration_ms,
            payload={
                "status": "error" if next_state.error_message is not None else "ok",
                "user_text": user_text,
                "criteria": next_state.criteria,
                "search_outcome": (
                    next_state.last_result.outcome if next_state.last_result is not None else None
                ),
                "resolved_outcome": next_state.resolved_outcome,
                "assistant_prompt": next_state.current_prompt,
                "current_topic": next_state.current_topic,
                "answered_topics": next_state.answered_topics,
                "candidate_count": (
                    len(next_state.last_result.candidates)
                    if next_state.last_result is not None
                    else None
                ),
                "next_step": next_state.step_number,
                "relaxation_status": next_state.relaxation_status,
                "error_message": next_state.error_message,
            },
        )

    def _execute_turn(
        self,
        state: WizardState,
        user_text: str,
        *,
        catch_recoverable: bool,
    ) -> WizardState:
        self._ensure_run_started(state)
        self._run_logger.log(
            run_id=state.run_id,
            step=state.step_number,
            event="turn_started",
            payload={
                "user_text": user_text,
                "current_topic": state.current_topic,
                "criteria": state.criteria,
                "resolved_outcome": state.resolved_outcome,
            },
            duration_ms=None,
        )
        start = self._clock()
        try:
            next_state = self._wizard_controller.handle_reply(state, user_text)
        except Exception as exc:
            duration_ms = self._elapsed_ms(start)
            if catch_recoverable and isinstance(exc, _RECOVERABLE_REPLY_ERRORS):
                next_state = self._build_reply_error_state(state, exc)
            else:
                self._log_unhandled_exception(
                    state,
                    exc,
                    operation="wizard_turn",
                    duration_ms=duration_ms,
                    extra={"user_text": user_text},
                )
                raise
        else:
            duration_ms = self._elapsed_ms(start)

        if next_state.error_diagnostics is not None:
            self._run_logger.log_error(
                run_id=next_state.run_id,
                step=state.step_number,
                error=next_state.error_diagnostics,
                operation="wizard_turn",
                handled=True,
                duration_ms=duration_ms,
                extra={"user_text": user_text},
            )
        self._log_turn_completed(
            pre_state=state,
            next_state=next_state,
            user_text=user_text,
            duration_ms=duration_ms,
        )
        return self._sync_cached_live_listings(next_state)

    def handle_reply(self, state: WizardState, user_text: str) -> WizardState:
        """Process one user reply within the current wizard session."""
        return self._execute_turn(state, user_text, catch_recoverable=False)

    @staticmethod
    def _build_reply_error_state(state: WizardState, exc: BaseException) -> WizardState:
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
            error_message=f"답변을 처리하지 못했어요: {exc}",
            error_diagnostics=error_diag,
            turn_diagnostics=turn_diag,
        )

    def capture_reply_error(self, state: WizardState, exc: BaseException) -> WizardState:
        """Preserve full exception type and traceback before formatting a UI error message."""
        self._ensure_run_started(state)
        error_state = self._build_reply_error_state(state, exc)
        if error_state.error_diagnostics is not None:
            self._run_logger.log_error(
                run_id=state.run_id,
                step=state.step_number,
                error=error_state.error_diagnostics,
                operation="capture_reply_error",
                handled=True,
            )
        return error_state

    def submit_reply(self, state: WizardState, user_text: str) -> WizardState:
        """Process a UI reply, preserving ``ErrorDiagnostics`` on recoverable failures."""
        return self._execute_turn(state, user_text, catch_recoverable=True)

    def poll_relaxation(self, state: WizardState) -> WizardState:
        """Poll any in-flight background relaxation job for ``state``."""
        if state.relaxation_status is not RelaxationStatus.RUNNING or state.relaxation_job_id is None:
            return state
        self._ensure_run_started(state)
        polled = self._call_logged(
            state,
            "poll_relaxation",
            lambda: self._wizard_controller.poll_relaxation(state),
        )
        if polled is not state and polled.relaxation_error_diagnostics is not None:
            err_diag = polled.relaxation_error_diagnostics
            relax_duration = (
                polled.relaxation_diagnostics.duration_ms
                if polled.relaxation_diagnostics is not None
                else None
            )
            self._run_logger.log_error(
                run_id=err_diag.run_id if err_diag.run_id is not None else state.run_id,
                step=err_diag.step_number if err_diag.step_number is not None else state.step_number,
                error=err_diag,
                operation="poll_relaxation",
                handled=True,
                duration_ms=relax_duration,
            )
        if polled is not state:
            polled = self._sync_cached_live_listings(polled)
        return polled

    @staticmethod
    def needs_on_demand_live_fetch(state: WizardState) -> tuple[bool, bool]:
        """Return ``(should_fetch, force_refresh)`` for the currently selected candidate."""
        if (
            state.selected_candidate_key is None
            or state.last_result is None
            or state.last_result.live_verification is None
        ):
            return False, False
        verified_keys = {
            candidate_key(c) for c in state.last_result.live_verification.verified
        }
        if state.selected_candidate_key in verified_keys:
            return False, False
        force_refresh = state.live_listings.status is LiveListingsStatus.FAILED
        return True, force_refresh

    def poll_live_scan(self, state: WizardState) -> WizardState:
        """Poll any in-flight background live-listing scan for ``state``."""
        if state.live_scan_status is not LiveScanStatus.RUNNING or state.live_scan_job_id is None:
            return state
        self._ensure_run_started(state)
        polled = self._call_logged(
            state,
            "poll_live_scan",
            lambda: self._wizard_controller.poll_live_scan(state),
        )
        if polled is not state:
            polled = self._sync_cached_live_listings(polled)
        return polled

    def _sync_cached_live_listings(
        self,
        state: WizardState,
        *,
        candidate: Candidate | None = None,
    ) -> WizardState:
        """Populate ``state.live_listings`` from pre-loaded results or cache without scraping."""
        if state.selected_candidate_key is None or (
            state.live_listings.status is not LiveListingsStatus.IDLE
        ):
            return state
        if state.last_result is not None:
            prefetched = state.last_result.live_listings_by_candidate.get(
                state.selected_candidate_key
            )
            if prefetched is not None and prefetched.status is not LiveListingsStatus.IDLE:
                return replace(state, live_listings=prefetched)
        target = candidate if candidate is not None else WizardController.selected_candidate(state)
        if target is None:
            return state
        cached = self._live_listing_provider.get_cached_listings(target)
        if cached is None:
            return state
        return replace(
            state,
            live_listings=_live_listings_state_from_fetch(cached, criteria=state.criteria),
        )

    def select_candidate(
        self,
        state: WizardState,
        selected_key: CandidateKey | None,
        *,
        source: CandidateSelectionSource | None = None,
    ) -> WizardState:
        """Select a ``Candidate`` for inspection or clear the current selection."""
        self._ensure_run_started(state)
        next_state = self._call_logged(
            state,
            "select_candidate",
            lambda: self._wizard_controller.select_candidate(state, selected_key),
        )
        if next_state is not state and selected_key is not None:
            candidates = next_state.last_result.candidates if next_state.last_result is not None else ()
            match = next(
                (
                    (idx, item)
                    for idx, item in enumerate(candidates, start=1)
                    if candidate_key(item) == selected_key
                ),
                None,
            )
            if match is not None:
                rank, candidate = match
                next_state = self._sync_cached_live_listings(next_state, candidate=candidate)
                self._run_logger.log(
                    run_id=state.run_id,
                    step=state.step_number,
                    event="candidate_selected",
                    payload={
                        "candidate_key": selected_key,
                        "candidate": candidate,
                        "rank": rank,
                        "previous_candidate_key": state.selected_candidate_key,
                        "selection_source": source,
                    },
                    duration_ms=None,
                )
        return next_state

    def inspect_candidate(self, state: WizardState) -> CandidateInspection | None:
        """Build the user-driven ``CandidateInspection`` view for the selected candidate."""
        return self._call_logged(
            state,
            "inspect_candidate",
            lambda: self._wizard_controller.inspect_candidate(state),
        )

    def set_sort_criterion(
        self,
        state: WizardState,
        criterion: SortCriterion,
    ) -> WizardState:
        """Update the active ``SortCriterion`` and immediately re-order current candidates."""
        self._ensure_run_started(state)
        start = self._clock()
        next_state = self._call_logged(
            state,
            "set_sort_criterion",
            lambda: self._wizard_controller.set_sort_criterion(state, criterion),
        )
        if next_state is not state:
            self._run_logger.log(
                run_id=state.run_id,
                step=state.step_number,
                event="sort_criterion_changed",
                payload={
                    "previous_sort_criterion": state.criteria.sort_criterion,
                    "sort_criterion": next_state.criteria.sort_criterion,
                    "candidate_count": (
                        len(next_state.last_result.candidates)
                        if next_state.last_result is not None
                        else 0
                    ),
                    "commute_minutes_estimated": (
                        next_state.last_result.commute_minutes_estimated
                        if next_state.last_result is not None
                        else False
                    ),
                },
                duration_ms=self._elapsed_ms(start),
            )
        return self._sync_cached_live_listings(next_state)

    def apply_manual_criteria(
        self,
        state: WizardState,
        criteria: SearchCriteria,
    ) -> WizardState:
        """Apply manually edited ``SearchCriteria``, preserving diagnostics on recoverable errors."""
        self._ensure_run_started(state)
        start = self._clock()
        try:
            next_state = self._wizard_controller.apply_manual_criteria(state, criteria)
        except Exception as exc:
            duration_ms = self._elapsed_ms(start)
            if isinstance(exc, _RECOVERABLE_REPLY_ERRORS):
                next_state = self._build_reply_error_state(state, exc)
            else:
                self._log_unhandled_exception(
                    state,
                    exc,
                    operation="apply_manual_criteria",
                    duration_ms=duration_ms,
                )
                raise
        else:
            duration_ms = self._elapsed_ms(start)

        if next_state.error_diagnostics is not None and next_state is not state:
            self._run_logger.log_error(
                run_id=next_state.run_id,
                step=state.step_number,
                error=next_state.error_diagnostics,
                operation="apply_manual_criteria",
                handled=True,
                duration_ms=duration_ms,
            )
        if next_state is not state:
            self._run_logger.log(
                run_id=next_state.run_id,
                step=state.step_number,
                event="manual_criteria_applied",
                payload={
                    "previous_criteria": state.criteria,
                    "criteria": next_state.criteria,
                    "resolved_outcome": next_state.resolved_outcome,
                    "candidate_count": (
                        len(next_state.last_result.candidates)
                        if next_state.last_result is not None
                        else None
                    ),
                    "error_message": next_state.error_message,
                },
                duration_ms=duration_ms,
            )
        return self._sync_cached_live_listings(next_state)

    def verify_more_candidates(self, state: WizardState) -> WizardState:
        """Scan an additional batch of unchecked candidates against live listings."""
        self._ensure_run_started(state)
        start = self._clock()
        next_state = self._call_logged(
            state,
            "verify_more_candidates",
            lambda: self._wizard_controller.verify_more_candidates(state),
        )
        if next_state is not state and next_state.last_result is not None:
            lv = next_state.last_result.live_verification
            self._run_logger.log(
                run_id=state.run_id,
                step=state.step_number,
                event="live_verification_more",
                payload={
                    "verified_count": len(lv.verified) if lv is not None else 0,
                    "unverified_count": len(lv.unverified) if lv is not None else 0,
                    "unchecked_count": len(lv.unchecked) if lv is not None else 0,
                    "scanned_count": lv.scanned_count if lv is not None else 0,
                    "candidate_count": len(next_state.last_result.candidates),
                    "resolved_outcome": next_state.resolved_outcome,
                },
                duration_ms=self._elapsed_ms(start),
            )
        return self._sync_cached_live_listings(next_state)

    def _failed_assessment_diagnostics(
        self,
        *,
        candidate: Candidate,
        run_context: RunContext,
        error: ErrorDiagnostics,
        duration_ms: float,
        base: AssessmentDiagnostics | None = None,
    ) -> AssessmentDiagnostics:
        cand_key = candidate_key(candidate)
        if base is not None:
            return replace(
                base,
                outcome=NeighborhoodAssessmentStatus.FAILED,
                duration_ms=duration_ms,
                error=error,
                run_id=run_context.run_id,
                step_number=run_context.step_number,
                candidate_key=cand_key,
            )
        return AssessmentDiagnostics(
            cache_hit=False,
            outcome=NeighborhoodAssessmentStatus.FAILED,
            model=getattr(self._neighborhood_assessor, "model", None),
            duration_ms=duration_ms,
            error=error,
            run_id=run_context.run_id,
            step_number=run_context.step_number,
            candidate_key=cand_key,
        )

    def _record_failed_assessment(
        self,
        *,
        exc: BaseException,
        candidate: Candidate | None,
        run_context: RunContext,
        duration_ms: float,
        handled: bool,
        base: AssessmentDiagnostics | None = None,
    ) -> tuple[ErrorDiagnostics, AssessmentDiagnostics | None]:
        error_diag = ErrorDiagnostics.from_exception(exc, run_context=run_context)
        assessment_diag: AssessmentDiagnostics | None = None
        if candidate is not None:
            assessment_diag = self._failed_assessment_diagnostics(
                candidate=candidate,
                run_context=run_context,
                error=error_diag,
                duration_ms=duration_ms,
                base=base,
            )
            self._run_logger.log_diagnostic(
                run_id=run_context.run_id,
                step=run_context.step_number,
                event="neighborhood_assessment",
                diagnostics=assessment_diag,
            )
        self._run_logger.log_error(
            run_id=run_context.run_id,
            step=run_context.step_number,
            error=error_diag,
            operation="assess_neighborhood",
            handled=handled,
            duration_ms=duration_ms,
        )
        return error_diag, assessment_diag

    def assess_neighborhood(self, state: WizardState) -> WizardState:
        """Produce a qualitative neighborhood assessment for the currently selected candidate."""
        self._ensure_run_started(state)
        start = self._clock()
        run_context = RunContext(run_id=state.run_id, step_number=state.step_number)
        candidate: Candidate | None = None
        try:
            candidate = WizardController.selected_candidate(state)
            if candidate is None:
                raise ValueError("No candidate is currently selected for neighborhood assessment.")
            res = call_assessor(
                self._neighborhood_assessor,
                candidate,
                criteria=state.criteria,
                run_context=run_context,
                clock=self._clock,
            )
        except NeighborhoodAssessmentError as exc:
            error_diag, assessment_diag = self._record_failed_assessment(
                exc=exc,
                candidate=candidate,
                run_context=run_context,
                duration_ms=self._elapsed_ms(start),
                handled=True,
                base=exc.diagnostics,
            )
            return replace(
                state,
                neighborhood_assessment=NeighborhoodAssessmentState(
                    status=NeighborhoodAssessmentStatus.FAILED,
                    error=str(exc).strip() or type(exc).__name__,
                ),
                assessment_diagnostics=assessment_diag,
                error_diagnostics=error_diag,
            )
        except Exception as exc:
            self._record_failed_assessment(
                exc=exc,
                candidate=candidate,
                run_context=run_context,
                duration_ms=self._elapsed_ms(start),
                handled=False,
            )
            raise

        if res.assessment is None:
            next_assessment = NeighborhoodAssessmentState(
                status=NeighborhoodAssessmentStatus.UNAVAILABLE,
            )
        else:
            next_assessment = NeighborhoodAssessmentState(
                status=NeighborhoodAssessmentStatus.READY,
                assessment=res.assessment,
            )

        self._run_logger.log_diagnostic(
            run_id=run_context.run_id,
            step=run_context.step_number,
            event="neighborhood_assessment",
            diagnostics=res.diagnostics,
        )
        return replace(
            state,
            neighborhood_assessment=next_assessment,
            assessment_diagnostics=res.diagnostics,
            error_diagnostics=None,
        )

    def _failed_live_listings_diagnostics(
        self,
        *,
        candidate: Candidate,
        run_context: RunContext,
        error: ErrorDiagnostics,
        duration_ms: float,
        force_refresh: bool,
        base: LiveListingDiagnostics | None = None,
    ) -> LiveListingDiagnostics:
        cand_key = candidate_key(candidate)
        if base is not None:
            return replace(
                base,
                outcome=LiveListingsStatus.FAILED,
                force_refresh=force_refresh,
                duration_ms=duration_ms,
                error=error,
                run_id=run_context.run_id,
                step_number=run_context.step_number,
                candidate_key=cand_key,
            )
        return LiveListingDiagnostics(
            cache_hit=False,
            outcome=LiveListingsStatus.FAILED,
            force_refresh=force_refresh,
            total_fetched_count=0,
            matched_count=None,
            duration_ms=duration_ms,
            error=error,
            run_id=run_context.run_id,
            step_number=run_context.step_number,
            candidate_key=cand_key,
        )

    def _record_failed_live_listings(
        self,
        *,
        exc: BaseException,
        candidate: Candidate | None,
        run_context: RunContext,
        duration_ms: float,
        force_refresh: bool,
        handled: bool,
        base: LiveListingDiagnostics | None = None,
    ) -> tuple[ErrorDiagnostics, LiveListingDiagnostics | None]:
        error_diag = ErrorDiagnostics.from_exception(exc, run_context=run_context)
        live_diag: LiveListingDiagnostics | None = None
        if candidate is not None:
            live_diag = self._failed_live_listings_diagnostics(
                candidate=candidate,
                run_context=run_context,
                error=error_diag,
                duration_ms=duration_ms,
                force_refresh=force_refresh,
                base=base,
            )
            self._run_logger.log_diagnostic(
                run_id=run_context.run_id,
                step=run_context.step_number,
                event="live_listings",
                diagnostics=live_diag,
            )
        self._run_logger.log_error(
            run_id=run_context.run_id,
            step=run_context.step_number,
            error=error_diag,
            operation="fetch_live_listings",
            handled=handled,
            duration_ms=duration_ms,
        )
        return error_diag, live_diag

    @staticmethod
    def _with_updated_result_live_listings(
        state: WizardState,
        cand_key: CandidateKey,
        live_state: LiveListingsState,
    ) -> SearchResult | None:
        if state.last_result is None:
            return None
        updated_map = dict(state.last_result.live_listings_by_candidate)
        updated_map[cand_key] = live_state
        return replace(state.last_result, live_listings_by_candidate=updated_map)

    def fetch_live_listings(
        self,
        state: WizardState,
        *,
        force_refresh: bool = False,
    ) -> WizardState:
        """Fetch and filter active live listings for the currently selected candidate."""
        self._ensure_run_started(state)
        start = self._clock()
        run_context = RunContext(run_id=state.run_id, step_number=state.step_number)
        candidate: Candidate | None = None
        try:
            candidate = WizardController.selected_candidate(state)
            if candidate is None:
                raise ValueError("No candidate is currently selected for live listings.")
            res = call_live_listing_provider(
                self._live_listing_provider,
                candidate,
                force_refresh=force_refresh,
                run_context=run_context,
                clock=self._clock,
            )
        except LiveListingError as exc:
            error_diag, live_diag = self._record_failed_live_listings(
                exc=exc,
                candidate=candidate,
                run_context=run_context,
                duration_ms=self._elapsed_ms(start),
                force_refresh=force_refresh,
                handled=True,
                base=exc.diagnostics,
            )
            failed_live_state = LiveListingsState(
                status=LiveListingsStatus.FAILED,
                error=str(exc).strip() or type(exc).__name__,
            )
            next_state = (
                self._wizard_controller.apply_on_demand_live_check(
                    state,
                    candidate,
                    LiveCheckStatus.LOOKUP_FAILED,
                    failed_live_state,
                )
                if candidate is not None
                else state
            )
            return replace(
                next_state,
                live_listings=failed_live_state,
                live_listings_diagnostics=live_diag,
                error_diagnostics=error_diag,
            )
        except Exception as exc:
            self._record_failed_live_listings(
                exc=exc,
                candidate=candidate,
                run_context=run_context,
                duration_ms=self._elapsed_ms(start),
                force_refresh=force_refresh,
                handled=False,
            )
            raise

        next_live_listings = _live_listings_state_from_fetch(
            res.result,
            criteria=state.criteria,
        )
        enriched_diag = replace(
            res.diagnostics,
            matched_count=len(next_live_listings.listings),
        )
        self._run_logger.log_diagnostic(
            run_id=run_context.run_id,
            step=run_context.step_number,
            event="live_listings",
            diagnostics=enriched_diag,
        )
        check_status = (
            LiveCheckStatus.LIVE
            if next_live_listings.status is LiveListingsStatus.READY
            and len(next_live_listings.listings) > 0
            else LiveCheckStatus.NO_LISTINGS
        )
        next_state = self._wizard_controller.apply_on_demand_live_check(
            state,
            candidate,
            check_status,
            next_live_listings,
        )
        return replace(
            next_state,
            live_listings=next_live_listings,
            live_listings_diagnostics=enriched_diag,
            error_diagnostics=None,
        )

    def shutdown(self, *, wait: bool = True) -> None:
        """Cancel active background jobs, close browser/scraper resources, and close the run logger."""
        try:
            self._relaxation_runner.shutdown(wait=wait)
        finally:
            try:
                if self._live_scan_runner is not None:
                    self._live_scan_runner.shutdown(wait=wait)
            finally:
                try:
                    close_provider = getattr(self._live_listing_provider, "close", None)
                    if callable(close_provider):
                        close_provider()
                finally:
                    self._run_logger.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        self.shutdown(wait=True)
