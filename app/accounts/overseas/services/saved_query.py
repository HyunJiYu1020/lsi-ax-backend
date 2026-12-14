"""저장한 조회 — 비용 기간 조회의 조건에 이름을 붙여 두고 다시 연다(QUERY.md).

기준 버전(기준연월 · 속보/실적 · 시나리오)은 저장하지 않는다. 열 때 화면이 보는 버전으로 다시 읽으므로, 다음 달에
같은 이름을 열면 그 달 표가 나온다. 연도 범위는 저장한 그대로다(2024 ~ 2026으로 저장했으면 내년에도 2024 ~ 2026).
로그인이 없어 계정(해외연구소) 안에서 모두가 같은 목록을 본다.
"""

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.accounts.overseas.cost_groups import CATEGORY_LABELS
from app.accounts.overseas.schemas import CostQuerySpec, SavedQueryIn, SavedQueryOut
from app.accounts.overseas.services.cost_query import check_span
from app.accounts.overseas.services.labs import ACCOUNT_KEY, ALL_SCOPE
from app.accounts.overseas.services.versions import VERSION_TYPE_LABELS
from app.shared.models.generic import SavedQuery

NAME_MAX = 60
_GRAIN = {"month": "월별", "quarter": "분기별", "year": "연도별"}
_SPLIT = {"sum": "전체 연구소 합", "lab": "연구소마다", "part": "파트마다"}
_VALUE = {"orig": "원본", "adjust": "조정값"}


def summary(spec: CostQuerySpec) -> str:
    """조건을 한 줄로 — "2024 ~ 2026년 · 연도별 · 연구소마다 · 인건비 · 인력". 목록과 승인 카드가 같은 문장을 쓴다."""
    lo, hi = spec.from_year, spec.to_year
    lo, hi = (lo if lo is not None else hi), (hi if hi is not None else lo)
    years = "화면 버전의 해" if lo is None else (f"{lo}년" if lo == hi else f"{lo} ~ {hi}년")
    labs = (
        ", ".join("전체 연구소" if str(x).upper() == ALL_SCOPE else str(x) for x in spec.labs)
        if spec.labs else _SPLIT[spec.split]
    )
    cats = " · ".join(CATEGORY_LABELS.get(c, c) for c in spec.categories) if spec.categories else "모든 계정"
    if spec.version_types:
        kinds = " · ".join(VERSION_TYPE_LABELS.get(v, v) for v in spec.version_types)
        cols = f"버전마다({kinds}) 월 · 분기 · 연간"
    else:
        cols = _GRAIN[spec.grain]
    parts = [years, cols, labs, cats]
    if spec.value in _VALUE:
        parts.append(_VALUE[spec.value])
    return " · ".join(parts)


def _out(row: SavedQuery) -> SavedQueryOut:
    spec = CostQuerySpec(**row.spec)
    return SavedQueryOut(id=row.id, name=row.name, spec=spec, summary=summary(spec), updated_at=row.updated_at)


def list_saved(db: Session) -> list[SavedQueryOut]:
    rows = db.scalars(select(SavedQuery).where(SavedQuery.account_key == ACCOUNT_KEY).order_by(SavedQuery.name))
    return [_out(r) for r in rows]


def find(db: Session, name: str) -> SavedQueryOut | None:
    row = db.scalar(select(SavedQuery).where(SavedQuery.account_key == ACCOUNT_KEY, SavedQuery.name == name.strip()))
    return None if row is None else _out(row)


def save(db: Session, body: SavedQueryIn) -> SavedQueryOut:
    name = body.name.strip()
    if not name:
        raise HTTPException(400, "조회 이름을 입력하세요.")
    if len(name) > NAME_MAX:
        raise HTTPException(400, f"조회 이름은 {NAME_MAX}자까지입니다.")
    if body.spec.from_year is not None or body.spec.to_year is not None:
        lo = body.spec.from_year if body.spec.from_year is not None else body.spec.to_year
        hi = body.spec.to_year if body.spec.to_year is not None else body.spec.from_year
        check_span(lo, hi)
    spec = body.spec.model_dump(exclude_none=True)
    row = db.scalar(select(SavedQuery).where(SavedQuery.account_key == ACCOUNT_KEY, SavedQuery.name == name))
    if row is not None and not body.overwrite:
        raise HTTPException(
            409, f"'{name}' 조회가 이미 있습니다({summary(CostQuerySpec(**row.spec))}). 이 조건으로 바꾸려면 덮어쓰기로 다시 저장하세요."
        )
    if row is None:
        row = SavedQuery(account_key=ACCOUNT_KEY, name=name, spec=spec)
        db.add(row)
    else:
        row.spec = spec
    db.commit()
    db.refresh(row)
    return _out(row)


def delete(db: Session, query_id: int) -> int:
    row = db.scalar(select(SavedQuery).where(SavedQuery.account_key == ACCOUNT_KEY, SavedQuery.id == query_id))
    if row is None:
        raise HTTPException(404, "저장한 조회를 찾을 수 없습니다.")
    db.delete(row)
    db.commit()
    return query_id
