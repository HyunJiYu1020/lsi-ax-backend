"""경영계획 — 해가 바뀌면 지난해 차수는 마감(core/plan_lock), 새 차수는 고른 차수를 복제해서 시작(services/plan_copy),
버전 완료 시 확정자를 남긴다. 실제 데이터가 없는 해(2098)만 쓰고, db 픽스처가 끝나면 롤백한다."""

from datetime import date

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.shared.core import plan_lock
from app.shared.endpoints.plan import (
    create_plan_version,
    delete_plan_version,
    update_plan_version,
    update_plan_version_account,
    upsert_plan_entry,
)
from app.shared.models.account import Account
from app.shared.models.plan import ManagementPlanEntry, ManagementPlanVersion
from app.shared.schemas.plan import PlanAccountStatusUpdate, PlanEntryIn, PlanVersionIn, PlanVersionUpdate

Y = 2098


def _entry(pn, month, amount):
    return PlanEntryIn(account_key="overseas", scope_key="T:LAB", year=Y, version_code=pn, category_key="sal", month=month, amount=amount)


def _months(db, pn):
    from app.shared.endpoints.plan import _entry_months_bulk

    e = db.scalar(select(ManagementPlanEntry).where(ManagementPlanEntry.year == Y, ManagementPlanEntry.version_code == pn))
    return _entry_months_bulk(db, [e.id])[e.id] if e else None


@pytest.fixture
def next_year(monkeypatch):
    """2099년이 된 것으로 친다 — 2098년 경영계획이 마감된다."""
    monkeypatch.setattr(plan_lock, "_today", lambda: date(Y + 1, 1, 1))


def test_new_version_copies_the_chosen_version(db):
    create_plan_version(PlanVersionIn(year=Y, version_code="P00"), db=db)
    upsert_plan_entry(_entry("P00", 1, 100.0), db=db)
    upsert_plan_entry(_entry("P00", 7, 700.0), db=db)
    out = create_plan_version(PlanVersionIn(year=Y, version_code="P01", copy_from="P00"), db=db)
    assert out.is_confirmed is False and out.is_final is False
    assert _months(db, "P01")[0] == 100.0 and _months(db, "P01")[6] == 700.0
    # 복제본을 고쳐도 원래 차수는 그대로
    upsert_plan_entry(_entry("P01", 1, 111.0), db=db)
    assert _months(db, "P00")[0] == 100.0 and _months(db, "P01")[0] == 111.0
    # 복제 안 하면 빈 차수
    create_plan_version(PlanVersionIn(year=Y, version_code="P02"), db=db)
    assert _months(db, "P02") is None


def test_copy_from_must_exist_in_that_year(db):
    create_plan_version(PlanVersionIn(year=Y, version_code="P00"), db=db)
    with pytest.raises(HTTPException) as e:
        create_plan_version(PlanVersionIn(year=Y, version_code="P01", copy_from="P09"), db=db)
    assert e.value.status_code == 400


def test_last_year_plan_is_closed(db, next_year):
    plan_lock._today = lambda: date(Y, 6, 1)  # 아직 그 해 — 만들고 값을 넣는다
    create_plan_version(PlanVersionIn(year=Y, version_code="P00"), db=db)
    create_plan_version(PlanVersionIn(year=Y, version_code="P01"), db=db)
    plan_lock._today = lambda: date(Y + 1, 1, 1)
    for call in (
        lambda: upsert_plan_entry(_entry("P00", 1, 1.0), db=db),
        lambda: create_plan_version(PlanVersionIn(year=Y, version_code="P02", copy_from="P00"), db=db),
        lambda: delete_plan_version(Y, "P01", db=db),
        lambda: update_plan_version(Y, "P01", PlanVersionUpdate(is_final=True), db=db),
        lambda: update_plan_version_account(Y, "P00", "overseas", PlanAccountStatusUpdate(status="done"), db=db),
    ):
        with pytest.raises(HTTPException) as e:
            call()
        assert e.value.status_code == 409 and f"{Y}년 경영계획" in e.value.detail


def test_version_records_who_confirmed(db):
    create_plan_version(PlanVersionIn(year=Y, version_code="P00"), db=db)
    keys = list(db.scalars(select(Account.key)))
    out = None
    for k in keys:
        out = update_plan_version_account(Y, "P00", k, PlanAccountStatusUpdate(status="done", confirmed_by="홍길동"), db=db)
    assert out.confirmed_by == "홍길동" and out.version_done is True
    v = db.get(ManagementPlanVersion, (Y, "P00"))
    assert v.finalized_by == "홍길동" and v.finalized_at is not None
    out = update_plan_version_account(Y, "P00", keys[0], PlanAccountStatusUpdate(status="drafting"), db=db)
    assert out.confirmed_by is None and v.finalized_by is None and v.finalized_at is None


def test_copy_carries_reason_and_vendor_rows(db):
    from app.accounts.overseas.models import OverseasLab, OverseasReasonRow, OverseasVendorRow
    from app.accounts.overseas.schemas import ReasonRow, VendorRow
    from app.accounts.overseas.services.reason_rows import upsert_reason_rows
    from app.accounts.overseas.models import OverseasVendorRowDetail
    from app.accounts.overseas.services.vendor import replace_vendor_rows

    lab = db.scalar(select(OverseasLab.lab_code).where(OverseasLab.part_code.is_(None)).limit(1))
    if lab is None:
        pytest.skip("연구소 기준정보가 없습니다")
    create_plan_version(PlanVersionIn(year=Y, version_code="P00"), db=db)
    ym = Y * 100 + 1
    upsert_reason_rows(db, [ReasonRow(lab_code=lab, yyyymm=ym, version_type="plan", version_code="P00", category_key="sal",
                                      block="y", cur_value=5, remark_plan="why")], {lab})
    replace_vendor_rows(db, Y, [VendorRow(lab_code=lab, yyyymm=ym, version_type="plan", version_code="P00", row_no=1,
                                          company="ACME", m=[3.0] * 12)], {lab})
    db.flush()
    create_plan_version(PlanVersionIn(year=Y, version_code="P01", copy_from="P00"), db=db)
    r = db.scalar(select(OverseasReasonRow).where(OverseasReasonRow.yyyymm == ym, OverseasReasonRow.version_code == "P01"))
    assert r is not None and r.remark_plan == "why" and float(r.cur_value) == 5
    v = db.scalar(select(OverseasVendorRow).where(OverseasVendorRow.yyyymm == ym, OverseasVendorRow.version_code == "P01"))
    assert v is not None and v.company == "ACME"
    ds = list(db.scalars(select(OverseasVendorRowDetail).where(OverseasVendorRowDetail.vendor_row_id == v.id)))
    assert len(ds) == 12 and all(float(d.amount) == 3.0 for d in ds)


def test_only_a_confirmed_final_version_is_locked(db):
    """★이면서 확정된 차수만 못 고친다. 첫 차수는 자동 ★지만 작성 중이면 고칠 수 있고, ★가 아닌 차수는 확정돼도 고친다."""
    create_plan_version(PlanVersionIn(year=Y, version_code="P00"), db=db)  # 자동 ★
    create_plan_version(PlanVersionIn(year=Y, version_code="P01"), db=db)
    upsert_plan_entry(_entry("P00", 1, 1.0), db=db)  # ★ · 작성 중 — 고친다
    p00, p01 = db.get(ManagementPlanVersion, (Y, "P00")), db.get(ManagementPlanVersion, (Y, "P01"))
    p01.is_confirmed = True
    upsert_plan_entry(_entry("P01", 1, 2.0), db=db)  # ★ 아님 · 확정 — 고친다
    p00.is_confirmed = True
    with pytest.raises(HTTPException) as e:
        upsert_plan_entry(_entry("P00", 1, 3.0), db=db)  # ★ · 확정 — 막는다
    assert e.value.status_code == 400 and "최종" in e.value.detail
