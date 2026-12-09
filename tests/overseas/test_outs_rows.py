"""[업로드 양식 관리] 외주용역 시트 [+ 행 추가] — Total 줄 위에 미리 적어 두는 줄."""

import pytest
from fastapi import HTTPException

import app.accounts.overseas.endpoints.outs_rows as m
from app.accounts.overseas.endpoints.outs_rows import create_outs_row, delete_outs_row, list_outs_rows, update_outs_row
from app.accounts.overseas.schemas import OutsRowIn


def _at(monkeypatch, ym: int) -> None:
    monkeypatch.setattr(m, "edit_month", lambda db: ym)


def _mine(db, ym):
    return [(r.category, r.project, r.company) for r in list_outs_rows(yyyymm=ym, db=db) if r.company.startswith("TEST")]


def test_create_update_order(db, monkeypatch):
    _at(monkeypatch, 209711)
    create_outs_row(OutsRowIn(category="Outsourcing", project="NPU", company="TEST A"), db=db)
    out = create_outs_row(OutsRowIn(category="Verification", company="TEST B", description="QA"), db=db)
    assert _mine(db, 209711) == [("Outsourcing", "NPU", "TEST A"), ("Verification", "", "TEST B")]
    assert _mine(db, 209710) == []  # 만든 달 전 양식에는 없다
    rid = next(r.id for r in out if r.company == "TEST B")
    update_outs_row(rid, OutsRowIn(category="Consulting", company="TEST B"), db=db)
    assert _mine(db, 209712)[1] == ("Consulting", "", "TEST B")


def test_delete_keeps_past_months(db, monkeypatch):
    _at(monkeypatch, 209709)
    rid = next(r.id for r in create_outs_row(OutsRowIn(company="TEST old"), db=db) if r.company == "TEST old")
    _at(monkeypatch, 209711)
    delete_outs_row(rid, db=db)
    assert _mine(db, 209711) == [] and _mine(db, 209710) == [("", "", "TEST old")]
    with pytest.raises(HTTPException):
        delete_outs_row(rid, db=db)
    # 만든 달에 지우면 흔적 없이 없어진다.
    nid = next(r.id for r in create_outs_row(OutsRowIn(company="TEST new"), db=db) if r.company == "TEST new")
    delete_outs_row(nid, db=db)
    assert db.get(m.OverseasOutsRow, nid) is None


@pytest.mark.parametrize("body", [OutsRowIn(), OutsRowIn(category="  "), OutsRowIn(category="Total", company="x"),
                                  OutsRowIn(project="합계"), OutsRowIn(company="x" * 201)])
def test_rejects(db, monkeypatch, body):
    _at(monkeypatch, 209711)
    with pytest.raises(HTTPException):
        create_outs_row(body, db=db)
