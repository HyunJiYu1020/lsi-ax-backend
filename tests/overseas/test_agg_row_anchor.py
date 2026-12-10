"""집계 ④ 전체 계정 표 — [수정] 중 행을 계정 밑으로 끌어 놓으면 그 계정을 품은 소계가 다시 계산된다.

- 직접 입력 행: 자리(anchor_key)를 정하면 소계에 더해지고, 행을 지우면 빠진다.
- 취합 추가 행: 같은 이름의 행을 모든 연구소에서 옮기고 소계 줄(cost_entries)을 다시 쓴다.
"""

import pytest
from fastapi import HTTPException

from app.accounts.overseas.endpoints.agg_manual import AggManual, AggManualRow, put_agg_manual
from app.accounts.overseas.endpoints.aggregate import get_aggregate_table
from app.accounts.overseas.endpoints.collect import _AnchorMove, _AnchorMoves, move_extra_row_anchors


def _tot(t, key="tot", j=0):
    return next(r.values[j] for r in t.rows if r.key == key)


def _ver(db):
    t = get_aggregate_table(mode="usd", db=db)
    return t.yyyymm, t.version_type


def test_manual_row_with_anchor_joins_the_subtotals_and_leaves_on_delete(db):
    ym, vt = _ver(db)
    before = get_aggregate_table(yyyymm=ym, version_type=vt, mode="usd", db=db)
    if _tot(before) is None:
        pytest.skip("1월 값이 없다")
    put_agg_manual(AggManual(rows=[AggManualRow(id="r1", label="시험", v=[1000.0] + [None] * 11, anchor_key="travel")]),
                   yyyymm=ym, version_type=vt, table="t1:usd", db=db)
    after = get_aggregate_table(yyyymm=ym, version_type=vt, mode="usd", db=db)
    assert _tot(after) == pytest.approx(_tot(before) + 1000.0)
    assert _tot(after, "labor") == _tot(before, "labor")  # 출장비는 인건비 밑이 아니다
    assert _tot(after, j=1) == _tot(before, j=1)

    put_agg_manual(AggManual(), yyyymm=ym, version_type=vt, table="t1:usd", db=db)
    gone = get_aggregate_table(yyyymm=ym, version_type=vt, mode="usd", db=db)
    assert _tot(gone) == pytest.approx(_tot(before))


def test_manual_row_without_anchor_stays_out(db):
    ym, vt = _ver(db)
    before = get_aggregate_table(yyyymm=ym, version_type=vt, mode="usd", db=db)
    put_agg_manual(AggManual(rows=[AggManualRow(id="r1", label="시험", v=[1000.0] + [None] * 11)]),
                   yyyymm=ym, version_type=vt, table="t1:usd", db=db)
    assert _tot(get_aggregate_table(yyyymm=ym, version_type=vt, mode="usd", db=db)) == _tot(before)


def test_top_of_table_rows_are_kept_and_stay_out_of_totals(db):
    """표 맨 위 자리(위 표 · 아래 표)는 저장되고, 어느 합계에도 더해지지 않는다."""
    ym, vt = _ver(db)
    before = get_aggregate_table(yyyymm=ym, version_type=vt, mode="usd", db=db)
    doc = put_agg_manual(AggManual(rows=[
        AggManualRow(id="r1", label="위 표 맨 위", v=[1000.0] + [None] * 11, anchor_key="__top__"),
        AggManualRow(id="r2", label="아래 표 맨 위", v=[1000.0] + [None] * 11, anchor_key="__top_ref__"),
    ]), yyyymm=ym, version_type=vt, table="t1:usd", db=db)
    assert [r.anchor_key for r in doc.rows] == ["__top__", "__top_ref__"]
    assert _tot(get_aggregate_table(yyyymm=ym, version_type=vt, mode="usd", db=db)) == _tot(before)


def test_bad_anchor_is_rejected(db):
    ym, vt = _ver(db)
    with pytest.raises(HTTPException):
        put_agg_manual(AggManual(rows=[AggManualRow(id="r1", label="시험", anchor_key="없는계정")]),
                       yyyymm=ym, version_type=vt, table="t1:usd", db=db)
    with pytest.raises(HTTPException):
        move_extra_row_anchors(_AnchorMoves(yyyymm=ym, version_type=vt, moves=[_AnchorMove(label="x", anchor_key="없는계정")]), db=db)


def test_unknown_label_moves_nothing(db):
    ym, vt = _ver(db)
    out = move_extra_row_anchors(_AnchorMoves(yyyymm=ym, version_type=vt, moves=[_AnchorMove(label="__없는 행__", anchor_key="travel")]), db=db)
    assert out["rows"] == 0


def test_moving_a_lab_extra_row_rewrites_subtotal_rows(db):
    """취합 추가 행을 기타경비 → 출장비 밑으로 옮기면 그 금액이 기타경비 쪽 소계에서 빠져 출장비 쪽 소계로 간다."""
    from sqlalchemy import select

    from app.accounts.overseas.cost_groups import GROUP_CALC
    from app.accounts.overseas.services.aggregate import group_tree
    from app.accounts.overseas.services.entries import entry_months_bulk
    from app.shared.models.common import CostEntry

    row = db.scalar(select(CostEntry).where(
        CostEntry.label.is_not(None), CostEntry.is_derived.is_(False), CostEntry.anchor_key == "misc"))
    if row is None:
        pytest.skip("기타경비 밑 추가 행이 없다")
    ym, vt, pk, label = row.yyyymm, row.version_type, row.scope_code, row.label
    amt = entry_months_bulk(db, [row], "orig").get(row.id) or []
    j = next((i for i, v in enumerate(amt) if v), None)
    if j is None:
        pytest.skip("금액이 있는 달이 없다")

    def heads():
        es = list(db.scalars(select(CostEntry).where(
            CostEntry.scope_code == pk, CostEntry.yyyymm == ym, CostEntry.version_type == vt,
            CostEntry.label.is_(None), CostEntry.category_code.in_(list(GROUP_CALC)))))
        ms = entry_months_bulk(db, es, "orig")
        return {e.category_code: (ms.get(e.id) or [None] * 12)[j] or 0.0 for e in es}

    before = heads()
    out = move_extra_row_anchors(_AnchorMoves(yyyymm=ym, version_type=vt, moves=[_AnchorMove(label=label, anchor_key="travel")]), db=db)
    assert out["rows"] >= 1
    after = heads()
    assert after["tot"] == pytest.approx(before["tot"])
    for g in GROUP_CALC:
        tree = group_tree(g)
        want = before.get(g, 0.0) + amt[j] * (("travel" in tree) - ("misc" in tree))
        assert after.get(g, 0.0) == pytest.approx(want), g
