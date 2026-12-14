"""챗봇 도구 save_overseas_category — [업로드 양식 관리]와 같은 저장(PUT /overseas/categories)을 거친다.

 1) 준 값만 바꾸고 나머지(이름 · 순서 · 사용 여부)는 그대로다.
 2) 상위 변경은 편성 중인 달부터 — 앞 달 계층은 그대로, 새 상위의 맨 아래 하위로 간다.
 3) 막아야 하는 이동은 서버 문장 그대로 실패한다.
 4) 승인 카드 문구에 적용 시점이 보인다.

도구의 HTTP 호출은 테스트 세션(롤백)을 쓰는 앱으로 보낸다 — 개발 DB에는 쓰지 않는다.
"""

import asyncio

import httpx
import pytest

from app import mcp_server
from app.accounts.overseas import cost_groups
from app.db.session import get_db
from app.main import app
from app.shared.endpoints.chat import _default_write_note

ED = 202611


@pytest.fixture
def tool(db, editing_month, monkeypatch):
    editing_month(ED)
    app.dependency_overrides[get_db] = lambda: db
    monkeypatch.setattr(mcp_server, "_client", httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://t/api/v1"))
    yield lambda **kw: asyncio.run(mcp_server.save_overseas_category(**kw))
    app.dependency_overrides.pop(get_db, None)


def test_move_keeps_other_fields_and_past_month(tool, db):
    out = tool(code="travel", parent_code="asset")
    assert out["parent_code"] == "asset" and out["name"] == "출장비" and out["is_active"]
    kids = cost_groups.tree_at(db, ED).group_calc["asset"]
    assert kids[-1] == "travel"
    assert "travel" in cost_groups.tree_at(db, ED - 1).group_calc["hr"]


def test_rename_only(tool, db):
    out = tool(code="travel", name="출장여비")
    assert out["name"] == "출장여비" and out["parent_code"] == "hr"


def test_rejected_move_returns_reason(tool):
    with pytest.raises(httpx.HTTPStatusError) as ei:
        tool(code="travel", parent_code="sal")
    assert "소계" in ei.value.response.text


def test_approval_text_names_the_timing():
    t = _default_write_note("save_overseas_category", {"code": "travel", "parent_code": "asset"})
    assert "자산성경비" in t and "지난달" in t


def test_after_code_is_next_line_same_parent(tool, db):
    """'출장비 아래에'(after_code) = 출장비와 같은 상위 안의 바로 다음 줄 — 출장비의 하위가 아니다."""
    out = tool(is_new=True, name="테스트계정Q", description="Zz Probe Fee", after_code="travel")
    assert out["parent_code"] == "hr"
    kids = cost_groups.tree_at(db, ED).group_calc["hr"]
    assert kids[kids.index("travel") + 1] == out["code"]


def test_remove_row(tool, db):
    tool(code="travel", removed=True)
    assert "travel" not in cost_groups.tree_at(db, ED).labels
    assert "travel" in cost_groups.tree_at(db, ED - 1).labels
