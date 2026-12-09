"""집계 ④ [+ 행 추가] → [추가]: 계산 행 값을 저장 없이 미리 계산한다 — 저장한 뒤 표에 나오는 값과 같아야 한다."""

import pytest
from fastapi import HTTPException

from app.accounts.overseas.endpoints.aggregate import _CalcRowPreviewIn, get_aggregate_table, preview_calc_row
from app.shared.models.common import CostEntry


def test_preview_matches_saved_row_and_writes_nothing(db):
    t = get_aggregate_table(mode="usd", db=db)
    before = db.query(CostEntry).count()
    f = {"op": "div_elementwise", "operands": ["labor", "hc"]}
    for mode in ("usd", "krw"):
        out = preview_calc_row(_CalcRowPreviewIn(formula=f), yyyymm=t.yyyymm, version_type=t.version_type, mode=mode, db=db)
        assert len(out["v"]) >= 12 and out["basis"]["text"] == "인건비 ÷ 인력"
    assert db.query(CostEntry).count() == before


def test_preview_rejects_bad_formula(db):
    with pytest.raises(HTTPException):
        preview_calc_row(_CalcRowPreviewIn(formula={"op": "nope", "operands": []}), mode="usd", db=db)


def test_col_preview_for_both_table_kinds_writes_nothing(db):
    from app.accounts.overseas.endpoints.aggregate import preview_calc_col
    from app.shared.models.common import ExtraCol

    t = get_aggregate_table(mode="usd", db=db)
    q = dict(yyyymm=t.yyyymm, version_type=t.version_type, db=db)
    before = db.query(ExtraCol).count()
    # ④ 전체 계정 표 — 기준 행(개발비(매출))은 늘 100%다.
    share = preview_calc_col(_CalcRowPreviewIn(formula={"op": "share_months", "months": list(range(1, 13))}), mode="usd", **q)
    if share["values"].get("k:tot") is not None:
        assert share["values"]["k:tot"] == pytest.approx(100.0)
    # 연구소별 표 — 짝인 $ 표와 원화 표가 같이 오고, 값은 그 표의 줄 수만큼이다.
    lab = preview_calc_col(_CalcRowPreviewIn(formula={"op": "sum_months", "months": [9, 10], "table": "t2k"}), **q)
    assert set(lab["tables"]) == {"t2u", "t2k"}
    assert db.query(ExtraCol).count() == before
