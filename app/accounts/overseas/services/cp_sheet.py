"""CP 계약 화면의 표 3개(① 인건비 단가표 · ② Overhead % · ③ 과제별 계약금액) — 계산 · 읽기 · 저장.

계산 규칙(화면의 회색 칸):
- ① 인건비 = Labor Cost × P/M
- ③ Man Month(c) = Dedicated(a) + Common(b)
- ③ Cost Year(d) = c × 그 직급(Job Title = CLs)의 Labor Cost — 그 줄의 a · b · Job Title을 고쳤을 때만 다시 계산한다.
  Labor Cost를 고쳐도 d는 그대로다: 단가 차이를 어느 POC 줄에 나눌지 정할 수 없어서 사람이 d를 고친다.
- ③ Cost Sum POC = Σd, MM Sum = Σc
- ③ Overhead and markup = (Cost Sum POC + Direct R&D) × Overhead %. Overhead %가 없으면 들어온 값 그대로
- ③ Total = Cost Sum POC + Direct R&D + Overhead and markup

①과 ③은 같은 계약을 직급(CLs)으로 묶은 것과 POC로 펼친 것이다. 그래서 warns로 짚는다:
- 직급별: ③에서 그 직급 줄의 Man Month 합 = ① P/M (다르면 그 줄들의 Man Month 칸),
  맞는데 Cost Year 합 ≠ ① 인건비면 그 줄들의 Cost Year 칸. Man Month가 맞아야 Cost Year를 맞출 수 있어서 한쪽만 짚는다.
- 합계: ① P/M 합계 = ③ MM Sum 합계, ① 인건비 합계 = ③ Cost Sum POC 합계.

mode:
- check: 값은 들어온 그대로 두고 계산식과 다른 칸을 diffs로 짚는다(저장돼 있던 값 읽기 · 저장 전 빈칸 채우기).
- upload: 계산 칸을 계산식으로 채운다(d는 파일 값 그대로). 파일 값과 계산값이 달랐던 칸 · 파일 합계 줄을 diffs로 알린다.
- edit: 계산 칸을 계산식으로 채운다. changed(고친 칸 주소)가 ③ 줄의 a · b · Job Title이면 그 줄의 d도.

저장은 services/cp.replace_cp_rows와 같은 함수를 지난다 — 검증 · 적용 시점(편성 기준월) 규칙이 한 벌이다.
"""

import math
from typing import Literal

from fastapi import HTTPException
from sqlalchemy import delete, insert, select
from sqlalchemy.orm import Session

from app.accounts.overseas.models import OverseasCpRate, OverseasCpRow
from app.accounts.overseas.schemas import (
    CpRow,
    CpSheet,
    CpSheetCheck,
    CpSheetDiff,
    CpSheetLine,
    CpSheetOut,
    CpSheetPoc,
    CpSheetRate,
    CpSheetTotals,
    CpSheetWarn,
)
from app.accounts.overseas.services.cp import contract_years_at, effective_set_at, replace_cp_rows
from app.accounts.overseas.services.labs import current_basis_yyyymm, to_yyyymm, ym_label
from app.shared.core.config import settings

CalcMode = Literal["check", "upload", "edit"]

_PM_TOLERANCE = 0.005  # P/M 합계 ↔ MM Sum: 소수 둘째 자리 반올림 차이까지
_MONEY_TOLERANCE = 1.0  # 금액($) 비교: 1$ 미만 반올림 차이까지


def _round(v: float) -> float:
    """반올림(0.5는 올림). 파이썬 round는 짝수 쪽으로 붙어서 계약서(엑셀) 반올림과 1$씩 갈린다."""
    return float(math.floor(v + 0.5))


def _key(cl: str) -> str:
    return (cl or "").strip().upper()


def _changed_row(changed: str | None) -> tuple[int, int] | None:
    """고친 칸 주소가 ③ 줄의 a · b · Job Title이면 (POC 순번, 줄 순번) — 그 줄의 d를 다시 계산한다."""
    q = (changed or "").split("|")
    if len(q) == 4 and q[0] == "row" and q[3] in ("a", "b", "title") and q[1].isdigit() and q[2].isdigit():
        return int(q[1]), int(q[2])
    return None


def calc_sheet(sheet: CpSheet, mode: CalcMode = "check", changed: str | None = None) -> CpSheetOut:
    """표 3개의 계산 칸 · 합계 · 맞춰 보기(warns)를 채운다. mode는 모듈 설명 참고."""
    if mode == "check":
        out = _fill(sheet, recalc=False)
        out.diffs = _diffs(out, _fill(sheet, recalc=True), totals_base=out)
    else:
        cr = _changed_row(changed) if mode == "edit" else None
        out = _fill(sheet, recalc=True, d_rows=frozenset([cr] if cr else []))
        if mode == "upload":
            out.diffs = _diffs(_fill(sheet, recalc=False), out, totals_base=out)
            for x in out.diffs:
                x.msg = f"{x.label} : 파일 값 {_fmt(x.value)} → 계산값 {_fmt(x.calc)}"
        # 파일 합계 줄은 업로드 직후 한 번만 맞대 본다 — 계산 칸을 채웠으니 화면 합계 줄도 계산값이다.
        out.file_totals = None
        out.file_rate_totals = None
    out.warns = _warns(out)
    if out.check:
        out.check.grade_ok = not any(w.kind == "fix" and w.cell.startswith("row|") for w in out.warns)
    out.formulas = _formulas(out)
    return out


def _formulas(out: CpSheetOut) -> dict[str, str]:
    """계산 칸마다 그 칸의 숫자를 넣은 식 — 화면 값(out)으로 만든다. 결과는 계산식으로 나온 값이다."""
    f: dict[str, str] = {}

    def add(xs: list[float]) -> str:
        return " + ".join(_fmt(x) for x in xs) if xs else "0"

    for i, r in enumerate(out.rates):
        f[f"rate|{i}|labor"] = f"{_fmt(r.labor_cost)} × {_fmt(r.pm)} = {_fmt(r.labor_cost * r.pm)}"
    unit = {_key(r.cl): r.labor_cost for r in out.rates if r.cl.strip()}
    oh = out.overhead_pct
    for pi, p in enumerate(out.pocs):
        for i, r in enumerate(p.rows):
            f[f"row|{pi}|{i}|c"] = f"{_fmt(r.a)} + {_fmt(r.b)} = {_fmt(r.a + r.b)}"
            u = unit.get(_key(r.title))
            if u is not None:
                f[f"row|{pi}|{i}|d"] = f"{_fmt(r.c)} × {_fmt(u)} = {_fmt(_round(r.c * u))}"
        f[f"poc|{pi}|cost_sum"] = f"{add([r.d for r in p.rows])} = {_fmt(sum(r.d for r in p.rows))}"
        f[f"poc|{pi}|mm_sum"] = f"{add([r.c for r in p.rows])} = {_fmt(sum(r.c for r in p.rows))}"
        if oh is not None:
            f[f"poc|{pi}|ovh"] = f"({_fmt(p.cost_sum)} + {_fmt(p.direct)}) × {_fmt(oh)}% = {_fmt(_round((p.cost_sum + p.direct) * oh / 100))}"
        f[f"poc|{pi}|total"] = f"{_fmt(p.cost_sum)} + {_fmt(p.direct)} + {_fmt(p.ovh)} = {_fmt(p.cost_sum + p.direct + p.ovh)}"
    lines = [r for p in out.pocs for r in p.rows]
    for k in ("a", "b", "c", "d"):
        xs = [getattr(r, k) for r in lines]
        f[f"tot|{k}"] = f"{add(xs)} = {_fmt(sum(xs))}"
    for k in ("cost_sum", "mm_sum", "direct", "ovh", "total"):
        xs = [getattr(p, k) for p in out.pocs]
        f[f"tot|{k}"] = f"{add(xs)} = {_fmt(sum(xs))}"
    f["ratetot|pm"] = f"{add([r.pm for r in out.rates])} = {_fmt(sum(r.pm for r in out.rates))}"
    f["ratetot|labor"] = f"{add([r.labor for r in out.rates])} = {_fmt(sum(r.labor for r in out.rates))}"
    return f


def _fmt(v: float) -> str:
    return f"{v:,.2f}".rstrip("0").rstrip(".")


def _near(a: float, b: float, tol: float) -> bool:
    return abs(a - b) < tol


def _diffs(got: CpSheetOut, want: CpSheetOut, totals_base: CpSheetOut) -> list[CpSheetDiff]:
    """got(들어온 값)과 want(계산값)이 다른 칸. Cost Year(d)는 사람이 고치는 칸이라 여기서 보지 않는다(warns가 본다).

    합계 줄은 파일에 적힌 합계(got.file_totals)를 totals_base의 합계와 맞댄다 — check는 들어온 줄들의 합, upload는 계산값."""
    out: list[CpSheetDiff] = []

    def put(cell: str, label: str, v: float, c: float, tol: float) -> None:
        if not _near(v, c, tol):
            out.append(CpSheetDiff(cell=cell, label=label, value=v, calc=c))

    for i, (g, w) in enumerate(zip(got.rates, want.rates)):
        put(f"rate|{i}|labor", f"① {g.cl} 인건비", g.labor, w.labor, _MONEY_TOLERANCE)
    for pi, (gp, wp) in enumerate(zip(got.pocs, want.pocs)):
        name = gp.proj or gp.type or f"POC {pi + 1}"
        for i, (g, w) in enumerate(zip(gp.rows, wp.rows)):
            put(f"row|{pi}|{i}|c", f"{name} · {g.title} Man Month", g.c, w.c, _PM_TOLERANCE)
        put(f"poc|{pi}|cost_sum", f"{name} Cost Sum POC", gp.cost_sum, wp.cost_sum, _MONEY_TOLERANCE)
        put(f"poc|{pi}|mm_sum", f"{name} MM Sum", gp.mm_sum, wp.mm_sum, _PM_TOLERANCE)
        put(f"poc|{pi}|ovh", f"{name} Overhead and markup", gp.ovh, wp.ovh, _MONEY_TOLERANCE)
        put(f"poc|{pi}|total", f"{name} Total", gp.total, wp.total, _MONEY_TOLERANCE)
    base = totals_base
    tot = base.totals.model_dump()
    for k, v in (got.file_totals or {}).items():
        if k in tot:
            put(f"tot|{k}", f"③ 합계 {_TOT_LABEL.get(k, k)}", float(v), tot[k], _PM_TOLERANCE if k in _MM_KEYS else _MONEY_TOLERANCE)
    rt = got.file_rate_totals
    if rt is not None:
        if rt.pm is not None:
            put("ratetot|pm", "① 합계 P/M", rt.pm, base.rate_pm_sum, _PM_TOLERANCE)
        if rt.labor is not None:
            put("ratetot|labor", "① 합계 인건비", rt.labor, base.rate_labor_sum, _MONEY_TOLERANCE)
    return out


def _warns(out: CpSheetOut) -> list[CpSheetWarn]:
    """①(직급별)과 ③(POC별)이 맞지 않는 칸 — 자동으로 고칠 수 없어 사람이 고쳐야 하는 칸(fix)과,
    그 칸에서 계산돼 같이 틀린 칸(affected: 그 줄 Cost Year, 그 POC의 Cost Sum · MM Sum · Overhead · Total, 합계 줄)."""
    fix: dict[str, list[str]] = {}
    hit: dict[str, list[str]] = {}

    def put(d: dict[str, list[str]], cell: str, msg: str) -> None:
        if msg not in d.setdefault(cell, []):
            d[cell].append(msg)

    rows_of: dict[str, list[tuple[int, int, CpSheetLine]]] = {}
    for pi, p in enumerate(out.pocs):
        for i, r in enumerate(p.rows):
            rows_of.setdefault(_key(r.title), []).append((pi, i, r))
    for rate in out.rates:
        k = _key(rate.cl)
        rows = rows_of.get(k) if k else None
        if not rows:
            continue
        cl = rate.cl.strip()
        sc, sd = sum(r.c for _, _, r in rows), sum(r.d for _, _, r in rows)
        if not _near(sc, rate.pm, _PM_TOLERANCE):
            msg = f"{cl} Man Month 합 {_fmt(sc)} ≠ ① P/M {_fmt(rate.pm)} — {cl} 줄의 (a) · (b)를 고치세요"
            why = f"{cl} Man Month가 ① P/M과 맞지 않아 이 값도 달라졌습니다"
            for pi, i, _ in rows:
                put(fix, f"row|{pi}|{i}|c", msg)
                put(hit, f"row|{pi}|{i}|d", why)
                for c in ("cost_sum", "mm_sum", "ovh", "total"):
                    put(hit, f"poc|{pi}|{c}", why)
            for c in ("c", "d", "cost_sum", "mm_sum", "ovh", "total"):
                put(hit, f"tot|{c}", why)
        elif not _near(sd, rate.labor, _MONEY_TOLERANCE):
            msg = f"{cl} Cost Year 합 ${_fmt(sd)} ≠ ① 인건비 ${_fmt(rate.labor)} — {cl} 줄의 Cost Year를 고치세요"
            why = f"{cl} Cost Year가 ① 인건비와 맞지 않아 이 값도 달라졌습니다"
            for pi, i, _ in rows:
                put(fix, f"row|{pi}|{i}|d", msg)
                for c in ("cost_sum", "ovh", "total"):
                    put(hit, f"poc|{pi}|{c}", why)
            for c in ("d", "cost_sum", "ovh", "total"):
                put(hit, f"tot|{c}", why)
    if out.rates and out.pocs:
        t = out.totals
        if not _near(out.rate_pm_sum, t.mm_sum, _PM_TOLERANCE):
            msg = f"① P/M 합계 {_fmt(out.rate_pm_sum)} ≠ ③ MM Sum 합계 {_fmt(t.mm_sum)}"
            put(fix, "ratetot|pm", msg)
            put(fix, "tot|mm_sum", msg)
        if not _near(out.rate_labor_sum, t.cost_sum, _MONEY_TOLERANCE):
            msg = f"① 인건비 합계 ${_fmt(out.rate_labor_sum)} ≠ ③ Cost Sum POC 합계 ${_fmt(t.cost_sum)}"
            put(fix, "ratetot|labor", msg)
            put(fix, "tot|cost_sum", msg)
    w = [CpSheetWarn(cell=c, msg=" / ".join(m)) for c, m in fix.items()]
    w += [CpSheetWarn(cell=c, msg=" / ".join(m), kind="affected") for c, m in hit.items() if c not in fix]
    return w


_MM_KEYS = {"a", "b", "c", "mm_sum"}
_TOT_LABEL = {
    "a": "Dedicated (a)", "b": "Common (b)", "c": "Man Month", "d": "Cost Year", "cost_sum": "Cost Sum POC",
    "mm_sum": "MM Sum", "direct": "Direct R&D", "ovh": "Overhead and markup", "total": "Total",
}


def _fill(sheet: CpSheet, recalc: bool, d_rows: frozenset[tuple[int, int]] = frozenset()) -> CpSheetOut:
    """recalc=False면 들어온 값 그대로(빈 Man Month · 인건비 칸만 채움), True면 계산 칸을 계산식으로.

    d_rows: recalc=True일 때 Cost Year를 다시 계산할 줄((POC 순번, 줄 순번)) — 나머지 줄의 Cost Year는 그대로."""
    oh = sheet.overhead_pct
    rates = [
        CpSheetRate(
            cl=r.cl.strip(), labor_cost=r.labor_cost, pm=r.pm,
            labor=r.labor_cost * r.pm if recalc or not r.labor else r.labor,
        )
        for r in sheet.rates
    ]
    unit = {_key(r.cl): r.labor_cost for r in rates if r.cl.strip()}

    pocs: list[CpSheetPoc] = []
    for pi, p in enumerate(sheet.pocs):
        lines = []
        for i, r in enumerate(p.rows):
            line = CpSheetLine(title=r.title.strip(), a=r.a, b=r.b, c=r.c, d=r.d)
            if not recalc and not line.c:
                line.c = line.a + line.b  # 계약서에 Man Month 칸이 비어 있으면 (a)+(b)
            if recalc:
                line.c = line.a + line.b
                u = unit.get(_key(line.title))
                if u is not None and (pi, i) in d_rows:
                    line.d = _round(line.c * u)
            lines.append(line)
        poc = CpSheetPoc(
            type=p.type, proj=p.proj, desc=p.desc, rows=lines, cost_sum=p.cost_sum, mm_sum=p.mm_sum,
            direct=p.direct, ovh=p.ovh, total=p.total,
        )
        if recalc:
            poc.cost_sum = sum(x.d for x in lines)
            poc.mm_sum = sum(x.c for x in lines)
            if oh is not None:
                poc.ovh = _round((poc.cost_sum + poc.direct) * oh / 100)
            poc.total = poc.cost_sum + poc.direct + poc.ovh
        poc.ovh_mismatch = oh is not None and abs(poc.ovh - (poc.cost_sum + poc.direct) * oh / 100) > _MONEY_TOLERANCE
        pocs.append(poc)

    all_lines = [x for p in pocs for x in p.rows]
    totals = CpSheetTotals(
        a=sum(x.a for x in all_lines), b=sum(x.b for x in all_lines),
        c=sum(x.c for x in all_lines), d=sum(x.d for x in all_lines),
        cost_sum=sum(p.cost_sum for p in pocs), mm_sum=sum(p.mm_sum for p in pocs),
        direct=sum(p.direct for p in pocs), ovh=sum(p.ovh for p in pocs), total=sum(p.total for p in pocs),
    )
    rate_pm = sum(r.pm for r in rates)
    rate_labor = sum(r.labor for r in rates)
    check = None
    if rates and pocs:
        check = CpSheetCheck(
            pm_sum=rate_pm, mm_sum=totals.mm_sum, pm_ok=abs(rate_pm - totals.mm_sum) < _PM_TOLERANCE,
            labor_sum=rate_labor, cost_sum=totals.cost_sum,
            labor_ok=abs(rate_labor - totals.cost_sum) < _MONEY_TOLERANCE,
        )
    return CpSheetOut(
        year=sheet.year, overhead_pct=oh, rates=rates, pocs=pocs, source_file=sheet.source_file,
        file_totals=sheet.file_totals, file_rate_totals=sheet.file_rate_totals,
        rate_pm_sum=rate_pm, rate_labor_sum=rate_labor, totals=totals, check=check,
        ovh_mismatch=any(p.ovh_mismatch for p in pocs),
    )


def sheet_to_rows(sheet: CpSheet) -> list[CpRow]:
    """화면 표 → overseas_cp_rows 모양(POC 헤더값을 직급 행마다 반복)."""
    out: list[CpRow] = []
    for p in sheet.pocs:
        for r in p.rows:
            if not r.title.strip():
                continue
            out.append(
                CpRow(
                    year=sheet.year, poc_type=p.type.strip(), poc_proj=p.proj.strip(), poc_desc=p.desc, title=r.title.strip(),
                    dedicated=r.a, common=r.b, man_month=r.c, cost_year=r.d,
                    poc_cost_sum=p.cost_sum, poc_mm_sum=p.mm_sum, poc_direct=p.direct, poc_ovh=p.ovh, poc_total=p.total,
                    overhead_pct=sheet.overhead_pct, source_file=sheet.source_file,
                )
            )
    return out


def _sheet_from_db(year: str, rows: list[OverseasCpRow], rates: list[OverseasCpRate]) -> CpSheet:
    pocs: dict[tuple[str, str], CpSheetPoc] = {}
    for r in rows:
        key = (r.poc_type, r.poc_proj)
        if key not in pocs:
            pocs[key] = CpSheetPoc(
                type=r.poc_type, proj=r.poc_proj, desc=r.poc_desc, cost_sum=float(r.poc_cost_sum),
                mm_sum=float(r.poc_mm_sum), direct=float(r.poc_direct), ovh=float(r.poc_ovh), total=float(r.poc_total),
            )
        pocs[key].rows.append(
            CpSheetLine(title=r.title, a=float(r.dedicated), b=float(r.common), c=float(r.man_month), d=float(r.cost_year))
        )
    oh = next((float(r.overhead_pct) for r in rows if r.overhead_pct is not None), None)
    return CpSheet(
        year=year, overhead_pct=oh,
        rates=[CpSheetRate(cl=r.cl, labor_cost=float(r.labor_cost), pm=float(r.pm), labor=float(r.labor)) for r in rates],
        pocs=list(pocs.values()), source_file=rows[0].source_file if rows else "",
    )


def _file_order(rows: list[OverseasCpRow]) -> list[OverseasCpRow]:
    """계약서(또는 화면 표)에 적힌 순서 — POC도 직급 행도. 저장할 때 표 순서대로 한 번에 넣으므로
    id 순서가 곧 파일 순서다. POC는 그 POC의 첫 행이 나온 자리로 줄 세운다."""
    rows = sorted(rows, key=lambda r: r.id)
    first: dict[tuple[str, str], int] = {}
    for r in rows:
        first.setdefault((r.poc_type, r.poc_proj), r.id)
    return sorted(rows, key=lambda r: (first[(r.poc_type, r.poc_proj)], r.id))


def read_sheet(db: Session, year: int, as_of: int | None = None) -> CpSheetOut:
    """그 달(as_of, YYYYMM)에 저장돼 있던 표 3개 — 그 달 이하 가장 최근 세트. 안 주면 지금 편성 기준월.

    지금 편성 기준월이 아니면 read_only다 — 지난 달을 고치면 보고한 분기 정산액이 소급해서 바뀐다.
    개발 모드(APP_MODE=dev)에서는 어느 달이든 고칠 수 있다(그 달 시점 세트로 저장된다)."""
    year_key = f"{int(year):04d}"
    cur = current_basis_yyyymm(db)
    ym = to_yyyymm(as_of) or cur
    set_ym = effective_set_at(db, year_key, ym)
    if set_ym is None:
        out = calc_sheet(CpSheet(year=year_key))
        out.note = (
            f"{year}년 CP 계약이 {ym_label(ym)} 시점에 등록되지 않았다. 집계의 CP 정산 칸은 0이 아니라 빈칸이다."
        )
    else:
        rows = list(
            db.scalars(select(OverseasCpRow).where(OverseasCpRow.year == year_key, OverseasCpRow.yyyymm == set_ym))
        )
        rates = list(
            db.scalars(
                select(OverseasCpRate)
                .where(OverseasCpRate.year == year_key, OverseasCpRate.yyyymm == set_ym)
                .order_by(OverseasCpRate.row_no)
            )
        )
        out = calc_sheet(_sheet_from_db(year_key, _file_order(rows), rates))
        out.yyyymm = set_ym
        uploaded = max((r.uploaded_at for r in rows if r.uploaded_at), default=None)
        out.uploaded_at = uploaded.strftime("%Y.%m.%d %H:%M") if uploaded else ""
        out.note = f"{ym_label(ym)}에 저장돼 있던 {year}년 CP 계약({ym_label(set_ym)}부터 적용된 값)."
    out.as_of = ym
    # 연도 칩 — 조회 달의 연도(계약이 없어도 늘)와 그 뒤 연도만. 지난 해는 칩에서 빠진다.
    this_year = f"{ym // 100:04d}"
    out.years = sorted({this_year, *(y for y in contract_years_at(db, ym) if y >= this_year)})
    out.current_yyyymm = cur
    out.read_only = ym != cur and settings.app_mode != "dev"
    if out.read_only:
        out.note += f" 조회 전용 — 업로드 · 수정은 지금 편성 기준월({ym_label(cur)})에서만 된다."
    elif ym != cur:
        out.note += f" 개발 모드 — 저장하면 {ym_label(ym)} 시점 계약으로 들어간다."
    return out


def replace_cp_rates(db: Session, year: str, effective_from: int, rates: list[CpSheetRate]) -> None:
    """그 세트(yyyymm = effective_from)의 ① 단가표를 통째로 바꾼다. commit은 하지 않는다."""
    db.execute(delete(OverseasCpRate).where(OverseasCpRate.year == year, OverseasCpRate.yyyymm == effective_from))
    keep = [r for r in rates if r.cl.strip()]
    seen: set[str] = set()
    for r in keep:
        k = _key(r.cl)
        if k in seen:
            raise HTTPException(400, f"① 인건비 단가표에 직급 '{r.cl.strip()}'이 두 번 있다. 저장하지 않았다.")
        seen.add(k)
    if keep:
        db.execute(
            insert(OverseasCpRate),
            [
                {
                    "year": year, "yyyymm": effective_from, "row_no": i + 1,
                    "cl": r.cl.strip(), "labor_cost": r.labor_cost, "pm": r.pm, "labor": r.labor,
                }
                for i, r in enumerate(keep)
            ],
        )


def save_sheet(db: Session, sheet: CpSheet, effective_from: int) -> None:
    """표 3개를 그 적용 시점 세트로 저장한다. commit은 하지 않는다.

    행 값은 들어온 그대로 저장한다 — 화면의 표는 이미 /cp-sheet/calc(upload · edit)를 지나 계산 칸이 채워져 있다.
    비어 있는 인건비 · Man Month 칸만 채운다."""
    filled = calc_sheet(sheet)  # 빈 인건비 · Man Month 칸만 채운다(그 밖의 값은 그대로)
    rows = sheet_to_rows(filled)
    if not rows:
        raise HTTPException(400, "③ 과제별 계약금액에 직급 행이 하나도 없다. 저장하지 않았다.")
    replace_cp_rows(db, rows, effective_from)
    replace_cp_rates(db, sheet.year, effective_from, filled.rates)


__all__ = ["CalcMode", "calc_sheet", "read_sheet", "replace_cp_rates", "save_sheet", "sheet_to_rows"]
