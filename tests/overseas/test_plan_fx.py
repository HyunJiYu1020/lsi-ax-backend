"""경영계획은 경영 환율(기준정보 › 환율 › 경영)로 원화 환산한다 — services/fxcalc.plan_rate_arrays.

경영 환율은 원/통화로 저장돼 있다(속보 · 실적 원본은 통화/$). 돌려주는 모양은 다른 버전과 같아야 한다:
'USD' = 원/$, 현지통화 = 현지통화/$ (= 원/$ ÷ 원/현지). db 픽스처가 끝나면 롤백한다.
"""

import pytest
from fastapi import HTTPException

from app.accounts.overseas.services.fxcalc import rate_arrays
from app.shared.models.fx import FxRate

YEAR = 2098  # 아무도 쓰지 않는 해


def _put(db, month, cur, krw):
    db.add(FxRate(yyyymm=YEAR * 100 + month, currency_code=cur, kind="plan", rate=krw, source_file="test"))


def test_plan_rates_are_read_from_the_plan_table(db):
    for m in range(1, 13):
        _put(db, m, "USD", 1350)
        _put(db, m, "ILS", 400)
    db.flush()
    out = rate_arrays(db, YEAR, 1, "plan", {"ILS"}, tuple(range(12)))
    assert out["USD"] == [1350.0] * 12
    assert out["ILS"][0] == pytest.approx(1350 / 400)


def test_missing_plan_usd_month_stops_instead_of_borrowing(db):
    """경영 환율이 없는 달을 다른 환율로 대신 채우지 않는다 — 조회 기간에 비어 있으면 멈춘다."""
    for m in range(1, 12):
        _put(db, m, "USD", 1350)
    db.flush()
    with pytest.raises(HTTPException) as e:
        rate_arrays(db, YEAR, 1, "plan", set(), tuple(range(12)))
    assert e.value.status_code == 404 and "경영 환율" in e.value.detail and "12" in e.value.detail
    assert rate_arrays(db, YEAR, 1, "plan", set(), (0, 1))["USD"][0] == 1350.0
