"""합계 시트(part_code="TOTAL", 예 SARC:TOTAL) — 파트(CPU · GPU) 원본의 합으로만 만든다.

연구소가 파일로 보내는 합계 시트(Format)는 업로드 미리보기에서 파트 합과 맞대 보는 검증 재료로만 쓴다
(check_upload). 저장되는 값은 늘 파트 원본의 합이다. 파트 값을 바꾸는 쓰기(일괄 저장 · 추가 행 · 행 합치기 ·
시나리오 수정 저장)는 끝에 sync_total을 불러 합계 시트를 다시 만든다. 고친 파트 자신의 소계 줄도 이때
다시 쓴다(sync_for_pk · sync_totals).

합계 시트를 직접 고치는 길은 막는다(check_not_total) — 합계에서 고친 값을 파트에 어떤 비율로 나눌지가
정해지지 않았다.

다시 만드는 규칙:
- 월 칸: 파트들의 같은 줄(고정 계정은 계정 키, 추가 행은 row_key)을 더한다. 모든 파트가 빈칸인 달은 빈칸이다.
- 소계 줄은 파트에서 가져오지 않고, 다 만든 뒤 합계 시트 자신의 하위 합으로 다시 쓴다(services/subtotals.py).
  비율 줄은 저장하지 않는다 — 보는 쪽이 계산한다.
- 1Q~4Q · 연간 칸은 저장하지 않는다 — 보는 쪽이 월에서 계산한다(인력은 평균).
- 파트에 없는 추가 행은 합계 시트에서 지운다. 고정 계정 줄은 헤더(비고)를 남기고 값만 비운다.
- 조정(cost_adjustments)은 합계 시트에 넣지 않는다 — 편성표 총계 탭이 파트 조정을 더해 보여준다.
"""

from fastapi import HTTPException
from sqlalchemy import delete, insert, select
from sqlalchemy.orm import Session

from app.accounts.overseas.cost_groups import CATEGORY_LABELS, GROUP_CALC
from app.accounts.overseas.models import OverseasLab
from app.accounts.overseas.services.entries import entry_months_bulk
from app.accounts.overseas.services.labs import ACCOUNT_KEY, current_labs
from app.accounts.overseas.services.subtotals import sync_subtotals
from app.db.session import INCLUDE_SCENARIOS
from app.shared.core.periods import ym_year
from app.shared.models.common import SCENARIO_ORIGIN, CostEntry, CostEntryDetail

TOTAL = "TOTAL"
TOTAL_LOCKED = (
    "총계 시트는 고칠 수 없습니다 — 파트(CPU · GPU) 값의 합으로 자동 계산됩니다. 파트 시트에서 고치세요."
)
# 파일 총계와 파트 합의 차이를 넘기는 폭 — 저장 단위가 $라 K$ 양식에서 온 값은 반올림 꼬리가 남는다
# (cost_adjust의 소계 대조와 같은 폭).
EPS = 0.5


def _any(stmt):
    """세션의 "원본만" 조건을 뗀다 — 시나리오(SV01 …)의 합계 시트도 다시 만든다. scenario_code는 직접 건다."""
    return stmt.execution_options(**{INCLUDE_SCENARIOS: True})


def summed_key(category_code: str, is_custom: bool) -> bool:
    """합계 시트에 더해 넣는 줄인가 — 추가 행과 입력 계정(인력 포함). 소계 · 비율은 계산 줄이라 뺀다."""
    if is_custom:
        return True
    return category_code in CATEGORY_LABELS and category_code not in GROUP_CALC and category_code != "pct"


def is_total_pk(db: Session, pk: str) -> bool:
    part = db.scalar(select(OverseasLab.part_code).where(OverseasLab.pk == pk))
    return (part or "").upper() == TOTAL


def check_not_total(db: Session, pk: str) -> None:
    """합계 시트를 직접 고치는 쓰기를 막는다(400)."""
    if is_total_pk(db, pk):
        raise HTTPException(status_code=400, detail=TOTAL_LOCKED)


def total_pks(db: Session) -> dict[str, str]:
    """연구소 코드 -> 합계 시트 pk. 합계 시트가 있는 연구소(파트가 나뉜 연구소)만."""
    return {lab.lab_code: lab.pk for lab in current_labs(db) if (lab.part_code or "").upper() == TOTAL}


def part_pks(db: Session, lab_code: str) -> list[str]:
    """그 연구소의 사용 중인 파트 pk(합계 시트 제외). 꺼 둔 파트는 그 달 취합 · 집계에서 빠지므로 합계에도 넣지
    않는다 — 넣으면 합계가 화면에 보이는 파트들의 합과 달라진다."""
    return [
        lab.pk for lab in current_labs(db)
        if lab.lab_code == lab_code and lab.part_code and lab.part_code.upper() != TOTAL and lab.is_active
    ]


def lab_code_of(db: Session, pk: str) -> str | None:
    return db.scalar(select(OverseasLab.lab_code).where(OverseasLab.pk == pk))


def add_months(acc: list[float | None], ms: list[float | None]) -> list[float | None]:
    """빈칸(None)은 0으로 세지 않는다 — 모든 쪽이 빈칸인 달만 빈칸으로 남는다."""
    if len(acc) < len(ms):
        acc.extend([None] * (len(ms) - len(acc)))
    for i, v in enumerate(ms):
        if v is not None:
            acc[i] = (acc[i] or 0.0) + float(v)
    return acc


def sync_total(db: Session, yyyymm: int, version_type: str, scenario_code: str, lab_code: str) -> None:
    """그 연구소의 합계 시트(그 달 · 속보/실적 · 시나리오)를 파트 원본의 합으로 다시 만든다. 커밋은 부르는 쪽이 한다."""
    tot = total_pks(db).get(lab_code)
    if not tot:
        return
    parts = part_pks(db, lab_code)
    where = (
        CostEntry.account_key == ACCOUNT_KEY, CostEntry.yyyymm == yyyymm, CostEntry.version_type == version_type,
        CostEntry.scenario_code == scenario_code,
    )
    part_e = list(
        db.scalars(
            _any(
                select(CostEntry)
                .where(*where, CostEntry.scope_code.in_(parts), CostEntry.is_derived.is_(False))
                .order_by(CostEntry.id)
            )
        )
    ) if parts else []
    months = entry_months_bulk(db, part_e, "orig")
    sums: dict[str, list[float | None]] = {}
    src: dict[str, CostEntry] = {}  # 줄 -> 이름 · 자리를 가져올 첫 파트의 헤더
    for e in part_e:
        if not summed_key(e.category_code, e.label is not None):
            continue
        add_months(sums.setdefault(e.category_code, []), months.get(e.id) or [])
        src.setdefault(e.category_code, e)

    tot_e = {e.category_code: e for e in db.scalars(_any(select(CostEntry).where(*where, CostEntry.scope_code == tot)))}
    # 합계 시트에 따로 만든 계산 행(is_derived)은 값을 저장하지 않는 줄이라 건드리지 않는다.
    drop = [e.id for k, e in tot_e.items() if not e.is_derived and e.label is not None and k not in src]
    if drop:
        db.execute(_any(delete(CostEntry).where(CostEntry.id.in_(drop))))
    objs = {k: e for k, e in tot_e.items() if not e.is_derived and e.id not in drop}
    for k, s in src.items():
        e = tot_e.get(k)
        if e is not None and e.is_derived:
            continue
        if e is None:
            e = CostEntry(
                account_key=ACCOUNT_KEY, scope_code=tot, yyyymm=yyyymm, version_type=version_type,
                scenario_code=scenario_code, category_code=k,
            )
            db.add(e)
            objs[k] = e
        if s.label is not None:
            e.label, e.label_en, e.anchor_key = s.label, s.label_en, s.anchor_key
    db.flush()
    ids = {k: e.id for k, e in objs.items()}

    if ids:
        db.execute(
            delete(CostEntryDetail).where(
                CostEntryDetail.cost_entry_id.in_(list(ids.values())),
                CostEntryDetail.period_type.in_(("MONTH", "QUARTER", "YEAR")),
                CostEntryDetail.col_name == "",
            )
        )
    year = ym_year(yyyymm)
    rows = [
        {
            "cost_entry_id": ids[k], "year": year + i // 12, "period_type": "MONTH", "period": i % 12 + 1,
            "col_name": "", "amount": v,
        }
        for k, ms in sums.items() if k in ids
        for i, v in enumerate(ms)
        if v is not None
    ]
    if rows:
        db.execute(insert(CostEntryDetail), rows)
    sync_subtotals(db, yyyymm, version_type, scenario_code, [tot])


def sync_totals(db: Session, yyyymm: int, version_type: str, scenario_code: str = SCENARIO_ORIGIN) -> None:
    """합계 시트가 있는 연구소 전부를 다시 만들고, 그 달 모든 연구소의 소계 줄을 하위 합으로 다시 쓴다."""
    for lab_code in total_pks(db):
        sync_total(db, yyyymm, version_type, scenario_code, lab_code)
    sync_subtotals(db, yyyymm, version_type, scenario_code)


def sync_for_pk(db: Session, pk: str, yyyymm: int, version_type: str, scenario_code: str = SCENARIO_ORIGIN) -> None:
    """연구소(파트) 하나를 고친 뒤 — 그 소계 줄을 다시 쓰고, 그 연구소에 합계 시트가 있으면 다시 만든다."""
    sync_subtotals(db, yyyymm, version_type, scenario_code, [pk])
    code = lab_code_of(db, pk)
    if code and not is_total_pk(db, pk):
        sync_total(db, yyyymm, version_type, scenario_code, code)


def check_upload(
    db: Session, lab_pk: str, yyyymm: int, version_type: str,
    vals: dict[str, list[float | None]], part_vals: dict[str, dict[str, list[float | None]]] | None,
) -> tuple[dict[str, list[float | None]], list[tuple[str, int, float | None, float | None]], list[str]] | None:
    """업로드 미리보기의 합계 시트 1차 검증. 합계 시트 카드가 아니면 None.

    파트 값은 **같은 파일의 파트 시트**(part_vals)를 쓰고, 파일에 없는 파트는 저장된 원본(그 달 · 원본)을 쓴다 —
    반영하면 합계 시트는 그 둘의 합으로 저장된다(파일에 없는 파트는 이미 저장된 값이 그대로 남으므로).
    돌려주는 것: (계산한 합 — 계정 -> 12칸, 파일 값과 다른 칸 [(계정, 월 1~12, 파일 값, 합)], 저장값을 쓴 파트 pk)."""
    if not is_total_pk(db, lab_pk):
        return None
    code = lab_code_of(db, lab_pk)
    parts = part_pks(db, code) if code else []
    given = {pk: v for pk, v in (part_vals or {}).items() if pk in parts}
    from_db = [pk for pk in parts if pk not in given]
    calc: dict[str, list[float | None]] = {}
    for pv in given.values():
        for k, ms in pv.items():
            if summed_key(k, False):
                add_months(calc.setdefault(k, []), (ms or [])[:12])
    if from_db:
        es = [
            e for e in db.scalars(
                select(CostEntry).where(
                    CostEntry.account_key == ACCOUNT_KEY, CostEntry.yyyymm == yyyymm,
                    CostEntry.version_type == version_type, CostEntry.scope_code.in_(from_db),
                    CostEntry.is_derived.is_(False), CostEntry.label.is_(None),
                )
            )
            if summed_key(e.category_code, False)
        ]
        months = entry_months_bulk(db, es, "orig")
        for e in es:
            add_months(calc.setdefault(e.category_code, []), (months.get(e.id) or [])[:12])
    calc = {k: (ms + [None] * 12)[:12] for k, ms in calc.items()}
    diffs: list[tuple[str, int, float | None, float | None]] = []
    for k in [x for x in CATEGORY_LABELS if summed_key(x, False)]:
        f = ((vals or {}).get(k) or []) + [None] * 12
        c = calc.get(k) or [None] * 12
        for i in range(12):
            if f[i] is None and c[i] is None:
                continue
            if f[i] is None or c[i] is None or abs(float(f[i]) - c[i]) >= EPS:
                diffs.append((k, i + 1, None if f[i] is None else float(f[i]), c[i]))
    return calc, diffs, from_db
