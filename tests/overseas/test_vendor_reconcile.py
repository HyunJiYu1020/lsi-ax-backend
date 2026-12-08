"""외주용역 대사(services/vendor.vendor_reconcile) — 상세 합계 vs 비용 시트 외주용역비, 원본끼리.
아무도 안 쓰는 달(2031-03)에 넣고 db 픽스처가 끝나면 롤백한다."""

import pytest
from sqlalchemy import select

from app.accounts.overseas.schemas import VendorRow
from app.accounts.overseas.services.entries import bulk_upsert_cost_entries
from app.accounts.overseas.services.vendor import replace_vendor_rows, vendor_reconcile

YM = 203103


def test_reconcile_detail_vs_cost(db):
    from app.accounts.overseas.models import OverseasLab

    lab = db.scalar(select(OverseasLab).where(OverseasLab.part_code.is_(None)).order_by(OverseasLab.id).limit(1))
    if lab is None:
        pytest.skip("연구소 기준정보가 없습니다")
    replace_vendor_rows(db, YM // 100, [
        VendorRow(lab_code=lab.lab_code, yyyymm=YM, row_no=1, company="A", m=[100.0] * 12),
        VendorRow(lab_code=lab.lab_code, yyyymm=YM, row_no=2, company="B", m=[50.0] * 12),
    ], {lab.lab_code})
    bulk_upsert_cost_entries(db, [(lab.pk, "forecast", "outs", YM, [150.0] * 11 + [100.0])])
    db.flush()
    (r,) = vendor_reconcile(db, "forecast", YM, [lab.lab_code])
    assert r["count"] == 2 and r["detail"][0] == 150.0 and r["cost"][0] == 150.0
    assert r["diff"][11] == 50.0 and r["diff"][0] == 0.0
    assert r["detail"][16] == 1800.0 and r["diff"][16] == 50.0  # 연간 = 월 합
    assert r["items"][0][12] == 300.0  # 건별 1Q
