"""모델 호출 — 이 파일 한 곳에서만 모델을 부른다.

챗봇(endpoints/chat.py)과 증감사유 번역 · 초안 · 요약(core/reason_translate.py)이 같은 모델을 같은 길로 부른다.
모델 서버와는 공통 형식(OpenAI 호환 /chat/completions) 하나로만 주고받는다 — 모델을 바꿀 때 .env만 고치면
되도록, 이 파일에는 특정 모델 전용 코드를 두지 않는다. 어느 서버로 보낼지는 _endpoint()가 .env를 보고 정한다.

- is_configured(): 모델 서버가 설정돼 있는지
- complete_text(prompt): 도구 없이 묻고 답 글자만 받는다(번역 · 초안 · 요약)
- chat_turn(messages, system, tools): 대화 한 턴 — 모델 답(messages에 붙일 한 건) · 답 글자 · 도구 호출
- tool_result_message(call_id, text, is_error): 도구 실행 결과를 다음 턴에 넣을 메시지로 만든다

messages는 화면과 JSON으로 왕복하고 chat.py가 직접 읽으므로, 서버 형식과 따로 이 파일의 모양으로 담는다.
- 모델 답: {"role": "model", "content": [{"text"} · {"function_call": {"id", "name", "args"}}]}
- 도구 결과: {"role": "user", "content": [{"function_response": {"id", "response"}}]}
- 사용자 글: {"role": "user", "content": "글"}
서버로 보낼 때만 _to_server()가 공통 형식으로 바꾼다.
"""

import json
import uuid
from typing import Any, NamedTuple

import httpx
from fastapi import HTTPException
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.shared.core.config import settings as app_settings


class _Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash-lite"


_settings = _Settings()

# GEMINI_API_KEY만 있을 때 보내는 곳 — 같은 공통 형식을 받는 주소다.
_GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai"


class _Endpoint(NamedTuple):
    url: str
    headers: dict[str, str]
    model: str
    extra: dict[str, Any]  # 그 서버에만 보내는 본문 값


def _endpoint() -> _Endpoint:
    """.env를 보고 보낼 곳을 정한다. 사내 서버 주소(DS_API_BASE_URL)가 있으면 그쪽이 먼저다."""
    if app_settings.ds_api_base_url:
        return _Endpoint(
            url=app_settings.ds_api_base_url.rstrip("/") + "/chat/completions",
            headers={
                "x-dep-ticket": app_settings.ds_credential_key,
                "Send-System-Name": app_settings.ds_system_name,
                "User-Id": app_settings.ds_user_id,
                "User-Type": "AD_ID",
                "Prompt-Msg-Id": str(uuid.uuid4()),
                "Completion-Msg-Id": str(uuid.uuid4()),
            },
            model=app_settings.ds_model,
            extra={},
        )
    if _settings.gemini_api_key:
        return _Endpoint(
            url=_GEMINI_BASE_URL + "/chat/completions",
            headers={"Authorization": f"Bearer {_settings.gemini_api_key}"},
            model=_settings.gemini_model,
            # 추론을 길게 하면 출력 상한을 추론이 다 써서 빈 답이 온다.
            extra={"reasoning_effort": "low"},
        )
    raise HTTPException(
        status_code=400,
        detail="모델 서버가 설정되지 않았습니다. backend/.env에 DS_API_BASE_URL 또는 GEMINI_API_KEY를 넣어주세요.",
    )


def is_configured() -> bool:
    return bool(app_settings.ds_api_base_url or _settings.gemini_api_key)


async def _post(body: dict[str, Any]) -> dict[str, Any]:
    """모델 서버에 한 번 보내고 첫 답(choices[0].message)을 돌려준다."""
    ep = _endpoint()
    try:
        async with httpx.AsyncClient(timeout=300.0) as client:
            r = await client.post(ep.url, headers=ep.headers, json={"model": ep.model, **ep.extra, **body})
            r.raise_for_status()
            return r.json()["choices"][0]["message"] or {}
    except httpx.HTTPStatusError as e:
        raise HTTPException(status_code=502, detail=f"모델 호출 오류: {e.response.status_code} {e.response.text[:300]}") from e
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"모델 호출 오류: {type(e).__name__} {e}") from e


async def complete_text(prompt: str, max_tokens: int = 4096) -> str:
    """프롬프트 하나를 보내고 답 글자만 돌려준다(번역 · 초안 · 요약). 프롬프트가 JSON 답을 시키고, 파서가 답에서
    JSON 부분만 잘라 읽는다."""
    msg = await _post(
        {
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": max_tokens,
            "temperature": 0,
        }
    )
    return msg.get("content") or ""


# ---------- 대화(도구 호출) ----------


class ToolCall(NamedTuple):
    id: str
    name: str
    args: dict[str, Any]


class Turn(NamedTuple):
    message: dict[str, Any]  # messages에 그대로 붙일 모델 답
    text: str  # 사용자에게 보일 답 글자
    call: ToolCall | None  # 모델이 부른 도구(첫 번째 하나만)


def _call_id(d: dict[str, Any]) -> str:
    # id가 없는 기록은 도구 이름을 id로 쓴다 — 결과 쪽도 같은 규칙이라 짝이 맞는다.
    return d.get("id") or d.get("name") or ""


def _to_server(messages: list[dict[str, Any]], system: str) -> list[dict[str, Any]]:
    """이 파일 모양의 messages를 서버 공통 형식으로 바꾼다."""
    out: list[dict[str, Any]] = [{"role": "system", "content": system}] if system else []
    for m in messages:
        content = m.get("content")
        parts = content if isinstance(content, list) else [{"text": content if isinstance(content, str) else ""}]
        text = "".join(p.get("text") or "" for p in parts if isinstance(p, dict))
        if m.get("role") == "model":
            calls = [p["function_call"] for p in parts if isinstance(p, dict) and p.get("function_call")]
            if not text and not calls:
                continue  # 빈 답 — 내용 없는 assistant 메시지는 서버가 거절한다
            msg: dict[str, Any] = {"role": "assistant", "content": text or None}
            if calls:
                msg["tool_calls"] = [
                    {
                        **(c.get("extra") or {}),
                        "id": _call_id(c),
                        "type": "function",
                        "function": {"name": c.get("name", ""), "arguments": json.dumps(c.get("args") or {}, ensure_ascii=False)},
                    }
                    for c in calls
                ]
            out.append(msg)
            continue
        for p in parts:
            if isinstance(p, dict) and p.get("function_response"):
                r = p["function_response"]
                out.append(
                    {"role": "tool", "tool_call_id": _call_id(r), "content": json.dumps(r.get("response"), ensure_ascii=False)}
                )
        if text:
            out.append({"role": "user", "content": text})
    return out


def _tools(tools: list[Any]) -> list[dict[str, Any]]:
    """MCP 도구 목록(name · description · input_schema)을 공통 형식 도구 선언으로 바꾼다."""
    return [
        {"type": "function", "function": {"name": t.name, "description": t.description or "", "parameters": t.input_schema}}
        for t in tools
    ]


def _args(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    try:
        v = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return v if isinstance(v, dict) else {}


# 답 한 번의 출력 상한. 가공 도구는 인자로 코드를 통째로 쓰므로, 상한이 낮으면 도구 호출이 중간에 잘려 빈 답이 된다.
CHAT_MAX_TOKENS = 4096


async def chat_turn(
    messages: list[dict[str, Any]], system: str, tools: list[Any], max_tokens: int = CHAT_MAX_TOKENS
) -> Turn:
    body: dict[str, Any] = {"messages": _to_server(messages, system), "max_tokens": max_tokens}
    if tools:
        body["tools"] = _tools(tools)
    msg = await _post(body)

    text = msg.get("content") or ""
    parts: list[dict[str, Any]] = [{"text": text}] if text else []
    call = None
    tool_calls = msg.get("tool_calls") or []
    if tool_calls:
        # 도구는 한 턴에 하나만 실행한다. 실행 안 한 호출을 기록에 남기면 다음 턴에 결과 짝이 없어 서버가 거절한다.
        tc = tool_calls[0]
        fn = tc.get("function") or {}
        call = ToolCall(id=tc.get("id") or f"call_{uuid.uuid4().hex[:12]}", name=fn.get("name", ""), args=_args(fn.get("arguments")))
        fc: dict[str, Any] = {"id": call.id, "name": call.name, "args": call.args}
        # 서버가 호출에 붙여 준 다른 값(id · type · function 밖)은 다음 턴에 그대로 돌려줘야 하는 서버가 있다.
        extra = {k: v for k, v in tc.items() if k not in ("id", "type", "function", "index")}
        if extra:
            fc["extra"] = extra
        parts.append({"function_call": fc})
    return Turn(message={"role": "model", "content": parts}, text=text, call=call)


def tool_result_message(call_id: str, text: str, is_error: bool) -> dict[str, Any]:
    return {
        "role": "user",
        "content": [{"function_response": {"id": call_id, "response": {"result": text, "is_error": is_error}}}],
    }
