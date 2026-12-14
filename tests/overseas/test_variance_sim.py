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
    sim = _sim(db, a_yyyymm=202609, a_version_type="forecast", b_yyyymm=202608, b_version_type="actual")
    try:
        labs = ov.get_variance_labs(yyyymm=202609, base_version="prev", db=db)
        table = ov.get_variance_table(yyyymm=202609, base_version="prev", db=db)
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
            if x.unit != "hc":  # 인력 행은 환차 칸이 없다(None)
                assert x.fx_usd == pytest.approx(ref[x.category_key].fx_usd, **MONEY)


def test_lab_rows_add_up_and_split_is_consistent(db):
    sim = _sim(db, a_yyyymm=202609, a_version_type="forecast", b_yyyymm=202608, b_version_type="actual")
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
    every = _sim(db, a_yyyymm=202609, a_version_type="forecast", b_yyyymm=202608, b_version_type="actual")
    one = _sim(db, a_yyyymm=202609, a_version_type="forecast", b_yyyymm=202608, b_version_type="actual",
               lab_scope="DSRA")
    assert len(one.labs) == len(every.labs)
    dsra = next(r for r in one.labs if r.lab_code == "DSRA").cells["y"]
    tot = next(x for x in one.periods["y"] if x.category_key == "tot")
    assert tot.diff == pytest.approx(dsra.diff, **MONEY)


def test_same_version_twice_is_rejected(db):
    with pytest.raises(HTTPException) as e:
        ov.get_variance_sim(a_yyyymm=202609, a_version_type="forecast",
                            b_yyyymm=202609, b_version_type="forecast", db=db)
    assert e.value.status_code == 400


def test_plan_side_splits_fx_with_plan_rates(db):
    """경영계획 쪽은 경영 환율로 원화 환산해 환차를 가른다(증감분석과 같은 규칙) — 증감 = 환차 + 환차外."""
    try:
        sim = _sim(db, a_yyyymm=202609, a_version_type="forecast", b_yyyymm=202601, b_version_type="plan", b_version_code="P02")
    except HTTPException as e:
        pytest.skip(f"경영계획 데이터 · 경영 환율이 없어 스킵: {e.detail}")
    c = next(r for r in sim.labs if r.is_total).cells["y"]
    assert c.fx_outside == pytest.approx(c.diff - c.fx, **MONEY)


def test_empty_version_compares_as_zero_and_says_so(db):
    """값이 없는 버전은 404가 아니라 has_data=False로 0과 비교한다 — v3처럼 "0으로 비교된다"를 알린다.
    경영계획 쪽에 아무 달 속보의 추가 행을 빌려 붙여 '값 있음'이 되면 안 된다."""
    sim = _sim(db, a_yyyymm=202609, a_version_type="forecast", b_yyyymm=203101, b_version_type="plan", b_version_code="P09")
    assert sim.a.has_data is True
    assert sim.b.has_data is False
    c = next(r for r in sim.labs if r.is_total).cells["y"]
    assert c.base == 0
    assert c.diff == pytest.approx(c.cur, **MONEY)


def test_plan_without_month_needs_version_code(db):
    with pytest.raises(HTTPException) as e:
        ov.get_variance_sim(a_yyyymm=202609, a_version_type="forecast", b_yyyymm=202601, b_version_type="plan", db=db)
    assert e.value.status_code == 400


def test_all_period_has_halves_and_sums_add_up(db):
    """'전 기간'은 연간 · 반기 · 분기 · 월 19개이고, 반기 = 두 분기 합 · 연간 = 두 반기 합이다."""
    sim = _sim(db, a_yyyymm=202609, a_version_type="forecast", b_yyyymm=202608, b_version_type="actual")
    assert [p.key for p in sim.period_list][:3] == ["y", "h1", "h2"] and len(sim.period_list) == 19
    tot = next(r for r in sim.labs if r.is_total).cells
    for f in ("diff", "fx_local", "fx_usd", "fx_outside"):
        assert getattr(tot["h1"], f) == pytest.approx(getattr(tot["q1"], f) + getattr(tot["q2"], f), **MONEY)
        assert getattr(tot["y"], f) == pytest.approx(getattr(tot["h1"], f) + getattr(tot["h2"], f), **MONEY)


def test_paired_periods_match_month_by_month(db):
    """A 3Q vs B 2Q = 같은 순서 달끼리(7↔4, 8↔5, 9↔6). 같은 버전이면 A 금액 = 그 버전의 3Q, B 금액 = 2Q."""
    sim = _sim(db, a_yyyymm=202609, a_version_type="forecast", b_yyyymm=202609, b_version_type="forecast",
               a_period="q3", b_period="q2")
    whole = _sim(db, a_yyyymm=202609, a_version_type="forecast", b_yyyymm=202608, b_version_type="actual")
    assert [p.key for p in sim.period_list] == ["sel"]
    assert sim.period_list[0].a_months == [7, 8, 9] and sim.period_list[0].b_months == [4, 5, 6]
    s, w = next(r for r in sim.labs if r.is_total), next(r for r in whole.labs if r.is_total)
    assert s.cells["sel"].cur == pytest.approx(w.cells["q3"].cur, **MONEY)
    assert s.cells["sel"].base == pytest.approx(
        _sim(db, a_yyyymm=202609, a_version_type="forecast", b_yyyymm=202608, b_version_type="actual",
             a_period="q2", b_period="q2").labs[0].cells["sel"].cur, **MONEY)


def test_period_lengths_must_match(db):
    with pytest.raises(HTTPException) as e:
        ov.get_variance_sim(a_yyyymm=202609, a_version_type="forecast", b_yyyymm=202608, b_version_type="actual",
                            a_period="q3", b_period="m2", db=db)
    assert e.value.status_code == 400 and "개월 수" in e.value.detail


def test_currency_modes(db):
    """달러 표: $→원 환차 0, 증감 = 현지→$ + 환차外. 현지통화 표: 환차 칸 없음, 통화가 섞이는 전체 줄은 비운다."""
    usd = _sim(db, a_yyyymm=202609, a_version_type="forecast", b_yyyymm=202608, b_version_type="actual", cm="usd")
    for r in usd.labs:
        c = r.cells["y"]
        assert c.fx_usd == 0
        assert c.diff == pytest.approx(c.fx_local + c.fx_outside, abs=0.01)
    loc = _sim(db, a_yyyymm=202609, a_version_type="forecast", b_yyyymm=202608, b_version_type="actual", cm="loc")
    total = next(r for r in loc.labs if r.is_total).cells["y"]
    assert total.cur is None and total.diff is None
    for r in loc.labs:
        if not r.is_total:
            c = r.cells["y"]
            assert c.fx is None and c.fx_local is None and c.diff == pytest.approx(c.fx_outside, abs=0.01)


def test_basis_rows_rebuild_summary(db):
    """엑셀 '계산 근거' 줄로 다시 계산한 증감 · 환차가 요약 값(checks)과 같다."""
    sim = _sim(db, a_yyyymm=202609, a_version_type="forecast", b_yyyymm=202608, b_version_type="actual", with_basis=True)
    for c in sim.checks:
        rows = [b for b in sim.basis if (c.lab_code == "ALL" or b.lab_code == c.lab_code)
                and (c.part == "계" or b.part == c.part)]
        diff = sum(b.a_usd * b.a_krw_rate - b.b_usd * b.b_krw_rate for b in rows)
        fx_usd = sum(b.a_usd * (b.a_krw_rate - b.b_krw_rate) for b in rows)
        assert diff == pytest.approx(c.diff, **MONEY), (c.lab_code, c.part)
        assert fx_usd == pytest.approx(c.fx_usd, **MONEY), (c.lab_code, c.part)


def test_quick_select_patterns(db):
    """기본 빠른 선택: 26.09 속보 기준 전월비 = 같은 버전 9월 vs 8월, 1월이면 전년 12월 실적의 12월."""
    from app.accounts.overseas.services import variance_sim as sim

    mom = sim.apply_pattern(db, "mom", 202609, "forecast", None)
    assert (mom.b_yyyymm, mom.b_version_type, mom.a_period, mom.b_period) == (202609, "forecast", "m9", "m8")
    jan = sim.apply_pattern(db, "mom", 202701, "forecast", None)
    assert (jan.b_yyyymm, jan.b_version_type, jan.b_period) == (202612, "actual", "m12")
    yoy = sim.apply_pattern(db, "yoy", 202609, "forecast", None)
    assert (yoy.a_period, yoy.b_period) == ("r:1-9", "r:1-9")
    inf = sim.infer_pattern(db, 202609, "forecast", None, 202609, "forecast", None, "q3", "q2")
    assert inf.ok and (inf.b_rel, inf.a_period_rel, inf.b_period_rel) == ("same", "cq", "pq")


def test_cp_is_shown_in_contract_dollars(db):
    """CP 줄은 계약 금액($)이라 현지→$ 환차가 없고, 현지통화 표에는 USD (계약)로 적는다. 계산 근거 합도 같다."""
    kw = dict(a_yyyymm=202609, a_version_type="forecast", b_yyyymm=202608, b_version_type="actual")
    krw, loc = _sim(db, **kw, with_basis=True), _sim(db, **kw, cm="loc")
    if not krw.cp_contract:
        pytest.skip(f"CP 계약이 없다: {krw.cp_note}")
    cp = next(r for r in krw.labs if r.lab_code == "CP").cells["y"]
    assert cp.fx_local == 0 and cp.cur > 0
    assert next(r for r in loc.labs if r.lab_code == "CP").currency == "USD (계약)"
    rows = [b for b in krw.basis if b.lab_code == "CP"]
    assert {b.currency for b in rows} == {"USD"}
    assert sum(b.a_usd * b.a_krw_rate for b in rows) == pytest.approx(cp.cur, **MONEY)
