"""비중(%) 계산 — 계산 행(share_elementwise) · 계산 열(share_months) · 연구소별 표의 계산 열."""

import pytest
from fastapi import HTTPException

from app.accounts.overseas.cost_groups import resolve_leaves
from app.accounts.overseas.services.aggregate import derived_columns, lab_table_columns
from app.accounts.overseas.services.extra_rows import check_col_formula, check_row_formula, eval_row_formula

LEAF = resolve_leaves("labor")[0]
TOT_LEAVES = resolve_leaves("tot")


def test_share_row_is_numerator_over_base_times_100():
    by_cat = {k: [10.0] * 12 for k in TOT_LEAVES}
    f = check_row_formula({"op": "share_elementwise", "operands": [LEAF], "base": "tot"})
    v, basis = eval_row_formula(by_cat, f)
    want = 10.0 / (10.0 * len(TOT_LEAVES)) * 100
    assert v[0] == pytest.approx(want, abs=1e-3)
    assert basis["annual"]["result"] == pytest.approx(want, abs=1e-3)  # 연간도 기간 합끼리 나눈다
    assert basis["share"]["num"][0] == 10.0 and len(basis["share"]["base"]) == 12


def test_share_row_base_defaults_to_total_and_zero_base_is_zero():
    f = check_row_formula({"op": "share_elementwise", "operands": [LEAF]})
    assert f["base"] == "tot"
    v, _ = eval_row_formula({LEAF: [0.0] * 12}, f)
    assert v[0] == 0.0


def test_share_col_on_account_table():
    rows = [("k:tot", [100.0] * 12, "usd", None), ("k:sal", [25.0] * 12, "usd", None),
            ("k:hc", [5.0] * 12, "hc", None), ("d:r1", [0.3] * 12, "usd", ([1.0] * 12, [2.0] * 12))]
    [c] = derived_columns([("9~10월 비중", "share_months", [9, 10], "tot")], rows)
    assert c["values"]["k:sal"] == pytest.approx(25.0)
    assert c["values"]["k:tot"] == pytest.approx(100.0)
    assert c["values"]["k:hc"] is None and c["values"]["d:r1"] is None  # 인력 · 비율 행은 비중을 내지 않는다


def test_sum_col_still_works_with_the_wider_tuple():
    [c] = derived_columns([("9~10월", "sum_months", [9, 10], None)], [("k:sal", [1.0] * 12, "usd", None)])
    assert c["values"]["k:sal"] == 2.0


def test_lab_table_share_uses_the_total_row():
    rows = [
        {"label": "환율", "format": "rate", "values": [1300.0] * 17, "total": False},
        {"label": "합계", "format": "krw", "values": [200.0] * 17, "total": True},
        {"label": "A", "format": "krw", "values": [50.0] * 17, "total": False},
        {"label": "B", "format": "krw", "values": [None] * 17, "total": False},
    ]
    [c] = lab_table_columns([("연간 비중", "share_months", list(range(1, 13)))], rows)
    assert c["values"] == [None, pytest.approx(100.0), pytest.approx(25.0), None]


def test_col_formula_table_is_normalised_to_the_usd_key():
    assert check_col_formula({"op": "share_months", "months": [1], "table": "t2k"})["table"] == "t2u"
    assert check_col_formula({"op": "share_months", "months": [1]})["base"] == "tot"
    with pytest.raises(HTTPException):
        check_col_formula({"op": "sum_months", "months": [1], "table": "t1"})


def test_lab_table_col_roundtrip_through_the_api(db):
    """① 개발비 표에 '연간 비중' 열을 붙이면 $ 표와 원화 표 양쪽에 나오고, ④ 전체 계정 표에는 안 나온다."""
    from app.accounts.overseas.endpoints.aggregate import get_aggregate_table, get_lab_tables
    from app.accounts.overseas.endpoints.collect import delete_extra_col, upsert_extra_col
    from app.accounts.overseas.schemas import ExtraColIn

    t = get_aggregate_table(mode="usd", db=db)
    ym, vt = t.yyyymm, t.version_type
    body = ExtraColIn(lab_pk="ALL", version_type=vt, yyyymm=ym, label="__시험 연간 비중__", is_derived=True,
                      formula={"op": "share_months", "months": list(range(1, 13)), "table": "t2k"})
    out = upsert_extra_col(body, db=db)
    assert out.lab_pk == "ALL:t2u" and out.formula["table"] == "t2u"

    tabs = get_lab_tables(yyyymm=ym, version_type=vt, db=db).tables
    for key in ("t2u", "t2k"):
        if key not in tabs:
            continue
        [c] = [c for c in tabs[key].derived_cols if c.label == "__시험 연간 비중__"]
        assert len(c.values) == len(tabs[key].rows)
        tot = next(i for i, r in enumerate(tabs[key].rows) if r.total)
        if tabs[key].rows[tot].values[16]:
            assert c.values[tot] == pytest.approx(100.0)
    assert all(c.label != "__시험 연간 비중__" for c in tabs["t3"].derived_cols)
    assert all(c.label != "__시험 연간 비중__" for c in get_aggregate_table(yyyymm=ym, version_type=vt, mode="usd", db=db).derived_cols)

    delete_extra_col(lab_pk="ALL:t2u", version_type=vt, label="__시험 연간 비중__", yyyymm=ym, step="집계", db=db)
    assert not get_lab_tables(yyyymm=ym, version_type=vt, db=db).tables["t3"].derived_cols
