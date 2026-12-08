from datetime import date, datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.shared.core.enums import CodeGroup, VersionAccountState
from app.shared.models.account import Account
from app.shared.models.system import CommonCode
from app.shared.models.version import Version, VersionAccountStatus
from app.shared.services.version_sync import sync_version
from app.shared.schemas.version import (
    VersionAccountStatusOut,
    VersionAccountStatusUpdate,
    VersionIn,
    VersionOut,
    VersionStatusUpdate,
)

router = APIRouter()


def _out(v: Version) -> VersionOut:
    return VersionOut(
        yyyymm=v.yyyymm, version_type=v.version_type, status=v.status, confirmed_at=v.confirmed_at,
        confirmed_by=v.confirmed_by, reopened_at=v.reopened_at,
    )


@router.get("/versions", response_model=list[VersionOut])
def list_versions(year: int | None = None, db: Session = Depends(get_db)) -> list[VersionOut]:
    """열려 있는(행이 있는) 속보·실적 버전만 돌려준다. 열리지 않은 연월은 행이 없는 것으로 "예정"을
    나타내므로, 화면의 연간 달력은 이 목록에 없는 (yyyymm,version_type) 칸을 예정으로 그리면 된다.
    year를 주면 그 연도의 열두 달만 돌려준다."""
    stmt = select(Version).order_by(Version.yyyymm, Version.version_type)
    if year is not None:
        stmt = stmt.where(Version.yyyymm.between(year * 100 + 1, year * 100 + 12))
    return [_out(v) for v in db.scalars(stmt)]


@router.post("/versions", response_model=VersionOut)
def open_version(body: VersionIn, db: Session = Depends(get_db)) -> VersionOut:
    """그 연월의 속보·실적 버전을 연다(작성중으로 행 생성). 이미 열려 있으면 에러."""
    if body.version_type not in ("forecast", "actual"):
        raise HTTPException(status_code=400, detail="version_type은 forecast 또는 actual이어야 합니다.")
    if not 200001 <= body.yyyymm <= 299912 or not 1 <= body.yyyymm % 100 <= 12:
        raise HTTPException(status_code=400, detail=f"yyyymm은 YYYYMM 형식이어야 합니다: {body.yyyymm}")
    if db.scalar(select(Version).where(Version.yyyymm == body.yyyymm, Version.version_type == body.version_type)):
        raise HTTPException(status_code=400, detail=f"이미 열린 버전입니다: {body.yyyymm}-{body.version_type}")
    v = Version(yyyymm=body.yyyymm, version_type=body.version_type, status="drafting")
    db.add(v)
    db.commit()
    return _out(v)


@router.put("/versions/{yyyymm}/{version_type}", response_model=VersionOut)
def update_version_status(yyyymm: int, version_type: str, body: VersionStatusUpdate, db: Session = Depends(get_db)) -> VersionOut:
    """작성중 ↔ 완료 전환. 완료되는 순간 확정일을 오늘로 찍고, 완료를 취소하면 확정일을 지운다."""
    v = db.scalar(select(Version).where(Version.yyyymm == yyyymm, Version.version_type == version_type))
    if not v:
        raise HTTPException(status_code=404, detail=f"열린 버전이 없습니다: {yyyymm}-{version_type}")
    if body.status not in ("drafting", "done"):
        raise HTTPException(status_code=400, detail="status는 drafting 또는 done이어야 합니다.")
    if body.status == "done" and v.status != "done":
        v.confirmed_at = date.today()
    elif body.status != "done":
        v.confirmed_at, v.confirmed_by = None, None
    v.status = body.status
    db.commit()
    return _out(v)


@router.delete("/versions/{yyyymm}/{version_type}")
def delete_version(yyyymm: int, version_type: str, db: Session = Depends(get_db)) -> dict[str, str]:
    v = db.scalar(select(Version).where(Version.yyyymm == yyyymm, Version.version_type == version_type))
    if not v:
        raise HTTPException(status_code=404, detail=f"열린 버전이 없습니다: {yyyymm}-{version_type}")
    if v.status == "done":
        raise HTTPException(status_code=400, detail="완료된 버전은 지울 수 없습니다. 먼저 완료를 취소하세요.")
    db.delete(v)
    db.commit()
    return {"status": "ok"}


# ---------- 버전 × 계정의 "계정 확정" ----------
# 버전 전체의 확정(위 update_version_status)과는 다른 층이다 — 계정 담당자가 각자 자기 계정을 먼저
# 확정하고, 전부 완료되면 버전을 확정한다. 행이 없으면 "작성 중"이라서 미리 만들어 두지 않는다.


def _account_state_labels(db: Session) -> dict[str, str]:
    """VERSION_ACCOUNT_STATUS 코드 -> 화면 라벨(공통코드의 name).
    계정 상태(account._status_labels)와 같은 방식 — 라벨의 주인은 DB다."""
    return {
        c.code: c.name
        for c in db.scalars(
            select(CommonCode).where(CommonCode.group_code == CodeGroup.VERSION_ACCOUNT_STATUS.value)
        )
    }


def _version_or_404(yyyymm: int, version_type: str, db: Session) -> Version:
    v = db.scalar(select(Version).where(Version.yyyymm == yyyymm, Version.version_type == version_type))
    if not v:
        raise HTTPException(status_code=404, detail=f"열린 버전이 없습니다: {yyyymm}-{version_type}")
    return v


@router.get("/versions/{yyyymm}/{version_type}/accounts", response_model=list[VersionAccountStatusOut])
def list_version_accounts(yyyymm: int, version_type: str, db: Session = Depends(get_db)) -> list[VersionAccountStatusOut]:
    """그 버전의 **계정 19개 전부**를 상태와 함께 돌려준다.

    확정 행이 있는 계정만 내려주면 빠진 계정의 상태를 화면이 알아서 정해야 하고, 같은 버전이
    자리마다 다르게 보인다. 행이 없으면 not_started로 실어 보낸다 — 저장은 안 하되(계정 19개 × 버전마다 행을 미리 만들지
    않는다) 응답에는 담아서, 상태를 정하는 곳을 서버 한 곳으로 모은다."""
    v = _version_or_404(yyyymm, version_type, db)
    by_code = {
        r.account_key: r
        for r in db.scalars(select(VersionAccountStatus).where(VersionAccountStatus.version_id == v.id))
    }
    labels = _account_state_labels(db)
    accounts = db.scalars(select(Account).order_by(Account.id))
    out: list[VersionAccountStatusOut] = []
    for a in accounts:
        r = by_code.get(a.key)
        status = r.status if r else VersionAccountState.NOT_STARTED.value
        out.append(
            VersionAccountStatusOut(
                account_key=a.key,
                status=status,
                status_label=labels.get(status, status),
                confirmed_at=r.confirmed_at if r else None,
                confirmed_by=r.confirmed_by if r else None,
                note=r.note if r else "",
            )
        )
    return out


@router.put("/versions/{yyyymm}/{version_type}/accounts/{account_key}", response_model=VersionAccountStatusOut)
def update_version_account(
    yyyymm: int,
    version_type: str,
    account_key: str,
    body: VersionAccountStatusUpdate,
    db: Session = Depends(get_db),
) -> VersionAccountStatusOut:
    """계정 확정 / 확정 취소. 완료로 바꾸는 순간 확정 일시를 찍고, 작성중으로 되돌리면 일시와
    note를 같이 지운다 — 되돌렸는데 "미업로드 2개 포함 확정"이 남아 있으면 그게 지금 상태인 줄
    오해한다(공통 RULE: 완료 후 수정 시 작성중 + 일자 삭제).

    버전 상태도 여기서 같이 정한다(services/version_sync): 계정 전부 완료 → 버전 완료, 완료된
    계정을 확정 취소 → 버전 작성 중 + 완료 일자 삭제."""
    if body.status not in ("drafting", "done"):
        raise HTTPException(status_code=400, detail="status는 drafting 또는 done이어야 합니다.")
    if not db.scalar(select(Account).where(Account.key == account_key)):
        raise HTTPException(status_code=404, detail=f"없는 계정입니다: {account_key!r}")
    v = _version_or_404(yyyymm, version_type, db)
    row = db.scalar(
        select(VersionAccountStatus).where(
            VersionAccountStatus.version_id == v.id, VersionAccountStatus.account_key == account_key
        )
    )
    if not row:
        row = VersionAccountStatus(version_id=v.id, account_key=account_key)
        db.add(row)
    done = body.status == "done"
    row.status = body.status
    row.confirmed_at = datetime.now(timezone.utc) if done else None
    row.confirmed_by = body.confirmed_by if done else None
    row.note = body.note.strip()[:200] if done else ""
    db.flush()
    synced = sync_version(db, v, row.status, row.confirmed_by)
    db.commit()
    db.refresh(row)
    return VersionAccountStatusOut(
        account_key=row.account_key,
        status=row.status,
        confirmed_at=row.confirmed_at,
        confirmed_by=row.confirmed_by,
        note=row.note,
        version_done=synced.done,
        version_completed_on=synced.completed_on,
        version_reopened_on=synced.reopened_on,
    )
