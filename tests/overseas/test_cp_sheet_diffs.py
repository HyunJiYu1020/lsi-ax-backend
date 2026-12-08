"""CP 계약 계산 — check(값 그대로 · diffs) · upload(계산 칸 채움 · 파일 값과 다른 칸) · edit(자동 계산 · warns)."""

from app.accounts.overseas.schemas import CpSheet
from app.accounts.overseas.services.cp_sheet import calc_sheet


def _sheet(**kw) -> CpSheet:
    base = dict(
        year="2026", overhead_pct=10,
        rates=[{"cl": "CL3", "labor_cost": 100, "pm": 2, "labor": 200}, {"cl": "CL4", "labor_cost": 200, "pm": 4, "labor": 800}],
        pocs=[{"type": "CP", "proj": "SoC", "rows": [
            {"title": "CL3", "a": 1.5, "b": 0.5, "c": 2, "d": 200},
            {"title": "CL4", "a": 3, "b": 1, "c": 4, "d": 800}],
            "cost_sum": 1000, "mm_sum": 6, "direct": 0, "ovh": 100, "total": 1100}],
    )
    base.update(kw)
    return CpSheet(**base)


def cells(out) -> dict[str, tuple[float, float]]:
    return {d.cell: (d.value, d.calc) for d in out.diffs}


def warn_cells(out) -> set[str]:
    """사람이 고칠 칸(fix)만."""
    return {w.cell for w in out.warns if w.kind == "fix"}


def affected_cells(out) -> set[str]:
    return {w.cell for w in out.warns if w.kind == "affected"}


def test_clean_file_has_no_diffs_or_warns():
    out = calc_sheet(_sheet(file_totals={"c": 6, "total": 1100}, file_rate_totals={"pm": 6, "labor": 1000}))
    assert out.diffs == [] and out.warns == []


def test_check_flags_wrong_cells_and_keeps_values():
    s = _sheet()
    s.pocs[0].rows[1].c = 4.2
    s.pocs[0].mm_sum = 6.2
    s.rates[1].labor = 900
    s.file_totals = {"total": 1200}
    s.file_rate_totals = {"pm": 5}
    out = calc_sheet(s)
    assert cells(out) == {
        "row|0|1|c": (4.2, 4.0), "poc|0|mm_sum": (6.2, 6.0), "rate|1|labor": (900, 800),
        "tot|total": (1200, 1100), "ratetot|pm": (5, 6),
    }
    assert out.pocs[0].rows[1].c == 4.2  # 값은 그대로 둔다


def test_upload_fills_calc_cells_and_reports_file_values():
    s = _sheet(file_totals={"total": 1200})
    s.pocs[0].rows[1].c = 4.2
    out = calc_sheet(s, "upload")
    assert out.pocs[0].rows[1].c == 4.0 and out.file_totals is None
    assert cells(out) == {"row|0|1|c": (4.2, 4.0), "tot|total": (1200, 1100)}
    assert calc_sheet(out).diffs == []


def test_edit_a_recalcs_row_cost_year_and_sums():
    s = _sheet()
    s.pocs[0].rows[0].a = 2.5  # CL3: c 2 → 3
    out = calc_sheet(s, "edit", "row|0|0|a")
    r = out.pocs[0].rows[0]
    p = out.pocs[0]
    assert (r.c, r.d) == (3, 300)
    assert (p.cost_sum, p.mm_sum, p.ovh, p.total) == (1100, 7, 110, 1210)
    assert out.totals.cost_sum == 1100 and out.totals.total == 1210
    # ① CL3 P/M 2 ≠ Man Month 합 3 → CL3 Man Month 칸, 합계 대조 칸
    assert warn_cells(out) == {"row|0|0|c", "ratetot|pm", "tot|mm_sum", "ratetot|labor", "tot|cost_sum"}
    # 틀린 Man Month에서 계산된 칸도 같이 칠한다(합계 줄의 고칠 칸은 fix로 한 번만)
    assert affected_cells(out) == {
        "row|0|0|d", "poc|0|cost_sum", "poc|0|mm_sum", "poc|0|ovh", "poc|0|total", "tot|c", "tot|d", "tot|ovh", "tot|total",
    }


def test_edit_labor_cost_keeps_cost_year_and_flags_it():
    s = _sheet()
    s.rates[0].labor_cost = 150  # CL3 인건비 200 → 300
    out = calc_sheet(s, "edit", "rate|0|labor_cost")
    assert out.rates[0].labor == 300
    assert out.pocs[0].rows[0].d == 200  # POC에 나눌 수 없어 그대로
    assert warn_cells(out) == {"row|0|0|d", "ratetot|labor", "tot|cost_sum"}
    assert affected_cells(out) == {"poc|0|cost_sum", "poc|0|ovh", "poc|0|total", "tot|d", "tot|ovh", "tot|total"}
    s2 = out.model_copy(deep=True)
    s2.pocs[0].rows[0].d = 300
    assert calc_sheet(s2, "edit", "row|0|0|d").warns == []


def test_edit_pm_flags_man_month_only():
    s = _sheet()
    s.rates[1].pm = 5
    out = calc_sheet(s, "edit", "rate|1|pm")
    assert warn_cells(out) == {"row|0|1|c", "ratetot|pm", "tot|mm_sum", "ratetot|labor", "tot|cost_sum"}
    s2 = out.model_copy(deep=True)
    s2.pocs[0].rows[1].b = 2  # CL4 c 4 → 5, d = 5 × 200
    fixed = calc_sheet(s2, "edit", "row|0|1|b")
    assert fixed.pocs[0].rows[1].d == 1000 and fixed.warns == []


def test_formulas_show_numbers_for_each_calc_cell():
    s = _sheet()
    s.pocs[0].rows[0].b = 1.5  # CL3: c 2 → 3
    f = calc_sheet(s, "edit", "row|0|0|b").formulas
    assert f["row|0|0|c"] == "1.5 + 1.5 = 3"
    assert f["row|0|0|d"] == "3 × 100 = 300"
    assert f["rate|1|labor"] == "200 × 4 = 800"
    assert f["poc|0|cost_sum"] == "300 + 800 = 1,100"
    assert f["poc|0|ovh"] == "(1,100 + 0) × 10% = 110"
    assert f["poc|0|total"] == "1,100 + 0 + 110 = 1,210"
    assert f["ratetot|pm"] == "2 + 4 = 6"
