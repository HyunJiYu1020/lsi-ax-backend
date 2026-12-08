"""비용 표 '비고'(cost_entries.memo)와, 화면에서 월을 고친 행의 분기·연간 지우기(cost_periods_clear).

 ① 비고는 PUT /overseas/cost-memo로 쓰고 GET /overseas/state의 V[자리].memo로 그대로 돌아온다.
 ② 빈 글자는 비고를 지운다. 비고가 없던 행에 빈 글자를 보내도 빈 헤더를 만들지 않는다.
 ③ 월을 고친 행의 1Q~4Q·연간(파일 값)을 지우면 월 값은 그대로 남는다 — 화면이 월 합으로 다시 계산한다.

가짜 기준월(2095년)만 쓰고 conftest의 db 픽스처가 끝에 롤백한다 — 개발 DB 자료를 건드리지 않는다.
"""

import pytest
from sqlalchemy import select

from app.accounts.overseas.endpoints.collect import put_cost_memo
from app.accounts.overseas.schemas import CostMemoIn, CostMemoItem, VersionData
from app.accounts.overseas.services.entries import bulk_upsert_cost_entries, clear_periods
from app.accounts.overseas.services.labs import ACCOUNT_KEY, all_labs
from app.accounts.overseas.services.state import _slot_entries
from app.shared.models.common import CostEntry, CostEntryDetail

YM = 209509


@pytest.fixture
def lab(db):
    labs = all_labs(db)
    if not labs:
        pytest.skip("연구소 기준정보가 없어 스킵합니다")
    return labs[0].pk


def _memo(db, lab, key="sal"):
    return db.scalar(
        select(CostEntry.memo).where(
            CostEntry.account_key == ACCOUNT_KEY, CostEntry.scope_code == lab,
            CostEntry.category_code == key, CostEntry.yyyymm == YM, CostEntry.version_type == "forecast",
        )
    )


def _put(db, lab, key, memo):
    return put_cost_memo(
        CostMemoIn(items=[CostMemoItem(lab_pk=lab, version_type="forecast", yyyymm=YM, category_key=key, memo=memo)]),
        db=db,
    )


def test_비고를_쓰고_state로_그대로_읽는다(db, lab):
    out = _put(db, lab, "sal", "  급여 인상 반영  ")
    assert out.saved == 1 and out.state_token
    assert _memo(db, lab) == "급여 인상 반영"  # 앞뒤 공백만 뗀다

    slot = VersionData(d={})
    _slot_entries(db, (2095, 9, "forecast", ""), {lab}, set(), slot)
    assert slot.memo == {lab: {"sal": "급여 인상 반영"}}


def test_빈_글자는_비고를_지우고_없던_행에는_헤더를_만들지_않는다(db, lab):
    _put(db, lab, "sal", "메모")
    _put(db, lab, "sal", "")
    assert _memo(db, lab) is None

    _put(db, lab, "edu", "")
    exists = db.scalar(
        select(CostEntry.id).where(
            CostEntry.scope_code == lab, CostEntry.category_code == "edu", CostEntry.yyyymm == YM,
        )
    )
    assert exists is None


def test_분기_연간만_지우고_월은_남긴다(db, lab):
    months = [1000.0] * 12
    bulk_upsert_cost_entries(
        db, [(lab, "forecast", "sal", YM, months)],
        periods={(lab, "forecast", "sal", YM): [9.0, 9.0, 9.0, 9.0, 36.0]},
    )
    entry_id = db.scalar(
        select(CostEntry.id).where(CostEntry.scope_code == lab, CostEntry.category_code == "sal", CostEntry.yyyymm == YM)
    )

    def kinds():
        return sorted(
            {r.period_type for r in db.scalars(select(CostEntryDetail).where(CostEntryDetail.cost_entry_id == entry_id))}
        )

    assert kinds() == ["MONTH", "QUARTER", "YEAR"]
    clear_periods(db, "forecast", YM, {lab: ["sal"]})
    assert kinds() == ["MONTH"]
