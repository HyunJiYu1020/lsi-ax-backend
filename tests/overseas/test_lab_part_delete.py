"""[업로드 양식 관리]에서 파트 시트 지우기 — 나중에 붙인 파트만 ✕, 지우면 편성 중인 달부터 빠진다."""

import pytest
from fastapi import HTTPException

from app.accounts.overseas.endpoints.collect import delete_lab_part, list_labs, upsert_lab
from app.accounts.overseas.schemas import LabIn, NewPartIn
from app.accounts.overseas.services.labs import edit_month, lab_views


def _sarc(db, ym):
    return {r.pk: r for r in list_labs(as_of=ym, db=db) if r.lab_code == "SARC"}


def test_added_part_flag_and_delete(db):
    ym = edit_month(db)
    now = _sarc(db, ym)
    if not now:
        pytest.skip("SARC가 없는 DB")
    first = next(iter(now.values()))
    # 같은 달에 붙인 파트는 '나중에 붙인 파트'가 아니다(첫 이력 달이 같다) — 다음 달 기준으로 본다.
    upsert_lab(LabIn(lab_code="SARC", name=first.lab_name, currency=first.currency,
                     new_parts=[NewPartIn(name="ZZ파트")]), db=db)
    new_pk = next(v.pk for v in lab_views(db, ym) if v.lab_code == "SARC" and v.part_name == "ZZ파트")
    delete_lab_part(new_pk, db=db)
    assert new_pk not in {v.pk for v in lab_views(db, ym)}


def test_total_and_last_part_blocked(db):
    ym = edit_month(db)
    now = _sarc(db, ym)
    if "SARC:TOTAL" not in now:
        pytest.skip("SARC 총계가 없는 DB")
    with pytest.raises(HTTPException):
        delete_lab_part("SARC:TOTAL", db=db)
    parts = [pk for pk, r in now.items() if r.part_code and r.part_code.upper() != "TOTAL"]
    for pk in parts[:-1]:
        delete_lab_part(pk, db=db)
    with pytest.raises(HTTPException) as ei:
        delete_lab_part(parts[-1], db=db)
    assert "하나만 남아" in ei.value.detail


def test_flag_marks_test_part_only(db):
    ym = edit_month(db)
    now = _sarc(db, ym)
    if "SARC:TEST" not in now:
        pytest.skip("TEST 파트가 없는 DB")
    assert now["SARC:TEST"].added and not now["SARC:CPU"].added and not now["SARC:TOTAL"].added


def test_deleted_part_stays_deleted_when_lab_is_edited(db):
    """지운 파트는 연구소 이름 · 통화를 고쳐도 되살아나지 않는다 — 되살아나면 목록 · 업로드 양식에 다시 선다."""
    ym = edit_month(db)
    now = _sarc(db, ym)
    if not now:
        pytest.skip("SARC가 없는 DB")
    first = next(iter(now.values()))
    upsert_lab(LabIn(lab_code="SARC", name=first.lab_name, currency=first.currency,
                     new_parts=[NewPartIn(name="ZZ지울파트")]), db=db)
    gone = next(v.pk for v in lab_views(db, ym) if v.lab_code == "SARC" and v.part_name == "ZZ지울파트")
    delete_lab_part(gone, db=db)

    upsert_lab(LabIn(lab_code="SARC", name="SARC 이름바꿈", currency=first.currency), db=db)

    after = _sarc(db, ym)
    assert gone not in after, "이름만 바꿨는데 지운 파트가 되살아났다"
    assert all(r.lab_name == "SARC 이름바꿈" for r in after.values())
