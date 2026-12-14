"""모델 호출(llm_client)은 어느 서버든 공통 형식 하나로 주고받는다.

- 사내 서버 주소(DS_API_BASE_URL)가 있으면 번역 · 챗봇 모두 그 서버로 간다(사내 헤더를 붙여서).
- 주소가 없고 GEMINI_API_KEY가 있으면 같은 형식으로 그 서버에 간다.
- 둘 다 없으면 400 — 챗봇은 '사용 불가'로 뜬다.
- 서버가 오류를 내면 502와 서버가 준 글을 돌려준다(화면이 실패 이유를 보인다).
- 챗봇 도구 호출은 호출 id로 결과와 짝지어 보내고, 서버가 호출에 붙인 값은 다음 턴에 그대로 돌려준다.
"""

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException

from app.shared.core import llm_client


def _fake_server(monkeypatch, handler):
    """모델 서버 대신 답하는 가짜 — 실제 통신 없이 요청을 handler로 넘긴다."""
    real = httpx.AsyncClient
    monkeypatch.setattr(llm_client.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))


def _in_house(monkeypatch):
    s = llm_client.app_settings
    monkeypatch.setattr(s, "ds_api_base_url", "http://ds.test/v1/")
    monkeypatch.setattr(s, "ds_credential_key", "ticket")
    monkeypatch.setattr(s, "ds_system_name", "slsi")
    monkeypatch.setattr(s, "ds_user_id", "tester")
    monkeypatch.setattr(s, "ds_model", "in-house-model")


def _no_server(monkeypatch):
    monkeypatch.setattr(llm_client.app_settings, "ds_api_base_url", "")
    monkeypatch.setattr(llm_client._settings, "gemini_api_key", "")


def _reply(message):
    return httpx.Response(200, json={"choices": [{"message": message}]})


def test_text_goes_to_the_in_house_server_when_its_address_is_set(monkeypatch):
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"], seen["headers"], seen["body"] = str(request.url), request.headers, json.loads(request.content)
        return _reply({"content": '{"t": "번역"}'})

    _in_house(monkeypatch)
    _fake_server(monkeypatch, handler)
    assert asyncio.run(llm_client.complete_text("옮겨 줘", max_tokens=100)) == '{"t": "번역"}'
    assert seen["url"] == "http://ds.test/v1/chat/completions"
    assert seen["headers"]["x-dep-ticket"] == "ticket" and seen["headers"]["Send-System-Name"] == "slsi"
    assert seen["headers"]["User-Id"] == "tester" and seen["headers"]["User-Type"] == "AD_ID"
    assert seen["headers"]["Prompt-Msg-Id"] != seen["headers"]["Completion-Msg-Id"]
    assert seen["body"]["model"] == "in-house-model" and seen["body"]["max_tokens"] == 100
    assert seen["body"]["messages"] == [{"role": "user", "content": "옮겨 줘"}]


def test_without_the_in_house_address_the_key_server_gets_the_same_format(monkeypatch):
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"], seen["headers"], seen["body"] = str(request.url), request.headers, json.loads(request.content)
        return _reply({"content": "답"})

    monkeypatch.setattr(llm_client.app_settings, "ds_api_base_url", "")
    monkeypatch.setattr(llm_client._settings, "gemini_api_key", "k")
    monkeypatch.setattr(llm_client._settings, "gemini_model", "key-model")
    _fake_server(monkeypatch, handler)
    assert asyncio.run(llm_client.complete_text("옮겨 줘")) == "답"
    assert seen["url"].endswith("/chat/completions") and seen["headers"]["Authorization"] == "Bearer k"
    assert "x-dep-ticket" not in seen["headers"]
    assert seen["body"]["model"] == "key-model" and seen["body"]["messages"] == [{"role": "user", "content": "옮겨 줘"}]


def test_server_error_comes_back_as_502_with_its_text(monkeypatch):
    _in_house(monkeypatch)
    _fake_server(monkeypatch, lambda request: httpx.Response(401, text="invalid ticket"))
    with pytest.raises(HTTPException) as e:
        asyncio.run(llm_client.complete_text("옮겨 줘"))
    assert e.value.status_code == 502 and "401" in e.value.detail and "invalid ticket" in e.value.detail


def test_with_no_server_set_nothing_is_called_and_chat_is_unavailable(monkeypatch):
    called = []
    _no_server(monkeypatch)
    _fake_server(monkeypatch, lambda request: called.append(request) or _reply({"content": ""}))
    assert llm_client.is_configured() is False
    with pytest.raises(HTTPException) as e:
        asyncio.run(llm_client.complete_text("옮겨 줘"))
    assert called == [] and e.value.status_code == 400


def test_in_house_address_alone_makes_chat_available(monkeypatch):
    _no_server(monkeypatch)
    _in_house(monkeypatch)
    assert llm_client.is_configured() is True


TOOL = SimpleNamespace(name="get_cost", description="비용 조회", input_schema={"type": "object", "properties": {"lab": {"type": "string"}}})


def test_chat_tool_call_round_trip_pairs_results_by_call_id(monkeypatch):
    sent = []
    replies = [
        {
            "content": None,
            "tool_calls": [
                {"id": "c-1", "type": "function", "function": {"name": "get_cost", "arguments": '{"lab": "SRA"}'},
                 "extra_content": {"sig": "abc"}},
                {"id": "c-2", "type": "function", "function": {"name": "get_cost", "arguments": '{"lab": "SRI"}'}},
            ],
        },
        {"content": "SRA 비용은 10입니다."},
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return _reply(replies[len(sent) - 1])

    _in_house(monkeypatch)
    _fake_server(monkeypatch, handler)

    history = [{"role": "user", "content": "SRA 비용?"}]
    turn = asyncio.run(llm_client.chat_turn(history, "시스템 지침", [TOOL]))
    assert turn.call == llm_client.ToolCall("c-1", "get_cost", {"lab": "SRA"})
    assert turn.text == ""
    # 실행할 첫 호출만 남긴다 — chat.py · 화면이 읽는 모양 그대로
    assert turn.message == {
        "role": "model",
        "content": [{"function_call": {"id": "c-1", "name": "get_cost", "args": {"lab": "SRA"}, "extra": {"extra_content": {"sig": "abc"}}}}],
    }
    first = sent[0]
    assert first["messages"] == [{"role": "system", "content": "시스템 지침"}, {"role": "user", "content": "SRA 비용?"}]
    assert first["tools"] == [{"type": "function", "function": {"name": "get_cost", "description": "비용 조회", "parameters": TOOL.input_schema}}]

    history = history + [turn.message, llm_client.tool_result_message(turn.call.id, "10", False)]
    turn2 = asyncio.run(llm_client.chat_turn(history, "시스템 지침", [TOOL]))
    assert turn2.call is None and turn2.text == "SRA 비용은 10입니다."
    assert turn2.message == {"role": "model", "content": [{"text": "SRA 비용은 10입니다."}]}
    assistant, tool = sent[1]["messages"][2], sent[1]["messages"][3]
    assert assistant == {
        "role": "assistant",
        "content": None,
        "tool_calls": [{"extra_content": {"sig": "abc"}, "id": "c-1", "type": "function",
                        "function": {"name": "get_cost", "arguments": '{"lab": "SRA"}'}}],
    }
    assert tool == {"role": "tool", "tool_call_id": "c-1", "content": '{"result": "10", "is_error": false}'}


def test_old_history_without_ids_still_pairs_by_tool_name(monkeypatch):
    sent = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return _reply({"content": "네"})

    _in_house(monkeypatch)
    _fake_server(monkeypatch, handler)
    history = [
        {"role": "user", "content": "비용?"},
        {"role": "model", "content": [{"function_call": {"name": "get_cost", "args": {}}, "thought_signature": "b2xk"}]},
        {"role": "user", "content": [{"function_response": {"name": "get_cost", "response": {"result": "1"}}}]},
        {"role": "model", "content": []},  # 빈 답은 보내지 않는다
        {"role": "user", "content": "고마워"},
    ]
    asyncio.run(llm_client.chat_turn(history, "", []))
    msgs = sent[0]["messages"]
    assert [m["role"] for m in msgs] == ["user", "assistant", "tool", "user"]
    assert msgs[1]["tool_calls"][0]["id"] == "get_cost" and msgs[2]["tool_call_id"] == "get_cost"
    assert "tools" not in sent[0]
