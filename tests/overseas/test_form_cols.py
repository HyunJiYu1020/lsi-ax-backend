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


# ---------- 시트별 목록(cost · rsn · outs) ----------


def _sheet_labels(db, sheet):
    return [c.label for c in list_form_cols(yyyymm=None, sheet=sheet, db=db)]


def test_sheets_are_independent(db):
    create_form_col(FormColIn(label="담당자"), db=db)
    out = create_form_col(FormColIn(label="담당자", sheet="rsn"), db=db)  # 다른 시트면 같은 이름도 된다
    assert all(c.sheet == "rsn" for c in out)
    create_form_col(FormColIn(label="계약번호", sheet="outs"), db=db)
    assert "계약번호" not in _sheet_labels(db, "cost") and "계약번호" not in _sheet_labels(db, "rsn")
    assert "계약번호" in _sheet_labels(db, "outs")
    assert _sheet_labels(db, "cost").count("담당자") == 1 and _sheet_labels(db, "rsn").count("담당자") == 1
    # 기본값은 비용 시트 — 예전 호출 그대로
    assert list_form_cols(yyyymm=None, db=db) == list_form_cols(yyyymm=None, sheet="cost", db=db)
    every = list_form_cols(yyyymm=None, sheet="all", db=db)
    assert {(c.sheet, c.label) for c in every} >= {("cost", "담당자"), ("rsn", "담당자"), ("outs", "계약번호")}


def test_duplicate_checked_within_sheet(db):
    create_form_col(FormColIn(label="담당자", sheet="rsn"), db=db)
    with pytest.raises(HTTPException):
        create_form_col(FormColIn(label="담당 자", sheet="rsn"), db=db)


def test_sort_order_counts_per_sheet(db):
    first = create_form_col(FormColIn(label="첫열", sheet="outs"), db=db)
    own = [c for c in first if c.label == "첫열"][0]
    assert own.sort_order == max(c.sort_order for c in first)
    create_form_col(FormColIn(label="비용열"), db=db)
    second = create_form_col(FormColIn(label="둘째열", sheet="outs"), db=db)
    assert [c.label for c in second][-2:] == ["첫열", "둘째열"]
    assert {c.sheet for c in second} == {"outs"}


@pytest.mark.parametrize("bad", ["구분", "Cost Element", "계정코드", "PLAN", "Difference", "vs PLAN", "VS 전기", "M2609A",
                                 "m2608a", "연간", "당월", "비고"])
def test_rsn_reserved(db, bad):
    with pytest.raises(HTTPException):
        create_form_col(FormColIn(label=bad, sheet="rsn"), db=db)


@pytest.mark.parametrize("bad", ["Category", "Project name", "Project", "과제", "Name of Company/Institution", "Company",
                                 "업체", "기관", "Description", "Purpose", "Description / Purpose", "Jan", "dec", "1월",
                                 "12월", "1Q", "Q4", "연간", "합계", "Total", "FY", "YTD"])
def test_outs_reserved(db, bad):
    with pytest.raises(HTTPException):
        create_form_col(FormColIn(label=bad, sheet="outs"), db=db)


def test_reserved_is_per_sheet(db):
    # 비용 시트 고정 머리글이라도 외주용역 시트엔 없는 이름이면 붙일 수 있다(반대도 같다).
    assert "비고" in _sheet_labels_after(db, "비고", "outs")
    assert "Category" in _sheet_labels_after(db, "Category", "cost")
    assert "1월" in _sheet_labels_after(db, "1월", "rsn")


def _sheet_labels_after(db, label, sheet):
    return [c.label for c in create_form_col(FormColIn(label=label, sheet=sheet), db=db)]


def test_order_per_sheet(db):
    create_form_col(FormColIn(label="비용열"), db=db)
    create_form_col(FormColIn(label="열가", sheet="rsn"), db=db)
    rsn = create_form_col(FormColIn(label="열나", sheet="rsn"), db=db)
    ids = [c.id for c in rsn]
    want = list(reversed(ids))
    assert [c.id for c in order_form_cols(FormColOrderIn(ids=want, sheet="rsn"), db=db)] == want
    # 다른 시트 목록으로 순서를 보내면 거절한다
    with pytest.raises(HTTPException):
        order_form_cols(FormColOrderIn(ids=want), db=db)
    cost_ids = [c.id for c in list_form_cols(yyyymm=None, db=db)]
    with pytest.raises(HTTPException):
        order_form_cols(FormColOrderIn(ids=cost_ids + ids[:1]), db=db)


def test_rename_and_delete_follow_own_sheet(db):
    create_form_col(FormColIn(label="같은이름"), db=db)
    out = create_form_col(FormColIn(label="이열", sheet="outs"), db=db)
    cid = next(c.id for c in out if c.label == "이열")
    # 비용 시트의 '같은이름'과는 시트가 달라 겹치지 않는다
    got = rename_form_col(cid, FormColIn(label="같은이름"), db=db)
    assert {c.sheet for c in got} == {"outs"} and "같은이름" in [c.label for c in got]
    # 외주용역 시트 고정 머리글로는 못 바꾼다(body.sheet가 기본 cost여도 열의 시트를 따른다)
    with pytest.raises(HTTPException):
        rename_form_col(cid, FormColIn(label="Company"), db=db)
    left = delete_form_col(cid, db=db)
    assert all(c.sheet == "outs" for c in left) and cid not in [c.id for c in left]
    assert "같은이름" in _sheet_labels(db, "cost")


def test_fixed_cols_listed_and_movable(db):
    """비용 시트 목록은 12월 오른쪽 열 — 1Q · 2Q · 3Q · 4Q · 연간 · 비고가 각각 한 열이고, 붙인 열과 한 줄로 순서를 바꾼다."""
    out = create_form_col(FormColIn(label="열다"), db=db)
    fixed = [c for c in out if c.fixed_key]
    assert [c.fixed_key for c in fixed] == ["q1", "q2", "q3", "q4", "y", "memo"]
    new = next(c for c in out if c.label == "열다")
    rest = [c.id for c in out if c.id != new.id]
    ids = rest[:2] + [new.id] + rest[2:]
    got = order_form_cols(FormColOrderIn(ids=ids), db=db)
    assert [c.fixed_key or c.label for c in got][:4] == ["q1", "q2", "열다", "q3"]


def test_fixed_col_delete_and_restore(db):
    """고정 열도 뺄 수 있고, 같은 이름으로 다시 추가하면 그 고정 열이 돌아온다. 이름은 못 바꾼다."""
    memo = next(c for c in list_form_cols(db=db) if c.fixed_key == "memo")
    with pytest.raises(HTTPException) as ei:
        rename_form_col(memo.id, FormColIn(label="메모칸"), db=db)
    assert "고정 열" in ei.value.detail
    delete_form_col(memo.id, db=db)
    assert all(c.fixed_key != "memo" for c in list_form_cols(db=db))
    back = create_form_col(FormColIn(label="Remarks"), db=db)
    assert [c.label for c in back if c.fixed_key == "memo"] == ["비고"]


def test_outs_fixed_cols(db):
    keys = [c.fixed_key for c in list_form_cols(sheet="outs", db=db) if c.fixed_key]
    assert keys == ["q1", "q2", "q3", "q4", "y"]


def test_head_cols_not_in_list(db):
    """A열 ~ 12월(구분 · Cost Element · 월, 증감분석 블록, 외주용역 머리 칸)은 자리가 고정이라 목록에 없다."""
    assert [c for c in list_form_cols(sheet="rsn", db=db) if c.fixed_key] == []
    assert all(c.fixed_key in (None, "q1", "q2", "q3", "q4", "y", "memo") for c in list_form_cols(sheet="all", db=db))


def test_quarter_delete_and_restore_one(db):
    """분기 열은 하나씩 뺀다 — 2Q만 빼고, '2Q'로 다시 추가하면 그 열만 돌아온다."""
    q2 = next(c for c in list_form_cols(db=db) if c.fixed_key == "q2")
    left = delete_form_col(q2.id, db=db)
    assert [c.fixed_key for c in left if c.fixed_key] == ["q1", "q3", "q4", "y", "memo"]
    back = create_form_col(FormColIn(label="2Q"), db=db)
    assert [c.label for c in back if c.fixed_key == "q2"] == ["2Q"]
