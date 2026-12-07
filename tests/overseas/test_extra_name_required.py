"""추가 행 · 열은 이름 없이 저장하지 않는다.

이름이 곧 식별자다 — 추가 행은 이름으로 연구소를 가로질러 같은 줄로 묶이고, 추가 열은 label 자체가 키다.
빈 이름을 받으면 빈 줄끼리 · 빈 열끼리 한 줄로 겹치고, 표에는 '행 이름' 자리표시만 남은 줄이 선다.
화면은 [저장] 전에 막고(ovNoNameBlock), 서버는 다른 길(챗봇 · 옛 화면)로 와도 400으로 막는다.
"""

import pytest
from fastapi import HTTPException

from app.accounts.overseas.endpoints.collect import upsert_cost_extra, upsert_extra_col, upsert_extra_row
from app.accounts.overseas.schemas import ExtraColIn, ExtraRowIn, ExtraValueIn
from app.accounts.overseas.services.labs import all_labs

# 실제 데이터가 없는 가짜 기준월 — 개발 DB의 2026년 자료를 건드리지 않는다(db 픽스처가 롤백도 한다).
YM = 209510


@pytest.fixture
def lab(db):
    pks = [x.pk for x in all_labs(db)]
    if not pks:
        pytest.skip("연구소 기준정보가 없어 스킵합니다")
    return pks[0]


@pytest.mark.parametrize("label", ["", "   "])
def test_빈_이름_행은_거절한다(db, lab, label):
    with pytest.raises(HTTPException) as e:
        upsert_extra_row(ExtraRowIn(lab_pk=lab, version_type="forecast", row_key="t_noname", label=label,
                                    yyyymm=YM, anchor_key="misc", v=[0.0] * 12), db)
    assert e.value.status_code == 400 and "행 이름" in e.value.detail


@pytest.mark.parametrize("label", ["", "   "])
def test_빈_이름_열은_거절한다(db, lab, label):
    with pytest.raises(HTTPException) as e:
        upsert_extra_col(ExtraColIn(lab_pk=lab, version_type="forecast", yyyymm=YM, label=label), db=db)
    assert e.value.status_code == 400 and "열 이름" in e.value.detail
    with pytest.raises(HTTPException) as e:
        upsert_cost_extra(ExtraValueIn(lab_pk=lab, version_type="forecast", row_key="hc", yyyymm=YM, label=label, value=1), db=db)
    assert e.value.status_code == 400 and "열 이름" in e.value.detail


def test_이름이_있으면_저장된다(db, lab):
    assert upsert_extra_row(ExtraRowIn(lab_pk=lab, version_type="forecast", row_key="t_named", label="AI 과제 인건비",
                                       yyyymm=YM, anchor_key="misc", v=[0.0] * 12), db)
    assert upsert_extra_col(ExtraColIn(lab_pk=lab, version_type="forecast", yyyymm=YM, label="AI 과제"), db=db)
