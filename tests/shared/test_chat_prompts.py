"""챗봇 시스템 프롬프트가 화면을 따라가는지 — 화면마다 제 설명과 제 규칙만 붙는다.

DB 없이 도는 순수 조립 테스트다(build_system_prompt는 세션을 받지 않는다)."""

import pytest

from app.shared.core import chat_prompts_overseas as overseas
from app.shared.core.chat_prompts import SCREENS, build_system_prompt

OV = {"menu": "편성", "acct": "해외연구소", "ver": "26.11 속보", "key": "overseas"}

# 프런트(agCtx)가 화면마다 보내는 값 -> 프롬프트에 찍혀야 하는 화면 이름.
CASES = [
    ({**OV, "step": "취합"}, "편성 › 해외연구소 › 취합"),
    ({**OV, "step": "집계"}, "편성 › 해외연구소 › 집계"),
    ({**OV, "menu": "분석", "ana": 1}, "분석 › 증감분석 › 해외연구소"),
    ({**OV, "ref_tab": "연구소"}, "기준정보 › 해외연구소 › 연구소"),
    ({**OV, "ref_tab": "CP 계약"}, "기준정보 › 해외연구소 › CP 계약"),
    ({"menu": "기준정보", "key": "ref:ver"}, "기준정보 › 버전"),
    ({"menu": "기준정보", "key": "ref:fx"}, "기준정보 › 환율"),
    ({"menu": "분석", "key": "anasim", "ana": 1}, "분석 › 증감분석 › 버전별 비교"),
    ({"menu": "실적결산", "key": "close", "step": "가공"}, "실적결산"),
]


@pytest.mark.parametrize(("context", "title"), CASES)
def test_screen_about_follows_context(context, title):
    """화면 정보가 오면 그 화면의 설명이 붙고, 다른 화면의 설명은 붙지 않는다."""
    prompt = build_system_prompt(context)
    assert f"이 화면({title})이 하는 일:" in prompt
    assert prompt.count("이 하는 일:") == 1


def test_analysis_menu_wins_over_stale_ref_tab():
    """분석 메뉴에서는 편성 화면에서 남은 기준정보 탭 값이 따라와도 증감분석으로 본다."""
    assert overseas.screen_of({**OV, "ana": 1, "ref_tab": "CP 계약"}) == "증감분석"


def test_each_screen_gets_only_its_rules():
    """같은 '금액 바꿔줘'가 화면마다 다른 일이라, 다른 화면의 규칙이 따라가면 안 된다."""
    collect = build_system_prompt({**OV, "step": "취합"})
    summary = build_system_prompt({**OV, "step": "집계"})
    variance = build_system_prompt({**OV, "ana": 1})

    # 검증 기준(해외-13)은 취합에만, 계산식 행(파생-계산식)은 집계에만, 인건비 분해(해외-7)는 증감분석에만.
    assert overseas.RULES["해외-13"] in collect
    assert overseas.RULES["해외-13"] not in summary
    assert overseas.WRITE_RULES["파생-계산식"] in summary
    assert overseas.WRITE_RULES["파생-계산식"] not in collect
    assert overseas.RULES["해외-7"] in variance
    assert overseas.RULES["해외-7"] not in collect

    # 단위 · 연구소 이름 해석은 어느 화면에서나 필요하다.
    for prompt in (collect, summary, variance):
        assert overseas.RULES["해외-6"] in prompt
        assert overseas.RULES["해외-2"] in prompt


def test_unknown_screen_gets_every_rule():
    """화면을 가릴 수 없으면 규칙을 덜어 내지 않는다 — 필요한 규칙이 빠지는 쪽이 더 위험하다."""
    prompt = build_system_prompt({"key": "overseas"})
    assert "이 하는 일:" not in prompt
    for text in overseas.RULES.values():
        assert text in prompt
    for text in overseas.WRITE_RULES.values():
        assert text.rstrip("\n") in prompt


def test_every_rule_is_attached_somewhere():
    """규칙을 새로 적고 화면에 붙이는 걸 잊으면, 화면을 따라가는 요청에는 영영 안 실린다."""
    screens = [*overseas.SCREENS.values(), *SCREENS.values()]
    rules = set(overseas.EVERY_SCREEN).union(*(s.rules for s in screens))
    write_rules = set().union(*(s.write_rules for s in screens))
    assert rules == set(overseas.RULES)
    assert write_rules == set(overseas.WRITE_RULES)


# ---------- 도구도 화면을 따라간다 ----------

# 어느 화면에도 주지 않는 도구와 그 이유. 화면을 가릴 수 없을 때(screen_tools가 None)만 모델에게 간다.
NOT_ON_ANY_SCREEN = {
    "upsert_cost_entry",  # 원본을 바로 고친다 — 금액은 시나리오 [수정] 칸으로만 바꾼다(_screen_write_hint)
    "update_version_status",  # 버전 완료는 계정 확정을 따라 저절로 된다 — 화면에 버튼이 없다
    "update_account",  # 홈 대시보드의 계정 상태 — 챗봇이 가리는 화면이 아니다
    # 원시 추가 열 칸 값 — 비용 표는 올라온 대로만 그린다(열을 새로 만들 수 있는 도구라 어느 화면에도 주지 않는다)
    "upsert_cost_extra",
}


def _mcp_names():
    import asyncio

    from app.mcp_server import mcp

    return {t.name for t in asyncio.run(mcp.list_tools())}


def _all_screens():
    return [*overseas.SCREENS.values(), *SCREENS.values()]


def test_screen_tools_exist():
    """화면에 적은 도구 이름이 실제 도구와 맞아야 한다 — 오타면 그 화면에서 그 일을 영영 못 한다."""
    from app.shared.core.chat_prompts import COMMON_TOOLS

    names = _mcp_names()
    listed = set(COMMON_TOOLS) | set(overseas.EVERY_SCREEN_TOOLS)
    for screen in _all_screens():
        listed |= set(screen.tools)
    assert listed <= names, listed - names


def test_every_tool_is_on_a_screen_or_excluded_on_purpose():
    """새 도구를 만들고 화면에 붙이는 걸 잊으면, 화면을 아는 요청에서는 그 도구를 못 쓴다."""
    from app.shared.core.chat_prompts import COMMON_TOOLS

    listed = set(COMMON_TOOLS) | set(overseas.EVERY_SCREEN_TOOLS) | set(overseas.FORM_ADMIN_TOOLS)
    for screen in _all_screens():
        listed |= set(screen.tools)
    assert _mcp_names() - listed == NOT_ON_ANY_SCREEN


def test_tools_follow_the_screen():
    """같은 '금액 바꿔줘'라도 화면마다 손이 닿는 도구가 다르다."""
    from app.shared.core.chat_prompts import screen_tools

    collect = screen_tools({**OV, "step": "취합"})
    cp = screen_tools({**OV, "ref_tab": "CP 계약"})
    variance = screen_tools({**OV, "ana": 1})
    assert "stage_scenario_edit" in collect and "update_cp_contract_amount" not in collect
    assert "update_cp_contract_amount" in cp and "stage_scenario_edit" not in cp
    assert "get_variance" in variance and "upsert_extra_row" not in variance
    # 원본을 바로 고치는 도구는 어느 화면에도 없다.
    for tools in (collect, cp, variance):
        assert "upsert_cost_entry" not in tools
    # 지침 · 계산은 어디서나.
    assert {"upsert_guideline", "calculate"} <= screen_tools({"key": "ref:fx"})


def test_unknown_screen_keeps_every_tool():
    from app.shared.core.chat_prompts import screen_tools

    assert screen_tools({"key": "overseas"}) is None
    assert screen_tools({"key": "dash"}) is None


def test_off_screen_call_is_refused():
    """대화 기록에 남은 다른 화면의 도구 이름을 다시 불러도 실행하지 않는다."""
    from app.shared.endpoints.chat import _off_screen_hint

    assert _off_screen_hint("update_cp_contract_amount", {**OV, "step": "취합"}) is not None
    assert _off_screen_hint("stage_scenario_edit", {**OV, "step": "취합"}) is None
    assert _off_screen_hint("update_cp_contract_amount", {"key": "overseas"}) is None


def test_form_admin_hides_per_lab_extra_tools():
    """[업로드 양식 관리] 창이 열려 있으면 한 연구소 추가 행 · 열 도구를 빼고 양식 도구만 남긴다."""
    from app.shared.core.chat_prompts import screen_tools

    base = {"key": "overseas", "step": "취합", "lab_pk": "SARC:CPU"}
    tools = screen_tools({**base, "form_admin": "[업로드 양식 관리] 창 열림"})
    assert "upsert_cost_extra" not in tools and "upsert_extra_row" not in tools
    assert overseas.FORM_ADMIN_TOOLS <= tools


def test_form_tools_only_in_form_admin_and_no_cost_table_adds():
    """양식은 양식 창에서만 고친다 — 창이 닫혀 있으면 양식을 고치는 도구를 주지 않는다. 비용 표는 올라온 대로만
    그려서 취합 화면에서는 추가 행 · 열을 새로 만드는 도구도 없다(올라온 것을 지우는 도구 · 조회 도구는 남는다)."""
    from app.shared.core.chat_prompts import screen_tools
    from app.shared.endpoints.chat import _off_screen_hint

    base = {"key": "overseas", "step": "취합", "lab_pk": "SARC:CPU"}
    collect = screen_tools(base)
    assert not (collect & overseas.FORM_ADMIN_TOOLS)
    assert not ({"upsert_extra_row", "upsert_extra_col", "upsert_cost_extra"} & collect)
    assert {"list_form_cols", "delete_extra_row", "delete_extra_col"} <= collect
    hint = _off_screen_hint("upsert_form_col", base)
    assert hint and "[업로드 양식 관리] 창" in hint


def test_form_admin_title_and_hint():
    """[업로드 양식 관리] 창이 열리면 화면 이름에 창까지 적고, 뺀 추가 행 도구를 부르면 다른 화면이 아니라 양식 도구로 돌린다."""
    from app.shared.endpoints.chat import _off_screen_hint

    base = {"key": "overseas", "step": "취합", "lab_pk": "SARC:CPU"}
    form = {**base, "form_admin": "[업로드 양식 관리] 창 열림"}
    assert "이 화면(편성 › 해외연구소 › 취합 › 업로드 양식 관리)" in build_system_prompt(form)
    assert "업로드 양식 관리)" not in build_system_prompt(base)
    hint = _off_screen_hint("upsert_extra_row", form)
    assert "save_overseas_category" in hint and "화면으로 가라고 안내하지 말고" in hint
    assert "그 화면으로 가서" in _off_screen_hint("get_labor_ratio", form)


def test_raw_extra_add_is_blocked_but_derived_passes(db):
    """집계 화면에도 upsert_extra_row · upsert_extra_col이 있다(계산 행 · 열). 원시로 부르면 비용 표에 행 · 열이
    새로 생기므로 막고, 계산 행 · 열은 그대로 통과시킨다."""
    from app.shared.endpoints.chat import _raw_extra_add_hint

    ctx = {"key": "overseas", "step": "집계"}
    raw = {"lab_pk": "SARC:CPU", "version_type": "forecast", "yyyymm": 202611, "row_key": "__no_such_row__", "label": "새 행"}
    assert "새로 만들 수 없다" in _raw_extra_add_hint("upsert_extra_row", raw, ctx, db)
    assert "새로 만들 수 없다" in _raw_extra_add_hint("upsert_extra_col", {**raw, "label": "새 열"}, ctx, db)
    assert "새로 만들 수 없다" in _raw_extra_add_hint("upsert_cost_extra", {**raw, "label": "__no_such_col__"}, ctx, db)
    assert _raw_extra_add_hint("upsert_extra_row", {**raw, "is_derived": True}, ctx, db) is None
    assert _raw_extra_add_hint("upsert_extra_col", {**raw, "is_derived": True}, ctx, db) is None
    assert _raw_extra_add_hint("delete_extra_row", raw, ctx, db) is None
