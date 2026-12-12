"""Focused single-step adaptive guided wizard UI components."""

from __future__ import annotations

from dataclasses import dataclass

import streamlit as st

from optihome.app.wizard import WizardState
from optihome.domain import (
    MAX_CANDIDATES,
    Candidate,
    CandidateKey,
    Deal,
    HousingType,
    Priority,
    QuestionTopic,
    RelaxationAction,
    RelaxationMode,
    RelaxationStatus,
    SearchCriteria,
    SearchOutcome,
    SearchResult,
    TransportMode,
    candidate_key,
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
    HousingType.DETACHED: "단독·다가구",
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


@dataclass(frozen=True, slots=True)
class WizardAction:
    """User action emitted by the guided wizard step card."""

    submitted_text: str | None = None
    reset_clicked: bool = False


def _step_heading(state: WizardState) -> str:
    if state.resolved_outcome is SearchOutcome.TARGET_REACHED:
        return f"{state.step_number}단계 · 검색 완료"
    if state.resolved_outcome is SearchOutcome.TOO_FEW:
        return f"{state.step_number}단계 · 결과 부족"
    if state.current_topic is not None:
        return f"{state.step_number}단계 · {_TOPIC_TITLES[state.current_topic]}"
    return f"{state.step_number}단계"


def _format_candidate_price(candidate: Candidate) -> str:
    if candidate.deal is Deal.WOLSE:
        return (
            f"{candidate.latest_amount_manwon:,}만원 / "
            f"월 {candidate.latest_monthly_rent_manwon:,}만원"
        )
    return f"{candidate.latest_amount_manwon:,}만원"


def render_wizard_card(state: WizardState) -> WizardAction:
    """Render the single-step guided wizard card with open-ended text input."""
    with st.container(border=True):
        st.caption(_step_heading(state))
        st.markdown(state.current_prompt)

        if state.relaxation_status is RelaxationStatus.RUNNING:
            st.info(
                "백그라운드에서 조건 완화 방안을 찾고 있어요 — 양보할 수 있는 조건을 알려주시거나, "
                "잠시만 기다리시면 추천 대안을 안내해 드릴게요."
            )
        elif (
            state.relaxation_status is RelaxationStatus.READY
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
        elif state.relaxation_status is RelaxationStatus.FAILED and state.relaxation_error:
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
                height=96,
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


def render_active_constraints(
    criteria: SearchCriteria,
    *,
    locked_relaxations: frozenset[RelaxationAction] = frozenset(),
) -> None:
    """Render a live summary card of all currently active search constraints."""
    with st.container(border=True):
        st.subheader("현재 검색 조건")

        if criteria.commute_constraints:
            commute_lines = [
                f"- **[{_PRIORITY_LABELS.get(c.priority, c.priority.value)}] {c.label}**: "
                f"{c.destination_query} "
                f"({c.max_travel_minutes}분, "
                f"{_TRANSPORT_LABELS.get(c.transport_mode, c.transport_mode.value.replace('_', ' '))})"
                for c in criteria.commute_constraints
            ]
            st.markdown("**통근 조건**\n" + "\n".join(commute_lines))
        else:
            st.markdown("**통근 조건:** _아직 설정되지 않음_")

        budget_parts: list[str] = []
        if criteria.budget.max_sale is not None:
            budget_parts.append(f"매매 ≤ {criteria.budget.max_sale:,}만원")
        if criteria.budget.max_deposit is not None:
            budget_parts.append(f"보증금 ≤ {criteria.budget.max_deposit:,}만원")
        if criteria.budget.max_monthly_rent is not None:
            budget_parts.append(f"월세 ≤ {criteria.budget.max_monthly_rent:,}만원")
        budget_text = " · ".join(budget_parts) if budget_parts else "_제한 없음_"
        st.markdown(f"**예산:** {budget_text}")

        deals_text = (
            ", ".join(_DEAL_LABELS[d] for d in criteria.deals)
            if criteria.deals is not None
            else "_무관_"
        )
        housing_text = (
            ", ".join(_HOUSING_LABELS[h] for h in criteria.housing_types)
            if criteria.housing_types is not None
            else "_무관_"
        )
        floor_text = (
            f"≥ {criteria.min_floor_space:.1f} m²"
            if criteria.min_floor_space is not None
            else "_무관_"
        )
        st.markdown(
            f"**거래 유형:** {deals_text}  \n"
            f"**주택 유형:** {housing_text}  \n"
            f"**최소 전용면적:** {floor_text}"
        )

        if locked_relaxations:
            locked_names = ", ".join(
                _RELAXATION_ACTION_LABELS[a]
                for a in RelaxationAction
                if a in locked_relaxations
            )
            st.caption(f"자동 완화에서 제외된 조건: {locked_names}")


def render_ranked_results(
    result: SearchResult,
    *,
    max_display: int = MAX_CANDIDATES,
    max_map_markers: int | None = DEFAULT_MAX_MAP_MARKERS,
    selected_candidate_key: CandidateKey | None = None,
) -> CandidateKey | None:
    """Render ranked candidate listings once ``SearchOutcome.TARGET_REACHED`` is reached.

    Returns the ``CandidateKey`` of the ranked candidate whose Inspect button was
    clicked on this render, or ``None`` if no ranked candidate was clicked.
    """
    clicked_key: CandidateKey | None = None
    with st.container(border=True):
        st.subheader("추천 후보 단지")
        total = len(result.candidates)
        is_map_capped = max_map_markers is not None and total > max_map_markers
        if total > max_display:
            map_note = (
                f"지도에는 상위 {max_map_markers:,}곳 표시"
                if is_map_capped and max_map_markers is not None
                else f"지도에 전체 {total:,}곳 표시"
            )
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

        for rank, cand in enumerate(result.candidates[:max_display], start=1):
            name = cand.building_name or cand.address or f"위치 #{cand.location_id}"
            area = f"{cand.latest_floor_space:.1f} m²" if cand.latest_floor_space else "정보 없음"
            preferred_suffix = (
                f" · 선호 조건 충족: {', '.join(cand.matched_preferred)}"
                if cand.matched_preferred
                else ""
            )
            cand_key = candidate_key(cand)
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
                    f"{_format_candidate_price(cand)} · {area}{preferred_suffix}"
                )
            with action_col:
                if st.button(
                    "상세 보는 중" if is_selected else "상세 보기",
                    key=btn_key,
                    disabled=is_selected,
                    use_container_width=True,
                ):
                    clicked_key = cand_key

    return clicked_key
