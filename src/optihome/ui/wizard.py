"""Focused single-step adaptive guided wizard UI components."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

import streamlit as st

from optihome.app.wizard import WizardState
from optihome.domain import (
    MAX_CANDIDATES,
    Budget,
    Candidate,
    CandidateKey,
    CommuteConstraint,
    Deal,
    HousingType,
    LiveListing,
    LiveListingsState,
    LiveListingsStatus,
    Priority,
    QuestionTopic,
    RelaxationAction,
    RelaxationMode,
    RelaxationStatus,
    SearchCriteria,
    SearchOutcome,
    SearchResult,
    SortCriterion,
    SortKind,
    TransportMode,
    candidate_key,
    format_deal_price,
    select_display_candidates,
)
from optihome.ui.map import DEFAULT_MAX_MAP_MARKERS

_RELAXATION_ACTION_LABELS: dict[RelaxationAction, str] = {
    RelaxationAction.EXPAND_COMMUTE: "통근 시간",
    RelaxationAction.INCREASE_BUDGET: "예산",
    RelaxationAction.BROADEN_HOUSING_TYPES: "주택 유형",
    RelaxationAction.BROADEN_DEALS: "거래 유형",
    RelaxationAction.LOWER_MIN_FLOOR_SPACE: "최소 전용면적",
}

_TOPIC_TITLES: dict[QuestionTopic, str] = {
    QuestionTopic.COMMUTE: "통근 목적지",
    QuestionTopic.BUDGET: "예산 범위",
    QuestionTopic.DEAL: "거래 유형",
    QuestionTopic.HOUSING_TYPE: "주택 유형",
    QuestionTopic.FLOOR_SPACE: "최소 전용면적",
    QuestionTopic.EXTRA_COMMUTE: "추가 목적지",
}

_HOUSING_LABELS: dict[HousingType, str] = {
    HousingType.APARTMENT: "아파트",
    HousingType.VILLA: "연립·다세대",
    HousingType.OFFICETEL: "오피스텔",
}

_DEAL_LABELS: dict[Deal, str] = {
    Deal.SALE: "매매",
    Deal.JEONSE: "전세",
    Deal.WOLSE: "월세",
}

_TRANSPORT_LABELS: dict[TransportMode, str] = {
    TransportMode.PUBLIC_TRANSPORT: "대중교통",
    TransportMode.DRIVING: "자가용",
    TransportMode.WALKING: "도보",
    TransportMode.CYCLING: "자전거",
}

_PRIORITY_LABELS: dict[Priority, str] = {
    Priority.REQUIRED: "필수",
    Priority.PREFERRED: "선호",
}


_SORT_WIDGET_KEY = "ranked_results_sort_criterion"
_SORT_SYNCED_KEY = "_ranked_results_synced_sort_criterion"

_MANUAL_SYNCED_CRITERIA_KEY = "_manual_editor_synced_criteria"
_MANUAL_DRAFT_COMMUTES_KEY = "_manual_editor_draft_commutes"
_MANUAL_HOUSING_KEY = "manual_criteria_housing_types"
_MANUAL_DEAL_KEY = "manual_criteria_deal_type"
_MANUAL_MAX_SALE_KEY = "manual_criteria_max_sale"
_MANUAL_MAX_DEPOSIT_KEY = "manual_criteria_max_deposit"
_MANUAL_MAX_MONTHLY_RENT_KEY = "manual_criteria_max_monthly_rent"
_MANUAL_MIN_FLOOR_SPACE_KEY = "manual_criteria_min_floor_space"
_MANUAL_SORT_KEY = "manual_criteria_sort_criterion"
_MANUAL_COMMUTE_KEY_PREFIX = "manual_commute_"

_PYEONG_PER_M2 = 3.305785


@dataclass(frozen=True, slots=True)
class ManualCriteriaAction:
    """User action emitted by the editable manual search-criteria panel."""

    applied_criteria: SearchCriteria | None = None


def clear_manual_editor_state() -> None:
    """Clear manual criteria editor session-state keys (e.g. on session switch/reset)."""
    for key in (
        _MANUAL_SYNCED_CRITERIA_KEY,
        _MANUAL_DRAFT_COMMUTES_KEY,
        _MANUAL_HOUSING_KEY,
        _MANUAL_DEAL_KEY,
        _MANUAL_MAX_SALE_KEY,
        _MANUAL_MAX_DEPOSIT_KEY,
        _MANUAL_MAX_MONTHLY_RENT_KEY,
        _MANUAL_MIN_FLOOR_SPACE_KEY,
        _MANUAL_SORT_KEY,
    ):
        st.session_state.pop(key, None)
    for key in [k for k in st.session_state if isinstance(k, str) and k.startswith(_MANUAL_COMMUTE_KEY_PREFIX)]:
        st.session_state.pop(key, None)


@dataclass(frozen=True, slots=True)
class WizardAction:
    """User action emitted by the guided wizard step card."""

    submitted_text: str | None = None
    reset_clicked: bool = False


@dataclass(frozen=True, slots=True)
class RankedResultsAction:
    """User action emitted by the ranked candidate results card."""

    selected_candidate_key: CandidateKey | None = None
    selected_sort_criterion: SortCriterion | None = None
    verify_more_clicked: bool = False


def format_sort_criterion(
    criterion: SortCriterion,
    *,
    multi_destination: bool = False,
) -> str:
    """Return a concise Korean display label for ``criterion``."""
    if criterion.kind is SortKind.DEFAULT:
        return "기본 정렬 (추천순)"
    if criterion.kind is SortKind.SHORTEST_COMMUTE:
        if criterion.destination_label:
            return f"통근시간 짧은 순 ({criterion.destination_label})"
        return "통근시간 짧은 순 (전체)" if multi_destination else "통근시간 짧은 순"
    if criterion.kind is SortKind.LOWEST_PRICE:
        return "가격 낮은 순"
    return "전용면적 넓은 순"


def build_sort_options(
    constraints: Sequence[CommuteConstraint],
    active_sort: SortCriterion,
) -> list[SortCriterion]:
    """Return ordered ``SortCriterion`` options for the manual results sort selector."""
    options: list[SortCriterion] = [
        SortCriterion.default(),
        SortCriterion.shortest_commute(),
    ]
    if len(constraints) >= 2:
        seen_labels: set[str] = set()
        for constraint in constraints:
            if constraint.label not in seen_labels:
                seen_labels.add(constraint.label)
                options.append(SortCriterion.shortest_commute(constraint.label))
    options.append(SortCriterion.lowest_price())
    options.append(SortCriterion.largest_floor_space())

    if active_sort not in options:
        insert_at = options.index(SortCriterion.shortest_commute()) + 1
        options.insert(insert_at, active_sort)
    return options


def _format_candidate_commute_durations(
    candidate: Candidate,
    constraints: Sequence[CommuteConstraint],
    *,
    estimated: bool,
) -> str:
    if not candidate.commute_minutes:
        return ""
    durations = candidate.commute_minutes_map
    ordered_labels = [c.label for c in constraints if c.label in durations]
    seen = set(ordered_labels)
    for label, _ in candidate.commute_minutes:
        if label not in seen:
            ordered_labels.append(label)
            seen.add(label)
    if not ordered_labels:
        return ""
    if estimated:
        parts = [f"{label} 약 {durations[label]}분" for label in ordered_labels]
        return f"예상 통근(직선거리): {' · '.join(parts)}"
    parts = [f"{label} {durations[label]}분" for label in ordered_labels]
    return f"통근: {' · '.join(parts)}"


def _step_heading(state: WizardState) -> str:
    if state.resolved_outcome is SearchOutcome.TARGET_REACHED:
        return f"{state.step_number}단계 · 검색 완료"
    if state.resolved_outcome is SearchOutcome.TOO_FEW:
        return f"{state.step_number}단계 · 결과 부족"
    if state.current_topic is not None:
        return f"{state.step_number}단계 · {_TOPIC_TITLES[state.current_topic]}"
    return f"{state.step_number}단계"


def _format_candidate_price(candidate: Candidate) -> str:
    return format_deal_price(
        candidate.deal,
        candidate.latest_amount_manwon,
        candidate.latest_monthly_rent_manwon,
    )


def _format_live_listing_price(listing: LiveListing) -> str:
    return format_deal_price(listing.deal, listing.amount_manwon, listing.monthly_rent_manwon)


def _format_live_verification_summary(
    *,
    is_verified: bool,
    is_unverified: bool,
    live_state: LiveListingsState | None,
) -> str:
    if is_verified:
        if (
            live_state is not None
            and live_state.status is LiveListingsStatus.READY
            and live_state.listings
        ):
            count = len(live_state.listings)
            sample = live_state.listings[0]
            parts = [
                _DEAL_LABELS[sample.deal],
                _format_live_listing_price(sample),
            ]
            if sample.floor_space_m2 is not None and not math.isnan(sample.floor_space_m2):
                parts.append(f"{sample.floor_space_m2:.1f} m²")
            if sample.floor_info.strip():
                parts.append(sample.floor_info.strip())
            extra = f" 외 {count - 1}건" if count > 1 else ""
            return f"`실시간 매물 확인됨` · **{count}건** ({' · '.join(parts)}{extra})"
        return "`실시간 매물 확인됨`"
    if is_unverified:
        return "`실시간 매물 미확인` (일시적 조회 오류 — 상세 보기에서 재시도 가능)"
    return ""


_WIZARD_INPUT_CSS = """
<style>
.st-key-wizard_step_form [data-testid="InputInstructions"],
div[data-testid="stForm"] [data-testid="InputInstructions"] {
    display: none !important;
}
.st-key-wizard_step_form textarea {
    min-height: 5.5rem;
    line-height: 1.5;
}
</style>
"""


def render_wizard_card(state: WizardState) -> WizardAction:
    """Render the single-step guided wizard card with open-ended text input."""
    with st.container(border=True):
        st.html(_WIZARD_INPUT_CSS)
        st.caption(_step_heading(state))
        st.markdown(state.current_prompt)

        if state.relaxation_status == RelaxationStatus.RUNNING:
            st.info(
                "백그라운드에서 조건 완화 방안을 찾고 있어요 — 양보할 수 있는 조건을 알려주시거나, "
                "잠시만 기다리시면 추천 대안을 안내해 드릴게요."
            )
        elif (
            state.relaxation_status == RelaxationStatus.READY
            and state.pending_relaxation is not None
        ):
            attempt = state.pending_relaxation
            mode_label = (
                "자동 적용된 조건 완화"
                if attempt.mode is RelaxationMode.AUTO_APPLY
                else "제안된 조건 완화"
            )
            delta_label = (
                f"+{attempt.additional_candidates}개 추가 "
                f"(총 {len(attempt.result.candidates):,}개)"
                if attempt.additional_candidates > 0
                else "추가 후보 없음"
            )
            details = "\n".join(f"- {desc}" for desc in attempt.descriptions)
            st.info(f"**{mode_label} ({delta_label})**\n{details}")
        elif state.relaxation_status == RelaxationStatus.FAILED and state.relaxation_error:
            st.warning(f"백그라운드 조건 완화를 사용할 수 없어요: {state.relaxation_error}")

        if state.error_message:
            st.error(state.error_message)

        button_label = (
            "검색 조건 업데이트"
            if state.resolved_outcome in (SearchOutcome.TARGET_REACHED, SearchOutcome.TOO_FEW)
            else "다음으로"
        )
        placeholder = (
            "예: 늘어난 통근 시간은 유지하고 예산만 원래대로 고정해 줘 — 또는 '수락'이라고 입력해 보세요"
            if state.resolved_outcome is SearchOutcome.TOO_FEW
            else (
                "예: 서울특별시 강남구 테헤란로 152까지 대중교통 30분 이내, "
                "전세 아파트 5억 이하, 전용면적 59m² 이상"
            )
        )
        with st.form("wizard_step_form", clear_on_submit=True):
            reply = st.text_area(
                "답변 입력",
                placeholder=placeholder,
                height="content",
                label_visibility="collapsed",
            )
            submitted = st.form_submit_button(
                button_label,
                type="primary",
                use_container_width=True,
            )

        reset_clicked = st.button("처음부터 다시", use_container_width=True)

    return WizardAction(
        submitted_text=reply if submitted else None,
        reset_clicked=reset_clicked,
    )


@dataclass(slots=True)
class _DraftCommute:
    """Mutable UI draft row for a single commute constraint."""

    label: str
    destination_query: str
    transport_mode: TransportMode
    max_travel_minutes: int
    priority: Priority


def _clear_commute_row_widget_keys() -> None:
    for key in [
        k
        for k in st.session_state
        if isinstance(k, str) and k.startswith(_MANUAL_COMMUTE_KEY_PREFIX)
    ]:
        st.session_state.pop(key, None)


def _sync_manual_editor_from_criteria(criteria: SearchCriteria) -> None:
    """Populate manual editor session-state widgets from ``criteria``."""
    drafts = [
        _DraftCommute(
            label=c.label,
            destination_query=c.destination_query,
            transport_mode=c.transport_mode,
            max_travel_minutes=c.max_travel_minutes,
            priority=c.priority,
        )
        for c in criteria.commute_constraints
    ]
    st.session_state[_MANUAL_DRAFT_COMMUTES_KEY] = drafts
    _clear_commute_row_widget_keys()
    for idx, draft in enumerate(drafts):
        st.session_state[f"{_MANUAL_COMMUTE_KEY_PREFIX}query_{idx}"] = draft.destination_query
        st.session_state[f"{_MANUAL_COMMUTE_KEY_PREFIX}label_{idx}"] = draft.label
        st.session_state[f"{_MANUAL_COMMUTE_KEY_PREFIX}mode_{idx}"] = draft.transport_mode
        st.session_state[f"{_MANUAL_COMMUTE_KEY_PREFIX}minutes_{idx}"] = draft.max_travel_minutes
        st.session_state[f"{_MANUAL_COMMUTE_KEY_PREFIX}priority_{idx}"] = draft.priority

    st.session_state[_MANUAL_HOUSING_KEY] = (
        list(criteria.housing_types) if criteria.housing_types is not None else []
    )
    st.session_state[_MANUAL_DEAL_KEY] = (
        criteria.deals[0] if criteria.deals and len(criteria.deals) == 1 else None
    )
    st.session_state[_MANUAL_MAX_SALE_KEY] = criteria.budget.max_sale or 0
    st.session_state[_MANUAL_MAX_DEPOSIT_KEY] = criteria.budget.max_deposit or 0
    st.session_state[_MANUAL_MAX_MONTHLY_RENT_KEY] = criteria.budget.max_monthly_rent or 0
    st.session_state[_MANUAL_MIN_FLOOR_SPACE_KEY] = (
        float(criteria.min_floor_space) if criteria.min_floor_space is not None else 0.0
    )
    st.session_state[_MANUAL_SORT_KEY] = criteria.sort_criterion
    st.session_state[_MANUAL_SYNCED_CRITERIA_KEY] = criteria


def render_active_constraints(
    criteria: SearchCriteria,
    *,
    locked_relaxations: frozenset[RelaxationAction] = frozenset(),
) -> ManualCriteriaAction:
    """Render an interactive manual search-criteria editor synced with ``criteria``."""
    if st.session_state.get(_MANUAL_SYNCED_CRITERIA_KEY) != criteria:
        _sync_manual_editor_from_criteria(criteria)

    drafts: list[_DraftCommute] = list(st.session_state.get(_MANUAL_DRAFT_COMMUTES_KEY, []))
    applied_criteria: SearchCriteria | None = None

    with st.container(border=True):
        st.subheader("현재 검색 조건")

        # --- Commute constraints ---
        st.markdown("**통근 조건**")
        remove_idx: int | None = None
        updated_drafts: list[_DraftCommute] = []
        if not drafts:
            st.caption("아직 설정된 통근 조건이 없어요. 아래 버튼으로 목적지를 추가해 보세요.")

        for idx, draft in enumerate(drafts):
            query_key = f"{_MANUAL_COMMUTE_KEY_PREFIX}query_{idx}"
            label_key = f"{_MANUAL_COMMUTE_KEY_PREFIX}label_{idx}"
            mode_key = f"{_MANUAL_COMMUTE_KEY_PREFIX}mode_{idx}"
            minutes_key = f"{_MANUAL_COMMUTE_KEY_PREFIX}minutes_{idx}"
            priority_key = f"{_MANUAL_COMMUTE_KEY_PREFIX}priority_{idx}"

            if query_key not in st.session_state:
                st.session_state[query_key] = draft.destination_query
            if label_key not in st.session_state:
                st.session_state[label_key] = draft.label
            if mode_key not in st.session_state:
                st.session_state[mode_key] = draft.transport_mode
            if minutes_key not in st.session_state:
                st.session_state[minutes_key] = draft.max_travel_minutes
            if priority_key not in st.session_state:
                st.session_state[priority_key] = draft.priority

            row_top_left, row_top_mid, row_top_del = st.columns([5, 3, 2])
            with row_top_left:
                dest_query = st.text_input(
                    "목적지",
                    key=query_key,
                    placeholder="예: 강남역, 테헤란로 152",
                )
            with row_top_mid:
                label = st.text_input(
                    "별칭",
                    key=label_key,
                    placeholder="예: 회사",
                )
            with row_top_del:
                st.markdown("<div style='height: 1.75rem;'></div>", unsafe_allow_html=True)
                if st.button("삭제", key=f"{_MANUAL_COMMUTE_KEY_PREFIX}remove_{idx}", use_container_width=True):
                    remove_idx = idx

            row_bot_mode, row_bot_min, row_bot_pri = st.columns([4, 3, 3])
            with row_bot_mode:
                mode = (
                    st.selectbox(
                        "이동 수단",
                        options=list(TransportMode),
                        format_func=lambda m: _TRANSPORT_LABELS[m],
                        key=mode_key,
                    )
                    or TransportMode.PUBLIC_TRANSPORT
                )
            with row_bot_min:
                minutes = int(
                    st.number_input(
                        "최대 시간(분)",
                        min_value=5,
                        max_value=180,
                        step=5,
                        key=minutes_key,
                    )
                )
            with row_bot_pri:
                priority = st.selectbox(
                    "우선순위",
                    options=[Priority.REQUIRED, Priority.PREFERRED],
                    format_func=lambda p: _PRIORITY_LABELS[p],
                    key=priority_key,
                )

            updated_drafts.append(
                _DraftCommute(
                    label=label,
                    destination_query=dest_query,
                    transport_mode=mode,
                    max_travel_minutes=minutes,
                    priority=priority,
                )
            )

        if remove_idx is not None:
            updated_drafts.pop(remove_idx)
            st.session_state[_MANUAL_DRAFT_COMMUTES_KEY] = updated_drafts
            _clear_commute_row_widget_keys()
            st.rerun()

        if st.button("+ 통근 조건 추가", key=f"{_MANUAL_COMMUTE_KEY_PREFIX}add", use_container_width=True):
            updated_drafts.append(
                _DraftCommute(
                    label="",
                    destination_query="",
                    transport_mode=TransportMode.PUBLIC_TRANSPORT,
                    max_travel_minutes=30,
                    priority=Priority.REQUIRED,
                )
            )
            st.session_state[_MANUAL_DRAFT_COMMUTES_KEY] = updated_drafts
            st.rerun()

        st.session_state[_MANUAL_DRAFT_COMMUTES_KEY] = updated_drafts

        # --- Housing types ---
        selected_housing: list[HousingType] = st.multiselect(
            "주택 유형",
            options=[HousingType.APARTMENT, HousingType.VILLA, HousingType.OFFICETEL],
            format_func=lambda h: _HOUSING_LABELS[h],
            placeholder="무관 (전체)",
            key=_MANUAL_HOUSING_KEY,
        )

        # --- Deal type & Budget caps ---
        selected_deal: Deal | None = st.selectbox(
            "거래 유형",
            options=[None, Deal.WOLSE, Deal.JEONSE, Deal.SALE],
            format_func=lambda d: "무관" if d is None else _DEAL_LABELS[d],
            key=_MANUAL_DEAL_KEY,
        )

        max_sale_val = 0
        max_deposit_val = 0
        max_monthly_rent_val = 0
        if selected_deal is Deal.SALE:
            max_sale_val = int(
                st.number_input(
                    "매매 상한 (만원, 0=제한 없음)",
                    min_value=0,
                    step=1000,
                    key=_MANUAL_MAX_SALE_KEY,
                )
            )
        elif selected_deal is Deal.JEONSE:
            max_deposit_val = int(
                st.number_input(
                    "전세 보증금 상한 (만원, 0=제한 없음)",
                    min_value=0,
                    step=1000,
                    key=_MANUAL_MAX_DEPOSIT_KEY,
                )
            )
        elif selected_deal is Deal.WOLSE:
            dep_col, rent_col = st.columns(2)
            with dep_col:
                max_deposit_val = int(
                    st.number_input(
                        "보증금 상한 (만원)",
                        min_value=0,
                        step=500,
                        key=_MANUAL_MAX_DEPOSIT_KEY,
                    )
                )
            with rent_col:
                max_monthly_rent_val = int(
                    st.number_input(
                        "월세 상한 (만원)",
                        min_value=0,
                        step=10,
                        key=_MANUAL_MAX_MONTHLY_RENT_KEY,
                    )
                )
        else:
            b1, b2, b3 = st.columns(3)
            with b1:
                max_sale_val = int(
                    st.number_input(
                        "매매 상한(만원)",
                        min_value=0,
                        step=1000,
                        key=_MANUAL_MAX_SALE_KEY,
                    )
                )
            with b2:
                max_deposit_val = int(
                    st.number_input(
                        "보증금(만원)",
                        min_value=0,
                        step=1000,
                        key=_MANUAL_MAX_DEPOSIT_KEY,
                    )
                )
            with b3:
                max_monthly_rent_val = int(
                    st.number_input(
                        "월세(만원)",
                        min_value=0,
                        step=10,
                        key=_MANUAL_MAX_MONTHLY_RENT_KEY,
                    )
                )

        # --- Minimum floor space ---
        min_floor_val = float(
            st.number_input(
                "최소 전용면적 (m², 0=무관)",
                min_value=0.0,
                max_value=500.0,
                step=5.0,
                key=_MANUAL_MIN_FLOOR_SPACE_KEY,
            )
        )
        if min_floor_val > 0:
            st.caption(f"약 {min_floor_val / _PYEONG_PER_M2:.1f}평 이상")

        # --- Sort criterion ---
        draft_constraints_for_sort = tuple(
            CommuteConstraint(
                label=(d.label.strip() or d.destination_query.strip()),
                destination_query=d.destination_query.strip(),
                max_travel_minutes=d.max_travel_minutes,
                transport_mode=d.transport_mode,
                priority=d.priority,
            )
            for d in updated_drafts
            if d.destination_query.strip()
        )
        current_sort_widget = st.session_state.get(_MANUAL_SORT_KEY, criteria.sort_criterion)
        sort_options = build_sort_options(draft_constraints_for_sort, current_sort_widget)
        if st.session_state.get(_MANUAL_SORT_KEY) not in sort_options:
            st.session_state[_MANUAL_SORT_KEY] = criteria.sort_criterion
        selected_sort: SortCriterion = st.selectbox(
            "정렬 기준",
            options=sort_options,
            format_func=lambda opt: format_sort_criterion(
                opt,
                multi_destination=len(draft_constraints_for_sort) >= 2,
            ),
            key=_MANUAL_SORT_KEY,
        )

        # --- Apply button ---
        if st.button("조건 적용", key="manual_criteria_apply", type="primary", use_container_width=True):
            if selected_deal is Deal.SALE:
                budget = Budget(max_sale=max_sale_val if max_sale_val > 0 else None)
            elif selected_deal is Deal.JEONSE:
                budget = Budget(max_deposit=max_deposit_val if max_deposit_val > 0 else None)
            elif selected_deal is Deal.WOLSE:
                budget = Budget(
                    max_deposit=max_deposit_val if max_deposit_val > 0 else None,
                    max_monthly_rent=max_monthly_rent_val if max_monthly_rent_val > 0 else None,
                )
            else:
                budget = Budget(
                    max_sale=max_sale_val if max_sale_val > 0 else None,
                    max_deposit=max_deposit_val if max_deposit_val > 0 else None,
                    max_monthly_rent=max_monthly_rent_val if max_monthly_rent_val > 0 else None,
                )

            applied_criteria = SearchCriteria(
                commute_constraints=draft_constraints_for_sort,
                budget=budget,
                deals=(selected_deal,) if selected_deal is not None else None,
                housing_types=tuple(selected_housing) if selected_housing else None,
                min_floor_space=min_floor_val if min_floor_val > 0 else None,
                sort_criterion=selected_sort,
                include_short_term=criteria.include_short_term,
                include_partial_unit=criteria.include_partial_unit,
            )

        if locked_relaxations:
            locked_names = ", ".join(
                _RELAXATION_ACTION_LABELS[a]
                for a in RelaxationAction
                if a in locked_relaxations
            )
            st.caption(f"자동 완화에서 제외된 조건: {locked_names}")

    return ManualCriteriaAction(applied_criteria=applied_criteria)


def render_ranked_results(
    result: SearchResult,
    *,
    sort_criterion: SortCriterion | None = None,
    commute_constraints: Sequence[CommuteConstraint] | None = None,
    max_display: int = MAX_CANDIDATES,
    max_map_markers: int | None = DEFAULT_MAX_MAP_MARKERS,
    selected_candidate_key: CandidateKey | None = None,
    live_scan_in_progress: bool = False,
) -> RankedResultsAction:
    """Render ranked candidate listings and manual sort selector.

    Returns a ``RankedResultsAction`` carrying either an Inspect button click or a
    newly selected ``SortCriterion`` from the manual sort selector.
    """
    active_sort = sort_criterion if sort_criterion is not None else SortCriterion.default()
    clicked_key: CandidateKey | None = None
    changed_sort: SortCriterion | None = None
    verify_more_clicked = False
    constraints: Sequence[CommuteConstraint] = (
        commute_constraints
        if commute_constraints is not None
        else tuple(rc.constraint for rc in result.resolved_constraints)
    )
    multi_destination = len(constraints) >= 2
    sort_options = build_sort_options(constraints, active_sort)

    if (
        st.session_state.get(_SORT_SYNCED_KEY) != active_sort
        or st.session_state.get(_SORT_WIDGET_KEY) not in sort_options
    ):
        st.session_state[_SORT_WIDGET_KEY] = active_sort
        st.session_state[_SORT_SYNCED_KEY] = active_sort

    with st.container(border=True):
        st.subheader("추천 후보 단지")
        selected_sort = st.selectbox(
            "정렬 기준",
            options=sort_options,
            index=sort_options.index(active_sort),
            format_func=lambda opt: format_sort_criterion(
                opt, multi_destination=multi_destination
            ),
            key=_SORT_WIDGET_KEY,
        )
        if selected_sort != active_sort:
            st.session_state[_SORT_SYNCED_KEY] = selected_sort
            changed_sort = selected_sort

        if result.commute_minutes_estimated and active_sort.kind is SortKind.SHORTEST_COMMUTE:
            st.caption(
                "TravelTime API를 사용할 수 없어 직선거리 기반 예상 통근시간으로 정렬했습니다."
            )

        total = len(result.candidates)
        is_map_capped = max_map_markers is not None and total > max_map_markers
        map_note = (
            f"지도에는 상위 {max_map_markers:,}곳 표시"
            if is_map_capped and max_map_markers is not None
            else f"지도에 전체 {total:,}곳 표시"
        )

        lv = result.live_verification
        if lv is not None:
            verified_keys = {candidate_key(c) for c in lv.verified}
            unverified_keys = {candidate_key(c) for c in lv.unverified}
            display_candidates: list[Candidate] = select_display_candidates(
                lv,
                display_limit=max_display,
                scan_complete=not live_scan_in_progress,
            )
            if live_scan_in_progress:
                st.caption(
                    f"실시간 매물 확인 중… {len(lv.verified):,}/{max_display}곳 확인됨 "
                    f"(스캔 {lv.scanned_count:,}곳 · {map_note})."
                )
                if not display_candidates:
                    st.info("상위 후보 단지의 실시간 매물을 확인하고 있어요...")
            else:
                summary_parts = [f"실시간 매물 확인 {len(lv.verified):,}곳"]
                if lv.unverified:
                    summary_parts.append(f"미확인 {len(lv.unverified):,}곳")
                if lv.unchecked:
                    summary_parts.append(f"미검사 {len(lv.unchecked):,}곳")
                st.caption(f"{' · '.join(summary_parts)} ({map_note}).")
                if not display_candidates:
                    if lv.scanned_count == 0 and lv.unchecked:
                        st.info(
                            "아직 실시간 매물 확인이 시작되지 않았어요. "
                            "아래 버튼으로 상위 단지의 실시간 매물을 확인해 보세요."
                        )
                    else:
                        next_step_hint = (
                            "조건을 완화하거나 추가 단지의 매물을 확인해 보세요."
                            if lv.unchecked
                            else "조건을 완화해 다시 검색해 보세요."
                        )
                        st.info(
                            f"상위 {lv.scanned_count:,}곳의 실시간 매물을 확인했으나 "
                            f"현재 조건에 맞는 활성 매물이 없었어요. {next_step_hint}"
                        )
        else:
            verified_keys = set()
            unverified_keys = set()
            display_candidates = result.candidates[:max_display]
            if total > max_display:
                st.caption(
                    f"전체 {total:,}곳 중 상위 {max_display}개 후보를 표시합니다 ({map_note})."
                )
            elif is_map_capped and max_map_markers is not None:
                st.caption(
                    f"후보 {total:,}곳을 모두 표시합니다 "
                    f"(지도에는 상위 {max_map_markers:,}곳 표시)."
                )
            else:
                st.caption(f"후보 {total:,}곳을 모두 표시합니다.")

        for rank, cand in enumerate(display_candidates, start=1):
            name = cand.building_name or cand.address or f"위치 #{cand.location_id}"
            area = f"{cand.latest_floor_space:.1f} m²" if cand.latest_floor_space else "정보 없음"
            preferred_suffix = (
                f" · 선호 조건 충족: {', '.join(cand.matched_preferred)}"
                if cand.matched_preferred
                else ""
            )
            commute_line = _format_candidate_commute_durations(
                cand,
                constraints,
                estimated=result.commute_minutes_estimated,
            )
            commute_md = f"  \n{commute_line}" if commute_line else ""
            cand_key = candidate_key(cand)
            live_line = _format_live_verification_summary(
                is_verified=cand_key in verified_keys,
                is_unverified=cand_key in unverified_keys,
                live_state=result.live_listings_by_candidate.get(cand_key),
            )
            live_md = f"  \n{live_line}" if live_line else ""
            is_selected = cand_key == selected_candidate_key
            btn_key = (
                f"inspect_ranked_{cand.location_id}_"
                f"{cand.housing_type.value}_{cand.deal.value}"
            )

            info_col, action_col = st.columns([7, 3], vertical_alignment="center")
            with info_col:
                st.markdown(
                    f"**{rank}. {name}**  \n"
                    f"{cand.address} · {_HOUSING_LABELS[cand.housing_type]} · "
                    f"{_DEAL_LABELS[cand.deal]}  \n"
                    f"{_format_candidate_price(cand)} · {area}"
                    f"{preferred_suffix}{commute_md}{live_md}"
                )
            with action_col:
                if st.button(
                    "상세 보는 중" if is_selected else "상세 보기",
                    key=btn_key,
                    disabled=is_selected,
                    use_container_width=True,
                ):
                    clicked_key = cand_key

        if (
            lv is not None
            and not live_scan_in_progress
            and len(lv.verified) < max_display
            and lv.unchecked
        ):
            verify_more_clicked = st.button(
                "추가 단지 실시간 매물 확인",
                key="verify_more_live_listings",
                use_container_width=True,
            )

    return RankedResultsAction(
        selected_candidate_key=clicked_key,
        selected_sort_criterion=changed_sort,
        verify_more_clicked=verify_more_clicked,
    )
