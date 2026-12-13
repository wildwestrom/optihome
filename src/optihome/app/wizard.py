"""Application service implementing the adaptive guided wizard state machine."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field, replace

from optihome.app._diagnostics import (
    call_classifier_topic,
    call_llm_generate_prompt,
    call_llm_parse_constraints,
    call_llm_parse_relaxation_reply,
    run_search_with_context,
)
from optihome.app.live_scan import BackgroundLiveScanRunner, LiveScanStatus
from optihome.app.relaxation import BackgroundRelaxationRunner, SearchRunner
from optihome.app.run_logger import RunLogger
from optihome.app.search import DestinationNotFoundError, SearchService
from optihome.domain import (
    NARROWING_TOPICS,
    AssessmentDiagnostics,
    Budget,
    Candidate,
    CandidateInspection,
    CandidateKey,
    ClassifierCallDiagnostics,
    ConstraintUpdate,
    ErrorDiagnostics,
    LiveCheckStatus,
    LiveListingDiagnostics,
    LiveListingsState,
    LiveVerificationResult,
    LLMCallDiagnostics,
    NeighborhoodAssessmentState,
    QuestionTopic,
    RelaxationAction,
    RelaxationAttempt,
    RelaxationDiagnostics,
    RelaxationMode,
    RelaxationStatus,
    RunContext,
    SearchCriteria,
    SearchOutcome,
    SearchResult,
    SortCriterion,
    TurnDiagnostics,
    apply_relaxation_action,
    build_candidate_inspection,
    find_candidate_by_key,
    merge_criteria,
    resolve_outcome,
    revert_relaxation_actions,
    sort_candidates,
    topics_populated_by,
)
from optihome.ports import Classifier, LLMClient, LLMError

INITIAL_WIZARD_PROMPT: str = (
    "어떤 집을 찾고 계신지 편하게 말씀해 주세요! 통근 목적지와 최대 통근 시간, "
    "예산, 거래 유형(매매/전세/월세), 주거 형태, 최소 전용면적 중 정해 두신 조건이 "
    "있다면 함께 알려주세요."
)


def _format_live_scan_shortfall_prompt(verification: LiveVerificationResult) -> str:
    """Build an accurate wizard prompt when completed live verification drops below MIN_CANDIDATES."""
    scanned = verification.scanned_count
    verified = len(verification.verified)
    if verified == 0:
        return (
            f"실거래 기준 상위 {scanned:,}곳의 실시간 매물을 확인했으나 현재 조건에 맞는 "
            "활성 매물이 있는 단지를 찾지 못했어요. 완화할 수 있는 조건을 알려주시거나, "
            "잠시 후 제안되는 조건 완화안을 확인해 보세요."
        )
    return (
        f"실거래 기준 상위 {scanned:,}곳의 실시간 매물을 확인한 결과, 현재 조건에 맞는 "
        f"활성 매물이 있는 단지가 {verified:,}곳뿐이에요. 완화할 수 있는 조건을 알려주시거나, "
        "잠시 후 제안되는 조건 완화안을 확인해 보세요."
    )


def generate_run_id() -> str:
    """Return a globally unique identifier for a single wizard session run."""
    return uuid.uuid4().hex


@dataclass(frozen=True, slots=True)
class WizardState:
    """Immutable session state for the adaptive guided wizard."""

    criteria: SearchCriteria
    answered_topics: frozenset[QuestionTopic]
    current_topic: QuestionTopic | None
    current_prompt: str
    step_number: int
    last_result: SearchResult | None
    resolved_outcome: SearchOutcome | None
    run_id: str = field(default_factory=generate_run_id)
    last_user_text: str | None = None
    error_message: str | None = None
    locked_relaxations: frozenset[RelaxationAction] = frozenset()
    relaxation_status: RelaxationStatus = RelaxationStatus.IDLE
    relaxation_job_id: int | None = None
    pending_relaxation: RelaxationAttempt | None = None
    relaxation_error: str | None = None
    live_scan_status: LiveScanStatus = LiveScanStatus.IDLE
    live_scan_job_id: int | None = None
    live_scan_revision: int = -1
    selected_candidate_key: CandidateKey | None = None
    neighborhood_assessment: NeighborhoodAssessmentState = field(
        default_factory=NeighborhoodAssessmentState
    )
    live_listings: LiveListingsState = field(default_factory=LiveListingsState)
    turn_diagnostics: TurnDiagnostics | None = None
    error_diagnostics: ErrorDiagnostics | None = None
    relaxation_error_diagnostics: ErrorDiagnostics | None = None
    relaxation_diagnostics: RelaxationDiagnostics | None = None
    assessment_diagnostics: AssessmentDiagnostics | None = None
    live_listings_diagnostics: LiveListingDiagnostics | None = None


@dataclass(frozen=True, slots=True)
class _ReconciledInspection:
    selected_candidate_key: CandidateKey | None = None
    neighborhood_assessment: NeighborhoodAssessmentState = field(
        default_factory=NeighborhoodAssessmentState
    )
    assessment_diagnostics: AssessmentDiagnostics | None = None
    live_listings: LiveListingsState = field(default_factory=LiveListingsState)
    live_listings_diagnostics: LiveListingDiagnostics | None = None


def _filter_criteria_changed(a: SearchCriteria, b: SearchCriteria) -> bool:
    """Return whether filter dimensions (ignoring ``sort_criterion``) differ between ``a`` and ``b``."""
    return replace(a, sort_criterion=SortCriterion.default()) != replace(
        b, sort_criterion=SortCriterion.default()
    )


def _topics_from_criteria(criteria: SearchCriteria) -> set[QuestionTopic]:
    """Return the set of wizard topics currently populated by ``criteria``."""
    topics: set[QuestionTopic] = set()
    if criteria.has_required_commute:
        topics.add(QuestionTopic.COMMUTE)
    if len(criteria.commute_constraints) >= 2:
        topics.add(QuestionTopic.EXTRA_COMMUTE)
    if (
        criteria.budget.max_sale is not None
        or criteria.budget.max_deposit is not None
        or criteria.budget.max_monthly_rent is not None
    ):
        topics.add(QuestionTopic.BUDGET)
    if criteria.deals is not None:
        topics.add(QuestionTopic.DEAL)
    if criteria.housing_types is not None:
        topics.add(QuestionTopic.HOUSING_TYPE)
    if criteria.min_floor_space is not None:
        topics.add(QuestionTopic.FLOOR_SPACE)
    return topics


def _reported_candidate_count(
    result: SearchResult | None,
    outcome: SearchOutcome | None,
) -> int:
    """Return verified count when live verification caused ``TOO_FEW``, else remaining pool count."""
    if result is None:
        return 0
    if outcome is SearchOutcome.TOO_FEW and result.live_verification is not None:
        return len(result.live_verification.verified)
    return len(result.candidates)


def _reconcile_inspection_state(
    state: WizardState,
    *,
    next_criteria: SearchCriteria,
    next_result: SearchResult | None,
) -> _ReconciledInspection:
    """Keep selected candidate, assessment, and live listings consistent after criteria/result updates."""
    if state.selected_candidate_key is None or next_result is None:
        return _ReconciledInspection()
    if find_candidate_by_key(next_result.candidates, state.selected_candidate_key) is None:
        return _ReconciledInspection()
    if _filter_criteria_changed(next_criteria, state.criteria):
        return _ReconciledInspection(selected_candidate_key=state.selected_candidate_key)
    return _ReconciledInspection(
        selected_candidate_key=state.selected_candidate_key,
        neighborhood_assessment=state.neighborhood_assessment,
        assessment_diagnostics=state.assessment_diagnostics,
        live_listings=state.live_listings,
        live_listings_diagnostics=state.live_listings_diagnostics,
    )


class WizardController:
    """Drive the adaptive guided wizard turn-by-turn via ``LLMClient`` and ``Classifier``."""

    def __init__(
        self,
        *,
        search_service: SearchRunner,
        llm: LLMClient,
        classifier: Classifier,
        relaxation_runner: BackgroundRelaxationRunner | None = None,
        live_scan_runner: BackgroundLiveScanRunner | None = None,
        run_logger: RunLogger | None = None,
    ) -> None:
        self._search_service = search_service
        self._llm = llm
        self._classifier = classifier
        self._run_logger = run_logger
        self._live_scan_runner = live_scan_runner
        self._relaxation_runner = relaxation_runner or BackgroundRelaxationRunner(
            search_service=search_service,
            classifier=classifier,
            run_logger=run_logger,
        )

    @staticmethod
    def initial_state(*, run_id: str | None = None) -> WizardState:
        """Create the initial wizard state for a fresh session."""
        if run_id is not None and not run_id.strip():
            raise ValueError("run_id must be a non-empty string.")
        return WizardState(
            criteria=SearchCriteria(commute_constraints=(), budget=Budget()),
            answered_topics=frozenset(),
            current_topic=QuestionTopic.COMMUTE,
            current_prompt=INITIAL_WIZARD_PROMPT,
            step_number=1,
            last_result=None,
            resolved_outcome=None,
            run_id=generate_run_id() if run_id is None else run_id,
        )

    def cancel_relaxation(self, state: WizardState) -> None:
        """Cancel any in-flight background relaxation associated with ``state``."""
        self._relaxation_runner.cancel(state.relaxation_job_id)

    def cancel_live_scan(self, state: WizardState) -> None:
        """Cancel any in-flight background live-listing scan associated with ``state``."""
        if self._live_scan_runner is not None:
            self._live_scan_runner.cancel(state.live_scan_job_id)

    def _run_search(
        self,
        criteria: SearchCriteria,
        *,
        run_context: RunContext,
    ) -> SearchResult:
        if self._live_scan_runner is not None and isinstance(self._search_service, SearchService):
            return self._search_service.search_with_context(
                criteria,
                run_live_verification=False,
                run_context=run_context,
            )
        return run_search_with_context(
            self._search_service,
            criteria,
            run_context=run_context,
        )

    def _start_background_live_scan(
        self,
        *,
        result: SearchResult | None,
        criteria: SearchCriteria,
        run_context: RunContext,
    ) -> tuple[LiveScanStatus, int | None, int]:
        if self._live_scan_runner is None:
            return LiveScanStatus.IDLE, None, -1
        if result is None or result.live_verification is None or not result.candidates:
            return LiveScanStatus.COMPLETED, None, 0
        if result.live_verification.scanned_count > 0:
            return LiveScanStatus.COMPLETED, None, 0
        job_id = self._live_scan_runner.start(
            result.candidates,
            criteria,
            run_context=run_context,
        )
        if job_id is None:
            return LiveScanStatus.COMPLETED, None, 0
        return LiveScanStatus.RUNNING, job_id, -1

    def resume_live_scan_if_needed(self, state: WizardState) -> WizardState:
        """Resume a background live scan when a restored session has unscanned candidates."""
        if (
            state.live_scan_status is LiveScanStatus.RUNNING
            or state.last_result is None
            or state.last_result.live_verification is None
            or not state.last_result.live_verification.unchecked
        ):
            return state
        run_context = RunContext(run_id=state.run_id, step_number=state.step_number)
        scan_status, scan_job_id, scan_revision = self._start_background_live_scan(
            result=state.last_result,
            criteria=state.criteria,
            run_context=run_context,
        )
        if scan_status is not LiveScanStatus.RUNNING:
            return state
        return replace(
            state,
            live_scan_status=scan_status,
            live_scan_job_id=scan_job_id,
            live_scan_revision=scan_revision,
        )

    @staticmethod
    def selected_candidate(state: WizardState) -> Candidate | None:
        """Return the currently selected ``Candidate`` from ``state.last_result``, if any."""
        if state.selected_candidate_key is None or state.last_result is None:
            return None
        return find_candidate_by_key(
            state.last_result.candidates,
            state.selected_candidate_key,
        )

    def select_candidate(
        self,
        state: WizardState,
        selected_key: CandidateKey | None,
    ) -> WizardState:
        """Select a ``Candidate`` for inspection or clear the current selection."""
        clear_failed_err = (
            state.assessment_diagnostics is not None
            and state.assessment_diagnostics.error is not None
        ) or (
            state.live_listings_diagnostics is not None
            and state.live_listings_diagnostics.error is not None
        )
        next_error_diag = None if clear_failed_err else state.error_diagnostics

        if selected_key is None:
            if (
                state.selected_candidate_key is None
                and state.neighborhood_assessment == NeighborhoodAssessmentState()
                and state.assessment_diagnostics is None
                and state.live_listings == LiveListingsState()
                and state.live_listings_diagnostics is None
                and not clear_failed_err
            ):
                return state
            return replace(
                state,
                selected_candidate_key=None,
                neighborhood_assessment=NeighborhoodAssessmentState(),
                assessment_diagnostics=None,
                live_listings=LiveListingsState(),
                live_listings_diagnostics=None,
                error_diagnostics=next_error_diag,
            )

        candidates = state.last_result.candidates if state.last_result is not None else ()
        if find_candidate_by_key(candidates, selected_key) is None:
            raise ValueError(
                f"Candidate {selected_key!r} is not present in the current search results."
            )

        if selected_key == state.selected_candidate_key:
            return state

        return replace(
            state,
            selected_candidate_key=selected_key,
            neighborhood_assessment=NeighborhoodAssessmentState(),
            assessment_diagnostics=None,
            live_listings=LiveListingsState(),
            live_listings_diagnostics=None,
            error_diagnostics=next_error_diag,
        )

    def inspect_candidate(self, state: WizardState) -> CandidateInspection | None:
        """Build the user-driven ``CandidateInspection`` view for the selected candidate."""
        candidate = self.selected_candidate(state)
        if candidate is None:
            return None
        return build_candidate_inspection(
            candidate,
            criteria=state.criteria,
            answered_topics=state.answered_topics,
        )

    def _re_sort_result(
        self,
        result: SearchResult,
        criteria: SearchCriteria,
        *,
        run_live_verification: bool | None = None,
    ) -> SearchResult:
        if isinstance(self._search_service, SearchService):
            run_sync = (
                self._live_scan_runner is None
                if run_live_verification is None
                else run_live_verification
            )
            return self._search_service.re_sort_result(
                result,
                criteria,
                run_live_verification=run_sync,
            )
        re_sort_fn = getattr(self._search_service, "re_sort_result", None)
        if callable(re_sort_fn):
            re_sorted: SearchResult = re_sort_fn(result, criteria)
            return re_sorted
        ordered = sort_candidates(
            criteria.sort_criterion,
            result.candidates,
            constraints=criteria.commute_constraints,
        )
        return replace(result, candidates=ordered)

    def set_sort_criterion(
        self,
        state: WizardState,
        criterion: SortCriterion,
    ) -> WizardState:
        """Update the active ``SortCriterion`` and immediately re-order existing results."""
        if criterion == state.criteria.sort_criterion:
            return state
        self.cancel_live_scan(state)
        run_context = RunContext(run_id=state.run_id, step_number=state.step_number)
        next_criteria = replace(state.criteria, sort_criterion=criterion)
        next_result = (
            self._re_sort_result(state.last_result, next_criteria)
            if state.last_result is not None
            else None
        )
        next_pending = state.pending_relaxation
        if next_pending is not None:
            next_pending_relaxed = replace(next_pending.relaxed_criteria, sort_criterion=criterion)
            next_pending = replace(
                next_pending,
                original_criteria=replace(next_pending.original_criteria, sort_criterion=criterion),
                relaxed_criteria=next_pending_relaxed,
                result=self._re_sort_result(
                    next_pending.result,
                    next_pending_relaxed,
                    run_live_verification=True,
                ),
            )
        next_resolved = state.resolved_outcome
        if next_result is not None and next_result.live_verification is not None:
            unanswered = [topic for topic in NARROWING_TOPICS if topic not in state.answered_topics]
            next_resolved = resolve_outcome(
                next_result.outcome,
                has_unanswered_topics=bool(unanswered),
            )
        scan_status, scan_job_id, scan_revision = self._start_background_live_scan(
            result=next_result,
            criteria=next_criteria,
            run_context=run_context,
        )
        reconciled = _reconcile_inspection_state(
            state,
            next_criteria=next_criteria,
            next_result=next_result,
        )
        return replace(
            state,
            criteria=next_criteria,
            last_result=next_result,
            resolved_outcome=next_resolved,
            pending_relaxation=next_pending,
            live_scan_status=scan_status,
            live_scan_job_id=scan_job_id,
            live_scan_revision=scan_revision,
            selected_candidate_key=reconciled.selected_candidate_key,
            neighborhood_assessment=reconciled.neighborhood_assessment,
            assessment_diagnostics=reconciled.assessment_diagnostics,
            live_listings=reconciled.live_listings,
            live_listings_diagnostics=reconciled.live_listings_diagnostics,
            error_message=None,
        )

    def apply_manual_criteria(
        self,
        state: WizardState,
        new_criteria: SearchCriteria,
    ) -> WizardState:
        """Apply manually edited ``SearchCriteria``, re-run search if needed, and sync wizard state."""
        if new_criteria == state.criteria:
            return state
        if not _filter_criteria_changed(new_criteria, state.criteria):
            return self.set_sort_criterion(state, new_criteria.sort_criterion)

        self._relaxation_runner.cancel(state.relaxation_job_id)
        self.cancel_live_scan(state)
        run_context = RunContext(run_id=state.run_id, step_number=state.step_number)

        answered = set(state.answered_topics) | _topics_from_criteria(new_criteria)
        if not new_criteria.has_required_commute:
            answered.discard(QuestionTopic.COMMUTE)
            return WizardState(
                criteria=new_criteria,
                answered_topics=frozenset(answered),
                current_topic=QuestionTopic.COMMUTE,
                current_prompt=state.current_prompt,
                step_number=state.step_number + 1,
                last_result=None,
                resolved_outcome=None,
                run_id=state.run_id,
                last_user_text=state.last_user_text,
                error_message=None,
                locked_relaxations=state.locked_relaxations,
            )

        try:
            result = self._run_search(
                new_criteria,
                run_context=run_context,
            )
        except DestinationNotFoundError as exc:
            err_diag = ErrorDiagnostics.from_exception(exc, run_context=run_context)
            preserved_criteria = replace(
                new_criteria,
                commute_constraints=state.criteria.commute_constraints,
            )
            preserved_answered = set(state.answered_topics) | _topics_from_criteria(
                preserved_criteria
            )
            recovery_topic = (
                state.current_topic
                if preserved_criteria.has_required_commute
                else QuestionTopic.COMMUTE
            )
            reconciled = _reconcile_inspection_state(
                state,
                next_criteria=preserved_criteria,
                next_result=state.last_result,
            )
            return WizardState(
                criteria=preserved_criteria,
                answered_topics=frozenset(preserved_answered),
                current_topic=recovery_topic,
                current_prompt=state.current_prompt,
                step_number=state.step_number,
                last_result=state.last_result,
                resolved_outcome=state.resolved_outcome,
                run_id=state.run_id,
                last_user_text=state.last_user_text,
                error_message=f"{exc} 더 구체적인 주소, 지하철역 또는 랜드마크를 입력해 주세요.",
                locked_relaxations=state.locked_relaxations,
                selected_candidate_key=reconciled.selected_candidate_key,
                neighborhood_assessment=reconciled.neighborhood_assessment,
                live_listings=reconciled.live_listings,
                error_diagnostics=err_diag,
                assessment_diagnostics=reconciled.assessment_diagnostics,
                live_listings_diagnostics=reconciled.live_listings_diagnostics,
            )

        unanswered = [topic for topic in NARROWING_TOPICS if topic not in answered]
        resolved = resolve_outcome(result.outcome, has_unanswered_topics=bool(unanswered))
        if resolved is SearchOutcome.TOO_MANY:
            next_topic: QuestionTopic | None = (
                state.current_topic if state.current_topic in unanswered else unanswered[0]
            )
            relax_status = RelaxationStatus.IDLE
            relax_job_id: int | None = None
        elif resolved is SearchOutcome.TOO_FEW:
            next_topic = None
            relax_status, relax_job_id = self._start_background_relaxation(
                criteria=new_criteria,
                result=result,
                locked_actions=state.locked_relaxations,
                last_user_text=state.last_user_text,
                run_context=run_context,
            )
        else:
            next_topic = None
            relax_status = RelaxationStatus.IDLE
            relax_job_id = None

        scan_status, scan_job_id, scan_revision = self._start_background_live_scan(
            result=result,
            criteria=new_criteria,
            run_context=run_context,
        )
        reconciled = _reconcile_inspection_state(
            state,
            next_criteria=new_criteria,
            next_result=result,
        )
        return WizardState(
            criteria=new_criteria,
            answered_topics=frozenset(answered),
            current_topic=next_topic,
            current_prompt=state.current_prompt,
            step_number=state.step_number + 1,
            last_result=result,
            resolved_outcome=resolved,
            run_id=state.run_id,
            last_user_text=state.last_user_text,
            error_message=None,
            locked_relaxations=state.locked_relaxations,
            relaxation_status=relax_status,
            relaxation_job_id=relax_job_id,
            pending_relaxation=None,
            relaxation_error=None,
            live_scan_status=scan_status,
            live_scan_job_id=scan_job_id,
            live_scan_revision=scan_revision,
            selected_candidate_key=reconciled.selected_candidate_key,
            neighborhood_assessment=reconciled.neighborhood_assessment,
            live_listings=reconciled.live_listings,
            turn_diagnostics=TurnDiagnostics(
                run_id=run_context.run_id,
                step_number=run_context.step_number,
                search_diagnostics=result.diagnostics,
            ),
            assessment_diagnostics=reconciled.assessment_diagnostics,
            live_listings_diagnostics=reconciled.live_listings_diagnostics,
        )

    def poll_live_scan(self, state: WizardState) -> WizardState:
        """Poll an in-flight background live-listing scan and fold progressive updates into state."""
        if (
            self._live_scan_runner is None
            or state.live_scan_status is not LiveScanStatus.RUNNING
            or state.live_scan_job_id is None
            or state.last_result is None
        ):
            return state

        snap = self._live_scan_runner.poll(
            state.live_scan_job_id,
            since_revision=state.live_scan_revision,
        )
        if snap is None:
            return state

        next_result = SearchService.apply_live_scan_snapshot(state.last_result, snap)
        unanswered = [topic for topic in NARROWING_TOPICS if topic not in state.answered_topics]
        next_resolved = resolve_outcome(
            next_result.outcome,
            has_unanswered_topics=bool(unanswered),
        )
        next_scan_status = (
            LiveScanStatus.COMPLETED if snap.is_complete else LiveScanStatus.RUNNING
        )
        next_scan_job_id = None if snap.is_complete else state.live_scan_job_id

        next_relax_status = state.relaxation_status
        next_relax_job_id = state.relaxation_job_id
        next_topic = state.current_topic
        next_prompt = state.current_prompt
        if (
            snap.is_complete
            and next_resolved is SearchOutcome.TOO_FEW
            and state.relaxation_status is RelaxationStatus.IDLE
            and state.pending_relaxation is None
        ):
            next_prompt = _format_live_scan_shortfall_prompt(snap.verification)
            next_topic = None
            run_context = RunContext(run_id=state.run_id, step_number=state.step_number)
            next_relax_status, next_relax_job_id = self._start_background_relaxation(
                criteria=state.criteria,
                result=next_result,
                locked_actions=state.locked_relaxations,
                last_user_text=state.last_user_text,
                run_context=run_context,
            )

        reconciled = _reconcile_inspection_state(
            state,
            next_criteria=state.criteria,
            next_result=next_result,
        )
        return replace(
            state,
            current_topic=next_topic,
            current_prompt=next_prompt,
            last_result=next_result,
            resolved_outcome=next_resolved,
            relaxation_status=next_relax_status,
            relaxation_job_id=next_relax_job_id,
            live_scan_status=next_scan_status,
            live_scan_job_id=next_scan_job_id,
            live_scan_revision=snap.revision,
            selected_candidate_key=reconciled.selected_candidate_key,
            neighborhood_assessment=reconciled.neighborhood_assessment,
            assessment_diagnostics=reconciled.assessment_diagnostics,
            live_listings=reconciled.live_listings,
            live_listings_diagnostics=reconciled.live_listings_diagnostics,
        )

    def apply_on_demand_live_check(
        self,
        state: WizardState,
        candidate: Candidate,
        status: LiveCheckStatus,
        listing_state: LiveListingsState | None = None,
    ) -> WizardState:
        """Fold an on-demand live-listing lookup for ``candidate`` into ``state.last_result``."""
        if state.last_result is None:
            return state
        if (
            self._live_scan_runner is not None
            and state.live_scan_status is LiveScanStatus.RUNNING
            and state.live_scan_job_id is not None
        ):
            self._live_scan_runner.record_on_demand_check(
                state.live_scan_job_id,
                candidate,
                status,
                listing_state,
            )
        scan_complete = state.live_scan_status is not LiveScanStatus.RUNNING
        next_result = SearchService.apply_on_demand_live_check(
            state.last_result,
            candidate,
            status,
            listing_state,
            scan_complete=scan_complete,
        )
        unanswered = [topic for topic in NARROWING_TOPICS if topic not in state.answered_topics]
        next_resolved = resolve_outcome(
            next_result.outcome,
            has_unanswered_topics=bool(unanswered),
        )
        return replace(
            state,
            last_result=next_result,
            resolved_outcome=next_resolved,
        )

    def verify_more_candidates(self, state: WizardState) -> WizardState:
        """Verify an additional batch of ``unchecked`` candidates on ``state.last_result``."""
        if state.last_result is None:
            return state
        verify_more_fn = getattr(self._search_service, "verify_more_candidates", None)
        if not callable(verify_more_fn):
            return state
        run_context = RunContext(run_id=state.run_id, step_number=state.step_number)
        next_result: SearchResult = verify_more_fn(
            state.last_result,
            state.criteria,
            run_context=run_context,
        )
        if next_result is state.last_result:
            return state
        unanswered = [topic for topic in NARROWING_TOPICS if topic not in state.answered_topics]
        next_resolved = resolve_outcome(
            next_result.outcome,
            has_unanswered_topics=bool(unanswered),
        )
        reconciled = _reconcile_inspection_state(
            state,
            next_criteria=state.criteria,
            next_result=next_result,
        )
        return replace(
            state,
            last_result=next_result,
            resolved_outcome=next_resolved,
            selected_candidate_key=reconciled.selected_candidate_key,
            neighborhood_assessment=reconciled.neighborhood_assessment,
            assessment_diagnostics=reconciled.assessment_diagnostics,
            live_listings=reconciled.live_listings,
            live_listings_diagnostics=reconciled.live_listings_diagnostics,
            error_message=None,
        )

    def _start_background_relaxation(
        self,
        *,
        criteria: SearchCriteria,
        result: SearchResult,
        locked_actions: frozenset[RelaxationAction],
        last_user_text: str | None,
        run_context: RunContext,
    ) -> tuple[RelaxationStatus, int | None]:
        job_id = self._relaxation_runner.start(
            criteria=criteria,
            original_result=result,
            locked_actions=locked_actions,
            last_user_text=last_user_text,
            run_context=run_context,
        )
        if job_id is None:
            return RelaxationStatus.IDLE, None
        return RelaxationStatus.RUNNING, job_id

    def poll_relaxation(self, state: WizardState) -> WizardState:
        """Check whether an in-flight background relaxation job has finished and fold it into state."""
        if state.relaxation_status is not RelaxationStatus.RUNNING or state.relaxation_job_id is None:
            return state

        job_result = self._relaxation_runner.poll(state.relaxation_job_id)
        if job_result is None:
            return state

        if job_result.cancelled:
            return replace(
                state,
                relaxation_status=RelaxationStatus.IDLE,
                relaxation_job_id=None,
            )

        poll_ctx = RunContext(
            run_id=job_result.run_id or state.run_id,
            step_number=job_result.step_number or state.step_number,
        )
        if job_result.error is not None or job_result.attempt is None:
            return replace(
                state,
                relaxation_status=RelaxationStatus.FAILED,
                relaxation_job_id=None,
                relaxation_error=job_result.error
                or "조건 완화를 적용해도 추가 후보 단지를 찾지 못했어요.",
                relaxation_error_diagnostics=job_result.error_diagnostics,
                relaxation_diagnostics=RelaxationDiagnostics(
                    run_id=poll_ctx.run_id,
                    step_number=poll_ctx.step_number,
                    classifier_calls=job_result.classifier_calls,
                    duration_ms=job_result.duration_ms,
                    error=job_result.error_diagnostics,
                ),
            )

        attempt = job_result.attempt
        if attempt.additional_candidates > 0 and attempt.mode is RelaxationMode.AUTO_APPLY:
            self.cancel_live_scan(state)
            next_criteria = attempt.relaxed_criteria
            next_result: SearchResult | None = attempt.result
            next_scan_status = (
                LiveScanStatus.COMPLETED
                if self._live_scan_runner is not None
                else state.live_scan_status
            )
            next_scan_job_id: int | None = None
            next_scan_revision = 0 if self._live_scan_runner is not None else state.live_scan_revision
        else:
            next_criteria = state.criteria
            next_result = state.last_result
            next_scan_status = state.live_scan_status
            next_scan_job_id = state.live_scan_job_id
            next_scan_revision = state.live_scan_revision
        reconciled = _reconcile_inspection_state(
            state,
            next_criteria=next_criteria,
            next_result=next_result,
        )

        try:
            prompt_res = call_llm_generate_prompt(
                self._llm,
                topic=None,
                outcome=SearchOutcome.TOO_FEW,
                criteria=next_criteria,
                candidate_count=_reported_candidate_count(
                    next_result,
                    next_result.outcome if next_result is not None else SearchOutcome.TOO_FEW,
                ),
                last_user_text=state.last_user_text,
                relaxation=attempt,
                run_logger=self._run_logger,
                run_context=poll_ctx,
            )
        except LLMError as exc:
            err_diag = ErrorDiagnostics.from_exception(exc, run_context=poll_ctx)
            failed_prompt_diag = (
                replace(exc.diagnostics, error=err_diag)
                if exc.diagnostics is not None
                else LLMCallDiagnostics(
                    operation="generate_prompt",
                    model=getattr(self._llm, "model", type(self._llm).__name__),
                    prompt_payload=None,
                    raw_text=None,
                    parsed_output=None,
                    duration_ms=0.0,
                    error=err_diag,
                )
            )
            return replace(
                state,
                relaxation_status=RelaxationStatus.FAILED,
                relaxation_job_id=None,
                relaxation_error=f"조건 완화 안내를 요약하지 못했어요: {exc}",
                relaxation_error_diagnostics=err_diag,
                relaxation_diagnostics=RelaxationDiagnostics(
                    run_id=poll_ctx.run_id,
                    step_number=poll_ctx.step_number,
                    classifier_calls=attempt.classifier_calls,
                    prompt_call=failed_prompt_diag,
                    search_diagnostics=attempt.result.diagnostics,
                    duration_ms=attempt.duration_ms,
                    error=err_diag,
                ),
            )

        return replace(
            state,
            criteria=next_criteria,
            current_prompt=prompt_res.value,
            last_result=next_result,
            relaxation_status=RelaxationStatus.READY,
            relaxation_job_id=None,
            pending_relaxation=attempt,
            relaxation_error=None,
            relaxation_error_diagnostics=None,
            live_scan_status=next_scan_status,
            live_scan_job_id=next_scan_job_id,
            live_scan_revision=next_scan_revision,
            relaxation_diagnostics=RelaxationDiagnostics(
                run_id=poll_ctx.run_id,
                step_number=poll_ctx.step_number,
                classifier_calls=attempt.classifier_calls,
                prompt_call=prompt_res.diagnostics,
                search_diagnostics=attempt.result.diagnostics,
                duration_ms=attempt.duration_ms,
            ),
            selected_candidate_key=reconciled.selected_candidate_key,
            neighborhood_assessment=reconciled.neighborhood_assessment,
            assessment_diagnostics=reconciled.assessment_diagnostics,
            live_listings=reconciled.live_listings,
            live_listings_diagnostics=reconciled.live_listings_diagnostics,
        )

    def handle_reply(self, state: WizardState, user_text: str) -> WizardState:
        """Process one free-text user reply and return the next ``WizardState``.

        - Parses all mentioned constraints in a single turn via ``LLMClient``.
        - Runs ``SearchRunner.search`` once at least one required ``CommuteConstraint`` exists.
        - Uses ``Classifier`` (Jev, with no fallback) whenever ``SearchOutcome`` is ``TOO_MANY``
          and unanswered narrowing topics remain.
        - On ``TOO_FEW`` (including 0 candidates from non-intersecting required isochrones),
          returns immediately with the sparse-results prompt and launches concurrent background
          relaxation via Jev.
        - Applies ``resolve_outcome`` to transition ``TOO_MANY`` -> ``TARGET_REACHED`` once all
          narrowing topics are exhausted, keeping all candidates on ``last_result``.
        """
        cleaned = user_text.strip()
        if not cleaned:
            return replace(
                state,
                error_message="계속하려면 답변을 입력해 주세요.",
                error_diagnostics=None,
            )

        if state.resolved_outcome is SearchOutcome.TOO_FEW:
            return self._handle_relaxation_reply(state, cleaned)

        self._relaxation_runner.cancel(state.relaxation_job_id)
        self.cancel_live_scan(state)
        run_context = RunContext(run_id=state.run_id, step_number=state.step_number)

        parse_res = call_llm_parse_constraints(
            self._llm,
            cleaned,
            current_criteria=state.criteria,
            current_topic=state.current_topic,
            run_logger=self._run_logger,
            run_context=run_context,
        )
        update = parse_res.value
        new_criteria = merge_criteria(state.criteria, update)
        populated = topics_populated_by(update, new_criteria)

        is_sort_only = (
            (update.sort_criterion is not None or update.clear_sort_criterion)
            and not _filter_criteria_changed(new_criteria, state.criteria)
            and not populated
            and state.last_result is not None
        )
        if is_sort_only and state.last_result is not None:
            re_sorted = self._re_sort_result(state.last_result, new_criteria)
            next_resolved: SearchOutcome | None = state.resolved_outcome
            if re_sorted.live_verification is not None:
                unanswered = [
                    topic for topic in NARROWING_TOPICS if topic not in state.answered_topics
                ]
                next_resolved = resolve_outcome(
                    re_sorted.outcome,
                    has_unanswered_topics=bool(unanswered),
                )
            scan_status, scan_job_id, scan_revision = self._start_background_live_scan(
                result=re_sorted,
                criteria=new_criteria,
                run_context=run_context,
            )
            prompt_res = call_llm_generate_prompt(
                self._llm,
                topic=state.current_topic,
                outcome=next_resolved,
                criteria=new_criteria,
                candidate_count=_reported_candidate_count(re_sorted, next_resolved),
                last_user_text=cleaned,
                run_logger=self._run_logger,
                run_context=run_context,
            )
            reconciled = _reconcile_inspection_state(
                state,
                next_criteria=new_criteria,
                next_result=re_sorted,
            )
            return WizardState(
                criteria=new_criteria,
                answered_topics=state.answered_topics,
                current_topic=state.current_topic,
                current_prompt=prompt_res.value,
                step_number=state.step_number + 1,
                last_result=re_sorted,
                resolved_outcome=next_resolved,
                run_id=state.run_id,
                last_user_text=cleaned,
                error_message=None,
                locked_relaxations=state.locked_relaxations,
                live_scan_status=scan_status,
                live_scan_job_id=scan_job_id,
                live_scan_revision=scan_revision,
                selected_candidate_key=reconciled.selected_candidate_key,
                neighborhood_assessment=reconciled.neighborhood_assessment,
                live_listings=reconciled.live_listings,
                turn_diagnostics=TurnDiagnostics(
                    run_id=run_context.run_id,
                    step_number=run_context.step_number,
                    llm_calls=(parse_res.diagnostics, prompt_res.diagnostics),
                ),
                assessment_diagnostics=reconciled.assessment_diagnostics,
                live_listings_diagnostics=reconciled.live_listings_diagnostics,
            )

        answered = set(state.answered_topics) | set(populated)

        has_required_commute = new_criteria.has_required_commute
        if state.current_topic is not None and (
            state.current_topic is not QuestionTopic.COMMUTE or has_required_commute
        ):
            answered.add(state.current_topic)

        if not has_required_commute:
            prompt_res = call_llm_generate_prompt(
                self._llm,
                topic=QuestionTopic.COMMUTE,
                outcome=None,
                criteria=new_criteria,
                candidate_count=None,
                last_user_text=cleaned,
                run_logger=self._run_logger,
                run_context=run_context,
            )
            return WizardState(
                criteria=new_criteria,
                answered_topics=frozenset(answered),
                current_topic=QuestionTopic.COMMUTE,
                current_prompt=prompt_res.value,
                step_number=state.step_number + 1,
                last_result=state.last_result,
                resolved_outcome=None,
                run_id=state.run_id,
                last_user_text=cleaned,
                error_message=None,
                locked_relaxations=state.locked_relaxations,
                turn_diagnostics=TurnDiagnostics(
                    run_id=state.run_id,
                    step_number=state.step_number,
                    llm_calls=(parse_res.diagnostics, prompt_res.diagnostics),
                ),
            )

        try:
            result = self._run_search(
                new_criteria,
                run_context=run_context,
            )
        except DestinationNotFoundError as exc:
            err_diag = ErrorDiagnostics.from_exception(exc, run_context=run_context)
            non_commute_update = replace(
                update,
                commute_constraints=(),
                replace_commute_targets=(),
            )
            preserved_criteria = merge_criteria(state.criteria, non_commute_update)
            preserved_answered = set(state.answered_topics) | set(
                topics_populated_by(non_commute_update, preserved_criteria)
            )
            recovery_topic = (
                state.current_topic
                if preserved_criteria.has_required_commute
                else QuestionTopic.COMMUTE
            )
            reconciled = _reconcile_inspection_state(
                state,
                next_criteria=preserved_criteria,
                next_result=state.last_result,
            )
            return WizardState(
                criteria=preserved_criteria,
                answered_topics=frozenset(preserved_answered),
                current_topic=recovery_topic,
                current_prompt=state.current_prompt,
                step_number=state.step_number,
                last_result=state.last_result,
                resolved_outcome=state.resolved_outcome,
                run_id=state.run_id,
                last_user_text=cleaned,
                error_message=f"{exc} 더 구체적인 주소, 지하철역 또는 랜드마크를 입력해 주세요.",
                locked_relaxations=state.locked_relaxations,
                selected_candidate_key=reconciled.selected_candidate_key,
                neighborhood_assessment=reconciled.neighborhood_assessment,
                live_listings=reconciled.live_listings,
                turn_diagnostics=TurnDiagnostics(
                    run_id=state.run_id,
                    step_number=state.step_number,
                    llm_calls=(parse_res.diagnostics,),
                ),
                error_diagnostics=err_diag,
                assessment_diagnostics=reconciled.assessment_diagnostics,
                live_listings_diagnostics=reconciled.live_listings_diagnostics,
            )

        return self._finalize_search_turn(
            state=state,
            run_context=run_context,
            new_criteria=new_criteria,
            answered=frozenset(answered),
            result=result,
            cleaned_user_text=cleaned,
            locked_relaxations=state.locked_relaxations,
            bg_excluded_actions=state.locked_relaxations,
            initial_llm_calls=(parse_res.diagnostics,),
        )

    def _handle_relaxation_reply(self, state: WizardState, cleaned: str) -> WizardState:
        self._relaxation_runner.cancel(state.relaxation_job_id)
        self.cancel_live_scan(state)
        run_context = RunContext(run_id=state.run_id, step_number=state.step_number)

        feedback_res = call_llm_parse_relaxation_reply(
            self._llm,
            cleaned,
            current_criteria=state.criteria,
            pending_relaxation=state.pending_relaxation,
            locked_actions=state.locked_relaxations,
            run_logger=self._run_logger,
            run_context=run_context,
        )
        feedback = feedback_res.value

        locked = (set(state.locked_relaxations) | set(feedback.lock_actions)) - set(
            feedback.willing_actions
        )
        attempt = state.pending_relaxation
        reverted_set = set(feedback.revert_actions) | set(feedback.lock_actions)
        has_explicit_update = feedback.constraint_update != ConstraintUpdate()

        already_applied: frozenset[RelaxationAction] = frozenset()
        if attempt is not None:
            if reverted_set:
                new_criteria = revert_relaxation_actions(
                    original=attempt.original_criteria,
                    relaxed=attempt.relaxed_criteria,
                    actions_to_revert=reverted_set,
                )
                already_applied = frozenset(attempt.actions_applied) - reverted_set
            elif feedback.accept_relaxed or attempt.mode is RelaxationMode.AUTO_APPLY:
                new_criteria = attempt.relaxed_criteria
                already_applied = frozenset(attempt.actions_applied)
            else:
                new_criteria = state.criteria
        else:
            new_criteria = state.criteria

        for action in feedback.willing_actions:
            if action not in locked and action not in already_applied:
                new_criteria, _ = apply_relaxation_action(new_criteria, action)

        if has_explicit_update:
            new_criteria = merge_criteria(new_criteria, feedback.constraint_update)

        answered = set(state.answered_topics) | set(
            topics_populated_by(feedback.constraint_update, new_criteria)
        )

        is_relaxation_sort_only = (
            (
                feedback.constraint_update.sort_criterion is not None
                or feedback.constraint_update.clear_sort_criterion
            )
            and not feedback.accept_relaxed
            and not feedback.revert_actions
            and not feedback.lock_actions
            and not feedback.willing_actions
            and not _filter_criteria_changed(new_criteria, state.criteria)
            and state.last_result is not None
        )

        if is_relaxation_sort_only and state.last_result is not None:
            result = self._re_sort_result(state.last_result, new_criteria)
        elif attempt is not None and new_criteria == attempt.relaxed_criteria:
            result = attempt.result
        else:
            try:
                result = self._run_search(
                    new_criteria,
                    run_context=run_context,
                )
            except DestinationNotFoundError as exc:
                err_diag = ErrorDiagnostics.from_exception(exc, run_context=run_context)
                return replace(
                    state,
                    relaxation_job_id=None,
                    relaxation_status=RelaxationStatus.READY
                    if state.pending_relaxation is not None
                    else RelaxationStatus.IDLE,
                    last_user_text=cleaned,
                    error_message=f"{exc} 더 구체적인 주소, 지하철역 또는 랜드마크를 입력해 주세요.",
                    error_diagnostics=err_diag,
                    turn_diagnostics=TurnDiagnostics(
                        run_id=state.run_id,
                        step_number=state.step_number,
                        llm_calls=(feedback_res.diagnostics,),
                    ),
                )

        locked_frozen = frozenset(locked)
        bg_excluded = locked_frozen | frozenset(feedback.revert_actions)
        return self._finalize_search_turn(
            state=state,
            run_context=run_context,
            new_criteria=new_criteria,
            answered=frozenset(answered),
            result=result,
            cleaned_user_text=cleaned,
            locked_relaxations=locked_frozen,
            bg_excluded_actions=bg_excluded,
            initial_llm_calls=(feedback_res.diagnostics,),
        )

    def _finalize_search_turn(
        self,
        *,
        state: WizardState,
        run_context: RunContext,
        new_criteria: SearchCriteria,
        answered: frozenset[QuestionTopic],
        result: SearchResult,
        cleaned_user_text: str,
        locked_relaxations: frozenset[RelaxationAction],
        bg_excluded_actions: frozenset[RelaxationAction],
        initial_llm_calls: tuple[LLMCallDiagnostics, ...] = (),
    ) -> WizardState:
        unanswered = [topic for topic in NARROWING_TOPICS if topic not in answered]
        resolved = resolve_outcome(result.outcome, has_unanswered_topics=bool(unanswered))
        classifier_calls: list[ClassifierCallDiagnostics] = []

        if resolved is SearchOutcome.TOO_MANY:
            topic_res = call_classifier_topic(
                self._classifier,
                available_topics=unanswered,
                criteria=new_criteria,
                candidate_count=len(result.candidates),
                last_user_text=cleaned_user_text,
                run_logger=self._run_logger,
                run_context=run_context,
            )
            next_topic: QuestionTopic | None = topic_res.topic
            classifier_calls.append(topic_res.diagnostics)
            relax_status = RelaxationStatus.IDLE
            relax_job_id: int | None = None
        elif resolved is SearchOutcome.TOO_FEW:
            next_topic = None
            relax_status, relax_job_id = self._start_background_relaxation(
                criteria=new_criteria,
                result=result,
                locked_actions=bg_excluded_actions,
                last_user_text=cleaned_user_text,
                run_context=run_context,
            )
        else:
            next_topic = None
            relax_status = RelaxationStatus.IDLE
            relax_job_id = None

        prompt_res = call_llm_generate_prompt(
            self._llm,
            topic=next_topic,
            outcome=resolved,
            criteria=new_criteria,
            candidate_count=_reported_candidate_count(result, resolved),
            last_user_text=cleaned_user_text,
            run_logger=self._run_logger,
            run_context=run_context,
        )

        scan_status, scan_job_id, scan_revision = self._start_background_live_scan(
            result=result,
            criteria=new_criteria,
            run_context=run_context,
        )
        reconciled = _reconcile_inspection_state(
            state,
            next_criteria=new_criteria,
            next_result=result,
        )
        return WizardState(
            criteria=new_criteria,
            answered_topics=answered,
            current_topic=next_topic,
            current_prompt=prompt_res.value,
            step_number=state.step_number + 1,
            last_result=result,
            resolved_outcome=resolved,
            run_id=state.run_id,
            last_user_text=cleaned_user_text,
            error_message=None,
            locked_relaxations=locked_relaxations,
            relaxation_status=relax_status,
            relaxation_job_id=relax_job_id,
            pending_relaxation=None,
            relaxation_error=None,
            live_scan_status=scan_status,
            live_scan_job_id=scan_job_id,
            live_scan_revision=scan_revision,
            selected_candidate_key=reconciled.selected_candidate_key,
            neighborhood_assessment=reconciled.neighborhood_assessment,
            live_listings=reconciled.live_listings,
            turn_diagnostics=TurnDiagnostics(
                run_id=run_context.run_id,
                step_number=run_context.step_number,
                llm_calls=(*initial_llm_calls, prompt_res.diagnostics),
                classifier_calls=tuple(classifier_calls),
                search_diagnostics=result.diagnostics,
            ),
            assessment_diagnostics=reconciled.assessment_diagnostics,
            live_listings_diagnostics=reconciled.live_listings_diagnostics,
        )
