"""공통 RULE "기준정보 변경": 변경한 버전부터 적용되고 지난 버전은 영향받지 않는다.

연구소 통화를 바꾸면 환차를 현지통화로 쪼개는지가 달라지므로, 지금 값으로 과거 버전을 다시
계산하면 이미 마감해서 보고한 증감분석 숫자가 바뀐다. 그래서 "그 시점 값"으로 읽히는지 본다.
"""

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.accounts.overseas.models import OverseasLabRevision
from app.accounts.overseas.services.labs import lab_views

from app.accounts.overseas.endpoints.collect import upsert_lab
from app.accounts.overseas.schemas import LabIn

# 여러 달에 걸쳐 저장하는 테스트 — editing_month로 그 달이 편성 기준월이었던 것으로 흉내 낸다(tests/conftest.py).

CODE = "ZZTEST"  # 실제 연구소와 안 겹치는 테스트 전용 코드


def _view(db, as_of):
    got = {lab.lab_code: lab for lab in lab_views(db, as_of)}
    return got.get(CODE)


def test_currency_change_applies_from_that_version_only(db, editing_month):
    editing_month(202601)
    upsert_lab(LabIn(lab_code=CODE, name="테스트연구소", currency="USD"), db=db)
    editing_month(202609)
    upsert_lab(LabIn(lab_code=CODE, name="테스트연구소", currency="ILS"), db=db)

    # 변경 전 버전은 바뀌기 전 통화 그대로
    assert _view(db, 202608).currency == "USD"
    # 변경한 버전부터 새 통화
    assert _view(db, 202609).currency == "ILS"
    assert _view(db, 202612).currency == "ILS"


def test_month_is_required(db):
    # 기준정보는 달마다 값이 있어 "달을 정하지 않은 값"이 없다
    with pytest.raises(HTTPException) as e:
        lab_views(db, None)
    assert e.value.status_code == 400


def test_reverting_in_the_same_month_leaves_no_revision(db, editing_month):
    editing_month(202601)
    upsert_lab(LabIn(lab_code=CODE, name="테스트연구소", currency="USD"), db=db)
    editing_month(202609)
    upsert_lab(LabIn(lab_code=CODE, name="테스트연구소", currency="ILS"), db=db)
    upsert_lab(LabIn(lab_code=CODE, name="테스트연구소", currency="USD"), db=db)  # 같은 달에 되돌림

    months = db.scalars(select(OverseasLabRevision.yyyymm).where(OverseasLabRevision.lab_pk == CODE)).all()
    assert months == [202601]  # 바뀐 적 없는 것으로 남는다
    assert _view(db, 202609).currency == "USD"


def test_new_lab_does_not_appear_in_past_versions(db, editing_month):
    editing_month(202609)
    upsert_lab(LabIn(lab_code=CODE, name="테스트연구소", currency="USD"), db=db)

    # 만들기 전 버전에서는 "없던 연구소"라 목록 · 집계 · 업로드 진척에서 빠진다
    assert _view(db, 202608) is None
    assert _view(db, 202609).is_active is True


def test_deactivation_does_not_shrink_past_totals(db, editing_month):
    editing_month(202601)
    upsert_lab(LabIn(lab_code=CODE, name="테스트연구소", currency="USD"), db=db)
    editing_month(202609)
    upsert_lab(
        LabIn(lab_code=CODE, name="테스트연구소", currency="USD", is_active=False), db=db
    )

    assert _view(db, 202608).is_active is True  # 지난 버전 합계에는 그대로 들어간다
    assert _view(db, 202609).is_active is False


def test_second_change_does_not_overwrite_the_original_baseline(db, editing_month):
    editing_month(202601)
    upsert_lab(LabIn(lab_code=CODE, name="테스트연구소", currency="USD"), db=db)
    editing_month(202605)
    upsert_lab(LabIn(lab_code=CODE, name="테스트연구소", currency="ILS"), db=db)
    editing_month(202609)
    upsert_lab(LabIn(lab_code=CODE, name="테스트연구소", currency="INR"), db=db)

    # 두 번째 변경이 "원래 값" 고정 줄을 덮어쓰면 과거가 다시 흔들린다 — 안 흔들리는지 확인
    assert _view(db, 202604).currency == "USD"
    assert _view(db, 202605).currency == "ILS"
    assert _view(db, 202609).currency == "INR"

