"""계정 확정한 버전은 원본을 다시 올릴 수 없다(재업로드 차단) — 값이 그대로인 저장은 통과한다.

화면은 확정 뒤 새 시나리오를 저장할 때도 전체 상태(PUT /overseas/state)를 같이 보낸다. 그래서 확정 여부만 보고
거절하면 시나리오 저장까지 막힌다 — 원본 값이 실제로 바뀔 때만 409다(services/state.save_state).
db 픽스처가 끝나면 롤백한다(tests/conftest.py).
"""

from datetime import datetime, timezone

import pytest
from fastapi import BackgroundTasks, HTTPException
from sqlalchemy import select

from app.accounts.overseas.endpoints.collect import get_overseas_state, save_overseas_state as _save
from app.shared.models.version import Version, VersionAccountStatus


def save_overseas_state(**kw):
    # 저장 뒤 번역 예열을 응답 뒤로 미루는 BackgroundTasks — 테스트는 만들어 넘기고 돌리지 않는다.
    return _save(background=BackgroundTasks(), **kw)


def _confirm(db, ym: int) -> None:
    v = db.scalar(select(Version).where(Version.yyyymm == ym, Version.version_type == "forecast"))
    if v is None:
        pytest.skip(f"{ym} 속보 버전이 없다")
    row = db.scalar(select(VersionAccountStatus).where(
        VersionAccountStatus.version_id == v.id, VersionAccountStatus.account_key == "overseas"))
    if row is None:
        row = VersionAccountStatus(version_id=v.id, account_key="overseas")
        db.add(row)
    row.status, row.confirmed_at, row.locked_at = "done", datetime.now(timezone.utc), None
    db.flush()


@pytest.fixture
def confirmed_state(db):
    state = get_overseas_state(db=db)
    if not state.yyyymm % 100 or not state.V["cur"].d:
        pytest.skip("당월 속보 값이 없다")
    _confirm(db, state.yyyymm)
    return get_overseas_state(db=db)


def test_same_values_save_passes(db, confirmed_state):
    """확정 뒤에도 원본 값이 그대로인 저장(시나리오 저장에 같이 실려 오는 전체 상태)은 통과한다."""
    assert save_overseas_state(state=confirmed_state, db=db)["status"] == "ok"


def test_changed_value_is_refused(db, confirmed_state):
    pk, cat, j = next(
        (pk, cat, j)
        for pk, cats in confirmed_state.V["cur"].d.items() if not pk.endswith(":TOTAL")
        for cat, ms in cats.items() if cat != "pct"
        for j, v in enumerate(ms[:12]) if v is not None
    )
    confirmed_state.V["cur"].d[pk][cat][j] = (confirmed_state.V["cur"].d[pk][cat][j] or 0) + 123.0
    with pytest.raises(HTTPException) as e:
        save_overseas_state(state=confirmed_state, db=db)
    assert e.value.status_code == 409
    assert "계정 확정" in e.value.detail and f"{pk}/{cat}" in e.value.detail


def test_file_periods_are_refused(db, confirmed_state):
    """업로드가 실어 오는 분기 · 연간(cost_periods)이 있으면 재업로드다 — 거절한다."""
    pk = next(iter(confirmed_state.V["cur"].d))
    confirmed_state.cost_periods = {pk: {"sal": [1.0, None, None, None, None]}}
    with pytest.raises(HTTPException) as e:
        save_overseas_state(state=confirmed_state, db=db)
    assert e.value.status_code == 409
