"""경영계획 차수 복제 — 새 차수를 만들 때 고른 차수의 값을 그대로 깔고 시작한다.

복제하는 것: 금액(management_plan_entries + 월 값), 증감사유 회신 · 외주용역(경영계획 자리 = 계획 연도*100+1),
증감사유 문장(variance_reasons). 확정 상태 · ★ · 비교 차수는 복제하지 않는다 — 새 차수는 작성 중에서 시작한다.
"""

from sqlalchemy import and_, insert, literal, select
from sqlalchemy.orm import Session

from app.accounts.overseas.models import OverseasReasonRow, OverseasVendorRow, OverseasVendorRowDetail
from app.shared.models.generic import VarianceReason
from app.shared.models.plan import ManagementPlanEntry, ManagementPlanEntryDetail

_SKIP = {"id", "created_at", "updated_at"}


def _copy_rows(db: Session, model, where, dst: str) -> int:
    cols = [c for c in model.__table__.columns if c.name not in _SKIP]
    sel = select(*[literal(dst).label(c.name) if c.name == "version_code" else c for c in cols]).where(where)
    return db.execute(insert(model).from_select([c.name for c in cols], sel)).rowcount or 0


def _copy_details(db: Session, head, detail, fk: str, keys: list[str], where_src, dst: str) -> None:
    """머리 행을 복제한 뒤 세부(월 값)를 붙인다 — 새 머리 행은 자연 키(keys)로 옛 머리 행과 짝짓는다."""
    o, n = head.__table__.alias("o"), head.__table__.alias("n")
    cols = [c for c in detail.__table__.columns if c.name not in _SKIP]
    sel = (
        select(*[n.c.id.label(fk) if c.name == fk else c for c in cols])
        .select_from(
            detail.__table__.join(o, getattr(detail.__table__.c, fk) == o.c.id).join(
                n, and_(n.c.version_code == dst, *[n.c[k] == o.c[k] for k in keys])
            )
        )
        .where(where_src(o))
    )
    db.execute(insert(detail).from_select([c.name for c in cols], sel))


def copy_plan_version(db: Session, year: int, src: str, dst: str) -> None:
    ym = year * 100 + 1
    _copy_rows(db, ManagementPlanEntry, and_(ManagementPlanEntry.year == year, ManagementPlanEntry.version_code == src), dst)
    _copy_details(
        db, ManagementPlanEntry, ManagementPlanEntryDetail, "plan_entry_id",
        ["year", "account_key", "scope_code", "category_code"],
        lambda o: and_(o.c.year == year, o.c.version_code == src), dst,
    )
    _copy_rows(db, OverseasReasonRow, and_(
        OverseasReasonRow.version_type == "plan", OverseasReasonRow.yyyymm == ym, OverseasReasonRow.version_code == src,
    ), dst)
    _copy_rows(db, OverseasVendorRow, and_(
        OverseasVendorRow.version_type == "plan", OverseasVendorRow.yyyymm == ym, OverseasVendorRow.version_code == src,
    ), dst)
    _copy_details(
        db, OverseasVendorRow, OverseasVendorRowDetail, "vendor_row_id",
        ["lab_code", "yyyymm", "scenario_code", "row_no"],
        lambda o: and_(o.c.version_type == "plan", o.c.yyyymm == ym, o.c.version_code == src), dst,
    )
    _copy_rows(db, VarianceReason, and_(
        VarianceReason.version_type == "plan", VarianceReason.yyyymm == ym, VarianceReason.version_code == src,
    ), dst)
