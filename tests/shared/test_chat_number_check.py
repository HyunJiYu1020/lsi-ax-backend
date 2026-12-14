"""챗봇 답의 숫자는 서버가 낸 숫자여야 한다 — 계산은 서버 도구가 하고 모델은 옮겨 적기만 한다.

- 도구 결과 · 사용자 글 · 화면 값에 없는 숫자가 답에 있으면 그 답은 내보내지 않고 모델에게 돌려보낸다.
- 두 번 돌려보내도 안 되면 답을 버리고 안내만 보낸다.
- 연도 · 월 · 버전 이름 · 개수는 검사하지 않는다. K$ ↔ $ 환산과 반올림은 같은 숫자로 본다.
- 해외연구소 취합 화면에서만 건다.
"""

import asyncio
import json

from app.shared.core import llm_client, number_check
from app.shared.core.llm_client import ToolCall, Turn
from app.shared.endpoints import chat
from app.shared.endpoints.chat import NUMBER_CHECK_FAILED, NUMBER_CHECK_TAG, _last_said_by_user, _run_turn

CHUI = {"key": "overseas", "step": "취합", "yyyymm_api": 202611, "version_type": "forecast"}
TABLE = json.dumps(
    {
        "summary": "2026년 · 인건비 · 인력",
        "sources": ["26.11 속보"],
        "rows": [{"label": "인건비", "values": [165402.0]}, {"label": "인력", "values": [85.3]}],
    },
    ensure_ascii=False,
)
ANALYSIS = json.dumps({"ok": True, "output": "월평균 13783.5\n인당 1939.062134\n비중 0.1234"}, ensure_ascii=False)


def test_numbers_the_server_gave_pass():
    reply = (
        "26.11 속보 기준 2026년 1~12월 인건비는 165,402 K$($165,402,000)입니다. 월평균 13,783.5 K$(약 13,784), "
        "인당 1,939.06 K$, 인력 85명, 비중 12.3%입니다. 상위 3곳 · 12개월 · 54줄 · 202611 · 2026.11 · SV01."
    )
    assert number_check.unverified(reply, [TABLE, ANALYSIS]) == []


def test_numbers_the_model_made_are_caught():
    reply = "인건비 165,402 K$를 인력 85.3명으로 나누면 인당 1,939.06 K$, 전년 대비 7.4% 늘었고 합은 179,185.5입니다."
    assert number_check.unverified(reply, [TABLE]) == ["1,939.06", "7.4", "179,185.5"]


def test_rounding_and_truncation_only_at_the_shown_digit():
    assert number_check.unverified("13,783 K$ · 13,784 K$ · 13.8", ["13783.56"]) == []
    assert number_check.unverified("13,785 K$", ["13783.56"]) == ["13,785"]
    assert number_check.unverified("13,783.6 · 13,783.5", ["13783.56"]) == []
    assert number_check.unverified("13,783.7", ["13783.56"]) == ["13,783.7"]


def test_what_is_not_a_calculated_value_is_skipped():
    skipped = "2026년 11월, 25.12 실적, '26.09, 3분기, 12개월, 10,000줄, 상위 5개, 1. 첫째, `x = 1234.5`, 결과_2026.xlsx, 전체 100%"
    assert number_check.claims(skipped) == []
    # 단위가 붙으면 작은 정수도 값이다
    assert [c.text for c in number_check.claims("5% 늘어 3명, $40")] == ["5", "3", "40"]


def test_comma_joined_values_in_server_text():
    assert number_check.unverified("200 K$", ["[100,200,300]", "100,200,300"]) == []


def _fake_model(monkeypatch, turns, tool_result=TABLE):
    """모델 답을 순서대로 내놓는 가짜. 도구는 부르면 tool_result를 돌려준다."""
    seen: list[list[dict]] = []

    async def chat_turn(messages, system, tools, max_tokens=0):
        seen.append(messages)
        t = turns[len(seen) - 1]
        if isinstance(t, tuple):
            name, args = t
            return Turn({"role": "model", "content": [{"function_call": {"name": name, "args": args}}]}, "", ToolCall(name, name, args))
        return Turn({"role": "model", "content": [{"text": t}]}, t, None)

    async def no_tools(context):
        return []

    async def tool_result_text(name, args, context):
        return tool_result, False

    monkeypatch.setattr(llm_client, "chat_turn", chat_turn)
    monkeypatch.setattr(chat, "_screen_mcp_tools", no_tools)
    monkeypatch.setattr(chat, "_tool_result_text", tool_result_text)
    return seen


def _ask(text, context=CHUI):
    return asyncio.run(_run_turn([{"role": "user", "content": text}], context))


def test_reply_is_sent_back_then_answered_from_server_numbers(monkeypatch):
    seen = _fake_model(
        monkeypatch,
        [("get_cost_table", {"grain": "year"}), "인당 인건비는 1,939.06 K$입니다.", "인건비 165,402 K$, 인력 85.3명입니다."],
    )
    out = _ask("2026년 인당 인건비")
    assert out.reply == "인건비 165,402 K$, 인력 85.3명입니다."
    sent_back = seen[2][-1]
    assert sent_back["role"] == "user" and sent_back["content"].startswith(NUMBER_CHECK_TAG)
    assert "1,939.06" in sent_back["content"] and "165,402" not in sent_back["content"]
    # 돌려보낸 글은 사용자의 말로 치지 않는다
    assert _last_said_by_user(seen[2]) == "2026년 인당 인건비"


def test_reply_is_dropped_after_two_send_backs(monkeypatch):
    seen = _fake_model(monkeypatch, ["약 1,939.06 K$입니다."] * 3)
    out = _ask("2026년 인당 인건비")
    assert len(seen) == 3 and out.reply == NUMBER_CHECK_FAILED
    assert out.messages[-1].content == [{"text": NUMBER_CHECK_FAILED}]
    # 다음 질문은 다시 두 번까지 돌려보낸다
    history = [m.model_dump() for m in out.messages] + [{"role": "user", "content": "그럼 인력은?"}]
    again = _fake_model(monkeypatch, ["인력은 91.7명입니다."] * 3)
    assert asyncio.run(_run_turn(history, CHUI)).reply == NUMBER_CHECK_FAILED and len(again) == 3


def test_numbers_the_user_typed_are_known(monkeypatch):
    _fake_model(monkeypatch, ["10% 올리는 시나리오는 [수정]에서 넣을 수 있습니다."])
    assert _ask("인건비를 10% 올리면?").reply.startswith("10%")


def test_other_screens_are_not_checked(monkeypatch):
    _fake_model(monkeypatch, ["약 1,939.06 K$입니다."])
    assert _ask("인당 인건비", {**CHUI, "step": "집계"}).reply == "약 1,939.06 K$입니다."


def test_list_numbers_are_not_values():
    from app.shared.core import number_check
    reply = "순위입니다. (단위: $)\n\n5. **SIRC**: 391,450.00 $\n6. **SSIR**: 358,467.67 $\n10) **DSRJ**: 197,616.67 $"
    assert number_check.unverified(reply, [{"v": [391450.0, 358467.67, 197616.67]}]) == []
    # 문장 안의 숫자는 그대로 검사한다
    assert number_check.unverified("합계는 6.5 $입니다", [{"v": [1.0]}]) == ["6.5"]
