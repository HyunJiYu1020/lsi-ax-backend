"""[업로드 양식 관리] › [+ 시트 추가] — 만든 달부터 붙고, 지우면 지운 달부터 빠지며, 지난달 값은 남는다."""

import pytest
from fastapi import HTTPException

from app.accounts.overseas.endpoints import extra_sheets as ex
from app.accounts.overseas.models import OverseasExtraSheet, OverseasExtraSheetData, OverseasLab
from app.accounts.overseas.schemas import ExtraSheetDataIn, ExtraSheetIn
from sqlalchemy import select


@pytest.fixture
def ym(db, monkeypatch):
    # 편성 중인 달을 고정한다 — 원본 잠금이 없는 먼 미래 달.
    monkeypatch.setattr(ex, "edit_month", lambda _db: 209903)
    return 209903


def _lab(db):
    return db.scalar(select(OverseasLab.lab_code).limit(1))


def test_create_rejects_fixed_and_duplicate_names(db, ym):
    got = ex.create_extra_sheet(ExtraSheetIn(sheet_name="인력 상세", columns=["구분", "항목"]), db=db)
    assert [s.sheet_name for s in got] == ["인력 상세"] and got[0].from_yyyymm == ym
    with pytest.raises(HTTPException) as e:
        ex.create_extra_sheet(ExtraSheetIn(sheet_name="인력 상세", columns=["a"]), db=db)
    assert "이미 있습니다" in e.value.detail
    with pytest.raises(HTTPException):
        ex.create_extra_sheet(ExtraSheetIn(sheet_name="Format", columns=["a"]), db=db)
    with pytest.raises(HTTPException):
        ex.create_extra_sheet(ExtraSheetIn(sheet_name="a/b", columns=["a"]), db=db)
    with pytest.raises(HTTPException):
        ex.create_extra_sheet(ExtraSheetIn(sheet_name="빈 머리글", columns=[" "]), db=db)


def test_sheet_only_from_created_month(db, ym):
    ex.create_extra_sheet(ExtraSheetIn(sheet_name="추가시트1", columns=["구분"]), db=db)
    assert [s.sheet_name for s in ex.list_extra_sheets(yyyymm=ym - 1, db=db)] == []
    assert [s.sheet_name for s in ex.list_extra_sheets(yyyymm=ym + 1, db=db)] == ["추가시트1"]


def test_delete_later_month_keeps_past_values(db, ym, monkeypatch):
    sid = ex.create_extra_sheet(ExtraSheetIn(sheet_name="추가시트1", columns=["구분"]), db=db)[0].id
    lab = _lab(db)
    ex.save_extra_sheet_data(ExtraSheetDataIn(sheet_id=sid, lab_code=lab, version_type="forecast", yyyymm=ym,
                                              grid=[["구분"], ["a"]], source_file="f.xlsx"), db=db)
    # 다음 달에 지운다 → 만든 달 값은 남고, 다음 달 목록에서는 빠진다.
    monkeypatch.setattr(ex, "edit_month", lambda _db: ym + 1)
    assert ex.delete_extra_sheet(sid, db=db) == []
    assert db.get(OverseasExtraSheet, sid).to_yyyymm == ym + 1
    kept = ex.list_extra_sheet_data(yyyymm=ym, version_type="forecast", db=db)
    assert [(d.sheet_id, d.grid) for d in kept] == [(sid, [["구분"], ["a"]])]


def test_delete_in_created_month_removes_all(db, ym):
    sid = ex.create_extra_sheet(ExtraSheetIn(sheet_name="추가시트1", columns=["구분"]), db=db)[0].id
    ex.save_extra_sheet_data(ExtraSheetDataIn(sheet_id=sid, lab_code=_lab(db), version_type="forecast", yyyymm=ym,
                                              grid=[["x"]]), db=db)
    ex.delete_extra_sheet(sid, db=db)
    assert db.get(OverseasExtraSheet, sid) is None
    assert db.scalar(select(OverseasExtraSheetData).where(OverseasExtraSheetData.sheet_id == sid)) is None


def test_save_replaces_whole_sheet(db, ym):
    sid = ex.create_extra_sheet(ExtraSheetIn(sheet_name="추가시트1", columns=["구분"]), db=db)[0].id
    lab = _lab(db)
    for grid in ([["a"], ["b"], ["c"]], [["z"]]):
        ex.save_extra_sheet_data(ExtraSheetDataIn(sheet_id=sid, lab_code=lab, version_type="forecast", yyyymm=ym,
                                                  grid=grid), db=db)
    got = ex.list_extra_sheet_data(yyyymm=ym, version_type="forecast", db=db)
    assert [d.grid for d in got] == [[["z"]]]
    with pytest.raises(HTTPException):
        ex.save_extra_sheet_data(ExtraSheetDataIn(sheet_id=sid, lab_code="NOPE", version_type="forecast", yyyymm=ym,
                                                  grid=[]), db=db)
