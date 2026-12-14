"""챗봇 도구 save_overseas_category · upsert_form_col의 자리(after/before)와 계층(parent) 계산.

서버 호출은 가짜로 바꿔 보낸 본문만 본다 — 저장 규칙 검사는 test_categories_api가 한다.
"""

import asyncio

import pytest

from app import mcp_server

# A(개발비) ─ hr(인원성경비) ─ sal · bonus / travel(여비) / misc  ·  hc(인력)
ROWS = [
    {"code": "hc", "name": "인력", "description": "HC", "parent_code": None, "sort_order": 10, "is_active": True},
    {"code": "A", "name": "개발비", "description": "Dev", "parent_code": None, "sort_order": 20, "is_active": True},
    {"code": "hr", "name": "인원성경비", "description": "HR", "parent_code": "A", "sort_order": 30, "is_active": True},
    {"code": "sal", "name": "급여", "description": "Salary", "parent_code": "hr", "sort_order": 40, "is_active": True},
    {"code": "bonus", "name": "상여", "description": "Bonus", "parent_code": "hr", "sort_order": 50, "is_active": True},
    {"code": "travel", "name": "여비", "description": "Travel", "parent_code": "A", "sort_order": 60, "is_active": True},
    {"code": "misc", "name": "기타", "description": "Misc", "parent_code": "A", "sort_order": 70, "is_active": True},
]


class _Resp:
    def __init__(self, body):
        self._body = body
        self.status_code = 200

    def raise_for_status(self):
        pass

    def json(self):
        return self._body


@pytest.fixture
def sent(monkeypatch):
    box: dict = {}

    async def fake_get(path, params=None):
        return [dict(r) for r in ROWS]

    class FakeClient:
        async def put(self, path, json):
            box["body"] = json
            out = {r["code"]: dict(r) for r in ROWS}
            for b in json:
                out[b["code"] or "newc"] = dict(b, code=b["code"] or "newc")
            return _Resp(list(out.values()))

    monkeypatch.setattr(mcp_server, "_get", fake_get)
    monkeypatch.setattr(mcp_server, "_client", FakeClient())
    return box


def _run(**kw):
    return asyncio.run(mcp_server.save_overseas_category(**kw))


def _order(body):
    """보낸 본문을 지금 행에 덮어 화면 순서로 늘어놓는다 — (코드, 상위)."""
    by = {r["code"]: dict(r) for r in ROWS}
    for b in body:
        by[b["code"] or "newc"] = dict(b, code=b["code"] or "newc")
    live = [r for r in by.values() if not r.get("removed")]
    return [(c, by[c]["parent_code"]) for c in mcp_server._cat_dfs(live)]


def test_after_leaf_is_next_line_same_parent(sent):
    _run(is_new=True, name="통신비", description="Telecom", after_code="travel")
    assert _order(sent["body"]) == [
        ("hc", None), ("A", None), ("hr", "A"), ("sal", "hr"), ("bonus", "hr"),
        ("travel", "A"), ("newc", "A"), ("misc", "A"),
    ]


def test_after_group_goes_after_its_children(sent):
    _run(is_new=True, name="통신비", description="Telecom", after_code="hr")
    o = _order(sent["body"])
    assert o.index(("newc", "A")) == o.index(("bonus", "hr")) + 1


def test_parent_puts_last_child(sent):
    _run(is_new=True, name="수당", description="Allowance", parent_code="hr")
    o = _order(sent["body"])
    assert o.index(("newc", "hr")) == o.index(("bonus", "hr")) + 1


def test_before_code(sent):
    _run(is_new=True, name="통신비", description="Telecom", before_code="sal")
    o = _order(sent["body"])
    assert o.index(("newc", "hr")) == o.index(("sal", "hr")) - 1


def test_move_group_carries_children(sent):
    _run(code="hr", after_code="misc")
    assert [c for c, _ in _order(sent["body"])][-3:] == ["hr", "sal", "bonus"]


def test_remove_group_lifts_children_in_place(sent):
    out = _run(code="hr", removed=True)
    assert out["lifted"] == ["급여", "상여"]
    assert _order(sent["body"])[2:4] == [("sal", "A"), ("bonus", "A")]
    assert next(b for b in sent["body"] if b["code"] == "hr")["removed"] is True


def test_anchor_parent_mismatch_rejected(sent):
    with pytest.raises(ValueError, match="맞지 않습니다"):
        _run(is_new=True, name="x", description="X", after_code="travel", parent_code="hr")


def test_new_needs_place(sent):
    with pytest.raises(ValueError, match="자리"):
        _run(is_new=True, name="x", description="X")


def test_remove_by_screen_name(sent):
    """사용자는 코드 대신 구분(한글명) · Cost Element로 말한다 — 그 이름으로 계정을 찾는다."""
    _run(code="여비", removed=True)
    assert next(b for b in sent["body"] if b["code"] == "travel")["removed"] is True
    _run(code="sal ary", removed=True)
    assert next(b for b in sent["body"] if b["code"] == "sal")["removed"] is True


def test_new_after_screen_name(sent):
    _run(is_new=True, name="통신비", description="Telecom", after_code="여비")
    o = _order(sent["body"])
    assert o.index(("newc", "A")) == o.index(("travel", "A")) + 1


def test_unknown_name_rejected(sent):
    with pytest.raises(ValueError, match="없습니다"):
        _run(code="없는계정", removed=True)


def test_new_needs_cost_element(sent):
    with pytest.raises(ValueError, match="Cost Element"):
        _run(is_new=True, name="x", after_code="travel")


def test_form_col_wrong_sheet_names_the_right_one(monkeypatch):
    """증감분석 시트로 '4Q 오른쪽'을 찾으면 비용 시트에 있다고 알려 sheet를 고쳐 부르게 한다."""
    cols = {"cost": [{"id": 1, "label": "4Q", "fixed_key": "q4"}], "rsn": [], "outs": []}

    async def fake_get(path, params=None):
        return cols[params["sheet"]]

    monkeypatch.setattr(mcp_server, "_get", fake_get)
    with pytest.raises(ValueError, match="비용 시트\\(sheet=cost\\)에 있다"):
        asyncio.run(mcp_server.upsert_form_col(label="검토열", sheet="rsn", after_label="4Q"))


@pytest.mark.parametrize("said,key", [("비용", "cost"), ("비용 시트", "cost"), ("Format", "cost"), ("cost", "cost"),
                                      ("증감분석", "rsn"), ("외주용역", "outs")])
def test_sheet_name_said_by_user(said, key):
    """사용자가 말한 시트 이름 그대로 넘겨도 API 값으로 바꾼다 — 그대로 넘기면 거절되고 모델이 '열이 없다'로 읽는다."""
    assert asyncio.run(mcp_server._sheet_key(said)) == key


def test_form_col_after_4q_on_cost_said_in_korean(monkeypatch):
    calls = []

    async def fake_get(path, params=None):
        calls.append(params["sheet"])
        return [{"id": 1, "label": "4Q", "fixed_key": "q4"}, {"id": 2, "label": "연간", "fixed_key": "y"}]

    async def fake_post(path, body):
        calls.append(body["sheet"])
        return [{"id": 1, "label": "4Q"}, {"id": 2, "label": "연간"}, {"id": 3, "label": body["label"]}]

    class FakeClient:
        async def put(self, path, json):
            calls.append(json["ids"])
            return _Resp(json["ids"])

    monkeypatch.setattr(mcp_server, "_get", fake_get)
    monkeypatch.setattr(mcp_server, "_post", fake_post)
    monkeypatch.setattr(mcp_server, "_client", FakeClient())
    asyncio.run(mcp_server.upsert_form_col(label="검토열", sheet="비용", after_label="4Q"))
    assert calls == ["cost", "cost", [1, 3, 2]]
