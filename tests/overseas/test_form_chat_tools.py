"""챗봇 도구 — [업로드 양식 관리] 시트 · 양식 열 · 추가 시트 · 파트 삭제가 화면과 같은 API를 거친다.

도구의 HTTP 호출은 테스트 세션(롤백)을 쓰는 앱으로 보낸다 — 개발 DB에는 쓰지 않는다.
"""

import asyncio

import httpx
import pytest

from app import mcp_server
from app.db.session import get_db
from app.main import app
from app.shared.endpoints.chat import _default_write_note, _is_destructive_tool, _is_write_tool

ED = 202611


@pytest.fixture
def call(db, editing_month, monkeypatch):
    editing_month(ED)
    app.dependency_overrides[get_db] = lambda: db
    monkeypatch.setattr(mcp_server, "_client", httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://t/api/v1"))
    yield lambda name, **kw: asyncio.run(getattr(mcp_server, name)(**kw))
    app.dependency_overrides.pop(get_db, None)


def test_sheet_off_keeps_name_and_cost_cannot_be_off(call):
    out = call("set_overseas_sheet", sheet="variance", is_active=False)
    row = next(r for r in out if r["code"] == "variance")
    assert row["is_active"] is False and row["description"] == "Analysis"
    with pytest.raises(httpx.HTTPStatusError):
        call("set_overseas_sheet", sheet="cost", is_active=False)


def test_form_cols_add_rename_order_delete(call):
    call("upsert_form_col", label="챗열가")
    call("upsert_form_col", label="챗열나")
    call("upsert_form_col", label="챗열다", rename_from="챗열나")
    labels = [c["label"] for c in call("list_form_cols")]
    assert "챗열다" in labels and "챗열나" not in labels
    want = ["챗열다", "챗열가"] + [l for l in labels if l not in ("챗열가", "챗열다")]
    got = call("set_form_col_order", labels=want)
    assert [c["label"] for c in got] == want
    call("delete_form_col", label="챗열가")
    assert "챗열가" not in [c["label"] for c in call("list_form_cols")]


def test_unknown_form_col_names_the_current_ones(call):
    with pytest.raises(ValueError):
        call("delete_form_col", label="없는열이름")


def test_extra_sheet_create_edit_delete(call):
    out = call("save_extra_sheet", sheet_name="챗추가시트", columns=["구분", "내용", "비고"])
    sid = next(x["id"] for x in out if x["sheet_name"] == "챗추가시트")
    out = call("save_extra_sheet", sheet_id=sid, sheet_name="챗추가시트", columns=["구분", "비고"])
    assert next(x for x in out if x["id"] == sid)["columns"] == ["구분", "비고"]
    call("delete_extra_sheet", sheet_id=sid)
    assert sid not in [x["id"] for x in call("list_extra_sheets")]


def test_outs_row_create_edit_delete(call):
    out = call("upsert_outs_row", category="Outsourcing", company="챗업체")
    rid = next(x["id"] for x in out if x["company"] == "챗업체")
    out = call("upsert_outs_row", row_id=rid, category="Consulting", company="챗업체")
    assert next(x for x in out if x["id"] == rid)["category"] == "Consulting"
    call("delete_outs_row", row_id=rid)
    assert rid not in [x["id"] for x in call("list_outs_rows")]


@pytest.mark.parametrize("name,write,destructive", [
    ("list_extra_sheets", False, False), ("list_form_cols", False, False),
    ("set_overseas_sheet", True, False), ("save_extra_sheet", True, False),
    ("upsert_form_col", True, False), ("set_form_col_order", True, False),
    ("delete_extra_sheet", True, True), ("delete_form_col", True, True), ("delete_lab_part", True, True),
    ("list_outs_rows", False, False), ("upsert_outs_row", True, False), ("delete_outs_row", True, True),
])
def test_approval_kind(name, write, destructive):
    assert _is_write_tool(name) is write and _is_destructive_tool(name) is destructive


def test_approval_text_says_uploaded_values_stay():
    assert "올린 값은 남" in _default_write_note("set_overseas_sheet", {"sheet": "variance", "is_active": False})
    assert "이미 올린 값" in _default_write_note("delete_form_col", {"label": "사용률"})
    assert "SARC:TEST" in _default_write_note("delete_lab_part", {"pk": "SARC:TEST"})


def test_form_col_position_by_any_column(call):
    """'1분기 다음에' · '연간 앞에' · '12월 뒤에'처럼 자리를 줘도 그 자리에 들어간다. A열 ~ 12월 사이에는 못 넣는다."""
    got = [c["fixed_key"] or c["label"] for c in call("upsert_form_col", label="챗자리가", after_label="1분기")]
    assert got[got.index("q1") + 1] == "챗자리가"
    got = [c["fixed_key"] or c["label"] for c in call("upsert_form_col", label="챗자리나", before_label="연간")]
    assert got[got.index("y") - 1] == "챗자리나"
    got = [c["fixed_key"] or c["label"] for c in call("upsert_form_col", label="챗자리다", after_label="12월")]
    assert got[0] == "챗자리다"
    with pytest.raises(ValueError):
        call("upsert_form_col", label="챗자리라", before_label="월")
