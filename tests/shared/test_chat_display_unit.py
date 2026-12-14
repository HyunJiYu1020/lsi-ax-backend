"""화면 표시 단위에 맞춰 들어온 금액이 저장 단위($)로 환산되는지 — DB 없이 순수 함수만 본다.

저장은 $, 화면 기본 표시는 K$다. 그래서 기본(K$ 화면)에서 들어온 금액은
×1000이고, "$로 보여줘" 상태에서 들어온 금액은 이미 $라서 그대로 간다.
"""

import asyncio

import pytest

from app.shared.endpoints.chat import SAFE_NON_PREFIXED_TOOLS, _is_write_tool, _to_stored_dollar, _tool_result_text
from app.mcp_server import set_display_unit

DOLLAR = {"usd_unit": "dollar"}
KDOLLAR = {"usd_unit": "kdollar"}


def test_amount_untouched_when_screen_already_shows_dollars():
    args = {"lab_pk": "SARC:CPU", "amount": 1_200_000, "month": 9}
    assert _to_stored_dollar("upsert_cost_entry", args, DOLLAR)["amount"] == 1_200_000
    v = _to_stored_dollar("upsert_extra_row", {"v": [1_200_000, 0, None]}, DOLLAR)["v"]
    assert v == [1_200_000, 0, None]


def test_amount_is_multiplied_by_1000_when_screen_shows_kdollars():
    """화면 기본은 K$다 — 사용자가 "1,200"이라고 말하면 저장은 $1,200,000이어야 한다."""
    args = {"amount": 1200}
    assert _to_stored_dollar("upsert_cost_entry", args, KDOLLAR)["amount"] == 1_200_000
    assert _to_stored_dollar("upsert_cost_entry", args, {})["amount"] == 1_200_000  # 키가 없으면 기본(K$)
    # 월 12개 배열(upsert_extra_row의 v)도 같이 환산된다. None은 "그 달은 미등록"이라 건드리지 않는다.
    v = _to_stored_dollar("upsert_extra_row", {"v": [1200, 0, None]}, KDOLLAR)["v"]
    assert v == [1_200_000, 0, None]


def test_non_amount_tools_untouched():
    # 추가 열(upsert_cost_extra)은 금액이 아닐 수도 있어 환산 대상이 아니다 — 화면 입력칸도 그대로 쓴다.
    assert _to_stored_dollar("upsert_cost_extra", {"value": 1200}, KDOLLAR)["value"] == 1200
    assert _to_stored_dollar("list_cost_entries", {"month": 9}, KDOLLAR)["month"] == 9


def test_set_display_unit_runs_without_approval():
    assert "set_display_unit" in SAFE_NON_PREFIXED_TOOLS
    assert not _is_write_tool("set_display_unit")


def test_set_display_unit_normalizes_aliases():
    run = lambda unit: asyncio.run(set_display_unit(unit))  # noqa: E731
    assert run("$")["display_unit"] == "dollar"
    assert run("K$")["display_unit"] == "kdollar"
    # 저장값이 $라서 $ 모드는 그대로 보여주고(배수 1), K$ 모드가 1000으로 나눈다.
    assert run("dollar")["factor"] == 1
    assert run("kdollar")["factor"] == 0.001
    with pytest.raises(ValueError):
        run("원화")


def test_bad_unit_comes_back_as_readable_tool_error():
    """잘못된 unit은 MCP가 UnexpectedToolError로 감싸는데, chat.py가 원인(ValueError) 문구를 살려서
    모델에게 돌려줘야 스스로 고쳐 재시도할 수 있다."""
    text, is_error = asyncio.run(_tool_result_text("set_display_unit", {"unit": "원화"}, {}))
    assert is_error
    assert "dollar" in text and "kdollar" in text


def test_list_results_reach_the_model_as_json_arrays():
    """빈 목록은 '[]', 여러 원소는 JSON 배열 — 빈 문자열이면 모델이 다른 인자로 다시 불러 엉뚱한 목록을 답한다."""
    from app.shared.endpoints.chat import _result_text
    import json as _json

    assert _result_text([], False) == "[]"
    assert _json.loads(_result_text(['{"a": 1}', '{"a": 2}'], False)) == [{"a": 1}, {"a": 2}]
    assert _result_text(['{"a": 1}'], False) == '{"a": 1}'
    assert _result_text(["실패"], True) == "실패"


def test_form_col_tools_get_the_sheet_the_user_is_looking_at():
    """sheet를 빼고 부르면 보는 시트로 채우고, 모델이 적은 시트(사용자가 말한 시트)는 그대로 둔다."""
    from app.shared.endpoints.chat import _inject_sheet

    rsn = {"sheet_kind": "rsn"}
    assert _inject_sheet("list_form_cols", {}, rsn) == {"sheet": "rsn"}
    assert _inject_sheet("upsert_form_col", {"label": "x"}, rsn) == {"label": "x", "sheet": "rsn"}
    assert _inject_sheet("upsert_form_col", {"label": "x", "sheet": "cost"}, rsn)["sheet"] == "cost"
    assert _inject_sheet("list_form_cols", {}, {}) == {}
    assert _inject_sheet("list_form_cols", {}, {"sheet_kind": "xs"}) == {}
    assert _inject_sheet("save_overseas_category", {}, rsn) == {}


def test_agg_calc_col_goes_to_the_table_like_the_screen():
    """집계 계산 열은 화면 [+ 열 추가]처럼 lab_pk='ALL' · 보는 연구소별 표 — 모델이 연구소 코드를 넣어도 바로잡는다."""
    from app.shared.endpoints.chat import _inject_agg_col_scope as f

    share = {"op": "share_months", "months": list(range(1, 13))}
    agg = {"step": "집계", "agg_table": "t2k"}
    out = f("upsert_extra_col", {"lab_pk": "SARC", "is_derived": True, "formula": share}, agg)
    assert out["lab_pk"] == "ALL" and out["formula"]["table"] == "t2u"
    out = f("upsert_extra_col", {"is_derived": True, "formula": share}, {"step": "집계", "agg_table": "t1"})
    assert out["lab_pk"] == "ALL" and "table" not in out["formula"]
    raw = f("upsert_extra_col", {"label": "메모"}, {"step": "취합", "lab_pk": "SARC"})
    assert raw["lab_pk"] == "SARC"


def test_formula_without_is_derived_is_still_a_calc_col():
    from app.shared.endpoints.chat import _inject_agg_col_scope as f

    out = f("upsert_extra_col", {"formula": {"op": "share_months", "months": [1], "table": "t2u"}},
            {"step": "집계", "agg_table": "t2u"})
    assert out["is_derived"] is True and out["lab_pk"] == "ALL"
    assert f("upsert_extra_row", {"formula": {"op": "share_elementwise"}}, {"step": "집계"})["is_derived"] is True


def test_calc_col_without_op_goes_back_before_approval():
    from app.shared.endpoints.chat import _calc_col_op_hint as f

    assert "share_months" in f("upsert_extra_col", {"is_derived": True, "formula": {"months": [1]}})
    assert f("upsert_extra_col", {"is_derived": True, "formula": {"op": "share_months", "months": [1]}}) is None
    assert f("upsert_extra_col", {"label": "메모"}) is None
