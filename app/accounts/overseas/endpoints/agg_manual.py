"""집계 ①~④ 탭의 직접 입력 행 · 열 — [+ 행 추가] · [+ 열 추가] · [수정] → [저장].

규칙:
- (버전, 집계표) 하나당 문서 1건을 통째로 읽고 쓴다. 화면이 [저장]을 누를 때 한 번에 보낸다.
- 행: 이름 + 1~12월 값(숫자 또는 빈칸) + 자리(anchor_key). 분기 · 연간은 화면이 월 합으로 그린다.
- 열: 이름 + 행마다 적은 글자(숫자든 글자든 원문 그대로).
- 자리: ④ 전체 계정 표에서 [수정] 중 행을 끌어 계정 밑에 놓으면 그 계정이 anchor_key가 된다. 자리가 있는
  행은 그 계정을 품은 소계(개발비 · 인건비 …)에 더해진다(anchored_months → 집계표 응답). 자리가 없으면
  어느 합계에도 안 들어가고 표 맨 위에 놓인다 — ④ 화면은 표가 둘(위: 전체 계정, 아래: 참고 — IT 관련 비용 ·
  외주용역비)이라 아래 표 맨 위는 TOP_REF_ANCHOR로 적는다(None · TOP_ANCHOR는 위 표 맨 위). 다른 집계표(①②③)의
  행은 자리가 없다.
"""

import re

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.accounts.overseas.models import OverseasAggManual
from app.accounts.overseas.services.aggregate import ANCHORABLE, TOP_ANCHORS, to_17
from app.db.session import get_db

router = APIRouter()

_TABLE_KEY = re.compile(r"^(t[1-7][uk]?|t1:(usd|krw))$")
_ID = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
MAX_ROWS, MAX_COLS, MAX_LABEL, MAX_CELL = 100, 30, 100, 500


class AggManualRow(BaseModel):
    id: str
    label: str = ""
    v: list[float | None] = Field(default_factory=lambda: [None] * 12)
    anchor_key: str | None = None  # ④ 전체 계정 표에서 이 계정 밑에 놓고 그 소계에 더한다. None이면 맨 아래 · 합산 안 함
    # 응답 전용 17칸(월 12 + 1Q~4Q + 연간). 분기 · 연간은 적힌 달만 더하고 하나도 없으면 빈칸 — 저장하지 않는다.
    values: list[float | None] | None = None


class AggManualCol(BaseModel):
    id: str
    label: str = ""


class AggManual(BaseModel):
    rows: list[AggManualRow] = Field(default_factory=list)
    cols: list[AggManualCol] = Field(default_factory=list)
    # cells[col_id][row_key] = 글자. row_key는 화면이 정한다(직접 입력 행은 "m:<id>").
    cells: dict[str, dict[str, str]] = Field(default_factory=dict)


def _key(yyyymm: int, version_type: str, plan_version_code: str | None, table: str) -> tuple[int, str, str, str]:
    if version_type not in ("forecast", "actual", "plan"):
        raise HTTPException(400, "version_type은 forecast · actual · plan 중 하나입니다.")
    if not _TABLE_KEY.match(table):
        raise HTTPException(400, f"집계표 키가 올바르지 않습니다: {table}")
    return yyyymm, version_type, (plan_version_code or "") if version_type == "plan" else "", table


def _clean(body: AggManual) -> AggManual:
    if len(body.rows) > MAX_ROWS or len(body.cols) > MAX_COLS:
        raise HTTPException(400, f"행은 {MAX_ROWS}개, 열은 {MAX_COLS}개까지 추가할 수 있습니다.")
    ids = [r.id for r in body.rows] + [c.id for c in body.cols]
    if any(not _ID.match(i) for i in ids) or len(set(ids)) != len(ids):
        raise HTTPException(400, "행 · 열 id가 올바르지 않거나 겹칩니다.")
    for x in [*body.rows, *body.cols]:
        x.label = x.label.strip()
        if not x.label:
            raise HTTPException(400, "추가한 행 · 열의 이름을 적어 주세요.")
        if len(x.label) > MAX_LABEL:
            raise HTTPException(400, f"이름은 {MAX_LABEL}자까지입니다: {x.label[:20]}…")
    for r in body.rows:
        if len(r.v) != 12:
            raise HTTPException(400, f"‘{r.label}’ 행의 월 값은 12칸이어야 합니다.")
        if r.anchor_key is not None and r.anchor_key not in ANCHORABLE and r.anchor_key not in TOP_ANCHORS:
            raise HTTPException(400, f"‘{r.label}’ 행의 자리 '{r.anchor_key}'는 계정 코드가 아닙니다.")
    col_ids = {c.id for c in body.cols}
    cells: dict[str, dict[str, str]] = {}
    for cid, by_row in body.cells.items():
        if cid not in col_ids:
            continue  # 지운 열의 칸은 버린다
        kept = {rk: str(v).strip() for rk, v in by_row.items() if str(v).strip() != ""}
        if any(len(v) > MAX_CELL for v in kept.values()):
            raise HTTPException(400, f"칸 하나는 {MAX_CELL}자까지입니다.")
        if kept:
            cells[cid] = kept
    body.cells = cells
    return body


def _find(db: Session, k: tuple[int, str, str, str]) -> OverseasAggManual | None:
    return db.scalar(select(OverseasAggManual).where(
        OverseasAggManual.yyyymm == k[0], OverseasAggManual.version_type == k[1],
        OverseasAggManual.version_code == k[2], OverseasAggManual.table_key == k[3]))


def anchored_months(
    db: Session, yyyymm: int, version_type: str, plan_version_code: str | None, table: str,
) -> dict[str, list[float | None]]:
    """그 집계표 직접 입력 행 중 자리가 있는 것을 "자리 계정 → 월 12칸(저장 단위)"으로 모은다.
    한 달도 안 적힌 행은 빈칸으로 남긴다(0으로 채우지 않는다)."""
    r = _find(db, _key(yyyymm, version_type, plan_version_code, table))
    out: dict[str, list[float | None]] = {}
    for row in (AggManual.model_validate(r.payload).rows if r else []):
        if row.anchor_key is None or row.anchor_key not in ANCHORABLE:
            continue
        acc = out.setdefault(row.anchor_key, [None] * 12)
        for i, v in enumerate(row.v[:12]):
            if v is not None:
                acc[i] = (acc[i] or 0.0) + v
    return out


def _with17(doc: AggManual) -> AggManual:
    for row in doc.rows:
        row.values = to_17(list(row.v[:12]), "sum")
    return doc


_NO17 = {"rows": {"__all__": {"values"}}}


@router.get("/overseas/agg-manual", response_model=AggManual)
def get_agg_manual(yyyymm: int, version_type: str, table: str, plan_version_code: str | None = None,
                   db: Session = Depends(get_db)) -> AggManual:
    """그 버전 · 그 집계표의 직접 입력 행 · 열. 없으면 빈 문서."""
    r = _find(db, _key(yyyymm, version_type, plan_version_code, table))
    return _with17(AggManual.model_validate(r.payload)) if r else AggManual()


@router.put("/overseas/agg-manual", response_model=AggManual)
def put_agg_manual(body: AggManual, yyyymm: int, version_type: str, table: str,
                   plan_version_code: str | None = None, db: Session = Depends(get_db)) -> AggManual:
    """[저장] — 그 버전 · 그 집계표의 직접 입력 행 · 열을 통째로 바꾼다. 행도 열도 없으면 문서를 지운다."""
    k = _key(yyyymm, version_type, plan_version_code, table)
    doc = _clean(body)
    r = _find(db, k)
    if not doc.rows and not doc.cols:
        if r:
            db.delete(r)
            db.commit()
        return AggManual()
    if r is None:
        r = OverseasAggManual(yyyymm=k[0], version_type=k[1], version_code=k[2], table_key=k[3])
        db.add(r)
    r.payload = doc.model_dump(exclude=_NO17)
    db.commit()
    return _with17(doc)
