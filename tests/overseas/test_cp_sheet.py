"""CP 계약 화면 표 3개(① 단가표 · ② Overhead % · ③ 과제별 계약금액) — 계산 · 저장 · 읽기.

저장 테스트는 실제 데이터가 없는 가짜 연도를 쓰고, db 픽스처가 끝나면 롤백한다.
"""

import pytest
from fastapi import HTTPException

from app.accounts.overseas.endpoints.collect import calc_cp_sheet, get_cp_sheet, save_cp_sheet
from app.accounts.overseas.schemas import CpSheet, CpSheetIn, CpSheetLine, CpSheetPoc, CpSheetRate

YEAR = "2094"


def _sheet(oh: float | None = 30) -> CpSheet:
    """목업 예시와 같은 숫자: VP 100,000 · CL4 80,000 · CL3 50,000 · CL2 30,000, Overhead 30%."""
    return CpSheet(
        year=YEAR, overhead_pct=oh, source_file="cp.xlsx",
        rates=[
            CpSheetRate(cl="VP", labor_cost=100000, pm=0.25),
            CpSheetRate(cl="CL4", labor_cost=80000, pm=1),
            CpSheetRate(cl="CL3", labor_cost=50000, pm=3.5),
            CpSheetRate(cl="CL2", labor_cost=30000, pm=12),
        ],
        pocs=[
            CpSheetPoc(
                type="POC", proj="Multi sensor camera", desc="35mm Main Camera", direct=300000,
                rows=[
                    CpSheetLine(title="VP", a=0.25), CpSheetLine(title="CL4", a=1),
                    CpSheetLine(title="CL3", a=3.5), CpSheetLine(title="cl2", a=12),
                ],
            )
        ],
    )


def test_calc_fills_every_computed_cell():
    # Cost Year는 그 줄의 a · b · Job Title을 고쳤을 때만 다시 계산한다 — 줄마다 (a)를 고친 것처럼 돌린다.
    out = _sheet()
    for i in range(len(out.pocs[0].rows)):
        out = calc_cp_sheet(body=out, mode="edit", changed=f"row|0|{i}|a")
    p = out.pocs[0]
    assert [r.c for r in p.rows] == [0.25, 1, 3.5, 12]
    assert [r.d for r in p.rows] == [25000, 80000, 175000, 360000]  # 직급은 대소문자 무시(cl2 = CL2)
    assert p.cost_sum == 640000 and p.mm_sum == 16.75
    assert p.ovh == 282000  # (640,000 + 300,000) × 30%
    assert p.total == 640000 + 300000 + 282000
    assert [r.labor for r in out.rates] == [25000, 80000, 175000, 360000]
    assert out.check and out.check.pm_ok and out.check.labor_ok
    assert out.totals.total == p.total and not out.ovh_mismatch


def test_without_overhead_pct_keeps_the_file_overhead():
    s = _sheet(oh=None)
    s.pocs[0].ovh = 12345
    out = calc_cp_sheet(body=s)
    assert out.pocs[0].ovh == 12345 and not out.pocs[0].ovh_mismatch


def test_unknown_title_keeps_its_cost_year():
    s = _sheet()
    s.pocs[0].rows.append(CpSheetLine(title="Intern", a=1, d=7777))
    out = calc_cp_sheet(body=s)
    assert out.pocs[0].rows[-1].d == 7777


def test_check_flags_rate_table_that_disagrees():
    s = _sheet()
    s.rates[0].pm = 9
    out = calc_cp_sheet(body=s)
    assert out.check and not out.check.pm_ok and not out.check.labor_ok


def _filled() -> CpSheet:
    """직급마다 Man Month · Cost Year를 맞게 채운 표."""
    s = _sheet()
    cost = {r.cl.upper(): r.labor_cost for r in s.rates}
    for r in s.pocs[0].rows:
        r.c, r.d = r.a, cost[r.title.upper()] * r.a
    return s


def _swapped() -> CpSheet:
    """CL4 · CL3 줄을 맞바꾼 표 — 합계는 그대로지만 직급별로는 틀린다."""
    s = _filled()
    rows = s.pocs[0].rows
    for k in ("a", "c", "d"):
        x, y = getattr(rows[1], k), getattr(rows[2], k)
        setattr(rows[1], k, y)
        setattr(rows[2], k, x)
    return s


def test_check_compares_each_grade():
    assert calc_cp_sheet(body=_filled()).check.grade_ok
    out = calc_cp_sheet(body=_swapped())
    assert out.check and out.check.pm_ok and out.check.labor_ok and not out.check.grade_ok
    assert {w.cell for w in out.warns if w.kind == "fix"} >= {"row|0|1|c", "row|0|2|c"}


def test_save_is_blocked_when_a_grade_disagrees(db):
    with pytest.raises(HTTPException) as e:
        save_cp_sheet(body=CpSheetIn(**_swapped().model_dump(), confirm_shrink=True), db=db)
    assert e.value.status_code == 400 and "CL4" in e.value.detail


def test_save_and_read_round_trip(db):
    computed = calc_cp_sheet(body=_filled())
    res = save_cp_sheet(body=CpSheetIn(**computed.model_dump(include=set(CpSheet.model_fields))), db=db)
    assert res["status"] == "ok"
    got = get_cp_sheet(year=int(YEAR), as_of=None, db=db)
    assert got.overhead_pct == 30
    assert [r.cl for r in got.rates] == ["VP", "CL4", "CL3", "CL2"]
    # 직급 행은 단가표 순서로 돌아온다(저장 순서인 가나다로 섞이지 않는다)
    assert [r.title for r in got.pocs[0].rows] == ["VP", "CL4", "CL3", "cl2"]
    assert got.pocs[0].total == computed.pocs[0].total and not got.read_only


def test_uploaded_values_are_kept_and_mismatch_is_flagged(db):
    computed = calc_cp_sheet(body=_filled())
    s = CpSheetIn(**computed.model_dump(include=set(CpSheet.model_fields)))
    s.pocs[0].ovh += 1000  # 계약서 Overhead가 계산식과 다르다
    s.pocs[0].total += 1000
    res = save_cp_sheet(body=s, db=db)
    got = res["sheet"]
    assert got.pocs[0].ovh == computed.pocs[0].ovh + 1000
    assert got.pocs[0].ovh_mismatch and got.ovh_mismatch


def test_shrinking_save_asks_first(db):
    computed = calc_cp_sheet(body=_filled())
    save_cp_sheet(body=CpSheetIn(**computed.model_dump(include=set(CpSheet.model_fields))), db=db)
    smaller = CpSheetIn(**computed.model_dump(include=set(CpSheet.model_fields)))
    smaller.pocs[0].rows = smaller.pocs[0].rows[:2]
    smaller.rates = smaller.rates[:2]  # 뺀 직급(CL3 · CL2)은 단가표에서도 빼야 직급별로 맞는다
    res = save_cp_sheet(body=smaller, db=db)
    assert res["status"] == "confirm" and "줄어듭니다" in res["note"]
    smaller.confirm_shrink = True
    assert save_cp_sheet(body=smaller, db=db)["status"] == "ok"


def test_read_keeps_the_file_order(db):
    """③ 과제별 계약금액은 계약서에 적힌 순서대로 — POC도 직급 행도 가나다순으로 다시 세우지 않는다."""
    s = _sheet()
    cost = {r.cl: r.labor_cost for r in s.rates}
    line = lambda t: CpSheetLine(title=t, a=1, c=1, d=cost[t])  # noqa: E731
    s.pocs = [
        CpSheetPoc(type="POC", proj="Zeta", rows=[line("CL2"), line("VP")]),
        CpSheetPoc(type="POC", proj="Alpha", rows=[line("VP"), line("CL4")]),
    ]
    s.rates = [CpSheetRate(cl=c, labor_cost=cost[c], pm=pm) for c, pm in (("VP", 2), ("CL4", 1), ("CL2", 1))]
    save_cp_sheet(body=CpSheetIn(**s.model_dump()), db=db)
    out = get_cp_sheet(year=int(YEAR), db=db)
    assert [(p.proj, [r.title for r in p.rows]) for p in out.pocs] == [("Zeta", ["CL2", "VP"]), ("Alpha", ["VP", "CL4"])]


def test_other_year_contract_is_kept_apart(db):
    """같은 달에 두 해 계약을 저장하면 연도별로 따로 쌓인다 — 다음 해 계약이 이번 해 계약을 덮지 않는다."""
    this_year = CpSheetIn(**calc_cp_sheet(body=_filled()).model_dump(include=set(CpSheet.model_fields)))
    save_cp_sheet(body=this_year, db=db)
    next_year = this_year.model_copy(deep=True)
    next_year.year = str(int(YEAR) + 1)
    next_year.pocs[0].proj = "Next year project"
    assert save_cp_sheet(body=next_year, db=db)["status"] == "ok"

    got_this = get_cp_sheet(year=int(YEAR), db=db)
    got_next = get_cp_sheet(year=int(YEAR) + 1, db=db)
    assert [p.proj for p in got_this.pocs] == ["Multi sensor camera"]
    assert [p.proj for p in got_next.pocs] == ["Next year project"]
    assert got_this.yyyymm == got_next.yyyymm == got_this.current_yyyymm


def test_years_list_has_viewed_year_and_saved_years(db):
    """연도 칩 목록 = 조회한 달의 연도 + 그 달까지 계약이 저장된 연도. 계약이 없는 해를 열어도 목록은 같다."""
    before = get_cp_sheet(year=int(YEAR), db=db)
    assert str(before.as_of // 100) in before.years and YEAR not in before.years
    save_cp_sheet(body=CpSheetIn(**calc_cp_sheet(body=_filled()).model_dump(include=set(CpSheet.model_fields))), db=db)
    after = get_cp_sheet(year=int(YEAR) + 1, db=db)
    assert not after.pocs and YEAR in after.years and str(int(YEAR) + 1) not in after.years
    assert after.years == sorted(after.years)


def test_dev_mode_saves_at_the_month_being_viewed(db, monkeypatch):
    """개발 모드에서는 지난 달 화면에서도 저장할 수 있고, 그 달 시점 세트로 들어간다 — 지난 해 계약 등록용."""
    from app.shared.core.config import settings

    monkeypatch.setattr(settings, "app_mode", "dev")
    past = 209412
    assert not get_cp_sheet(year=int(YEAR), as_of=past, db=db).read_only
    computed = calc_cp_sheet(body=_filled())
    body = CpSheetIn(**computed.model_dump(include=set(CpSheet.model_fields)), as_of=past, confirm_shrink=True)
    res = save_cp_sheet(body=body, db=db)
    assert res["status"] == "ok" and res["yyyymm"] == past
    got = get_cp_sheet(year=int(YEAR), as_of=past, db=db)
    assert got.yyyymm == past and got.pocs[0].total == computed.pocs[0].total


def test_prod_mode_ignores_the_viewed_month(db, monkeypatch):
    """운영 모드는 화면이 보낸 달을 보지 않는다 — 지난 달은 조회 전용이고, 저장은 편성 기준월이다."""
    from app.accounts.overseas.services.labs import edit_month
    from app.shared.core.config import settings

    monkeypatch.setattr(settings, "app_mode", "prod")
    past = 209412
    assert get_cp_sheet(year=int(YEAR), as_of=past, db=db).read_only
    computed = calc_cp_sheet(body=_filled())
    body = CpSheetIn(**computed.model_dump(include=set(CpSheet.model_fields)), as_of=past, confirm_shrink=True)
    assert save_cp_sheet(body=body, db=db)["yyyymm"] == edit_month(db)
