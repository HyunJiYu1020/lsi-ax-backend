"""같은 달의 속보와 실적은 따로 저장된다 — 비용 · 증감사유 · 외주용역 모두 한쪽 저장이 다른 쪽을 바꾸지 않는다."""

from sqlalchemy import select

from app.accounts.overseas.models import OverseasReasonRow, OverseasVendorRow
from app.accounts.overseas.schemas import OverseasState, ReasonRow, VendorRow, VersionData
from app.accounts.overseas.services.entries import entry_months_bulk
from app.accounts.overseas.services.reason_rows import upsert_reason_rows
from app.accounts.overseas.services.state import save_state
from app.accounts.overseas.services.vendor import replace_vendor_rows
from app.shared.models.common import CostEntry

YM = 209503
LAB = "SIRC"


def _cost(db, version_type):
    e = db.scalar(select(CostEntry).where(
        CostEntry.scope_code == LAB, CostEntry.yyyymm == YM, CostEntry.version_type == version_type,
        CostEntry.category_code == "sal"))
    return entry_months_bulk(db, [e], "orig")[e.id][0] if e else None


def test_cost_saved_by_version_type(db):
    for vt, amount in (("forecast", 100.0), ("actual", 200.0)):
        save_state(db, OverseasState(yyyymm=YM, version_type=vt, V={"cur": VersionData(d={LAB: {"sal": [amount] * 12}})}))
    assert (_cost(db, "forecast"), _cost(db, "actual")) == (100.0, 200.0)


def test_reason_rows_split(db):
    rows = [ReasonRow(lab_code=LAB, version_type=vt, yyyymm=YM, category_key="sal", block="y", cur_value=v, remark_prev=vt)
            for vt, v in (("actual", 2), ("forecast", 1))]
    assert upsert_reason_rows(db, rows, {LAB}) == 2
    got = db.execute(select(OverseasReasonRow.version_type, OverseasReasonRow.remark_prev).where(OverseasReasonRow.yyyymm == YM)).all()
    assert sorted(map(tuple, got)) == [("actual", "actual"), ("forecast", "forecast")]


def test_vendor_replace_keeps_other_version_type(db):
    def put(vt, company):
        replace_vendor_rows(db, YM // 100, [VendorRow(
            lab_code=LAB, version_type=vt, yyyymm=YM, row_no=1, company=company, m=[1.0] * 12)], {LAB})

    put("forecast", "속보업체")
    put("actual", "실적업체")
    put("actual", "실적업체2")
    got = db.execute(select(OverseasVendorRow.version_type, OverseasVendorRow.company).where(OverseasVendorRow.yyyymm == YM)).all()
    assert sorted(map(tuple, got)) == [("actual", "실적업체2"), ("forecast", "속보업체")]
