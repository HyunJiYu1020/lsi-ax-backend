"""경영계획 버전의 ★(최종) · 버전 완료 · 비교 기준 규칙.

- 그 해 첫 차수는 바로 ★. ★ 차수를 지우면 남은 첫 차수로 ★가 옮겨 간다. 작성 중인 차수도 ★가 된다.
- 버전 완료는 계정 확정에서 따라온다(속보 · 실적과 같다).
- 경영계획을 볼 때 비교 기준: 전년 = 최근 속보·실적, 전전년 = 전전년 12월 실적, 전실행 = 이전 차수(선택 가능).
"""

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.accounts.overseas.services.versions import resolve_bases
from app.shared.endpoints.plan import (
    create_plan_version,
    delete_plan_version,
    update_plan_version,
    update_plan_version_account,
)
from app.shared.models.account import Account
from app.shared.models.plan import ManagementPlanVersion
from app.shared.schemas.plan import PlanAccountStatusUpdate, PlanVersionIn, PlanVersionUpdate

Y = 2098  # 실제 데이터가 없는 해 — 바깥 트랜잭션이 롤백되니 DB에는 안 남는다.


def _mk(db, pn):
    return create_plan_version(PlanVersionIn(year=Y, version_code=pn), db=db)


def _final(db):
    return [v.version_code for v in db.scalars(select(ManagementPlanVersion).where(ManagementPlanVersion.year == Y)) if v.is_final]


def test_first_plan_of_the_year_is_final(db):
    assert _mk(db, "P00").is_final is True
    assert _mk(db, "P01").is_final is False
    assert _final(db) == ["P00"]


def test_star_moves_and_drafting_plan_can_be_final(db):
    _mk(db, "P00")
    _mk(db, "P01")
    out = update_plan_version(Y, "P01", PlanVersionUpdate(is_final=True), db=db)

    assert out.is_final is True and out.is_confirmed is False  # 작성 중이어도 ★
    assert _final(db) == ["P01"]


def test_deleting_the_final_plan_moves_the_star(db):
    _mk(db, "P00")
    _mk(db, "P01")
    delete_plan_version(Y, "P00", db=db)
    assert _final(db) == ["P01"]


def test_plan_version_completes_with_its_accounts(db):
    _mk(db, "P00")
    out = None
    for k in db.scalars(select(Account.key)):
        out = update_plan_version_account(Y, "P00", k, PlanAccountStatusUpdate(status="done"), db=db)
    assert out.version_done is True and out.version_completed_on is not None

    out = update_plan_version_account(Y, "P00", "overseas", PlanAccountStatusUpdate(status="drafting"), db=db)
    assert out.version_done is False and out.version_reopened_on is not None
    v = db.get(ManagementPlanVersion, (Y, "P00"))
    assert v.is_confirmed is False and v.finalized_at is None


def test_plan_view_compares_with_previous_revision(db):
    """경영계획 P02를 보면 전실행 = 바로 앞 차수(P01). 담당자가 P00을 고르면 P00. 자기 자신이나 뒤 차수는 못 고른다."""
    for pn in ("P00", "P01", "P02"):
        _mk(db, pn)
    by = {b.key: b for b in resolve_bases(db, Y * 100 + 1, "plan", "P02").bases}
    assert by["plan"].version_code == "P01" and by["plan"].label == "전실행"
    assert by["prev"].label == "전년" and by["prior"].label == "전전년"

    update_plan_version(Y, "P02", PlanVersionUpdate(compare_version_code="P00"), db=db)
    res = resolve_bases(db, Y * 100 + 1, "plan", "P02")
    assert next(b for b in res.bases if b.key == "plan").version_code == "P00"
    assert res.version_code == "P02"  # 이 버전 값은 ★(P00)가 아니라 보고 있는 차수에서 읽는다

    with pytest.raises(HTTPException):
        update_plan_version(Y, "P01", PlanVersionUpdate(compare_version_code="P02"), db=db)


def test_first_revision_has_no_previous(db):
    _mk(db, "P00")
    plan = next(b for b in resolve_bases(db, Y * 100 + 1, "plan", "P00").bases if b.key == "plan")
    assert plan.version_code == "" and plan.has_data is False and "이전 차수" in plan.fallback_note


def test_plan_view_prior_is_two_years_back_december(db):
    """경영계획 Y의 전전년 = Y-2년 12월 실적(그런 데이터가 없으면 그보다 앞선 최근 버전으로 물러난다)."""
    _mk(db, "P00")
    prior = next(b for b in resolve_bases(db, Y * 100 + 1, "plan", "P00").bases if b.key == "prior")
    assert prior.yyyymm <= (Y - 2) * 100 + 12
