"""값 조회 도구는 빈칸인 달을 0으로 치지 않고 건너뛴다.

연구소가 아직 값을 올리지 않으면 12개월이 모두 빈칸(None)이다. 그 연구소가 하나 섞여 있어도 조회가 실패하면 안 되고,
빈칸을 0으로 쳐서 평균을 낮추면 안 된다.
"""

import asyncio

from app.mcp_server import NO_VALUE_NOTE, _compute_stats, _sum_leaves_by_month, _summarize_cost_entries
from app.shared.endpoints.chat import _cost_group_all_labs_hint, _tool_result_text

CHUI = {"key": "overseas", "step": "취합", "yyyymm_api": 204011, "version_type": "forecast"}


def _rows(lab, amounts, category="hc"):
    return [
        {"lab_pk": lab, "version_type": "forecast", "category_key": category, "yyyymm": 204011, "year": 2040, "month": m, "amount": a}
        for m, a in enumerate(amounts, 1)
    ]


def test_all_blank_lab_does_not_break_the_others():
    out = {g["lab_pk"]: g for g in _summarize_cost_entries(_rows("LABA", [10.0] * 12) + _rows("LABB", [None] * 12))}
    assert (out["LABA"]["sum"], out["LABA"]["avg"]) == (120.0, 10.0) and "blank_months" not in out["LABA"]
    blank = out["LABB"]
    assert (blank["sum"], blank["avg"], blank["note"]) == (None, None, NO_VALUE_NOTE)
    assert blank["blank_months"] == list(range(1, 13)) and "max" not in blank and blank["mom_pct_change"] == {}


def test_blank_months_are_left_out_not_counted_as_zero():
    s = _compute_stats({"1": 10.0, "2": None, "3": 30.0, "4": 60.0})
    assert (s["sum"], s["avg"]) == (100.0, 33.33)  # 세 달로 나눈다
    assert s["min"] == {"month": 1, "amount": 10.0} and s["max"] == {"month": 4, "amount": 60.0}
    assert s["blank_months"] == [2]
    # 빈 달을 사이에 둔 1월 → 3월은 전월 대비가 아니다
    assert s["mom_pct_change"] == {"4": 100.0}


def test_no_rows_stays_as_before():
    assert _compute_stats({}) == {"sum": 0, "avg": 0.0, "mom_pct_change": {}}


def test_group_month_is_blank_only_when_every_leaf_is_blank():
    rows = _rows("LABA", [5.0, None, None], "sal") + _rows("LABA", [1.5, 2.0, None], "bonus") + _rows("LABA", [9.0] * 3, "dep")
    months = _sum_leaves_by_month(rows, {"sal", "bonus"})
    assert months == {"1": 6.5, "2": 2.0, "3": None}
    assert _compute_stats(months)["sum"] == 8.5


def test_group_total_of_all_labs_goes_to_the_period_query():
    """취합에서 연구소 없이 집계 행을 물으면 기간 조회로 돌려보낸다 — 올라온 행을 다 더한 값은 화면의 전체 합계가 아니다."""
    hint = _cost_group_all_labs_hint("get_cost_group", {"group_key": "labor"}, CHUI)
    assert "get_cost_table(categories=['labor'], split='sum')" in hint
    # 도구를 실제로 부르지 않고 그 안내가 결과로 돌아간다
    assert asyncio.run(_tool_result_text("get_cost_group", {"group_key": "labor", "yyyymm": 204011, "version_type": "forecast"}, CHUI)) == (hint, True)
    # 리프가 하나뿐인 집계는 비용표의 줄 이름(그 리프)으로 돌려보낸다
    assert "categories=['outs']" in _cost_group_all_labs_hint("get_cost_group", {"group_key": "outx"}, CHUI)
    # 연구소를 정했으면 그대로 조회한다
    assert _cost_group_all_labs_hint("get_cost_group", {"group_key": "labor", "lab_pk": "LABA"}, CHUI) is None
    # 다른 도구 · 다른 화면 · 기간 조회를 못 쓰는 경영계획 버전은 그대로 둔다
    assert _cost_group_all_labs_hint("list_cost_entries", {"category_key": "hc"}, CHUI) is None
    assert _cost_group_all_labs_hint("get_cost_group", {"group_key": "labor"}, {**CHUI, "step": "집계"}) is None
    assert _cost_group_all_labs_hint("get_cost_group", {"group_key": "labor"}, {**CHUI, "version_type": ""}) is None
