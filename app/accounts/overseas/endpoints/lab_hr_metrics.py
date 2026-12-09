"""연구소 기준정보의 [임금인상률] · [인력] 토글 — 버전 단위로 읽고 쓴다.

버전 하나 = (구분, 연도, 버전코드)가 같은 행 묶음이고, 저장은 버전 통째로 받는다(엑셀 붙여넣기 단위).
버전코드(V01 …)는 구분 · 연도마다 따로 세므로 경로도 /{category}/{year}/{version_code}다.
조회 조건은 연도뿐이다 — yyyymm은 등록한 편성 기준월을 적어 두는 칸일 뿐이다.
"""

import re
from collections import defaultdict

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.accounts.overseas.models import OverseasLabHrMetric
from app.accounts.overseas.schemas import LabHrMetricRowOut, LabHrMetricVersionIn, LabHrMetricVersionOut
from app.accounts.overseas.services.labs import edit_month
from app.db.session import get_db
from app.shared.core.enums import CodeGroup, OverseasHrMetricType as HrMetricType
from app.shared.models.system import CommonCode

router = APIRouter()

_CODE = re.compile(r"^V(0[1-9]|[1-9][0-9])$")
_V_MAX = 99
# 값 열(화면 표의 전년도 · 경영계획 · 당해년도).
VALUE_COLS = ("prev_year", "plan", "cur_year")


def column_total(category: str, values: list[float | None]) -> float | None:
    """표 맨 아래 "전체" 한 칸. 인력은 합, 임금인상률은 연구소 단순 평균(인력 표와 버전 짝이 없어 가중 못 한다).
    빈칸은 빼고, 값이 하나도 없으면 None."""
    vs = [v for v in values if v is not None]
    if not vs:
        return None
    if category == HrMetricType.HEADCOUNT.value:
        return round(sum(vs), 4)
    return round(sum(vs) / len(vs), 4)


def _check_category(db: Session, category: str) -> None:
    ok = db.scalar(
        select(CommonCode.id).where(
            CommonCode.group_code == CodeGroup.OVERSEAS_LAB_HR_METRIC.value,
            CommonCode.code == category,
            CommonCode.is_active.is_(True),
        )
    )
    if ok is None:
        raise HTTPException(status_code=400, detail=f"알 수 없는 구분입니다: {category}")


def _check_body(db: Session, body: LabHrMetricVersionIn) -> None:
    _check_category(db, body.category)
    if not 2000 <= body.year <= 2100:
        raise HTTPException(status_code=400, detail=f"연도가 올바르지 않습니다: {body.year}")
    if not body.version_name.strip():
        raise HTTPException(status_code=400, detail="버전명을 입력하세요.")
    if not body.rows:
        raise HTTPException(status_code=400, detail="행이 하나 이상 있어야 합니다.")
    # 연구소명은 목록과 대조하지 않는다. 비었거나 한 버전에 두 번 나오는 것만 막는다.
    for r in body.rows:
        r.lab_name = r.lab_name.strip()
        if not r.lab_name:
            raise HTTPException(status_code=400, detail="연구소명이 비어 있는 행이 있습니다.")
        if len(r.lab_name) > 100:
            raise HTTPException(status_code=400, detail=f"연구소명이 너무 깁니다(100자): {r.lab_name[:20]}…")
    keys = [r.lab_name.casefold() for r in body.rows]
    dup = sorted({r.lab_name for r, k in zip(body.rows, keys) if keys.count(k) > 1})
    if dup:
        raise HTTPException(status_code=400, detail=f"같은 연구소가 두 번 들어 있습니다: {', '.join(dup)}")


def _seq(code: str) -> int:
    m = _CODE.match(code)
    return int(m.group(1)) if m else 0


def _next_code(db: Session, category: str, year: int) -> str:
    """그 구분 · 연도의 가장 큰 차수 + 1. 해가 바뀌면 그 연도에 행이 없으니 V01부터 시작한다. V99까지.
    마지막 차수를 지우면 그 번호를 다시 쓴다(중간 차수를 지운 빈 번호는 그대로 둔다)."""
    used = db.scalars(
        select(OverseasLabHrMetric.version_code)
        .where(OverseasLabHrMetric.category == category, OverseasLabHrMetric.year == year)
        .distinct()
    )
    n = max((_seq(c) for c in used), default=0) + 1
    if n > _V_MAX:
        raise HTTPException(status_code=400, detail=f"버전은 한 해에 V{_V_MAX:02d}까지 만들 수 있습니다.")
    return f"V{n:02d}"


def _versions(rows: list[OverseasLabHrMetric]) -> list[LabHrMetricVersionOut]:
    by_key: dict[tuple[int, str], list[OverseasLabHrMetric]] = defaultdict(list)
    for r in rows:
        by_key[(r.year, r.version_code)].append(r)
    out = []
    for (_, code), rs in by_key.items():
        rs.sort(key=lambda r: (r.sort_order, r.id))
        vals = [{c: None if getattr(r, c) is None else float(getattr(r, c)) for c in VALUE_COLS} for r in rs]
        first = min(rs, key=lambda r: r.created_at)
        last = max(rs, key=lambda r: r.updated_at)
        out.append(
            LabHrMetricVersionOut(
                category=rs[0].category, year=rs[0].year, yyyymm=rs[0].yyyymm, month=rs[0].yyyymm % 100,
                editable=True,
                version_code=code, version_name=rs[0].version_name,
                created_at=first.created_at, updated_at=last.updated_at,
                rows=[
                    LabHrMetricRowOut(
                        lab_name=r.lab_name, **v,
                        created_at=r.created_at, updated_at=r.updated_at,
                    )
                    for r, v in zip(rs, vals)
                ],
                total={c: column_total(rs[0].category, [v[c] for v in vals]) for c in VALUE_COLS},
            )
        )
    # 가장 최근에 등록한 버전이 맨 앞 — 화면은 맨 앞 버전을 열어 둔다.
    out.sort(key=lambda v: (v.created_at, _seq(v.version_code)), reverse=True)
    return out


def _where(category: str, year: int, version_code: str):
    return (
        OverseasLabHrMetric.category == category,
        OverseasLabHrMetric.year == year,
        OverseasLabHrMetric.version_code == version_code,
    )


def _read(db: Session, category: str, year: int, version_code: str | None = None) -> list[LabHrMetricVersionOut]:
    stmt = select(OverseasLabHrMetric).where(OverseasLabHrMetric.category == category, OverseasLabHrMetric.year == year)
    if version_code is not None:
        stmt = stmt.where(OverseasLabHrMetric.version_code == version_code)
    return _versions(list(db.scalars(stmt)))


@router.get("/overseas/lab-hr-metrics", response_model=list[LabHrMetricVersionOut])
def list_lab_hr_metrics(category: str, year: int, db: Session = Depends(get_db)) -> list[LabHrMetricVersionOut]:
    """구분(wage_rate | headcount) · 연도의 버전 목록 — 가장 최근에 등록한 버전이 앞이고, 각 버전에
    연구소별 행이 붙는다. 월은 받지 않는다(그 해 버전은 어느 달에 봐도 같다)."""
    _check_category(db, category)
    return _read(db, category, year)


@router.post("/overseas/lab-hr-metrics", response_model=LabHrMetricVersionOut)
def create_lab_hr_metric_version(body: LabHrMetricVersionIn, db: Session = Depends(get_db)) -> LabHrMetricVersionOut:
    """[버전추가] — 버전코드(차수 V01, V02 …)는 서버가 그 구분 · 연도 안에서 매긴다."""
    _check_body(db, body)
    ym = edit_month(db)
    code = _next_code(db, body.category, body.year)
    for i, r in enumerate(body.rows):
        db.add(
            OverseasLabHrMetric(
                year=body.year, yyyymm=ym, category=body.category, version_code=code,
                version_name=body.version_name.strip(), lab_name=r.lab_name, sort_order=i,
                prev_year=r.prev_year, plan=r.plan, cur_year=r.cur_year,
            )
        )
    db.commit()
    return _read(db, body.category, body.year, code)[0]


@router.put("/overseas/lab-hr-metrics/{category}/{year}/{version_code}", response_model=LabHrMetricVersionOut)
def save_lab_hr_metric_version(
    category: str, year: int, version_code: str, body: LabHrMetricVersionIn, db: Session = Depends(get_db)
) -> LabHrMetricVersionOut:
    """버전 하나를 통째로 저장한다. 연구소명이 같은 행은 그대로 고쳐서 등록일시를 지키고(값 · 순서가
    안 바뀐 행은 수정일시도 안 움직인다), 빠진 연구소 행은 지우고, 새 연구소는 넣는다. 행 순서는
    받은 순서다."""
    _check_body(db, body)
    # 구분 · 연도는 차수를 매긴 기준이라 바꿀 수 없다 — 바꾸면 그 해의 V01이 둘이 될 수 있다.
    if body.category != category or body.year != year:
        raise HTTPException(status_code=400, detail="버전의 구분 · 연도는 바꿀 수 없습니다.")
    existing = {
        r.lab_name.casefold(): r
        for r in db.scalars(select(OverseasLabHrMetric).where(*_where(category, year, version_code)))
    }
    if not existing:
        raise HTTPException(status_code=404, detail=f"없는 버전입니다: {year} {version_code}")
    keep = {r.lab_name.casefold() for r in body.rows}
    for key, row in existing.items():
        if key not in keep:
            db.delete(row)
    db.flush()  # 지운 이름을 같은 저장에서 다시 넣어도 유니크 키에 걸리지 않게 먼저 반영
    name = body.version_name.strip()
    row_ym = next(iter(existing.values())).yyyymm
    for i, r in enumerate(body.rows):
        row = existing.get(r.lab_name.casefold())
        if row is None:
            db.add(
                OverseasLabHrMetric(
                    year=body.year, yyyymm=row_ym, category=body.category, version_code=version_code,
                    version_name=name, lab_name=r.lab_name, sort_order=i,
                    prev_year=r.prev_year, plan=r.plan, cur_year=r.cur_year,
                )
            )
            continue
        row.version_name = name
        if row.lab_name != r.lab_name:  # 대소문자만 고친 경우
            row.lab_name = r.lab_name
        if row.sort_order != i:
            row.sort_order = i
        for c in VALUE_COLS:
            old = getattr(row, c)
            new = getattr(r, c)
            if (None if old is None else float(old)) != new:
                setattr(row, c, new)
    db.commit()
    return _read(db, category, year, version_code)[0]


@router.delete("/overseas/lab-hr-metrics/{category}/{year}/{version_code}")
def delete_lab_hr_metric_version(category: str, year: int, version_code: str, db: Session = Depends(get_db)) -> dict[str, str]:
    """버전 하나를 통째로 지운다."""
    res = db.execute(delete(OverseasLabHrMetric).where(*_where(category, year, version_code)))
    if not res.rowcount:
        raise HTTPException(status_code=404, detail=f"없는 버전입니다: {year} {version_code}")
    db.commit()
    return {"deleted": f"{category} {year} {version_code}"}
