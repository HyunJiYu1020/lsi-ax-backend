from datetime import date, datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.shared.models.account import Account
from app.shared.models.plan import (
    ManagementPlanAccountStatus,
    ManagementPlanEntry,
    ManagementPlanEntryDetail,
    ManagementPlanVersion,
)
from app.shared.core.plan_lock import FINAL_LOCKED_NOTE, check_plan_year_open, plan_version_locked, plan_year_closed
from app.shared.services.plan_copy import copy_plan_version
from app.shared.services.version_sync import sync_plan_version
from app.shared.schemas.plan import (
    PlanAccountStatusOut,
    PlanAccountStatusUpdate,
    PlanEntryIn,
    PlanEntryOut,
    PlanVersionIn,
    PlanVersionOut,
    PlanVersionUpdate,
)

router = APIRouter()


def _version_out(v: ManagementPlanVersion) -> PlanVersionOut:
    return PlanVersionOut(
        year=v.year,
        version_code=v.version_code,
        is_confirmed=v.is_confirmed,
        is_final=v.is_final,
        finalized_at=v.finalized_at,
        finalized_by=v.finalized_by,
        reopened_at=v.reopened_at,
        compare_version_code=v.compare_version_code,
        year_closed=plan_year_closed(v.year),
    )


def _entry_months_bulk(db: Session, entry_ids: list[int]) -> dict[int, list[float]]:
    """엔트리별 월 값을 한 번의 쿼리로 모아 돌려준다 (호출부가 엔트리마다 따로 조회하지 않도록)."""
    if not entry_ids:
        return {}
    by_entry: dict[int, dict[int, float]] = {}
    for r in db.scalars(
        select(ManagementPlanEntryDetail).where(
            ManagementPlanEntryDetail.plan_entry_id.in_(entry_ids), ManagementPlanEntryDetail.period_type == "MONTH"
        )
    ):
        by_entry.setdefault(r.plan_entry_id, {})[r.period] = float(r.amount)
    return {eid: [by_entry.get(eid, {}).get(m, 0.0) for m in range(1, 13)] for eid in entry_ids}


@router.get("/management-plan/versions", response_model=list[PlanVersionOut])
def list_plan_versions(year: int | None = None, db: Session = Depends(get_db)) -> list[PlanVersionOut]:
    stmt = select(ManagementPlanVersion).order_by(ManagementPlanVersion.year, ManagementPlanVersion.version_code)
    if year is not None:
        stmt = stmt.where(ManagementPlanVersion.year == year)
    return [_version_out(v) for v in db.scalars(stmt)]


@router.post("/management-plan/versions", response_model=PlanVersionOut)
def create_plan_version(body: PlanVersionIn, db: Session = Depends(get_db)) -> PlanVersionOut:
    """새 차수를 연다. copy_from(같은 연도의 차수)을 주면 그 차수의 값을 복제해서 시작한다(services/plan_copy)."""
    check_plan_year_open(body.year)
    src = (body.copy_from or "").strip()
    if src and not db.get(ManagementPlanVersion, (body.year, src)):
        raise HTTPException(status_code=400, detail=f"복제할 차수가 {body.year}년에 없습니다: {src!r}")
    if db.get(ManagementPlanVersion, (body.year, body.version_code)):
        raise HTTPException(status_code=400, detail=f"이미 있는 버전입니다: {body.year}-{body.version_code}")
    # 그 해 첫 차수는 바로 ★(최종)이다 — 차수가 하나뿐이면 고를 것 없이 그게 그 해 경영계획이다.
    # 둘째부터는 ★를 그대로 두고, 담당자가 ☆를 눌러 옮긴다(작성 중인 차수도 ★가 될 수 있다).
    first = not db.scalar(select(ManagementPlanVersion.version_code).where(ManagementPlanVersion.year == body.year).limit(1))
    v = ManagementPlanVersion(year=body.year, version_code=body.version_code, is_final=first)
    db.add(v)
    db.flush()
    if src:
        copy_plan_version(db, body.year, src, body.version_code)
    db.commit()
    return _version_out(v)


@router.put("/management-plan/versions/{year}/{version_code}", response_model=PlanVersionOut)
def update_plan_version(
    year: int, version_code: str, body: PlanVersionUpdate, db: Session = Depends(get_db)
) -> PlanVersionOut:
    """★(is_final) 옮기기 · 비교 차수(compare_version_code) 지정 · (옛 화면용) 확정/확정취소.
    한 연도엔 ★가 하나뿐이라 is_final=true로 들어오면 그 연도의 다른 버전들은 서버에서 꺼준다."""
    v = db.get(ManagementPlanVersion, (year, version_code))
    if not v:
        raise HTTPException(status_code=404, detail=f"버전을 찾을 수 없습니다: {year}-{version_code}")
    check_plan_year_open(year)
    # 보낸 칸만 바꾼다. 화면은 확정을 보내지 않는다(계정 확정에서 따라온다 — services/version_sync).
    if body.is_confirmed is not None:
        if body.is_confirmed and not v.is_confirmed:
            v.finalized_at = date.today()
        elif not body.is_confirmed:
            v.finalized_at, v.finalized_by = None, None
        v.is_confirmed = body.is_confirmed
    if body.compare_version_code is not None:
        cmp_no = body.compare_version_code.strip()
        if cmp_no and (cmp_no >= version_code or not db.get(ManagementPlanVersion, (year, cmp_no))):
            raise HTTPException(status_code=400, detail=f"비교 차수는 {year}년 {version_code}보다 앞선 차수여야 합니다: {cmp_no!r}")
        v.compare_version_code = cmp_no or None
    # ★는 끌 수 없고 옮기기만 한다 — 그 해에 차수가 있는데 ★가 없으면 "경영계획 대비"가 어느
    # 차수인지 화면마다 달리 짐작한다. 다른 차수에 ★를 주면 이 차수는 저절로 꺼진다.
    if body.is_final:
        v.is_final = True
        db.execute(
            update(ManagementPlanVersion)
            .where(ManagementPlanVersion.year == year, ManagementPlanVersion.version_code != version_code)
            .values(is_final=False)
        )
    db.commit()
    return _version_out(v)


@router.delete("/management-plan/versions/{year}/{version_code}")
def delete_plan_version(year: int, version_code: str, db: Session = Depends(get_db)) -> dict[str, str]:
    v = db.get(ManagementPlanVersion, (year, version_code))
    if not v:
        raise HTTPException(status_code=404, detail=f"버전을 찾을 수 없습니다: {year}-{version_code}")
    check_plan_year_open(year)
    if v.is_confirmed:
        raise HTTPException(status_code=400, detail="확정된 버전은 삭제할 수 없습니다. 먼저 확정을 취소하세요.")
    db.execute(
        delete(ManagementPlanEntry).where(
            ManagementPlanEntry.year == year, ManagementPlanEntry.version_code == version_code
        )
    )
    was_final = v.is_final
    db.delete(v)
    db.flush()
    # ★ 차수를 지웠으면 남은 차수 중 첫 차수로 ★를 옮긴다 — 차수가 남아 있는데 ★가 없으면
    # "경영계획 대비"가 어느 차수와 비교하는지 화면마다 달리 짐작하게 된다.
    if was_final:
        nxt = db.scalars(
            select(ManagementPlanVersion)
            .where(ManagementPlanVersion.year == year)
            .order_by(ManagementPlanVersion.version_code)
            .limit(1)
        ).first()
        if nxt:
            nxt.is_final = True
    db.commit()
    return {"status": "ok"}


@router.get("/management-plan/entries", response_model=list[PlanEntryOut])
def list_plan_entries(
    year: int | None = None,
    version_code: str | None = None,
    account_key: str | None = None,
    scope_key: str | None = None,
    category_key: str | None = None,
    db: Session = Depends(get_db),
) -> list[PlanEntryOut]:
    stmt = select(ManagementPlanEntry)
    if year is not None:
        stmt = stmt.where(ManagementPlanEntry.year == year)
    if version_code:
        stmt = stmt.where(ManagementPlanEntry.version_code == version_code)
    if account_key:
        stmt = stmt.where(ManagementPlanEntry.account_key == account_key)
    if scope_key:
        stmt = stmt.where(ManagementPlanEntry.scope_code == scope_key)
    if category_key:
        stmt = stmt.where(ManagementPlanEntry.category_code == category_key)
    entries = list(db.scalars(stmt))
    months_by_entry = _entry_months_bulk(db, [e.id for e in entries])
    return [
        PlanEntryOut(
            account_key=e.account_key,
            scope_key=e.scope_code,
            year=e.year,
            version_code=e.version_code,
            category_key=e.category_code,
            month=m,
            amount=amount,
        )
        for e in entries
        for m, amount in enumerate(months_by_entry[e.id], start=1)
    ]


@router.put("/management-plan/entries", response_model=PlanEntryOut)
def upsert_plan_entry(body: PlanEntryIn, db: Session = Depends(get_db)) -> PlanEntryOut:
    v = db.get(ManagementPlanVersion, (body.year, body.version_code))
    if not v:
        raise HTTPException(status_code=400, detail=f"알 수 없는 경영계획 버전입니다: {body.year}-{body.version_code}")
    check_plan_year_open(body.year)
    if plan_version_locked(v):
        raise HTTPException(status_code=400, detail=FINAL_LOCKED_NOTE)
    stmt = pg_insert(ManagementPlanEntry).values(
        account_key=body.account_key, scope_code=body.scope_key, year=body.year, version_code=body.version_code,
        category_code=body.category_key,
    ).on_conflict_do_nothing(
        index_elements=["account_key", "scope_code", "category_code", "year", "version_code"]
    )
    db.execute(stmt)
    entry_id = db.scalar(
        select(ManagementPlanEntry.id).where(
            ManagementPlanEntry.account_key == body.account_key, ManagementPlanEntry.scope_code == body.scope_key,
            ManagementPlanEntry.category_code == body.category_key, ManagementPlanEntry.year == body.year,
            ManagementPlanEntry.version_code == body.version_code,
        )
    )
    s2 = pg_insert(ManagementPlanEntryDetail).values(
        plan_entry_id=entry_id, year=body.year, period_type="MONTH", period=body.month, col_name="", amount=body.amount,
    )
    s2 = s2.on_conflict_do_update(
        index_elements=["plan_entry_id", "year", "period_type", "period", "col_name"],
        set_={"amount": s2.excluded.amount},
    )
    db.execute(s2)
    db.commit()
    return PlanEntryOut(**body.model_dump())


# ---------- 경영계획 버전의 "계정 확정" (속보·실적의 /versions/.../accounts와 같은 층) ----------
# 계정 19개를 담당자가 각자 확정하고, 전부 완료돼야 버전을 확정한다. 이 상태는 서버에
# 둔다 — 브라우저에만 두면 옆자리에서는 안 보이고 저장소를 지우면 사라진다.
def _plan_version_or_404(year: int, version_code: str, db: Session) -> ManagementPlanVersion:
    v = db.get(ManagementPlanVersion, (year, version_code))
    if not v:
        raise HTTPException(status_code=404, detail=f"없는 경영계획 버전입니다: {year} {version_code}")
    return v


@router.get("/management-plan/versions/{year}/{version_code}/accounts", response_model=list[PlanAccountStatusOut])
def list_plan_version_accounts(year: int, version_code: str, db: Session = Depends(get_db)) -> list[PlanAccountStatusOut]:
    """그 경영계획 버전에서 확정 처리된 계정들. 행이 없는 계정은 아직 작성 중이라 목록에 안 나온다."""
    _plan_version_or_404(year, version_code, db)
    rows = db.scalars(
        select(ManagementPlanAccountStatus)
        .where(ManagementPlanAccountStatus.year == year, ManagementPlanAccountStatus.version_code == version_code)
        .order_by(ManagementPlanAccountStatus.account_key)
    )
    return [
        PlanAccountStatusOut(
            account_key=r.account_key, status=r.status, confirmed_at=r.confirmed_at, confirmed_by=r.confirmed_by, note=r.note
        )
        for r in rows
    ]


@router.put(
    "/management-plan/versions/{year}/{version_code}/accounts/{account_key}", response_model=PlanAccountStatusOut
)
def update_plan_version_account(
    year: int,
    version_code: str,
    account_key: str,
    body: PlanAccountStatusUpdate,
    db: Session = Depends(get_db),
) -> PlanAccountStatusOut:
    """계정 확정 / 확정 취소. 작성중으로 되돌리면 확정 일시와 note를 같이 지운다 — 되돌렸는데
    "미업로드 2개 포함 확정"이 남아 있으면 그게 지금 상태인 줄 오해한다(속보·실적과 같은 규칙)."""
    if body.status not in ("drafting", "done"):
        raise HTTPException(status_code=400, detail="status는 drafting 또는 done이어야 합니다.")
    if not db.scalar(select(Account).where(Account.key == account_key)):
        raise HTTPException(status_code=404, detail=f"없는 계정입니다: {account_key!r}")
    v = _plan_version_or_404(year, version_code, db)
    check_plan_year_open(year)
    row = db.scalar(
        select(ManagementPlanAccountStatus).where(
            ManagementPlanAccountStatus.year == year,
            ManagementPlanAccountStatus.version_code == version_code,
            ManagementPlanAccountStatus.account_key == account_key,
        )
    )
    if not row:
        row = ManagementPlanAccountStatus(year=year, version_code=version_code, account_key=account_key)
        db.add(row)
    done = body.status == "done"
    row.status = body.status
    row.confirmed_at = datetime.now(timezone.utc) if done else None
    row.confirmed_by = body.confirmed_by if done else None
    row.note = body.note.strip()[:200] if done else ""
    db.flush()
    synced = sync_plan_version(db, v, row.status, row.confirmed_by)
    db.commit()
    db.refresh(row)
    return PlanAccountStatusOut(
        account_key=row.account_key,
        status=row.status,
        confirmed_at=row.confirmed_at,
        confirmed_by=row.confirmed_by,
        note=row.note,
        version_done=synced.done,
        version_completed_on=synced.completed_on,
        version_reopened_on=synced.reopened_on,
    )
