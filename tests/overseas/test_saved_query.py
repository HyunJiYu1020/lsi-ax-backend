"""저장한 조회(/overseas/cost-queries · 챗봇 도구 save_cost_query · list_cost_queries · delete_cost_query) — 규칙은 QUERY.md.

 1) 저장되는 것은 조건뿐이다 — 기준 버전은 저장하지 않고, 열 때 준 버전으로 읽는다.
 2) 같은 이름은 덮어쓰기를 켜야 바뀐다(409). 빈 이름 · 긴 이름 · 10년 넘는 범위는 400이다.
 3) 챗봇: 같은 이름이면 승인 카드 전에 되묻고, 승인 카드 문장은 서버가 조건을 풀어 적는다.
 4) 저장한 조회를 이름으로 열면 저장한 조건 그대로 읽는다. 없는 이름은 지어내지 않게 목록을 돌려준다.

실제 데이터는 건드리지 않는다: 아무도 안 쓰는 이름('시험조회-…')과 해(2042 ~ 2043)를 쓰고 conftest의 db 픽스처가 롤백한다.
"""

import asyncio

import httpx
import pytest
from fastapi import HTTPException

from app import mcp_server
from app.accounts.overseas.schemas import CostQuerySpec, SavedQueryIn
from app.accounts.overseas.services import saved_query
from app.accounts.overseas.services.entries import bulk_upsert_cost_entries
from app.accounts.overseas.services.labs import is_summable, lab_views
from app.db.session import get_db
from app.main import app
from app.shared.endpoints.chat import _saved_query_dup_hint, _saved_query_name_hint, _saved_query_write_note

YM = 204309
NAME = "시험조회-인건비 추이"
SPEC = {"from_year": 2042, "to_year": 2043, "grain": "year", "categories": ["sal"]}


def _save(db, name=NAME, overwrite=False, **spec):
    return saved_query.save(db, SavedQueryIn(name=name, spec=CostQuerySpec(**{**SPEC, **spec}), overwrite=overwrite))


def test_save_list_delete(db):
    got = _save(db)
    assert got.name == NAME and got.summary == "2042 ~ 2043년 · 연도별 · 전체 연구소 합 · 급여"
    assert got.spec.from_year == 2042 and not hasattr(got.spec, "yyyymm")
    assert NAME in [q.name for q in saved_query.list_saved(db)]
    saved_query.delete(db, got.id)
    assert NAME not in [q.name for q in saved_query.list_saved(db)]
    with pytest.raises(HTTPException) as e:
        saved_query.delete(db, got.id)
    assert e.value.status_code == 404


def test_same_name_needs_overwrite(db):
    first = _save(db)
    with pytest.raises(HTTPException) as e:
        _save(db, grain="quarter")
    assert e.value.status_code == 409 and "연도별" in e.value.detail
    again = _save(db, overwrite=True, grain="quarter")
    assert again.id == first.id and again.spec.grain == "quarter"
    assert [q.name for q in saved_query.list_saved(db)].count(NAME) == 1


def test_bad_input(db):
    for name in ("  ", "가" * 61):
        with pytest.raises(HTTPException) as e:
            _save(db, name=name)
        assert e.value.status_code == 400
    with pytest.raises(HTTPException) as e:
        _save(db, from_year=2030, to_year=2043)
    assert e.value.status_code == 400 and "10년까지" in e.value.detail


def test_summary_wording():
    s = saved_query.summary
    assert s(CostQuerySpec(grain="month")) == "화면 버전의 해 · 월별 · 전체 연구소 합 · 모든 계정"
    assert s(CostQuerySpec(grain="quarter", from_year=2026, split="lab", value="orig", categories=["sal", "hc"])) == (
        "2026년 · 분기별 · 연구소마다 · 급여 · 인력 · 원본"
    )
    assert "전체 연구소, SRA" in s(CostQuerySpec(grain="year", labs=["ALL", "SRA"]))


# ---------- 챗봇 ----------
def test_chat_asks_before_overwriting(db):
    args = {"name": NAME, **SPEC}
    assert _saved_query_dup_hint("save_cost_query", args, db) is None
    assert _saved_query_write_note("save_cost_query", args, db).startswith(
        f"조회 '{NAME}'을(를) 저장합니다 — 2042 ~ 2043년 · 연도별 · 전체 연구소 합 · 급여."
    )
    _save(db)
    hint = _saved_query_dup_hint("save_cost_query", {**args, "grain": "quarter"}, db)
    assert "이미 있다" in hint and "연도별" in hint and "overwrite=true" in hint
    # 사용자가 바꾸겠다고 한 뒤에는 통과하고, 카드에 지금 조건과 바뀔 조건이 같이 적힌다
    yes = {**args, "grain": "quarter", "overwrite": True}
    assert _saved_query_dup_hint("save_cost_query", yes, db) is None
    note = _saved_query_write_note("save_cost_query", yes, db)
    assert "지금: 2042 ~ 2043년 · 연도별" in note and "바뀔 조건: 2042 ~ 2043년 · 분기별" in note
    assert "버전은 저장하지 않습니다" in note
    assert "삭제합니다" in _saved_query_write_note("delete_cost_query", {"name": NAME}, db)
    assert _saved_query_dup_hint("upsert_guideline", args, db) is None
    assert _saved_query_write_note("upsert_extra_row", args, db) is None


def test_chat_saves_only_a_name_the_user_said():
    """이름은 사용자가 친 글에 있어야 한다 — 모델이 조건을 줄여 지은 이름은 승인 카드 전에 멈춘다."""
    args = {"name": "인건비 추이", **SPEC}
    tool_result = {"role": "user", "content": [{"function_response": {"name": "x", "response": {"result": "인건비 추이"}}}]}
    asked = [{"role": "user", "content": "이 조회 저장해줘"}, {"role": "model", "content": [{"text": "인건비 추이"}]}, tool_result]
    assert "이름을 말하지 않았다" in _saved_query_name_hint("save_cost_query", args, asked)
    assert "이름을 말하지 않았다" in _saved_query_name_hint("save_cost_query", {**SPEC, "name": " "}, asked)
    # 띄어쓰기 · 따옴표가 달라도 같은 이름이다. 이름은 뒤 턴에 말해도 된다.
    said = asked + [{"role": "user", "content": [{"text": "'인건비추이'로 해"}]}]
    assert _saved_query_name_hint("save_cost_query", args, said) is None
    assert _saved_query_name_hint("delete_cost_query", args, asked) is None


@pytest.fixture
def client(db, monkeypatch):
    """도구의 HTTP 호출을 테스트 세션(롤백)을 쓰는 앱으로 보낸다 — 개발 DB에는 쓰지 않는다."""
    pks = [v.pk for v in lab_views(db, YM) if is_summable(v)]
    if not pks:
        pytest.skip("합산 대상 연구소가 있어야 합니다")
    bulk_upsert_cost_entries(db, [
        (pks[0], "forecast", "sal", YM, [1000.0] * 12), (pks[0], "actual", "sal", 204212, [800.0] * 12),
    ])
    db.flush()
    app.dependency_overrides[get_db] = lambda: db
    monkeypatch.setattr(mcp_server, "_client", httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://t/api/v1"))
    yield pks[0]
    app.dependency_overrides.pop(get_db, None)


def test_tools_save_open_delete(client):
    lab = client
    saved = asyncio.run(mcp_server.save_cost_query(
        name=NAME, grain="year", from_year=2042, to_year=2043, labs=[lab], categories=["sal"]))
    assert saved["name"] == NAME and "yyyymm" not in saved["spec"]
    assert NAME in [q["name"] for q in asyncio.run(mcp_server.list_cost_queries())]

    # 열 때는 조건을 다시 말하지 않는다 — 저장한 조건 + 화면이 보는 버전
    out = asyncio.run(mcp_server.get_cost_table(yyyymm=YM, version_type="forecast", saved=f" {NAME} "))
    assert out["saved"] == NAME and out["query"]["yyyymm"] == YM and out["query"]["from_year"] == 2042
    assert [s["label"] for s in out["sources"]] == ["42.12 실적", "43.09 속보"]
    (row,) = out["rows"]
    assert row["values"] == {"2042": 9600.0, "2043": 12000.0}

    with pytest.raises(Exception) as e:
        asyncio.run(mcp_server.save_cost_query(name=NAME, grain="month"))
    cause = e.value.__cause__ or e.value
    assert isinstance(cause, httpx.HTTPStatusError) and cause.response.status_code == 409

    assert asyncio.run(mcp_server.delete_cost_query(name=NAME)) == {"deleted": NAME}
    assert NAME not in [q["name"] for q in asyncio.run(mcp_server.list_cost_queries())]


def test_tools_unknown_name_lists_what_exists(client):
    asyncio.run(mcp_server.save_cost_query(name=NAME, grain="year"))
    for call in (
        mcp_server.get_cost_table(yyyymm=YM, version_type="forecast", saved="시험조회-없는 이름"),
        mcp_server.delete_cost_query(name="시험조회-없는 이름"),
    ):
        out = asyncio.run(call)
        assert "없다" in out["error"] and NAME in out["error"] and "rows" not in out
