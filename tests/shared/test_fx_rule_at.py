"""해외연구소 환산 기준(말일/월평균)을 한 달씩 묻는 경로 — 챗봇의 "10월 환율 기준이 뭐야?"가 이걸 쓴다.

기본값을 바꾸면 바꾼 달(편성 기준월) 이전 달은 옛 기준으로 고정되고, 그 달부터는 새 기본값을 따른다.
"""

from app.shared.endpoints.fx import get_overseas_fx_rule_at, set_overseas_fx_rule_default
from app.shared.models.fx import FxRate
from app.shared.schemas.fx import OverseasFxRuleDefaultIn
from app.shared.services.fx_rates import overseas_fx_default

# 개발 DB의 실제 환율과 안 겹치는 가짜 연도.
OCT, NOV, DEC = 209510, 209511, 209512


def test_default_change_freezes_earlier_months(db, editing_month):
    for ym in (OCT, NOV, DEC):
        db.add(FxRate(yyyymm=ym, currency_code="USD", kind="actual_avg", rate=1400))
    db.flush()
    old = overseas_fx_default(db)
    new = "avg" if old == "last" else "last"

    editing_month(NOV)  # 11월 편성 중에 기본값을 바꾼다
    set_overseas_fx_rule_default(OverseasFxRuleDefaultIn(rule=new), db)

    oct_, nov, dec = (get_overseas_fx_rule_at(yyyymm=ym, db=db) for ym in (OCT, NOV, DEC))
    assert (oct_.rule, oct_.is_override) == (old, True)  # 바꾸기 전 달은 옛 기준으로 고정
    assert (nov.rule, nov.is_override) == (new, False)  # 바꾼 달부터 새 기본값
    assert (dec.rule, dec.is_override) == (new, False)
    assert str(OCT // 100) in oct_.note


def test_bad_month_is_rejected(db):
    import pytest
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as e:
        get_overseas_fx_rule_at(yyyymm=209513, db=db)
    assert e.value.status_code == 400
