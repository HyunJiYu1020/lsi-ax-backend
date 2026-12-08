"""[업로드 양식 관리] › [+ 열 추가] — 비용 시트 양식의 비고 오른쪽에 붙는 열.

규칙:
- 열은 만든 달(편성 중인 달)부터 그 뒤 달 양식에 붙는다. 지난달 양식에는 생기지 않는다.
- 삭제는 지운 달부터 양식에서 빠지는 것이다. 이미 올린 칸 값(업로드 추가 열)은 지우지 않는다. 만든 달에 지우면 아예 없앤다.
- 머리글은 양식의 정해진 머리글(계정코드 · 구분 · Cost Element · 월 · 분기 · 연간 · 비고)이나 같은 달의 다른 열과 겹치면
  안 된다 — 업로드가 머리글 글자로 열을 가린다.
- 순서는 열마다 하나(sort_order)다 — 바꾸면 그 열이 붙는 모든 달 양식에 같은 순서로 나간다. 열 순서는 머리글
  모양일 뿐 업로드가 머리글 글자로 열을 찾으므로, 지난달 양식으로 올린 파일도 그대로 읽힌다.
- 연구소가 채워 올린 값은 업로드 추가 열(extra_cols)로 들어온다 — 이 테이블은 양식 모양만 정한다.
"""

import re

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.accounts.overseas.models import OverseasFormCol
from app.accounts.overseas.schemas import FormColIn, FormColOrderIn, FormColOut
from app.accounts.overseas.services.labs import edit_month
from app.db.session import get_db

router = APIRouter()

MAX_LABEL = 60
_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
# 양식이 이미 쓰는 머리글 — 같은 글자의 열을 붙이면 업로드가 월 · 분기 · 비고 칸으로 읽는다.
_RESERVED = re.compile(
    r"^(계정코드|구분|costelement|비고|remarks?|memo|notes?|[1-4]q|q[1-4]|연간|합계|total|fy|ytd|\d{1,2}|'?\d{2}|20\d\d|"
    r"\d{1,2}월|" + "|".join(_MONTHS) + r")$"
)


def _norm(s: str) -> str:
    return re.sub(r"[\s.]+", "", (s or "").lower())


def _active(yyyymm: int):
    return (OverseasFormCol.from_yyyymm <= yyyymm) & or_(
        OverseasFormCol.to_yyyymm.is_(None), OverseasFormCol.to_yyyymm > yyyymm
    )


def _list(db: Session, yyyymm: int) -> list[FormColOut]:
    rows = db.scalars(select(OverseasFormCol).where(_active(yyyymm)).order_by(OverseasFormCol.sort_order, OverseasFormCol.id))
    return [FormColOut(id=r.id, label=r.label, sort_order=r.sort_order, from_yyyymm=r.from_yyyymm, to_yyyymm=r.to_yyyymm)
            for r in rows]


@router.get("/overseas/form-cols", response_model=list[FormColOut])
def list_form_cols(yyyymm: int | None = None, db: Session = Depends(get_db)) -> list[FormColOut]:
    """그 달 비용 시트 양식에 붙는 열. yyyymm을 안 주면 지금 편성 중인 달."""
    return _list(db, yyyymm or edit_month(db))


def _check_label(label: str, others: list[FormColOut]) -> str:
    label = (label or "").strip()
    if not label:
        raise HTTPException(400, "열 이름이 비어 있습니다.")
    if len(label) > MAX_LABEL:
        raise HTTPException(400, f"열 이름은 {MAX_LABEL}자까지입니다.")
    if _RESERVED.match(_norm(label)):
        raise HTTPException(400, f"‘{label}’은(는) 양식에 이미 있는 머리글(월 · 분기 · 연간 · 비고 등)이라 쓸 수 없습니다.")
    if any(_norm(c.label) == _norm(label) for c in others):
        raise HTTPException(400, f"‘{label}’ 열이 이미 있습니다.")
    return label


@router.post("/overseas/form-cols", response_model=list[FormColOut])
def create_form_col(body: FormColIn, db: Session = Depends(get_db)) -> list[FormColOut]:
    """열을 만든다 — 지금 편성 중인 달부터 양식에 붙는다. 만든 뒤 그 달 목록을 돌려준다."""
    ym = edit_month(db)
    cur = _list(db, ym)
    label = _check_label(body.label, cur)
    db.add(OverseasFormCol(label=label, sort_order=max((c.sort_order for c in cur), default=0) + 1, from_yyyymm=ym))
    db.commit()
    return _list(db, ym)


@router.put("/overseas/form-cols/order", response_model=list[FormColOut])
def order_form_cols(body: FormColOrderIn, db: Session = Depends(get_db)) -> list[FormColOut]:
    """열 순서를 바꾼다 — 지금 편성 중인 달 양식에 붙는 열을 빠짐없이, 겹치지 않게 적어야 한다."""
    ym = edit_month(db)
    cur = {c.id for c in _list(db, ym)}
    if len(body.ids) != len(set(body.ids)) or set(body.ids) != cur:
        raise HTTPException(400, "열 목록이 바뀌었습니다. 창을 다시 열어 주세요.")
    for i, cid in enumerate(body.ids, start=1):
        db.get(OverseasFormCol, cid).sort_order = i
    db.commit()
    return _list(db, ym)


@router.put("/overseas/form-cols/{col_id}", response_model=list[FormColOut])
def rename_form_col(col_id: int, body: FormColIn, db: Session = Depends(get_db)) -> list[FormColOut]:
    """열 이름을 바꾼다. 이름은 열마다 하나라 그 열이 붙는 모든 달 양식에 같이 바뀐다. 이미 올린 칸 값은 옛 이름의
    업로드 추가 열로 남는다(업로드가 머리글 글자로 열을 가리므로)."""
    ym = edit_month(db)
    cur = _list(db, ym)
    r = db.get(OverseasFormCol, col_id)
    if r is None or col_id not in {c.id for c in cur}:
        raise HTTPException(404, "이 달 양식에 없는 열입니다.")
    r.label = _check_label(body.label, [c for c in cur if c.id != col_id])
    db.commit()
    return _list(db, ym)


@router.delete("/overseas/form-cols/{col_id}", response_model=list[FormColOut])
def delete_form_col(col_id: int, db: Session = Depends(get_db)) -> list[FormColOut]:
    """지금 편성 중인 달부터 양식에서 뺀다. 지난달 양식 · 이미 올린 값은 남긴다. 만든 달에 지우면 아예 없앤다."""
    ym = edit_month(db)
    r = db.get(OverseasFormCol, col_id)
    if r is None or not (r.from_yyyymm <= ym and (r.to_yyyymm is None or r.to_yyyymm > ym)):
        raise HTTPException(404, "이 달 양식에 없는 열입니다.")
    if r.from_yyyymm == ym:
        db.delete(r)
    else:
        r.to_yyyymm = ym
    db.commit()
    return _list(db, ym)
