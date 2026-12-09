"""챗봇의 금액 수정은 사용자가 보고 있는 화면을 따른다.

- 기준정보 › CP 계약 탭: CP 계약 금액만(update_cp_contract_amount).
- 취합: 지금 고른 시나리오의 [수정] 창을 채운다(stage_scenario_edit) — 저장은 사용자가 창의 [저장]으로.
  원본(연구소가 올린 값)은 고치지 않는다 — 시나리오를 안 골랐으면 고르라고 안내한다.
- upsert_cost_entry(원본을 바로 고침)는 어느 화면에서도 막는다.
"""

import asyncio

from app.shared.endpoints.chat import (
    _write_block_hint,
    _inject_scenario,
    _is_write_tool,
    _screen_write_hint,
    _stage_block_hint,
    _stage_group_row_hint,
    _tool_result_text,
)

CHUI = {"key": "overseas", "step": "취합", "lab_pk": "SARC:CPU", "yyyymm_api": 202611, "version_type": "forecast"}


def test_stage_needs_a_scenario():
    assert "시나리오" in _stage_block_hint({**CHUI, "scenario_code": ""})
    assert _stage_block_hint({**CHUI, "scenario_code": "SV01"}) is None


def test_stage_on_collect_or_aggregate_whatever_the_tab():
    """집계에서는 탭과 상관없이 연구소별 계정 값을 고친다 — 탭 정보를 보지 않는다."""
    agg = {**CHUI, "step": "집계", "scenario_code": "SV01"}
    assert _stage_block_hint(agg) is None
    assert _stage_block_hint({**CHUI, "ref_tab": "CP 계약", "scenario_code": "SV01"}) is not None


def test_on_aggregate_the_lab_is_not_guessed():
    """집계 표는 전체 연구소 합이라 '지금 연구소'가 없다 — 취합에서 보던 연구소로 채우지 않는다."""
    ctx = {**CHUI, "step": "집계", "scenario_code": "SV01"}
    assert _inject_scenario("stage_scenario_edit", {"row": "sal"}, ctx).get("lab_pk") is None


def test_stage_takes_month_version_and_scenario_from_the_screen():
    """모델이 다른 달 · 다른 시나리오를 적어도 화면 값으로 덮는다. 연구소는 말한 게 없을 때만 지금 연구소."""
    got = _inject_scenario(
        "stage_scenario_edit",
        {"row": "sal", "months": [3], "amounts": [1], "yyyymm": 209901, "scenario_code": "SV09"},
        {**CHUI, "scenario_code": "SV01"},
    )
    assert (got["yyyymm"], got["version_type"], got["scenario_code"], got["lab_pk"]) == (202611, "forecast", "SV01", "SARC:CPU")
    got = _inject_scenario("stage_scenario_edit", {"row": "sal", "lab_pk": "CP"}, {**CHUI, "scenario_code": "SV01"})
    assert got["lab_pk"] == "CP"


def test_stage_does_not_ask_for_approval():
    """저장하지 않는 도구라 승인 팝업이 없다 — 창의 [저장]이 승인이다."""
    assert not _is_write_tool("stage_scenario_edit", {})


def test_cp_contract_only_on_the_cp_contract_tab():
    assert _screen_write_hint("update_cp_contract_amount", {"key": "overseas", "ref_tab": "CP 계약"}) is None
    assert _screen_write_hint("update_cp_contract_amount", CHUI) is not None
    assert _screen_write_hint("update_cp_contract_amount", {"key": "overseas", "ref_tab": "연구소"}) is not None


def test_origin_is_never_written_from_chat():
    assert _screen_write_hint("upsert_cost_entry", {**CHUI, "scenario_code": "SV01"}) is not None


def test_blocked_stage_never_reaches_the_tool():
    text, is_error = asyncio.run(_tool_result_text(
        "stage_scenario_edit", {"row": "sal", "months": [3], "amounts": [1]}, {**CHUI, "scenario_code": ""}
    ))
    assert is_error and "시나리오" in text


def test_subtotal_row_is_stopped_before_the_tool():
    """'인건비'는 급여 · 상여 · 복리후생을 더한 소계 줄이라 채우지 않고, 어느 항목인지 묻게 돌려보낸다."""
    text, is_error = asyncio.run(_tool_result_text(
        "stage_scenario_edit", {"row": "인건비", "months": [3], "amounts": [2000]}, {**CHUI, "scenario_code": "SV01"}
    ))
    assert is_error and "급여" in text
    # 하위 항목이 하나뿐인 소계(외주용역비)는 그 항목을 고치면 되므로 막지 않는다.
    assert _stage_group_row_hint("stage_scenario_edit", {"row": "외주용역비"}) is None
    assert _stage_group_row_hint("stage_scenario_edit", {"row": "sal"}) is None
