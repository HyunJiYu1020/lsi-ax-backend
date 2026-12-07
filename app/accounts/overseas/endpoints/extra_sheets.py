"""[업로드 양식 관리] › [+ 시트 추가] — 자유 양식 추가 시트와 그 업로드 값.

규칙:
- 시트는 만든 달(편성 중인 달)부터 그 뒤 달 양식에 붙는다. 지난달 양식에는 생기지 않는다.
- 삭제는 지운 달부터 빠지는 것이다. 지난달 양식 · 지난달에 올린 값은 그대로 남는다. 만든 달에 지우면 아예 없앤다.
- 시트명은 엑셀 규칙(31자, [ ] : * ? / \\ 불가)을 따르고, 정해진 시트(비용 · 증감분석 · 외주용역)나 같은 달에
  붙는 다른 추가 시트와 겹치면 안 된다 — 업로드가 시트명으로 어느 시트인지 가린다.
- 업로드 값은 시트 원문 그대로 (시트, 연구소, 버전) 단위로 통째로 바꾼다. 계산에는 쓰지 않는다.
- 원본이 잠긴 달(계정 확정 · 전실행 잠금)에는 값을 바꿀 수 없다 — 다른 시트 업로드와 같은 잠금이다.
"""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.accounts.overseas.endpoints.categories import SHEET_BAD, SHEET_GROUP
from app.accounts.overseas.models import OverseasExtraSheet, OverseasExtraSheetData, OverseasLab
from app.accounts.overseas.schemas import ExtraSheetDataIn, ExtraSheetDataOut, ExtraSheetIn, ExtraSheetOut
from app.accounts.overseas.services.labs import edit_month
from app.accounts.overseas.services.scenario_lock import check_scenario_writable
from app.db.session import get_db
from app.shared.core.plan_lock import closed_note, plan_year_closed
from app.shared.models.common import SCENARIO_ORIGIN
from app.shared.models.system import CommonCode

router = APIRouter()

MAX_ROWS, MAX_COLS = 2000, 60


def _active(yyyymm: int):
    return (OverseasExtraSheet.from_yyyymm <= yyyymm) & or_(
        OverseasExtraSheet.to_yyyymm.is_(None), OverseasExtraSheet.to_yyyymm > yyyymm
    )


def _out(r: OverseasExtraSheet) -> ExtraSheetOut:
    return ExtraSheetOut(id=r.id, sheet_name=r.sheet_name, columns=list(r.columns or []), sort_order=r.sort_order,
                         from_yyyymm=r.from_yyyymm, to_yyyymm=r.to_yyyymm)


def _list(db: Session, yyyymm: int) -> list[ExtraSheetOut]:
    rows = db.scalars(select(OverseasExtraSheet).where(_active(yyyymm))
                      .order_by(OverseasExtraSheet.sort_order, OverseasExtraSheet.id))
    return [_out(r) for r in rows]


def _check_name(db: Session, name: str, yyyymm: int, self_id: int | None = None) -> str:
    n = (name or "").strip()
    if not n:
        raise HTTPException(400, "시트명이 비어 있습니다.")
    if len(n) > 31:
        raise HTTPException(400, "엑셀 시트명은 31자까지입니다.")
    if SHEET_BAD.search(n):
        raise HTTPException(400, "시트명에 [ ] : * ? / \\ 는 쓸 수 없습니다.")
    # 사용 안 함인 기본 시트도 막는다 — 다시 사용으로 돌리면 이름이 겹친다.
    fixed = db.scalars(select(CommonCode).where(CommonCode.group_code == SHEET_GROUP))
    for c in fixed:
        if n.lower() in {(c.description or "").strip().lower(), (c.name or "").strip().lower()}:
            raise HTTPException(400, f"‘{n}’은(는) 정해진 시트({c.name})의 이름입니다. 다른 이름을 쓰세요.")
    for r in db.scalars(select(OverseasExtraSheet).where(_active(yyyymm))):
        if r.id != self_id and r.sheet_name.strip().lower() == n.lower():
            raise HTTPException(400, f"‘{n}’ 시트가 이미 있습니다.")
    return n


def _check_cols(cols: list[str]) -> list[str]:
    out = [str(c).strip() for c in cols or [] if str(c).strip()]
    if not out:
        raise HTTPException(400, "머리글을 한 칸 이상 적어 주세요.")
    if len(out) > MAX_COLS:
        raise HTTPException(400, f"머리글은 {MAX_COLS}칸까지입니다.")
    return out


@router.get("/overseas/extra-sheets", response_model=list[ExtraSheetOut])
def list_extra_sheets(yyyymm: int | None = None, db: Session = Depends(get_db)) -> list[ExtraSheetOut]:
    """그 달 양식에 붙는 추가 시트. yyyymm을 안 주면 지금 편성 중인 달."""
    return _list(db, yyyymm or edit_month(db))


@router.post("/overseas/extra-sheets", response_model=list[ExtraSheetOut])
def create_extra_sheet(body: ExtraSheetIn, db: Session = Depends(get_db)) -> list[ExtraSheetOut]:
    """추가 시트를 만든다 — 지금 편성 중인 달부터 붙는다. 만든 뒤 그 달 목록을 돌려준다."""
    ym = edit_month(db)
    name = _check_name(db, body.sheet_name, ym)
    cols = _check_cols(body.columns)
    last = max((s.sort_order for s in _list(db, ym)), default=0)
    db.add(OverseasExtraSheet(sheet_name=name, columns=cols, sort_order=last + 1, from_yyyymm=ym))
    db.commit()
    return _list(db, ym)


@router.put("/overseas/extra-sheets/{sheet_id}", response_model=list[ExtraSheetOut])
def update_extra_sheet(sheet_id: int, body: ExtraSheetIn, db: Session = Depends(get_db)) -> list[ExtraSheetOut]:
    """시트명 · 머리글을 고친다. 이미 올린 값(원문)은 그대로 두고, 다음에 받는 양식부터 바뀐다."""
    ym = edit_month(db)
    r = db.get(OverseasExtraSheet, sheet_id)
    if r is None or not (r.from_yyyymm <= ym and (r.to_yyyymm is None or r.to_yyyymm > ym)):
        raise HTTPException(404, "이 달 양식에 없는 추가 시트입니다.")
    r.sheet_name = _check_name(db, body.sheet_name, ym, self_id=r.id)
    r.columns = _check_cols(body.columns)
    db.commit()
    return _list(db, ym)


@router.delete("/overseas/extra-sheets/{sheet_id}", response_model=list[ExtraSheetOut])
def delete_extra_sheet(sheet_id: int, db: Session = Depends(get_db)) -> list[ExtraSheetOut]:
    """지금 편성 중인 달부터 뺀다. 지난달 양식 · 올린 값은 남긴다. 만든 달에 지우면 값까지 없앤다."""
    ym = edit_month(db)
    r = db.get(OverseasExtraSheet, sheet_id)
    if r is None or not (r.from_yyyymm <= ym and (r.to_yyyymm is None or r.to_yyyymm > ym)):
        raise HTTPException(404, "이 달 양식에 없는 추가 시트입니다.")
    if r.from_yyyymm == ym:
        db.delete(r)
    else:
        r.to_yyyymm = ym
        db.query(OverseasExtraSheetData).filter(
            OverseasExtraSheetData.sheet_id == r.id, OverseasExtraSheetData.yyyymm >= ym,
            OverseasExtraSheetData.version_type != "plan",
        ).delete(synchronize_session=False)
    db.commit()
    return _list(db, ym)


@router.get("/overseas/extra-sheet-data", response_model=list[ExtraSheetDataOut])
def list_extra_sheet_data(
    yyyymm: int, version_type: str, version_code: str = "", db: Session = Depends(get_db)
) -> list[ExtraSheetDataOut]:
    """그 버전에 올린 추가 시트 값(연구소 전부)."""
    rows = db.scalars(select(OverseasExtraSheetData).where(
        OverseasExtraSheetData.yyyymm == yyyymm, OverseasExtraSheetData.version_type == version_type,
        OverseasExtraSheetData.version_code == (version_code or ""),
    ).order_by(OverseasExtraSheetData.sheet_id, OverseasExtraSheetData.lab_code))
    return [ExtraSheetDataOut(sheet_id=r.sheet_id, lab_code=r.lab_code, grid=r.grid or [], source_file=r.source_file,
                              uploaded_at=r.uploaded_at) for r in rows]


@router.put("/overseas/extra-sheet-data", response_model=ExtraSheetDataOut)
def save_extra_sheet_data(body: ExtraSheetDataIn, db: Session = Depends(get_db)) -> ExtraSheetDataOut:
    """추가 시트 한 장(연구소 하나)을 통째로 바꿔 넣는다."""
    vt, vc = body.version_type, (body.version_code or "").strip()
    if vt not in ("forecast", "actual", "plan"):
        raise HTTPException(400, 'version_type은 "forecast" · "actual" · "plan"이어야 합니다.')
    if (vt == "plan") != bool(vc):
        raise HTTPException(400, "경영계획은 차수(version_code)가 있어야 하고, 속보 · 실적은 비워야 합니다.")
    if vt == "plan":
        if body.yyyymm % 100 != 1:
            raise HTTPException(400, "경영계획 자리는 yyyymm = 계획 연도*100+1입니다.")
        if plan_year_closed(body.yyyymm // 100):
            raise HTTPException(409, closed_note(body.yyyymm // 100))
    else:
        check_scenario_writable(db, body.yyyymm, vt, SCENARIO_ORIGIN)
    sheet = db.get(OverseasExtraSheet, body.sheet_id)
    ym_form = body.yyyymm if vt != "plan" else edit_month(db)
    if sheet is None or not (sheet.from_yyyymm <= ym_form and (sheet.to_yyyymm is None or sheet.to_yyyymm > ym_form)):
        raise HTTPException(400, "이 달 양식에 없는 추가 시트입니다.")
    if not db.scalar(select(OverseasLab.id).where(OverseasLab.lab_code == body.lab_code)):
        raise HTTPException(400, f"알 수 없는 연구소 코드: {body.lab_code}")
    grid = [[c if isinstance(c, (int, float)) or c is None else str(c)[:500] for c in (row or [])[:MAX_COLS]]
            for row in (body.grid or [])[:MAX_ROWS]]
    row = db.scalar(select(OverseasExtraSheetData).where(
        OverseasExtraSheetData.sheet_id == sheet.id, OverseasExtraSheetData.lab_code == body.lab_code,
        OverseasExtraSheetData.version_type == vt, OverseasExtraSheetData.yyyymm == body.yyyymm,
        OverseasExtraSheetData.version_code == vc,
    ))
    if row is None:
        row = OverseasExtraSheetData(sheet_id=sheet.id, lab_code=body.lab_code, version_type=vt,
                                     yyyymm=body.yyyymm, version_code=vc)
        db.add(row)
    row.grid, row.source_file = grid, (body.source_file or "")[:255]
    db.commit()
    db.refresh(row)
    return ExtraSheetDataOut(sheet_id=row.sheet_id, lab_code=row.lab_code, grid=row.grid, source_file=row.source_file,
                             uploaded_at=row.uploaded_at)
