"""CP 계약 화면의 표 3개(① 인건비 단가표 · ② Overhead % · ③ 과제별 계약금액) — 계산 · 읽기 · 저장.

계산 규칙(화면의 회색 칸):
- ① 인건비 = Labor Cost × P/M
- ③ Man Month(c) = Dedicated(a) + Common(b)
- ③ Cost Year(d) = c × 그 직급(Job Title = CLs)의 Labor Cost. 단가표에 없는 직급은 들어온 d를 그대로 둔다
- ③ Cost Sum POC = Σd, MM Sum = Σc
- ③ Overhead and markup = (Cost Sum POC + Direct R&D) × Overhead %. Overhead %가 없으면 들어온 값 그대로
- ③ Total = Cost Sum POC + Direct R&D + Overhead and markup

업로드한 파일 값은 **다시 계산하지 않고** 그대로 저장한다(recalc=False) — 계약서 숫자가 계산식과 다르면
그걸 덮지 않고 노란 칸으로 알린다(ovh_mismatch). 화면에서 칸을 고치면 recalc=True로 표 전체를 다시 맞춘다.

저장은 services/cp.replace_cp_rows와 같은 함수를 지난다 — 검증 · 차수 · 적용 시점 규칙이 한 벌이다.
"""

import math

from fastapi import HTTPException
from sqlalchemy import delete, insert, select
from sqlalchemy.orm import Session

from app.accounts.overseas.models import OverseasCpRate, OverseasCpRow
from app.accounts.overseas.schemas import (
    CpRow,
    CpSheet,
    CpSheetCheck,
    CpSheetLine,
    CpSheetOut,
    CpSheetPoc,
    CpSheetRate,
    CpSheetTotals,
)
from app.accounts.overseas.services.cp import effective_set_at, next_version, replace_cp_rows
from app.accounts.overseas.services.labs import current_basis_yyyymm, to_yyyymm, ym_label

_PM_TOLERANCE = 0.005  # P/M 합계 ↔ MM Sum: 소수 둘째 자리 반올림 차이까지
_MONEY_TOLERANCE = 1.0  # 금액($) 비교: 1$ 미만 반올림 차이까지


def _round(v: float) -> float:
    """반올림(0.5는 올림). 파이썬 round는 짝수 쪽으로 붙어서 계약서(엑셀) 반올림과 1$씩 갈린다."""
    return float(math.floor(v + 0.5))


def _key(cl: str) -> str:
    return (cl or "").strip().upper()


def calc_sheet(sheet: CpSheet, recalc: bool) -> CpSheetOut:
    """표 3개의 계산 칸 · 합계 · 맞춰 보기를 채운다.

    recalc=False: 행 값(c · d · cost_sum · ovh · total …)은 들어온 그대로 두고 합계 · 맞춰 보기만 낸다.
    recalc=True: 위 계산 규칙으로 계산 칸을 전부 다시 채운다(화면에서 칸을 고쳤을 때)."""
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
    for p in sheet.pocs:
        lines = []
        for r in p.rows:
            line = CpSheetLine(title=r.title.strip(), a=r.a, b=r.b, c=r.c, d=r.d)
            if not recalc and not line.c:
                line.c = line.a + line.b  # 계약서에 Man Month 칸이 비어 있으면 (a)+(b)
            if recalc:
                line.c = line.a + line.b
                u = unit.get(_key(line.title))
                if u is not None:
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


def _rate_order(rows: list[OverseasCpRow], rates: list[OverseasCpRate]) -> list[OverseasCpRow]:
    """직급 행을 단가표 순서(VP → CL4 → …)로 — 저장 순서(직급명 가나다)로 두면 CL2가 VP 위로 올라간다.
    단가표에 없는 직급은 그 뒤에 원래 순서대로."""
    rank = {_key(r.cl): r.row_no for r in rates}
    return sorted(rows, key=lambda r: (r.poc_type, r.poc_proj, rank.get(_key(r.title), 10_000)))


def read_sheet(db: Session, year: int, as_of: int | str | None = None) -> CpSheetOut:
    """그 달(as_of, YYYYMM)에 저장돼 있던 표 3개 — 그 달 이하 가장 최근 세트. 안 주면 지금 편성 기준월.

    지금 편성 기준월이 아니면 read_only(조회 전용)다 — 지난 달 계약을 고치면 이미 마감 · 보고한 달의
    분기 정산액이 소급해서 바뀐다."""
    year_key = f"{int(year):04d}"
    cur = current_basis_yyyymm(db)
    ym = to_yyyymm(as_of) or cur
    set_ym = effective_set_at(db, year_key, ym)
    if set_ym is None:
        out = calc_sheet(CpSheet(year=year_key), recalc=False)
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
        out = calc_sheet(_sheet_from_db(year_key, _rate_order(rows, rates), rates), recalc=False)
        out.version = rows[0].version
        out.yyyymm = set_ym
        uploaded = max((r.uploaded_at for r in rows if r.uploaded_at), default=None)
        out.uploaded_at = uploaded.strftime("%Y.%m.%d %H:%M") if uploaded else ""
        out.note = f"{ym_label(ym)}에 저장돼 있던 {year}년 CP 계약({ym_label(set_ym)}부터 적용된 값)."
    out.as_of = ym
    out.current_yyyymm = cur
    out.read_only = ym != cur
    if out.read_only:
        out.note += f" 조회 전용 — 업로드 · 수정은 지금 편성 기준월({ym_label(cur)})에서만 된다."
    return out


def replace_cp_rates(db: Session, year: str, effective_from: int, version: int, rates: list[CpSheetRate]) -> None:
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
                    "year": year, "yyyymm": effective_from, "version": version, "row_no": i + 1,
                    "cl": r.cl.strip(), "labor_cost": r.labor_cost, "pm": r.pm, "labor": r.labor,
                }
                for i, r in enumerate(keep)
            ],
        )


def save_sheet(db: Session, sheet: CpSheet, effective_from: int) -> int:
    """표 3개를 그 적용 시점 세트로 저장하고 차수를 돌려준다. commit은 하지 않는다.

    행 값은 들어온 그대로 저장한다 — 화면에서 고친 표는 이미 /cp-sheet/calc를 지나 계산 칸이 맞춰져 있고,
    업로드한 표는 계약서 숫자를 그대로 남겨야 해서다. 비어 있는 인건비 · Man Month 칸만 채운다."""
    filled = calc_sheet(sheet, recalc=False)  # 빈 인건비 · Man Month 칸만 채운다(그 밖의 값은 그대로)
    rows = sheet_to_rows(filled)
    if not rows:
        raise HTTPException(400, "③ 과제별 계약금액에 직급 행이 하나도 없다. 저장하지 않았다.")
    version = next_version(db, sheet.year, effective_from)
    replace_cp_rows(db, rows, effective_from)
    replace_cp_rates(db, sheet.year, effective_from, version, filled.rates)
    return version


__all__ = ["calc_sheet", "read_sheet", "replace_cp_rates", "save_sheet", "sheet_to_rows"]
