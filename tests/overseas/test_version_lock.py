"""버전 잠금 — 계정 확정 시점의 시나리오 잠금 · 업로드 반영 시 전실행 잠금(app/shared/core/version_lock.py).

실제 데이터는 건드리지 않는다: 아무도 안 쓰는 달(2031-02 실적 · 2031-03 속보)에 연구소 한 곳의 원본을 만들어 쓰고,
conftest의 db 픽스처가 끝나면 전부 롤백한다. 한 테스트가 한 트랜잭션이라 DB의 now()가 고정이므로, "확정 뒤에 만든
시나리오"는 created_at을 직접 뒤로 민다."""

from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException
from sqlalchemy import select, update

from app.accounts.overseas.schemas import CostAdjustSaveIn
from app.accounts.overseas.services import cost_adjust, scenarios
from app.accounts.overseas.services.entries import bulk_upsert_cost_entries
from app.accounts.overseas.services.scenario_lock import check_scenario_writable
from app.shared.core.version_lock import check_version_writable, lock_info, lock_prev_of, prev_version
from app.shared.models.common import CostScenario
from app.shared.models.version import Version, VersionAccountStatus

FC, AC = 203103, 203102  # 속보 2031-03 · 그 전실행(실적 2031-02)


@pytest.fixture(autouse=True)
def prod_mode(monkeypatch):
    """전실행 잠금은 운영 모드 규칙이다 — 로컬 .env가 dev여도 운영 모드로 시험한다."""
    from app.shared.core.config import settings

    monkeypatch.setattr(settings, "app_mode", "prod")
    return settings


@pytest.fixture
def lab_pk(db):
    from app.accounts.overseas.models import OverseasLab

    pk = db.scalar(select(OverseasLab.pk).where(OverseasLab.part_code.is_(None)).order_by(OverseasLab.id).limit(1))
    if pk is None:
        pytest.skip("연구소 기준정보가 없습니다")
    for ym, version_type in ((FC, "forecast"), (AC, "actual")):
        bulk_upsert_cost_entries(db, [(pk, version_type, "sal", ym, [1000.0] * 12), (pk, version_type, "hc", ym, [10.0] * 12)])
        db.add(Version(yyyymm=ym, version_type=version_type))
    db.flush()
    return pk


def _later(db, ym, version_type, code, minutes=5):
    """그 시나리오를 '나중에 만든 것'으로 — 한 트랜잭션 안이라 created_at이 모두 같아서 직접 민다."""
    db.execute(
        update(CostScenario)
        .where(CostScenario.yyyymm == ym, CostScenario.version_type == version_type, CostScenario.scenario_code == code)
        .values(created_at=datetime.now(timezone.utc) + timedelta(minutes=minutes))
    )
    db.flush()


def _adjust(db, pk, code, ym=FC, version_type="forecast"):
    return cost_adjust.save_adjust(
        db, CostAdjustSaveIn(yyyymm=ym, version_type=version_type, scenario_code=code, pk=pk, cells={"k:sal": [None] * 11 + [-10.0]})
    )


def test_prev_version_rule():
    assert prev_version(203103, "forecast") == (203102, "actual")
    assert prev_version(203101, "forecast") == (203012, "actual")  # 1월 속보 → 전년 12월 실적
    assert prev_version(203103, "actual") == (203103, "forecast")


def test_confirm_locks_scenarios_made_before_it(db, lab_pk):
    old = scenarios.create_scenario(db, FC, "forecast", "확정 전")
    v = db.scalar(select(Version).where(Version.yyyymm == 203103, Version.version_type == "forecast"))
    db.add(VersionAccountStatus(version_id=v.id, account_key="overseas", status="done", confirmed_at=datetime.now(timezone.utc), note=""))
    db.flush()
    new = scenarios.create_scenario(db, FC, "forecast", "확정 후")  # 확정 뒤에도 만들 수 있다
    _later(db, FC, "forecast", new.scenario_code)

    by = {s.scenario_code: s for s in scenarios.list_scenarios(db, FC, "forecast")}
    assert by[old.scenario_code].locked and not by[new.scenario_code].locked
    with pytest.raises(HTTPException) as e:
        _adjust(db, lab_pk, old.scenario_code)
    assert e.value.status_code == 409 and "계정 확정" in e.value.detail
    with pytest.raises(HTTPException):
        scenarios.delete_scenario(db, FC, "forecast", old.scenario_code)
    _adjust(db, lab_pk, new.scenario_code)  # 확정 뒤에 만든 시나리오는 고칠 수 있다
    with pytest.raises(HTTPException):  # 확정된 달은 ★ 최종을 못 바꾼다
        cost_adjust.set_final(db, FC, "forecast", new.scenario_code)
    scenarios.delete_scenario(db, FC, "forecast", new.scenario_code)  # 지울 수도 있다

    # 확정을 취소하면 다시 풀린다
    row = db.scalar(select(VersionAccountStatus).where(VersionAccountStatus.version_id == v.id))
    row.status, row.confirmed_at = "drafting", None
    db.flush()
    check_scenario_writable(db, FC, "forecast", old.scenario_code)
    assert lock_info(db, FC, "forecast", "overseas")["cutoff"] is None


def test_upload_locks_prev_version_for_good(db, lab_pk):
    old = scenarios.create_scenario(db, AC, "actual", "업로드 전")
    check_version_writable(db, AC, "actual", "overseas")  # 업로드 전이면 전실행도 고칠 수 있다

    assert lock_prev_of(db, FC, "forecast", "overseas")  # 2031-03 속보 업로드 → 2031-02 실적 잠금
    assert not lock_prev_of(db, FC, "forecast", "overseas")  # 이미 잠겼으면 그대로(잠금 시각이 안 바뀐다)
    info = lock_info(db, AC, "actual", "overseas")
    assert info["locked"] and info["locked_note"] == "31.03 속보 업로드"

    with pytest.raises(HTTPException) as e:
        check_version_writable(db, AC, "actual", "overseas")
    assert "31.02 실적" in e.value.detail and "31.03 속보 업로드" in e.value.detail
    with pytest.raises(HTTPException):  # 잠금 전에 만든 시나리오도 잠긴다
        _adjust(db, lab_pk, old.scenario_code, AC, "actual")
    new = scenarios.create_scenario(db, AC, "actual", "업로드 후")  # 새 시나리오는 만들고 · 고치고 · 지울 수 있다
    _later(db, AC, "actual", new.scenario_code)
    _adjust(db, lab_pk, new.scenario_code, AC, "actual")
    scenarios.delete_scenario(db, AC, "actual", new.scenario_code)
    # 지금 속보(2031-03)는 잠기지 않는다
    check_version_writable(db, FC, "forecast", "overseas")


def test_actual_upload_locks_same_month_forecast(db, lab_pk):
    db.add(Version(yyyymm=203102, version_type="forecast"))
    db.flush()
    assert lock_prev_of(db, AC, "actual", "overseas")  # 2031-02 실적 업로드 → 2031-02 속보 잠금
    with pytest.raises(HTTPException) as e:
        check_version_writable(db, AC, "forecast", "overseas")
    assert "31.02 속보" in e.value.detail and "31.02 실적 업로드" in e.value.detail
    check_version_writable(db, AC, "actual", "overseas")  # 올린 실적 자신은 그대로 고칠 수 있다


def test_dev_mode_skips_upload_lock(db, lab_pk, prod_mode, monkeypatch):
    """개발 모드: 업로드해도 전실행을 잠그지 않고, 이미 잠긴 기록도 없는 것으로 본다."""
    assert lock_prev_of(db, FC, "forecast", "overseas")  # 운영 모드에서 잠가 두고
    db.flush()
    monkeypatch.setattr(prod_mode, "app_mode", "dev")
    check_version_writable(db, AC, "actual", "overseas")  # 막히지 않는다
    assert not lock_info(db, AC, "actual", "overseas")["locked"]
    check_scenario_writable(db, AC, "actual", "ORG")
    assert not lock_prev_of(db, AC, "actual", "overseas")  # 실적 업로드 → 속보 잠금도 걸리지 않는다
    assert not lock_info(db, FC, "forecast", "overseas")["locked"]
