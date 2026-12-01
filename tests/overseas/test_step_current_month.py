"""진행 단계는 계정의 '지금' 진행 상황 — 지금 편성 중인 회차(가장 늦게 연 속보)를 볼 때만 옮긴다.
[저장](PUT /overseas/state)은 단계를 건드리지 않는다. conftest의 db 픽스처가 끝나면 전부 롤백한다."""

from sqlalchemy import select

from app.accounts.overseas.endpoints.collect import get_overseas_step, update_overseas_step
from app.accounts.overseas.schemas import StepUpdate
from app.shared.models.version import Version


def _current(db) -> int:
    v = db.execute(
        select(Version.year, Version.month).where(Version.kind == "forecast").order_by(Version.year.desc(), Version.month.desc()).limit(1)
    ).first()
    return v[0] * 100 + v[1]


def test_step_moves_only_on_current_forecast(db):
    cur = _current(db)
    update_overseas_step(StepUpdate(step=1), db)
    # 지금 편성 중인 속보 → 옮겨진다
    r = update_overseas_step(StepUpdate(step=2, yyyymm=cur, kind="forecast"), db)
    assert r.saved and get_overseas_step(db).step == 2
    # 지난 달 속보 · 같은 달 실적 · 경영계획 → 그대로
    prev = cur - 1 if cur % 100 > 1 else cur - 89
    for y, k in ((prev, "forecast"), (cur, "actual"), (0, "plan")):
        r = update_overseas_step(StepUpdate(step=1, yyyymm=y, kind=k), db)
        assert not r.saved and r.step == 2
    assert get_overseas_step(db).step == 2
