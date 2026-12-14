"""[업로드 양식 관리] › 열 순서 — 업로드 양식 시트에서 월(12월) 오른쪽에 오는 열. 시트(sheet)마다 목록이 따로다:
cost(비용) · rsn(증감분석) · outs(외주용역).

A열부터 12월까지는 업로드가 계정 · 금액을 읽는 칸이라 이 목록에 없고 자리가 고정이다. 목록에는 처음부터 있던 열
(fixed_key: 1Q · 2Q · 3Q · 4Q · 연간 · 비고)과 [+ 열 추가]로 붙인 열이 같이 있고, 한 줄로 순서를 정하며 모두 뺄 수 있다.
업로드는 칸을 머리글 글자로 찾으므로 자리가 바뀌어도 읽힌다.

규칙:
- 열은 만든 달(편성 중인 달)부터 그 뒤 달 양식에 붙는다. 지난달 양식에는 생기지 않는다.
- 삭제는 지운 달부터 양식에서 빠지는 것이다. 이미 올린 칸 값은 지우지 않는다. 만든 달에 지우면 아예 없앤다.
- 머리글은 그 시트 양식의 정해진 머리글이나 같은 시트 · 같은 달의 다른 열과 겹치면 안 된다 — 업로드가 머리글
  글자로 열을 가린다. 정해진 머리글은 시트마다 다르다(_RESERVED). 다른 시트의 열과는 이름이 같아도 된다.
- 순서는 열마다 하나(sort_order)이고 시트 안에서만 센다 — 모든 달 양식에 같은 순서로 나간다.
- 이름 바꾸기 · 삭제는 그 열이 속한 시트에서 일어난다 — 응답도 그 시트 목록이다.
- 연구소가 채워 올린 값은 비용이면 업로드 추가 열(extra_cols)로, 증감분석 · 외주용역이면 그 행의 extra
  {열 머리글: 값}으로 들어온다 — 이 테이블은 양식 모양만 정한다.
"""

import re
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.accounts.overseas.models import OverseasFormCol
from app.accounts.overseas.schemas import FormColIn, FormColOrderIn, FormColOut
from app.accounts.overseas.services.labs import edit_month
from app.db.session import get_db

router = APIRouter()

MAX_LABEL = 60
SHEETS = ("cost", "rsn", "outs")
_SHEET_NAME = {"cost": "비용", "rsn": "증감분석", "outs": "외주용역"}
# 고정 열 — 이름은 정해져 있고, 뺀 뒤 같은 이름으로 [+ 열 추가]를 하면 그 고정 열이 다시 들어간다.
FIXED = {
    "cost": {"q1": "1Q", "q2": "2Q", "q3": "3Q", "q4": "4Q", "y": "연간", "memo": "비고"},
    "outs": {"q1": "1Q", "q2": "2Q", "q3": "3Q", "q4": "4Q", "y": "연간"},
}
_FIXED_RE = {
    **{f"q{i}": re.compile(rf"^({i}q|q{i}|{i}분기)$") for i in range(1, 5)},
    "y": re.compile(r"^(연간|합계|total|fy|'?\d{2})$"),
    "memo": re.compile(r"^(비고|remarks?|memo|notes?)$"),
}
_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
# 양식이 이미 쓰는 머리글 — 같은 글자의 열을 붙이면 업로드가 그 칸으로 읽는다. _norm(소문자, 공백 · 마침표 뺌)한 글자로 비교한다.
_RESERVED = {
    "cost": re.compile(
        r"^(계정코드|구분|costelement|비고|remarks?|memo|notes?|[1-4]q|q[1-4]|연간|합계|total|fy|ytd|\d{1,2}|'?\d{2}|20\d\d|"
        r"\d{1,2}월|" + "|".join(_MONTHS) + r")$"
    ),
    # 증감분석: 구분 · Cost Element · 계정코드 · PLAN · 전기/당기 실적(M2608A 꼴) · Difference · vs PLAN/vs 전기 사유 ·
    # 연간/당월 블록 머리 · 비고. 'vs'로 시작하는 글자는 모두 사유 칸으로 읽힐 수 있어 통째로 막는다.
    "rsn": re.compile(r"^(구분|costelement|계정코드|plan|difference|vs.*|m\d{4}a|연간|당월|비고)$"),
    # 외주용역: Category · Project name · Name of Company/Institution · Description / Purpose · 월(Jan~Dec, 1~12월) ·
    # 분기 · 연간/합계 칸.
    "outs": re.compile(
        r"^(category|projectname|project|과제|nameofcompany(/institution)?|company(/institution)?|institution|업체|기관|"
        r"description|purpose|description/purpose|([1-9]|1[0-2])월|[1-4]q|q[1-4]|연간|합계|total|fy|ytd|"
        + "|".join(_MONTHS) + r")$"
    ),
}


def _norm(s: str) -> str:
    return re.sub(r"[\s.]+", "", (s or "").lower())


def _active(yyyymm: int):
    return (OverseasFormCol.from_yyyymm <= yyyymm) & or_(
        OverseasFormCol.to_yyyymm.is_(None), OverseasFormCol.to_yyyymm > yyyymm
    )


def _list(db: Session, yyyymm: int, sheet: str) -> list[FormColOut]:
    """그 달 양식에 붙는 열. sheet='all'이면 모든 시트(시트 → 순서 순)."""
    q = select(OverseasFormCol).where(_active(yyyymm))
    if sheet != "all":
        q = q.where(OverseasFormCol.sheet == sheet)
    rows = sorted(db.scalars(q), key=lambda r: (SHEETS.index(r.sheet), r.sort_order, r.id))
    return [FormColOut(id=r.id, sheet=r.sheet, fixed_key=r.fixed_key, label=r.label,
                       sort_order=r.sort_order, from_yyyymm=r.from_yyyymm, to_yyyymm=r.to_yyyymm)
            for r in rows]


@router.get("/overseas/form-cols", response_model=list[FormColOut])
def list_form_cols(
    yyyymm: int | None = None, sheet: Literal["cost", "rsn", "outs", "all"] = "cost", db: Session = Depends(get_db)
) -> list[FormColOut]:
    """그 달 그 시트 양식에 붙는 열. yyyymm을 안 주면 지금 편성 중인 달, sheet를 안 주면 비용 시트(예전 호출 그대로).
    sheet='all'이면 세 시트를 한 번에 돌려준다(열마다 sheet가 붙어 있다)."""
    return _list(db, yyyymm or edit_month(db), sheet)


def _check_label(label: str, sheet: str, others: list[FormColOut]) -> str:
    """others는 같은 시트의 다른 열 — 다른 시트 열과는 이름이 겹쳐도 된다(업로드가 시트별로 머리글을 읽는다)."""
    label = (label or "").strip()
    if not label:
        raise HTTPException(400, "열 이름이 비어 있습니다.")
    if len(label) > MAX_LABEL:
        raise HTTPException(400, f"열 이름은 {MAX_LABEL}자까지입니다.")
    if _RESERVED[sheet].match(_norm(label)):
        raise HTTPException(400, f"‘{label}’은(는) {_SHEET_NAME[sheet]} 시트 양식에 이미 있는 머리글이라 쓸 수 없습니다.")
    if any(_norm(c.label) == _norm(label) for c in others):
        raise HTTPException(400, f"‘{label}’ 열이 이미 있습니다.")
    return label


@router.post("/overseas/form-cols", response_model=list[FormColOut])
def create_form_col(body: FormColIn, db: Session = Depends(get_db)) -> list[FormColOut]:
    """열을 만든다 — 그 시트 양식에 지금 편성 중인 달부터 붙는다(맨 오른쪽). 만든 뒤 그 시트의 그 달 목록을 돌려준다.
    뺀 고정 열의 이름(예: 2Q · 연간 · 비고)이면 그 고정 열을 다시 넣는다."""
    ym = edit_month(db)
    cur = _list(db, ym, body.sheet)
    nxt = max((c.sort_order for c in cur), default=0) + 1
    key = next((k for k in FIXED.get(body.sheet, {}) if _FIXED_RE[k].match(_norm(body.label))), None)
    if key:
        if any(c.fixed_key == key for c in cur):
            raise HTTPException(400, f"‘{FIXED[body.sheet][key]}’ 열은 이미 {_SHEET_NAME[body.sheet]} 시트 양식에 있습니다.")
        db.add(OverseasFormCol(sheet=body.sheet, fixed_key=key, label=FIXED[body.sheet][key], sort_order=nxt, from_yyyymm=ym))
        db.commit()
        return _list(db, ym, body.sheet)
    label = _check_label(body.label, body.sheet, cur)
    db.add(OverseasFormCol(sheet=body.sheet, label=label, sort_order=nxt, from_yyyymm=ym))
    db.commit()
    return _list(db, ym, body.sheet)


@router.put("/overseas/form-cols/order", response_model=list[FormColOut])
def order_form_cols(body: FormColOrderIn, db: Session = Depends(get_db)) -> list[FormColOut]:
    """열 순서를 바꾼다 — 그 시트의 지금 편성 중인 달 양식에 붙는 열을 빠짐없이, 겹치지 않게 적어야 한다.
    다른 시트의 열 id가 섞이면 거절한다."""
    ym = edit_month(db)
    cur = {c.id for c in _list(db, ym, body.sheet)}
    if len(body.ids) != len(set(body.ids)) or set(body.ids) != cur:
        raise HTTPException(400, "열 목록이 바뀌었습니다. 창을 다시 열어 주세요.")
    for i, cid in enumerate(body.ids, start=1):
        db.get(OverseasFormCol, cid).sort_order = i
    db.commit()
    return _list(db, ym, body.sheet)


@router.put("/overseas/form-cols/{col_id}", response_model=list[FormColOut])
def rename_form_col(col_id: int, body: FormColIn, db: Session = Depends(get_db)) -> list[FormColOut]:
    """열 이름을 바꾼다. 이름은 열마다 하나라 그 열이 붙는 모든 달 양식에 같이 바뀐다. 이미 올린 칸 값은 옛 이름의
    업로드 추가 열 · extra 키로 남는다(업로드가 머리글 글자로 열을 가리므로). 시트는 열이 원래 속한 시트를 따른다 —
    body.sheet는 보지 않는다. 응답은 그 시트 목록이다."""
    ym = edit_month(db)
    r = db.get(OverseasFormCol, col_id)
    cur = _list(db, ym, r.sheet) if r is not None else []
    if r is None or col_id not in {c.id for c in cur}:
        raise HTTPException(404, "이 달 양식에 없는 열입니다.")
    if r.fixed_key:
        raise HTTPException(400, f"‘{r.label}’은(는) 업로드가 머리글로 찾는 고정 열이라 이름을 바꿀 수 없습니다 — 순서를 바꾸거나 뺄 수는 있습니다.")
    r.label = _check_label(body.label, r.sheet, [c for c in cur if c.id != col_id])
    db.commit()
    return _list(db, ym, r.sheet)


@router.delete("/overseas/form-cols/{col_id}", response_model=list[FormColOut])
def delete_form_col(col_id: int, db: Session = Depends(get_db)) -> list[FormColOut]:
    """지금 편성 중인 달부터 양식에서 뺀다. 지난달 양식 · 이미 올린 값은 남긴다. 만든 달에 지우면 아예 없앤다.
    응답은 그 열이 속했던 시트 목록이다."""
    ym = edit_month(db)
    r = db.get(OverseasFormCol, col_id)
    if r is None or not (r.from_yyyymm <= ym and (r.to_yyyymm is None or r.to_yyyymm > ym)):
        raise HTTPException(404, "이 달 양식에 없는 열입니다.")
    sheet = r.sheet
    if r.from_yyyymm == ym:
        db.delete(r)
    else:
        r.to_yyyymm = ym
    db.commit()
    return _list(db, ym, sheet)
