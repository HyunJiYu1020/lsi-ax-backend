"""모델 호출 — 이 파일 한 곳에서만 모델을 부른다.

챗봇(endpoints/chat.py)과 증감사유 번역 · 초안 · 요약(core/reason_translate.py)이 같은 모델을 같은 키로
부른다. 어느 공급자 · 어느 모델인지, 키는 무엇인지는 이 파일과 .env만 안다 — 공급자를 바꿀 때 이 파일만
갈아 끼우면 되도록 바깥에는 아래 함수만 내놓는다.

- is_configured(): 키가 들어 있는지
- complete_text(prompt): 도구 없이 묻고 답 글자만 받는다(번역 · 초안 · 요약)
- chat_turn(messages, system, tools): 대화 한 턴 — 모델 답(messages에 붙일 한 건) · 답 글자 · 도구 호출
- tool_result_message(call_id, text, is_error): 도구 실행 결과를 다음 턴에 넣을 메시지로 만든다

messages는 화면과 JSON으로 왕복하므로 각 메시지의 content를 작은 dict 목록
({"text"} · {"function_call"} · {"function_response"})으로 담는다.
"""

import base64
from typing import Any, NamedTuple

from fastapi import HTTPException
from google import genai
from google.genai import types as genai_types
from pydantic_settings import BaseSettings, SettingsConfigDict


class _Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash-lite"


_settings = _Settings()


def is_configured() -> bool:
    return bool(_settings.gemini_api_key)


def _client() -> genai.Client:
    if not _settings.gemini_api_key:
        raise HTTPException(status_code=400, detail="GEMINI_API_KEY가 설정되지 않았습니다. backend/.env에 넣어주세요.")
    return genai.Client(api_key=_settings.gemini_api_key)


def _answer_text(parts: list[genai_types.Part]) -> str:
    # thought=True part는 내부 추론이라 답에서 뺀다.
    return "".join(p.text for p in parts if p.text and not p.thought)


async def complete_text(prompt: str, max_tokens: int = 4096) -> str:
    """프롬프트 하나를 보내고 답 글자만 돌려준다. 답은 JSON으로 받는다(번역 · 초안 · 요약 파서가 JSON을 읽는다)."""
    try:
        resp = await _client().aio.models.generate_content(
            model=_settings.gemini_model,
            contents=prompt,
            config=genai_types.GenerateContentConfig(
                response_mime_type="application/json",
                thinking_config=genai_types.ThinkingConfig(thinking_level="low"),
                max_output_tokens=max_tokens,
            ),
        )
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"모델 호출 오류: {e}") from e
    parts = (resp.candidates[0].content.parts if resp.candidates else None) or []
    return _answer_text(parts)


# ---------- 대화(도구 호출) ----------


class ToolCall(NamedTuple):
    id: str
    name: str
    args: dict[str, Any]


class Turn(NamedTuple):
    message: dict[str, Any]  # messages에 그대로 붙일 모델 답
    text: str  # 사용자에게 보일 답 글자(추론 제외)
    call: ToolCall | None  # 모델이 부른 도구(첫 번째 하나만)


def _part_to_dict(part: genai_types.Part) -> dict[str, Any]:
    # thought_signature는 다음 턴에 function_call part와 같이 돌려주지 않으면 400이 난다.
    sig = base64.b64encode(part.thought_signature).decode() if part.thought_signature else None
    if part.function_call is not None:
        d: dict[str, Any] = {"function_call": {"name": part.function_call.name, "args": dict(part.function_call.args or {})}}
    elif part.function_response is not None:
        d = {"function_response": {"name": part.function_response.name, "response": part.function_response.response}}
    else:
        d = {"text": part.text or ""}
    if sig:
        d["thought_signature"] = sig
    return d


def _dict_to_part(d: dict[str, Any]) -> genai_types.Part:
    kwargs: dict[str, Any] = {}
    if d.get("thought_signature"):
        kwargs["thought_signature"] = base64.b64decode(d["thought_signature"])
    if "function_call" in d:
        return genai_types.Part(function_call=genai_types.FunctionCall(**d["function_call"]), **kwargs)
    if "function_response" in d:
        return genai_types.Part(function_response=genai_types.FunctionResponse(**d["function_response"]), **kwargs)
    return genai_types.Part(text=d.get("text", ""), **kwargs)


def _contents(messages: list[dict[str, Any]]) -> list[genai_types.Content]:
    out = []
    for m in messages:
        content = m["content"]
        parts = content if isinstance(content, list) else [{"text": content}]
        out.append(genai_types.Content(role=m["role"], parts=[_dict_to_part(p) for p in parts]))
    return out


def _tool(tools: list[Any]) -> genai_types.Tool:
    """MCP 도구 목록(name · description · input_schema)을 모델 도구 선언으로 바꾼다."""
    return genai_types.Tool(
        function_declarations=[
            genai_types.FunctionDeclaration(name=t.name, description=t.description or "", parameters_json_schema=t.input_schema)
            for t in tools
        ]
    )


async def chat_turn(messages: list[dict[str, Any]], system: str, tools: list[Any], max_tokens: int = 1024) -> Turn:
    try:
        resp = await _client().aio.models.generate_content(
            model=_settings.gemini_model,
            contents=_contents(messages),
            config=genai_types.GenerateContentConfig(
                system_instruction=system,
                tools=[_tool(tools)],
                automatic_function_calling=genai_types.AutomaticFunctionCallingConfig(disable=True),
                thinking_config=genai_types.ThinkingConfig(thinking_level="low"),
                max_output_tokens=max_tokens,
            ),
        )
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"모델 호출 오류: {e}") from e

    parts = resp.candidates[0].content.parts or []
    message = {"role": "model", "content": [_part_to_dict(p) for p in parts]}
    fn = next((p.function_call for p in parts if p.function_call is not None), None)
    # 이 API는 호출 id가 없어서 도구 이름을 id로 쓴다(결과를 돌려줄 때 이름으로 짝짓는다).
    call = ToolCall(id=fn.name, name=fn.name, args=dict(fn.args or {})) if fn is not None else None
    return Turn(message=message, text=_answer_text(parts), call=call)


def tool_result_message(call_id: str, text: str, is_error: bool) -> dict[str, Any]:
    # 이 API는 role="tool"을 안 받아서(400) user role에 function_response part를 담아 보낸다.
    return {
        "role": "user",
        "content": [{"function_response": {"name": call_id, "response": {"result": text, "is_error": is_error}}}],
    }
