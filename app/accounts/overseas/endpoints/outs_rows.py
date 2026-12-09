"""[업로드 양식 관리] › 외주용역 시트 [+ 행 추가] — 양식의 Total 줄 위에 미리 적어 두는 줄.

규칙:
- Category · Project name · Name of Company/Institution · Description / Purpose만 적는다. 월 금액은 연구소가 채운다.
- 줄은 만든 달(편성 중인 달)부터 그 뒤 달 양식에 붙는다. 지난달 양식에는 생기지 않는다.
- 삭제는 지운 달부터 양식에서 빠지는 것이다. 만든 달에 지우면 아예 없앤다. 이미 올린 외주용역 값은 건드리지 않는다.
- Category나 Project name이 Total · 합계로 시작하면 안 된다 — 업로드가 그 줄을 Total 줄로 읽는다.
"""

import re

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.accounts.overseas.models import OverseasOutsRow
from app.accounts.overseas.schemas import OutsRowIn, OutsRowOut
from app.accounts.overseas.services.labs import edit_month
from app.db.session import get_db

router = APIRouter()

_LIMITS = {"category": 100, "project": 200, "company": 200, "description": 500}
_LABEL = {"category": "Category", "project": "Project name", "company": "Name of Company/Institution",
          "description": "Description / Purpose"}
_TOTAL = re.compile(r"^\s*(total|합계|계\s*$)", re.IGNORECASE)


def _active(yyyymm: int):
    return (OverseasOutsRow.from_yyyymm <= yyyymm) & or_(
        OverseasOutsRow.to_yyyymm.is_(None), OverseasOutsRow.to_yyyymm > yyyymm
    )


def _list(db: Session, yyyymm: int) -> list[OutsRowOut]:
    rows = db.scalars(select(OverseasOutsRow).where(_active(yyyymm)).order_by(OverseasOutsRow.sort_order, OverseasOutsRow.id))
    return [
        OutsRowOut(id=r.id, category=r.category, project=r.project, company=r.company, description=r.description,
                   sort_order=r.sort_order, from_yyyymm=r.from_yyyymm, to_yyyymm=r.to_yyyymm)
        for r in rows
    ]


def _clean(body: OutsRowIn) -> dict[str, str]:
    v = {k: (getattr(body, k) or "").strip() for k in _LIMITS}
    if not any(v.values()):
        raise HTTPException(400, "Category · Project name · 업체 · 내용 중 하나는 적어야 합니다.")
    for k, n in _LIMITS.items():
        if len(v[k]) > n:
            raise HTTPException(400, f"{_LABEL[k]}은(는) {n}자까지입니다.")
    if _TOTAL.match(v["category"] or v["project"]):
        raise HTTPException(400, "Total · 합계로 시작하는 줄은 업로드가 Total 줄로 읽어서 쓸 수 없습니다.")
    return v


def _live(db: Session, row_id: int, ym: int) -> OverseasOutsRow:
    r = db.get(OverseasOutsRow, row_id)
    if r is None or not (r.from_yyyymm <= ym and (r.to_yyyymm is None or r.to_yyyymm > ym)):
        raise HTTPException(404, "이 달 양식에 없는 줄입니다.")
    return r


@router.get("/overseas/outs-rows", response_model=list[OutsRowOut])
def list_outs_rows(yyyymm: int | None = None, db: Session = Depends(get_db)) -> list[OutsRowOut]:
    """그 달 외주용역 시트 양식에 미리 적어 두는 줄. yyyymm을 안 주면 지금 편성 중인 달."""
    return _list(db, yyyymm or edit_month(db))


@router.post("/overseas/outs-rows", response_model=list[OutsRowOut])
def create_outs_row(body: OutsRowIn, db: Session = Depends(get_db)) -> list[OutsRowOut]:
    """줄을 만든다 — 지금 편성 중인 달부터 양식 맨 아래(Total 위)에 붙는다. 만든 뒤 그 달 목록을 돌려준다."""
    ym = edit_month(db)
    cur = _list(db, ym)
    db.add(OverseasOutsRow(**_clean(body), sort_order=max((c.sort_order for c in cur), default=0) + 1, from_yyyymm=ym))
    db.commit()
    return _list(db, ym)


@router.put("/overseas/outs-rows/{row_id}", response_model=list[OutsRowOut])
def update_outs_row(row_id: int, body: OutsRowIn, db: Session = Depends(get_db)) -> list[OutsRowOut]:
    """줄 글자를 고친다. 글자는 줄마다 하나라 그 줄이 붙는 모든 달 양식에 같이 바뀐다."""
    ym = edit_month(db)
    r = _live(db, row_id, ym)
    for k, v in _clean(body).items():
        setattr(r, k, v)
    db.commit()
    return _list(db, ym)


@router.delete("/overseas/outs-rows/{row_id}", response_model=list[OutsRowOut])
def delete_outs_row(row_id: int, db: Session = Depends(get_db)) -> list[OutsRowOut]:
    """지금 편성 중인 달부터 양식에서 뺀다. 지난달 양식은 남긴다. 만든 달에 지우면 아예 없앤다."""
    ym = edit_month(db)
    r = _live(db, row_id, ym)
    if r.from_yyyymm == ym:
        db.delete(r)
    else:
        r.to_yyyymm = ym
    db.commit()
    return _list(db, ym)
