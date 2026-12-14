"""집계 ①②③ 연구소별 표의 계산 행 — 그 표의 줄(연구소 · 합계)끼리 같은 달끼리 계산한다."""

import pytest
from fastapi import HTTPException

from app.accounts.overseas.services.aggregate import lab_table_derived_rows, to_17
from app.accounts.overseas.services.extra_rows import LAB_ROW_TOTAL, check_row_formula

M = list(range(1, 13))
ROWS = [
    {"label": "적용 환율", "key": "", "format": "rate", "values": to_17([1300.0] * 12, "avgnz"), "total": False},
    {"label": "합계", "key": "", "format": "krw", "values": to_17([100.0] * 12), "total": True},
    {"label": "SARC", "key": "SARC", "format": "krw", "values": to_17([float(m) for m in M]), "total": False},
    {"label": "SIRC", "key": "SIRC", "format": "krw", "values": to_17([10.0] * 6 + [None] * 6), "total": False},
    {"label": "TDC", "key": "TDC", "format": "krw", "values": to_17([None] * 12), "total": False},
]


def one(formula):
    return lab_table_derived_rows([("r1", "계산", formula)], ROWS)[0]


def test_sum_of_labs_keeps_table_unit_and_blank_months():
    r = one({"op": "sum_elementwise", "operands": ["SARC", "SIRC"]})
    assert r["format"] == "krw"
    assert r["values"][0] == 11.0 and r["values"][11] == 12.0  # SIRC 빈 달은 0으로 더한다
    assert r["values"][16] == sum(M) + 60.0
    assert one({"op": "sum_elementwise", "operands": ["TDC", "TDC"]})["values"][0] is None  # 재료가 모두 빈칸이면 빈칸


def test_share_of_total_divides_period_sums():
    r = one({"op": "share_elementwise", "operands": ["SARC"], "base": LAB_ROW_TOTAL})
    assert r["format"] == "pct"
    assert r["values"][0] == pytest.approx(1.0)
    assert r["values"][16] == pytest.approx(sum(M) / 1200 * 100)


def test_division_without_period_is_ratio_of_sums():
    r = one({"op": "div_elementwise", "operands": ["SARC", "SIRC"]})
    assert r["format"] == "raw"
    assert r["values"][0] == pytest.approx(0.1)
    assert r["values"][6] is None  # 분모가 빈칸(0)인 달은 계산할 수 없어 빈칸
    assert r["values"][12] == pytest.approx((1 + 2 + 3) / 30)  # 1Q = 분자 합 ÷ 분모 합


def test_average_period_folds_monthly_results():
    r = one({"op": "sub_elementwise", "operands": ["SARC", "SIRC"], "period": "avg"})
    assert r["values"][12] == pytest.approx(((1 - 10) + (2 - 10) + (3 - 10)) / 3)


def test_lab_table_formula_defaults_base_to_the_total_row():
    f = check_row_formula({"op": "share_elementwise", "operands": ["SARC"]}, lab_table=True)
    assert f["base"] == LAB_ROW_TOTAL
    with pytest.raises(HTTPException):
        check_row_formula({"op": "sub_elementwise", "operands": ["SARC"]}, lab_table=True)


def test_saved_calc_row_shows_on_both_unit_tables(db):
    """저장한 계산 행은 짝인 $ 표 · 원화 표 둘 다에 붙고, ④ 전체 계정 표의 추가 행 목록에는 안 섞인다.
    db 픽스처가 끝나면 롤백한다 — 개발 DB에 남지 않는다."""
    from app.accounts.overseas.endpoints.aggregate import get_lab_tables
    from app.accounts.overseas.endpoints.collect import upsert_extra_row
    from app.accounts.overseas.schemas import ExtraRowIn
    from app.accounts.overseas.services.extra_rows import read_extra_rows
    from app.accounts.overseas.services.versions import table_inputs

    inp = table_inputs(db, None, "cur", with_rate=False)
    before = get_lab_tables(db=db).tables["t3"]
    lab = next(r.key for r in before.rows if r.key)
    upsert_extra_row(body=ExtraRowIn(
        lab_pk="ALL:t3", version_type=inp.api_version, row_key="der_test_lab", label="테스트 비중",
        yyyymm=inp.extras_yyyymm, anchor_key="misc", is_derived=True,
        formula={"op": "share_elementwise", "operands": [lab]},
    ), db=db)

    out = get_lab_tables(db=db)
    for key in ("t3", "t4"):
        if key not in out.tables:
            continue
        [d] = [x for x in out.tables[key].derived_rows if x.row_key == "der_test_lab"]
        assert d.format == "pct" and len(d.values) == 17
    assert all(r.lab_pk != "ALL:t3" for r in read_extra_rows(db, inp.extras_yyyymm, inp.api_version))
    with pytest.raises(HTTPException):
        upsert_extra_row(body=ExtraRowIn(
            lab_pk="ALL:t3", version_type=inp.api_version, row_key="raw_test_lab", label="직접",
            yyyymm=inp.extras_yyyymm, v=[0.0] * 12,
        ), db=db)
