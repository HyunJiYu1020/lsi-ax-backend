"""소계 줄(인건비 · 개발비 등 GROUP_CALC) 저장값 — 늘 하위 항목의 합으로 다시 써 둔다.

취합 비용 표는 소계를 하위 합으로 그린다. 연구소가 파일에 적어 보낸 소계가 하위 합과 달라도 표는 하위 합이고,
DB에도 같은 값이 있어야 소계 줄을 그대로 읽는 쪽(챗봇의 list_cost_entries 등)이 화면과 같은 값을 말한다.
그래서 하위 값을 바꾸는 쓰기(일괄 저장 · 계정 값 저장 · 추가 행 · 행 합치기 · 시나리오 수정 저장 · 합계 시트
재생성)는 끝에 이 함수를 부른다.

다시 만드는 규칙(비용 표 pl_rows와 같다):
- 월 칸: 그 소계 아래 리프 계정 + 그 아래에 얹힌 추가 행(anchor_key, 정하지 않았으면 기타경비, 합산 제외는 빼고)의 합.
  하나도 안 올라온 달은 빈칸이다(0이 아니다).
- 1Q~4Q · 연간 칸은 저장하지 않는다 — 보는 쪽이 월에서 계산한다. 파일에 적혀 온 소계 분기 · 연간도 지운다.
- 반올림: 리프는 저장된 원값($, 반올림 없이)을 그대로 더하고, 다 더한 뒤 소수 다섯째 자리에서 반올림한다
  (넷째 자리까지 남긴다). 리프마다 반올림한 뒤 더하지 않는다 — 합이 하위 원값 합과 어긋나지 않게.
- 조정(cost_adjustments)은 넣지 않는다 — 소계 줄에는 조정이 없고, 최종은 보는 쪽이 리프 조정을 더한다.
"""

from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import delete, insert, select
from sqlalchemy.orm import Session

from app.accounts.overseas.cost_groups import CATEGORY_LABELS, GROUP_CALC
from app.accounts.overseas.services.aggregate import ANCHORABLE, NO_ANCHOR, group_tree
from app.accounts.overseas.services.entries import entry_months_bulk
from app.accounts.overseas.services.labs import ACCOUNT_KEY
from app.db.session import INCLUDE_SCENARIOS
from app.shared.core.periods import ym_year
from app.shared.models.common import SCENARIO_ORIGIN, CostEntry, CostEntryDetail


def _any(stmt):
    """세션의 "원본만" 조건을 뗀다 — 시나리오(SV01 …)도 다시 만든다. scenario_code는 직접 건다."""
    return stmt.execution_options(**{INCLUDE_SCENARIOS: True})


_Q = Decimal("0.0001")


def _add(acc: list[Decimal | None], ms: list) -> None:
    """Decimal로 더한다 — float 합의 끝자리 오차가 반올림 경계를 넘지 않게."""
    if len(acc) < len(ms):
        acc.extend([None] * (len(ms) - len(acc)))
    for i, v in enumerate(ms):
        if v is not None:
            acc[i] = (acc[i] or Decimal(0)) + Decimal(str(v))


def sync_subtotals(
    db: Session, yyyymm: int, version_type: str, scenario_code: str = SCENARIO_ORIGIN, pks: list[str] | None = None,
) -> None:
    """그 달 · 속보/실적 · 시나리오의 소계 줄을 하위 합으로 다시 쓴다. pks가 None이면 그 달에 값이 있는 연구소 전부.
    커밋은 부르는 쪽이 한다."""
    where = [
        CostEntry.account_key == ACCOUNT_KEY, CostEntry.yyyymm == yyyymm, CostEntry.version_type == version_type,
        CostEntry.scenario_code == scenario_code, CostEntry.is_derived.is_(False),
    ]
    if pks is not None:
        if not pks:
            return
        where.append(CostEntry.scope_code.in_(pks))
    entries = list(db.scalars(_any(select(CostEntry).where(*where).order_by(CostEntry.id))))
    if not entries:
        return
    months = entry_months_bulk(db, entries, "orig")
    by_pk: dict[str, list[CostEntry]] = {}
    for e in entries:
        by_pk.setdefault(e.scope_code, []).append(e)

    trees = {g: group_tree(g) for g in GROUP_CALC}
    year = ym_year(yyyymm)
    for pk, es in by_pk.items():
        # 리프 계정과 추가 행을 "얹힐 계정 키 → 월 값" 하나로 모은다.
        leaf: dict[str, list[Decimal | None]] = {}
        for e in es:
            ms = months.get(e.id) or []
            if e.label is None:
                if e.category_code in CATEGORY_LABELS and e.category_code not in GROUP_CALC and e.category_code != "pct":
                    _add(leaf.setdefault(e.category_code, []), ms)
            elif e.anchor_key != NO_ANCHOR:
                _add(leaf.setdefault(e.anchor_key if e.anchor_key in ANCHORABLE else "misc", []), ms)
        head = {e.category_code: e for e in es if e.label is None and e.category_code in GROUP_CALC}
        sums: dict[str, list[Decimal | None]] = {}
        for g, tree in trees.items():
            acc: list[Decimal | None] = []
            # 소계 키에 바로 얹힌 추가 행도 그 소계와 위 소계에 들어간다(pl_rows의 extra_keys와 같다).
            for k, ms in leaf.items():
                if k in tree:
                    _add(acc, ms)
            if any(v is not None for v in acc) or g in head:
                sums[g] = acc
        if not sums:
            continue
        for g in sums:
            if g not in head:
                head[g] = CostEntry(
                    account_key=ACCOUNT_KEY, scope_code=pk, yyyymm=yyyymm, version_type=version_type,
                    scenario_code=scenario_code, category_code=g,
                )
                db.add(head[g])
        db.flush()
        ids = [head[g].id for g in sums]
        db.execute(
            delete(CostEntryDetail).where(
                CostEntryDetail.cost_entry_id.in_(ids),
                CostEntryDetail.period_type.in_(("MONTH", "QUARTER", "YEAR")),
                CostEntryDetail.col_name == "",
            )
        )
        rows = [
            {
                "cost_entry_id": head[g].id, "year": year + i // 12, "period_type": "MONTH", "period": i % 12 + 1,
                "col_name": "", "amount": v.quantize(_Q, rounding=ROUND_HALF_UP),
            }
            for g, ms in sums.items()
            for i, v in enumerate(ms)
            if v is not None
        ]
        if rows:
            db.execute(insert(CostEntryDetail), rows)
