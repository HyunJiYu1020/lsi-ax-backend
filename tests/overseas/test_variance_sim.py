"""분석 › 증감분석 › 시뮬레이션(버전 A vs 버전 B) — 증감분석과 같은 계산인지, 자유 비교의 경계를
어떻게 다루는지.

가장 중요한 계약: 시뮬레이션에서 "26.09 속보 vs 26.08 실적"을 고르면 증감분석의 "26.09 속보 ·
전실행 대비"와 **같은 숫자**여야 한다. 두 화면이 같은 비교를 다르게 계산하면 어느 쪽을 보고해야
하는지 알 수 없다. 읽기 전용 API라 실제 DB를 그대로 읽는다(쓰지 않는다).
"""

import pytest
from fastapi import HTTPException

from app.accounts.overseas.endpoints import variance as ov

MONEY = {"abs": 1.0}


def _sim(db, **kw):
    try:
        return ov.get_variance_sim(db=db, **kw)
    except HTTPException as e:
        if e.status_code == 404:
            pytest.skip(f"비교할 데이터가 없다: {e.detail}")
        raise


def test_same_pair_matches_the_variance_screen(db):
    """26.09 속보 vs 26.08 실적 = 증감분석 26.09 속보의 전실행 대비 — 연구소별 요약 · 계정별 상세 모두."""
    sim = _sim(db, a_year=2026, a_month=9, a_kind="forecast", b_year=2026, b_month=8, b_kind="actual")
    try:
        labs = ov.get_variance_labs(basis_year=2026, base_version="prev", basis_month=9, db=db)
        table = ov.get_variance_table(basis_year=2026, base_version="prev", basis_month=9, db=db)
    except HTTPException as e:
        pytest.skip(f"비교할 데이터가 없다: {e.detail}")
    if labs.base_label != "26.08 실적":
        pytest.skip(f"전실행이 26.08 실적이 아니다({labs.base_label}) — 같은 쌍이 아니다")

    by_code = {r.lab_code: r for r in labs.labs}
    for row in sim.labs:
        ref = by_code[row.lab_code]
        for period in ("y", "m9", "q3"):
            s, r = row.cells[period], ref.cells[period]
            for f in ("cur", "base", "diff", "fx_local", "fx_usd", "fx_outside", "labor_outside",
                      "fx_outside_usd_basis", "labor_outside_usd_basis", "non_labor_outside_usd_basis"):
                assert getattr(s, f) == pytest.approx(getattr(r, f), **MONEY), f"{row.lab_code}/{period}/{f}"
    for period in ("y", "m9"):
        ref = {x.category_key: x for x in table.periods[period]}
        for x in sim.periods[period]:
            assert x.diff == pytest.approx(ref[x.category_key].diff, **MONEY), f"{period}/{x.category_key}"
            assert x.fx_usd == pytest.approx(ref[x.category_key].fx_usd, **MONEY)


def test_lab_rows_add_up_and_split_is_consistent(db):
    sim = _sim(db, a_year=2026, a_month=9, a_kind="forecast", b_year=2026, b_month=8, b_kind="actual")
    total = next(r for r in sim.labs if r.is_total)
    each = [r for r in sim.labs if not r.is_total]
    for period in ("y", "m9"):
        for f in ("diff", "fx_local", "fx_usd", "fx_outside_usd_basis", "fx_outside"):
            assert sum(getattr(r.cells[period], f) for r in each) == pytest.approx(
                getattr(total.cells[period], f), **MONEY), f"{period}/{f}"
        c = total.cells[period]
        assert c.diff == pytest.approx(c.fx + c.fx_outside, **MONEY)
        assert c.fx_outside_usd_basis == pytest.approx(c.diff - c.fx_usd, **MONEY)


def test_lab_scope_narrows_only_the_detail(db):
    """lab_scope는 계정별 상세만 좁힌다 — 요약은 늘 전체 연구소 줄을 다 준다."""
    every = _sim(db, a_year=2026, a_month=9, a_kind="forecast", b_year=2026, b_month=8, b_kind="actual")
    one = _sim(db, a_year=2026, a_month=9, a_kind="forecast", b_year=2026, b_month=8, b_kind="actual",
               lab_scope="DSRA")
    assert len(one.labs) == len(every.labs)
    dsra = next(r for r in one.labs if r.lab_code == "DSRA").cells["y"]
    tot = next(x for x in one.periods["y"] if x.category_key == "tot")
    assert tot.diff == pytest.approx(dsra.diff, **MONEY)


def test_same_version_twice_is_rejected(db):
    with pytest.raises(HTTPException) as e:
        ov.get_variance_sim(a_year=2026, a_month=9, a_kind="forecast",
                            b_year=2026, b_month=9, b_kind="forecast", db=db)
    assert e.value.status_code == 400


def test_plan_side_cannot_split_fx(db):
    """경영계획이 끼면 환차를 가르지 않는다(증감분석과 같은 규칙) — 환차 0, 증감 전부 환차外."""
    sim = _sim(db, a_year=2026, a_month=9, a_kind="forecast", b_year=2026, b_kind="plan", b_plan_no="P02")
    assert sim.split_fx is False
    c = next(r for r in sim.labs if r.is_total).cells["y"]
    assert c.fx == 0 and c.fx_local == 0 and c.fx_usd == 0
    assert c.fx_outside == pytest.approx(c.diff, **MONEY)
    assert c.fx_outside_usd_basis == pytest.approx(c.diff, **MONEY)


def test_empty_version_compares_as_zero_and_says_so(db):
    """값이 없는 버전은 404가 아니라 has_data=False로 0과 비교한다 — v3처럼 "0으로 비교된다"를 알린다.
    경영계획 쪽에 아무 달 속보의 추가 행을 빌려 붙여 '값 있음'이 되면 안 된다."""
    sim = _sim(db, a_year=2026, a_month=9, a_kind="forecast", b_year=2031, b_kind="plan", b_plan_no="P09")
    assert sim.a.has_data is True
    assert sim.b.has_data is False
    c = next(r for r in sim.labs if r.is_total).cells["y"]
    assert c.base == 0
    assert c.diff == pytest.approx(c.cur, **MONEY)


def test_plan_without_month_needs_plan_no(db):
    with pytest.raises(HTTPException) as e:
        ov.get_variance_sim(a_year=2026, a_month=9, a_kind="forecast", b_year=2026, b_kind="plan", db=db)
    assert e.value.status_code == 400
