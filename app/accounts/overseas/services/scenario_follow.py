"""원본이 바뀌면 그 달 시나리오가 따라간다.

  비용      연구소(파트) 단위. 시나리오 행은 늘 원본과 같다 — 새 원본으로 다시 복사한다. 조정(cost_adjustments)은
            행과 따로 있어 그대로 남으므로, 최종 = 새 원본 + 조정으로 다시 계산된다.
  증감분석  연구소 단위. 당월 속보 값 · 사유 두 칸 — 새 원본 + 수정표.
  외주용역  연구소 단위. 건별 월 칸 — 새 원본 + 수정표.

증감분석 · 외주용역의 수정표는 따로 저장하지 않는다(services/scenarios.py 머리 주석): "시나리오 값이 원본과 다른 칸"이
곧 수정표다. 그래서 원본을 덮어쓴 **뒤에는** 어느 칸이 수정표였는지 알 수 없다 — 원본을 쓰기 **전에** 떠 두고
(snapshot), 쓴 뒤에 원본이 실제로 바뀐 연구소만 다시 만든다(follow).

시나리오에 그 연구소 행이 아직 없으면(시나리오를 만든 뒤에 원본이 올라온 연구소) 표는 원래 원본을 그대로 보여주므로
손대지 않는다. 원본이 잠기면 시나리오도 잠기고(scenario_lock), 원본이
열려 있는 동안에는 모든 시나리오가 열려 있다 — 따라가기가 잠금을 넘을 일은 없다.

쓰는 법: 원본을 쓰는 서비스가 쓰기 전에 `snap = snapshot(db)`, 커밋 전에 `follow(db, snap)`.
"""

from dataclasses import dataclass, field

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.accounts.overseas.models import OverseasReasonRow, OverseasVendorRow, OverseasVendorRowDetail
from app.accounts.overseas.schemas import ScenarioReasonCell
from app.accounts.overseas.services.entries import entry_months_bulk
from app.accounts.overseas.services.labs import ACCOUNT_KEY, ALL_SCOPE
from app.accounts.overseas.services.scenarios import (
    _EPS, _REASON_COLS, _any, rebuild_lab, rebuild_reason, rebuild_vendor,
)
from app.accounts.overseas.services.total_sheet import sync_for_pk
from app.shared.core.periods import ym_year
from app.shared.models.common import SCENARIO_ORIGIN, CostEntry, CostEntryDetail, CostScenario

Month = tuple[int, str]  # (yyyymm, version_type)


@dataclass
class _MonthSnap:
    codes: list[str]
    # (code, pk) -> category_code -> (label, label_en, anchor_key, 월 값 12 × 해 수 — 다음 해 판만 바뀌어도 따라간다)
    cost: dict[tuple[str, str], dict[str, tuple]] = field(default_factory=dict)
    # (code, lab_code) -> (category_key, block) -> 열 값 묶음
    reason: dict[tuple[str, str], dict[tuple[str, str], dict]] = field(default_factory=dict)
    # (code, lab_code) -> row_no -> (머리 칸 묶음, 12칸)
    vendor: dict[tuple[str, str], dict[int, tuple]] = field(default_factory=dict)


def _differs(a: float | None, b: float | None) -> bool:
    return (a is None) != (b is None) or (a is not None and abs(a - b) >= _EPS)


def _scenario_months(db: Session, months: list[Month] | None) -> dict[Month, list[str]]:
    q = select(CostScenario.yyyymm, CostScenario.version_type, CostScenario.scenario_code).where(
        CostScenario.account_key == ACCOUNT_KEY, CostScenario.scenario_code != SCENARIO_ORIGIN,
    )
    out: dict[Month, list[str]] = {}
    for ym, vt, code in db.execute(q):
        if months is None or (ym, vt) in months:
            out.setdefault((ym, vt), []).append(code)
    return out


def _load_cost(db: Session, ym: int, vt: str, codes: list[str]) -> dict[tuple[str, str], dict[str, tuple]]:
    entries = list(
        db.scalars(
            _any(
                select(CostEntry).where(
                    CostEntry.account_key == ACCOUNT_KEY, CostEntry.yyyymm == ym, CostEntry.version_type == vt,
                    CostEntry.scenario_code.in_(codes), CostEntry.is_derived.is_(False),
                    CostEntry.scope_code != ALL_SCOPE, func.right(CostEntry.scope_code, 6) != ":TOTAL",
                )
            )
        )
    )
    months = entry_months_bulk(db, entries, "orig")
    out: dict[tuple[str, str], dict[str, tuple]] = {}
    for e in entries:
        out.setdefault((e.scenario_code, e.scope_code), {})[e.category_code] = (
            e.label, e.label_en, e.anchor_key, tuple(months[e.id]),
        )
    return out


def _load_reason(db: Session, ym: int, vt: str, codes: list[str]) -> dict:
    rows = db.scalars(
        _any(
            select(OverseasReasonRow).where(
                OverseasReasonRow.yyyymm == ym, OverseasReasonRow.version_type == vt, OverseasReasonRow.scenario_code.in_(codes),
            )
        )
    )
    out: dict = {}
    for r in rows:
        vals = {c: getattr(r, c) for c in _REASON_COLS if c != "source_file"}
        for c in ("plan_value", "prev_value", "cur_value", "diff_plan", "diff_prev"):
            vals[c] = float(vals[c]) if vals[c] is not None else None
        out.setdefault((r.scenario_code, r.lab_code), {})[(r.category_key, r.block)] = vals
    return out


def _load_vendor(db: Session, ym: int, vt: str, codes: list[str]) -> dict:
    rows = list(
        db.scalars(
            _any(
                select(OverseasVendorRow).where(
                    OverseasVendorRow.yyyymm == ym, OverseasVendorRow.version_type == vt, OverseasVendorRow.scenario_code.in_(codes),
                )
            )
        )
    )
    months: dict[int, list[float | None]] = {r.id: [None] * 12 for r in rows}
    if rows:
        for d in db.scalars(
            select(OverseasVendorRowDetail).where(
                OverseasVendorRowDetail.vendor_row_id.in_(list(months)), OverseasVendorRowDetail.year == ym_year(ym)
            )
        ):
            months[d.vendor_row_id][d.month - 1] = float(d.amount)
    out: dict = {}
    for r in rows:
        head = (r.category, r.project, r.company, r.description)
        out.setdefault((r.scenario_code, r.lab_code), {})[r.row_no] = (head, tuple(months[r.id]))
    return out


def snapshot(db: Session, months: list[Month] | None = None) -> dict[Month, _MonthSnap]:
    """원본을 쓰기 전에 부른다 — 시나리오가 있는 달(months를 주면 그 달만)의 원본 · 시나리오 값을 떠 둔다."""
    out: dict[Month, _MonthSnap] = {}
    for (ym, vt), codes in _scenario_months(db, months).items():
        all_codes = [SCENARIO_ORIGIN, *codes]
        out[(ym, vt)] = _MonthSnap(
            codes=codes,
            cost=_load_cost(db, ym, vt, all_codes),
            reason=_load_reason(db, ym, vt, all_codes),
            vendor=_load_vendor(db, ym, vt, all_codes),
        )
    return out


def _reason_edits(scen: dict, orig: dict) -> dict[str, ScenarioReasonCell]:
    cells: dict[str, ScenarioReasonCell] = {}
    for (cat, block), f in scen.items():
        o = orig.get((cat, block))
        if o is None:
            continue  # 원본에서 지운 줄 — 따라 지운다
        cell = ScenarioReasonCell(
            cur_value=f["cur_value"] if _differs(f["cur_value"], o["cur_value"]) else None,
            remark_plan=f["remark_plan"] if (f["remark_plan"] or "") != (o["remark_plan"] or "") else None,
            remark_prev=f["remark_prev"] if (f["remark_prev"] or "") != (o["remark_prev"] or "") else None,
        )
        if cell.cur_value is not None or cell.remark_plan or cell.remark_prev:
            cells[f"{cat}|{block}"] = cell
    return cells


def _vendor_edits(scen: dict, orig: dict) -> dict[str, list[float | None]]:
    cells: dict[str, list[float | None]] = {}
    for no, (_, vals) in scen.items():
        if no not in orig:
            continue
        o = orig[no][1]
        row = [v if v is not None and _differs(v, ov) else None for v, ov in zip(vals, o)]
        if any(v is not None for v in row):
            cells[str(no)] = row
    return cells


def _targets(before: dict, after: dict, codes: list[str]):
    """원본이 바뀐 범위(pk · lab_code)마다, 그 범위 행을 가진 시나리오 코드."""
    scopes = {s for c, s in before if c == SCENARIO_ORIGIN} | {s for c, s in after if c == SCENARIO_ORIGIN}
    for scope in sorted(scopes):
        if before.get((SCENARIO_ORIGIN, scope)) == after.get((SCENARIO_ORIGIN, scope)):
            continue
        for code in codes:
            if (code, scope) in before:
                yield scope, code


def follow(db: Session, snap: dict[Month, _MonthSnap]) -> int:
    """원본을 쓴 뒤 · 커밋 전에 부른다. 원본이 바뀐 연구소만 그 달 시나리오를 다시 만든다(비용은 새 원본 그대로,
    증감분석 · 외주용역은 새 원본 + 수정표).
    다시 만든 (시나리오, 연구소, 시트) 수를 돌려준다."""
    n = 0
    db.flush()
    for (ym, vt), s in snap.items():
        origin = [SCENARIO_ORIGIN]
        cost_now = _load_cost(db, ym, vt, origin)
        for pk, code in _targets(s.cost, cost_now, s.codes):
            rebuild_lab(db, ym, vt, code, pk, {}, {})
            sync_for_pk(db, pk, ym, vt, code)
            n += 1
        reason_now = _load_reason(db, ym, vt, origin)
        for lab_code, code in _targets(s.reason, reason_now, s.codes):
            cells = _reason_edits(s.reason[(code, lab_code)], s.reason.get((SCENARIO_ORIGIN, lab_code), {}))
            rebuild_reason(db, ym, vt, code, lab_code, cells, strict=False)
            n += 1
        vendor_now = _load_vendor(db, ym, vt, origin)
        for lab_code, code in _targets(s.vendor, vendor_now, s.codes):
            cells = _vendor_edits(s.vendor[(code, lab_code)], s.vendor.get((SCENARIO_ORIGIN, lab_code), {}))
            rebuild_vendor(db, ym, vt, code, lab_code, cells, strict=False)
            n += 1
    return n
