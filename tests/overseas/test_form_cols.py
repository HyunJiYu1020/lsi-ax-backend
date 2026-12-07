"""[업로드 양식 관리] [+ 열 추가] — 비용 시트 양식의 비고 오른쪽 열."""

import pytest
from fastapi import HTTPException

from app.accounts.overseas.endpoints.form_cols import create_form_col, delete_form_col, list_form_cols, order_form_cols, rename_form_col
from app.accounts.overseas.models import OverseasFormCol
from app.accounts.overseas.schemas import FormColIn, FormColOrderIn
from app.accounts.overseas.services.labs import edit_month


def _labels(db, ym=None):
    return [c.label for c in list_form_cols(yyyymm=ym, db=db)]


def test_create_then_list_from_edit_month(db):
    ym = edit_month(db)
    out = create_form_col(FormColIn(label="사용률"), db=db)
    assert "사용률" in [c.label for c in out]
    assert all(c.from_yyyymm == ym for c in out if c.label == "사용률")
    prev = ym - 1 if ym % 100 > 1 else ym - 89
    assert "사용률" not in _labels(db, prev)


@pytest.mark.parametrize("bad", ["", "  ", "비고", "JAN", "1Q", "연간", "Cost Element", "구분", "'26", "3월"])
def test_rejects_reserved_or_empty(db, bad):
    with pytest.raises(HTTPException):
        create_form_col(FormColIn(label=bad), db=db)


def test_rejects_duplicate(db):
    create_form_col(FormColIn(label="Cloud 단가"), db=db)
    with pytest.raises(HTTPException) as ei:
        create_form_col(FormColIn(label="cloud  단가"), db=db)
    assert "이미 있습니다" in ei.value.detail


def test_delete_in_created_month_removes_row(db):
    out = create_form_col(FormColIn(label="임시열"), db=db)
    cid = next(c.id for c in out if c.label == "임시열")
    delete_form_col(cid, db=db)
    assert db.get(OverseasFormCol, cid) is None


def test_delete_later_month_keeps_past(db):
    ym = edit_month(db)
    prev = ym - 1 if ym % 100 > 1 else ym - 89
    r = OverseasFormCol(label="지난열", sort_order=99, from_yyyymm=prev)
    db.add(r)
    db.flush()
    delete_form_col(r.id, db=db)
    assert "지난열" in _labels(db, prev) and "지난열" not in _labels(db, ym)


def test_order_sets_left_to_right(db):
    create_form_col(FormColIn(label="열가"), db=db)
    out = create_form_col(FormColIn(label="열나"), db=db)
    ids = [c.id for c in out]
    want = list(reversed(ids))
    got = order_form_cols(FormColOrderIn(ids=want), db=db)
    assert [c.id for c in got] == want


@pytest.mark.parametrize("how", ["missing", "dup", "foreign"])
def test_order_must_list_every_column_once(db, how):
    create_form_col(FormColIn(label="열가"), db=db)
    ids = [c.id for c in create_form_col(FormColIn(label="열나"), db=db)]
    bad = {"missing": ids[:-1], "dup": ids + ids[:1], "foreign": ids + [10**9]}[how]
    with pytest.raises(HTTPException):
        order_form_cols(FormColOrderIn(ids=bad), db=db)


def test_rename(db):
    out = create_form_col(FormColIn(label="옛이름"), db=db)
    cid = next(c.id for c in out if c.label == "옛이름")
    got = rename_form_col(cid, FormColIn(label="새이름"), db=db)
    assert "새이름" in [c.label for c in got] and "옛이름" not in [c.label for c in got]


@pytest.mark.parametrize("bad", ["", "비고", "JAN", "다른열"])
def test_rename_rejects_reserved_empty_or_taken(db, bad):
    create_form_col(FormColIn(label="다른열"), db=db)
    out = create_form_col(FormColIn(label="이열"), db=db)
    cid = next(c.id for c in out if c.label == "이열")
    with pytest.raises(HTTPException):
        rename_form_col(cid, FormColIn(label=bad), db=db)


def test_rename_to_same_name_is_fine(db):
    out = create_form_col(FormColIn(label="이열"), db=db)
    cid = next(c.id for c in out if c.label == "이열")
    assert "이열" in [c.label for c in rename_form_col(cid, FormColIn(label="이열"), db=db)]
