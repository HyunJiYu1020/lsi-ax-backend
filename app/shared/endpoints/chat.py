"""담당자용 플로팅 채팅창이 쓰는 엔드포인트. mcp_server.py의 MCPServer 인스턴스를
그대로 in-process로 재사용한다(스키마 재정의·서브프로세스 없이 mcp.list_tools()/call_tool() 직접 호출).
읽기 도구(list_*, get_*)는 바로 실행하고, 쓰기 도구(upsert_*, record_*, update_*, delete_*)는
/chat/confirm으로 사람이 승인해야 실행된다.

공급자는 요청 바디의 provider 필드로 고른다(생략 시 settings.chat_provider)."""

import base64
import json
import re
from typing import Any

# 쓰지 않는 공급자 — 되살릴 때 같이 푼다.
# import anthropic
import httpx
from fastapi import APIRouter, Depends, HTTPException
from google import genai
from google.genai import types as genai_types
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.shared.core import anomaly
from app.shared.core.chat_prompts import build_system_prompt, screen_tools
from app.shared.core.config import settings
from app.shared.core.guidelines import (
    APPLIES_TO,
    SCOPE_LABELS,
    current_guideline,
    duplicate_hint,
    guidelines_text,
    same_topic_elsewhere,
    same_topic_hint,
    scope_label,
    similar_guidelines,
)
from app.accounts.overseas.cost_groups import GROUP_CALC, resolve_leaves
from app.accounts.overseas.schemas import AnomalyRuleIn
from app.accounts.overseas.services import anomaly_rules
from app.accounts.overseas.services.aggregate import NO_ANCHOR
from app.mcp_server import ANCHOR_KEYS, ANCHOR_REF_ONLY, CATEGORY_LABELS, mcp

router = APIRouter()

READ_PREFIXES = ("list_", "get_")
# list_*/get_* 패턴을 안 따르지만 저장된 데이터를 바꾸지 않는 도구 — 계산 · 보기 전환 · 번역 ·
# 후보 조회 · 미리 채우기라 승인 팝업 없이 바로 실행한다(매번 승인을 받으면 흐름이 끊긴다).
SAFE_NON_PREFIXED_TOOLS = {
    "calculate", "combine_series", "set_display_unit", "translate_reasons", "match_row_labels",
    "set_variance_filter",
    "pin_fx_currency",
    "set_row_visibility",
    "scan_anomalies",
    # 입력칸에 값을 채워 둘 뿐이고 창의 [저장]이 승인이다.
    "stage_scenario_edit",
}
# 데이터를 지우는 도구 — 되돌릴 방법이 없어서 쓰기 승인 위에 "정말 지울까요?"를 한 번 더 받는다.
DESTRUCTIVE_PREFIXES = ("delete_",)
MAX_TURNS = 10  # 도구 호출 연쇄의 무한 루프 방지 상한. 모자라면 못 구했다고 답하게 프롬프트로 막는다.


class ChatMessage(BaseModel):
    role: str  # "user" | "assistant" | "tool"
    content: Any  # 공급자별 메시지 포맷 그대로 왕복


class PendingTool(BaseModel):
    tool_use_id: str
    name: str
    input: dict[str, Any]
    # True면 프런트가 승인 시 "정말 삭제하시겠습니까?"를 한 번 더 묻는다. 판단은 서버 한 곳에서 한다.
    destructive: bool = False


class ChatRequest(BaseModel):
    messages: list[ChatMessage]
    context: dict[str, Any] = {}
    provider: str | None = None  # 생략 시 settings.chat_provider


class ChatResponse(BaseModel):
    messages: list[ChatMessage]  # 누적 대화 — 프런트가 다음 요청에 그대로 되돌려준다
    reply: str | None = None
    pending: PendingTool | None = None


class ConfirmRequest(BaseModel):
    messages: list[ChatMessage]
    pending: PendingTool
    approved: bool
    context: dict[str, Any] = {}
    provider: str | None = None


class ProviderInfo(BaseModel):
    default: str
    # anthropic_available: bool
    # ollama_available: bool
    gemini_available: bool


# dry_run=true면 저장 없이 미리보기만 돌려주는 도구들. 미리보기는 바로 실행하고 실제 실행만 승인받는다
# (안 그러면 두 번 승인하게 된다).
DRY_RUN_TOOLS = {"merge_rows"}


def _is_write_tool(name: str, args: dict[str, Any] | None = None) -> bool:
    if name in DRY_RUN_TOOLS and (args or {}).get("dry_run"):
        return False
    return not name.startswith(READ_PREFIXES) and name not in SAFE_NON_PREFIXED_TOOLS


def _is_destructive_tool(name: str) -> bool:
    return name.startswith(DESTRUCTIVE_PREFIXES)


_tools_cache: list[Any] | None = None


async def _mcp_tools() -> list[Any]:
    # 도구 목록은 프로세스 생애 동안 안 바뀌어서 한 번만 캐시한다.
    global _tools_cache
    if _tools_cache is None:
        _tools_cache = await mcp.list_tools()
    return _tools_cache


async def _screen_mcp_tools(context: dict[str, Any]) -> list[Any]:
    """지금 화면에서 쓰는 도구만 준다(chat_prompts.screen_tools). 화면을 가릴 수 없으면 전부."""
    allowed = screen_tools(context)
    tools = await _mcp_tools()
    return tools if allowed is None else [t for t in tools if t.name in allowed]


def _off_screen_hint(name: str, context: dict[str, Any]) -> str | None:
    """이 화면에 주지 않은 도구를 부르면 실행하지 않는다.

    대화 기록에 남은 다른 화면 도구를 다시 부르면 사용자가 보지 않는 화면의 값을 바꾸게 된다."""
    allowed = screen_tools(context)
    if allowed is None or name in allowed:
        return None
    return (
        f"도구 실행 실패: '{name}'는 지금 화면에서 쓰는 도구가 아니다. 재시도하지 말고, 시스템 프롬프트의 화면 안내에서 "
        "이 일을 하는 화면을 골라 그 화면으로 가서 다시 요청해 달라고 사용자에게 안내해라."
    )


# 화면 상태(cur/prev/prior/plan) → 도구의 version_type(forecast/actual)은 프론트(agChatCtx)가
# 미리 계산해 context로 넣어준다. plan은 도구가 다루지 못해 매핑하지 않는다.
# 시스템 프롬프트는 app/shared/core/chat_prompts.py가 조립한다.


def _parse_concat_json(text: str) -> list[Any]:
    """도구 결과를 이어붙인 "{...}{...}"(구분자 없는 JSON 객체 여러 개)를 읽는다."""
    decoder, items, idx, text = json.JSONDecoder(), [], 0, text.strip()
    while idx < len(text):
        obj, idx = decoder.raw_decode(text, idx)
        items.append(obj)
        while idx < len(text) and text[idx] in " \t\n\r":
            idx += 1
    return items


async def _lab_mismatch_hint(args: dict[str, Any], context: dict[str, Any]) -> str | None:
    """lab_pk로 조회했는데 결과가 비었고, 그 lab_pk가 화면에 떠 있는 연구소(lab_code)와 완전히 다른
    연구소를 가리킬 때 참고 문구를 만든다(list_labs로 확인한 사실이라 코드로 고정한다)."""
    lab_pk = args.get("lab_pk")
    ctx_lab_pk = context.get("lab_pk")
    if not lab_pk or not ctx_lab_pk or lab_pk == ctx_lab_pk:
        return None
    lab_code, ctx_lab_code = str(lab_pk).split(":")[0], str(ctx_lab_pk).split(":")[0]
    if lab_code == ctx_lab_code:
        return None  # 같은 연구소의 다른 파트(SARC:CPU vs SARC:GPU)는 사용자가 명시적으로 고른 것 — 정상
    try:
        labs_result = await mcp.call_tool("list_labs", {})
        labs = _parse_concat_json("".join(c.text for c in labs_result.content if hasattr(c, "text")))
    except Exception:
        return None
    if not any(lab.get("lab_code") == lab_code for lab in labs):
        return None  # 존재하지 않는 코드는 _check_lab_pk가 이미 400으로 걸러낸다
    ctx_candidates = sorted({lab["pk"] for lab in labs if lab.get("lab_code") == ctx_lab_code})
    return (
        f"[시스템 참고] 화면은 '{ctx_lab_pk}'인데, 방금 조회한 '{lab_pk}'는 전혀 다른 연구소이고 "
        f"결과가 비어 있다. 비슷한 이름의 다른 연구소를 착각했을 가능성이 높으니, 그냥 '없다'고만 "
        f"답하지 말고 화면과 다르다는 점을 짚어서 되물어라. 화면 연구소('{ctx_lab_code}')의 실제 "
        f"하위 후보: {', '.join(ctx_candidates)}."
    )


# 파생 행/열(다른 항목을 계산해 만든 값)을 추가하는 도구들 — '집계' 탭에서만 허용한다.
_DERIVED_ADD_TOOLS = {"upsert_extra_row": "행", "upsert_extra_col": "열"}
# 행·열을 지우는 도구들 — 서버의 단계 검사에 필요한 현재 단계는 context에 있다(_inject_step).
_STEP_SCOPED_DELETE_TOOLS = {"delete_extra_row", "delete_extra_col"}


def _derived_row_block_hint(name: str, args: dict[str, Any], context: dict[str, Any]) -> str | None:
    """파생 행/열(is_derived=True)은 '집계' 탭을 보고 있을 때만 허용한다. 지금 탭은
    context['step']에만 있어서 이 판정은 여기서 한다."""
    what = _DERIVED_ADD_TOOLS.get(name)
    if what is None or not args.get("is_derived"):
        return None
    if context.get("step") == "집계":
        return None
    return (
        f"도구 실행 실패: 지금 화면 탭은 '{context.get('step') or '알 수 없음'}'이다. 다른 항목을 "
        f"계산해 만든 파생 {what}은 '집계' 탭을 보고 있을 때만 추가할 수 있다. 재시도하지 "
        "말고, '집계' 탭으로 이동한 뒤 다시 요청해달라고 사용자에게 설명해라."
    )


def _anchor_missing_hint(name: str, args: dict[str, Any]) -> str | None:
    """원시 추가 행을 "어느 항목 아래"인지 정하지 않고 만들려 할 때 막는다.

    anchor_key를 비우면 표에서는 맨 끝에 붙지만 집계에서는 기타경비로 합산돼 자리가 조용히 틀린다.
    행이 어디 붙었는지 볼 수 없는 챗봇 경로에서만 위치를 먼저 받는다. 파생 행은 합계에 안 더해져 뺀다."""
    if name != "upsert_extra_row" or args.get("is_derived"):
        return None
    if str(args.get("anchor_key") or "").strip():
        return None
    return (
        "도구 실행 실패: 추가 행을 어느 항목 아래에 넣을지(anchor_key) 정하지 않았다. 비워 두면 표 "
        "맨 끝에 붙지만 집계에서는 기타경비로 합산되는데, 사용자는 그걸 모른 채 자기가 말한 자리에 "
        "들어간 줄 안다. 재시도하지 말고 사용자에게 어디에 넣을지 먼저 물어라 — 행 이름으로 보아 "
        f"어울리는 후보를 두셋 짚어서 함께 제시해라. 유효값: {ANCHOR_KEYS}.\n"
        f"{ANCHOR_REF_ONLY}는 집계표의 참고 행이다 — 이미 다른 분류에 잡힌 금액을 다른 각도로 묶어 "
        "보여주는 줄이라 개발비 합계에 안 올라간다. 그래서 여기에 붙인 행은 그 줄 합계에는 잡히지만 "
        "개발비 합계에는 안 들어간다. 이 자리를 후보로 제시할 때 그 사실을 같이 말해라 — 개발비 "
        "합계에도 잡혀야 하는 금액이면 실제 비용 분류(전산비 등)를 골라야 한다.\n"
        "사용자가 '아무 데나'·'맨 끝에'라고 답하면 그때 anchor_key='misc'(기타경비)로 넣고, "
        "집계에서 기타경비로 잡힌다는 점을 같이 알려라. 어느 중분류에도 넣지 않고 개발비 바로 "
        "아래에 두길 원하면 anchor_key='A'(개발비)다 — 그러면 총계에는 들어가고 중분류에는 안 든다.\n"
        f"사용자가 '어느 합계에도 넣지 마라'·'참고로만 둬라'라고 하면 anchor_key='{NO_ANCHOR}'다 — "
        "표에는 '참고'로 그려지고 개발비 합계에도, 어느 소계에도 안 들어간다. 금액이 합계에서 빠지는 "
        "자리라 사용자가 그렇게 말했을 때만 쓰고, 넣을 때 '이 행은 어느 합계에도 안 잡힌다'고 알려라."
    )


def _guideline_dup_hint(name: str, args: dict[str, Any], db: Session) -> str | None:
    """뜻이 겹치는 지침이 이미 있으면 **승인 카드를 띄우기 전에** 되묻게 한다.

    PUT /guidelines의 409는 승인 뒤에 걸려 두 번 승인하게 되므로 여기서 먼저 묻는다(409는 다른 경로의
    backstop). confirm_new_topic이 켜져 있으면 사용자가 답한 뒤라 통과시킨다."""
    if name != "upsert_guideline" or args.get("confirm_new_topic"):
        return None
    topic, text = str(args.get("topic") or "").strip(), str(args.get("text") or "").strip()
    if not topic or not text:
        return None  # 빈 입력은 엔드포인트가 400으로 거른다
    account_key, applies_to = str(args.get("account_key") or ""), str(args.get("applies_to") or "all")
    if applies_to not in APPLIES_TO:
        return None
    if current_guideline(db, account_key, applies_to, topic) is None:
        elsewhere = same_topic_elsewhere(db, account_key, applies_to, topic)
        if elsewhere:
            return same_topic_hint(elsewhere, topic)
    dups = similar_guidelines(db, account_key, applies_to, topic, text)
    if not dups:
        return None
    # 같은 주제로 들어온 건 교체라 중복이 아니다 — similar_guidelines가 이미 빼고 준다.
    return duplicate_hint(dups, topic)


def _guideline_write_note(name: str, args: dict[str, Any], db: Session | None) -> str | None:
    """같은 주제의 지침을 바꾸는 승인 카드에는 기존 문장과 바뀔 문장을 서버가 직접 적는다
    (모델 설명에 기존 문장이 빠지면 무엇이 사라지는지 모른 채 승인한다)."""
    if name != "upsert_guideline" or db is None:
        return None
    topic, text = str(args.get("topic") or "").strip(), str(args.get("text") or "").strip()
    prev = current_guideline(db, str(args.get("account_key") or ""), str(args.get("applies_to") or "all"), topic)
    if prev is None or prev.text == text:
        return None
    return (
        f"업무 지침 [{topic}]을 바꿉니다 — {scope_label(prev)}. "
        f"지금: \"{prev.text}\" → 바뀔 문장: \"{text}\". 승인하면 다음 요청부터 바뀐 지침이 적용됩니다."
    )


# 금액을 저장하는 도구 — 이 도구들의 category_key는 **저장되는 리프 계정**이어야 한다.
_AMOUNT_TOOLS = {"upsert_cost_entry"}


def _group_category_hint(name: str, args: dict[str, Any]) -> str | None:
    """계산되는 상위 분류(인건비·개발비 등)에 금액을 꽂으려 할 때 막는다.

    상위 분류는 리프 합으로 그려서, 거기 저장한 값은 안 보이거나 두 번 세어진다. 모델이 가끔만
    되묻기 때문에 프롬프트가 아니라 코드로 막는다.
    """
    if name not in _AMOUNT_TOOLS:
        return None
    key = str(args.get("category_key") or "").strip()
    if key not in GROUP_CALC:
        return None
    leaves = " · ".join(f"{k}({CATEGORY_LABELS.get(k, k)})" for k in resolve_leaves(key))
    return (
        f"도구 실행 실패: '{CATEGORY_LABELS.get(key, key)}'({key})는 하위 항목을 더해 만드는 "
        f"분류라서 금액을 직접 저장할 수 없다. 재시도하지 말고 사용자에게 어느 항목에 넣을지 "
        f"물어라 — 하위 항목: {leaves}. 사용자가 말한 금액을 그 항목에 넣으면 분류 금액은 "
        "자동으로 따라 올라간다는 점도 같이 알려라."
    )


def _stage_group_row_hint(name: str, args: dict[str, Any]) -> str | None:
    """시나리오 [수정] 칸을 소계 줄(인건비 · 개발비 등)에 채우려 할 때 도구를 부르기 전에 돌려보낸다.

    소계인지는 계정 구조만 보면 알 수 있어 API 호출 전에 가른다. 하위 항목이 하나뿐인 소계는 거르지 않는다."""
    if name != "stage_scenario_edit":
        return None
    row = "".join(str(args.get("row") or "").split()).lower()
    for key in GROUP_CALC:
        label = "".join(str(CATEGORY_LABELS.get(key, "")).split()).lower()
        leaves = resolve_leaves(key)
        if row in (key.lower(), label) and len(leaves) > 1:
            names = " · ".join(CATEGORY_LABELS.get(k, k) for k in leaves)
            return (
                f"도구 실행 실패: '{CATEGORY_LABELS.get(key, key)}'는 하위 항목을 더해 만드는 소계 줄이라 "
                f"고칠 수 없다. 재시도하지 말고 사용자에게 어느 항목에 넣을지 물어라 — 하위 항목: {names}. "
                "그 항목을 고치면 소계는 자동으로 따라 바뀐다는 점도 같이 알려라."
            )
    return None


def _screen_write_hint(name: str, context: dict[str, Any]) -> str | None:
    """금액을 바꾸는 도구는 사용자가 보고 있는 화면을 따른다.

    - 기준정보 › CP 계약 탭: CP 계약 금액(update_cp_contract_amount)만 고친다.
    - 취합: 지금 고른 시나리오의 칸을 고친다(stage_scenario_edit). 원본은 고치지 않는다.
    그래서 원본 값을 바로 쓰는 upsert_cost_entry는 어느 화면에서도 쓰지 않는다."""
    if name == "update_cp_contract_amount" and context.get("ref_tab") != "CP 계약":
        return (
            "도구 실행 실패: CP 계약 금액은 기준정보 › CP 계약 화면을 보고 있을 때만 고친다. 지금 화면은 "
            f"'{context.get('ref_tab') or context.get('step') or '알 수 없음'}'이다. 재시도하지 마라. 취합 화면에서 CP 연구소 "
            "비용 칸을 바꾸려는 것이면 stage_scenario_edit를 써라. 계약 자체를 바꾸려는 것이면 기준정보 › CP 계약 "
            "화면으로 가서 다시 요청해 달라고 안내해라."
        )
    if name == "upsert_cost_entry":
        return (
            "도구 실행 실패: 원본(연구소가 올린 값)은 고치지 않는다. 취합 화면에서 금액을 바꾸는 요청은 "
            "stage_scenario_edit로 지금 고른 시나리오 표의 [수정] 모드 입력칸에 채워라 — 시나리오를 고르지 않았으면 "
            "시나리오를 고르라고 안내해라."
        )
    return None


def _stage_block_hint(context: dict[str, Any]) -> str | None:
    """stage_scenario_edit는 취합 · 집계 화면에서 시나리오를 고른 상태에서만 쓴다.

    집계에서는 어느 탭을 보든 고치는 대상은 연구소별 계정 값이다(나머지 표는 거기서 계산된다)."""
    step = context.get("step")
    if context.get("key") != "overseas" or context.get("ref_tab") or step not in ("취합", "집계"):
        where = context.get("ref_tab") or step or context.get("menu") or "알 수 없음"
        return (
            f"도구 실행 실패: 지금 화면은 '{where}'이다. 비용 칸은 해외연구소 취합 · 집계 화면에서만 "
            "고친다. 재시도하지 말고 그 화면으로 가서 다시 요청해 달라고 안내해라."
        )
    if not context.get("scenario_code"):
        return (
            "도구 실행 실패: 지금 원본을 보고 있다 — 원본은 고치지 않는다. 재시도하지 말고, 위 시나리오 칩에서 "
            "시나리오를 고르거나(없으면 [＋ 새 시나리오]로 만든 뒤) 다시 요청해 달라고 안내해라."
        )
    return None


def _inject_scenario(name: str, args: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    """stage_scenario_edit의 기준월 · 속보/실적 · 시나리오는 화면이 보낸 값으로 채운다 — 모델이 고르면
    다른 달이나 다른 시나리오의 창을 열 수 있다. 연구소는 모델이 말한 게 없을 때만 지금 보는 연구소로."""
    if name != "stage_scenario_edit":
        return args
    out = {
        **args,
        "yyyymm": context.get("yyyymm_api"),
        "version_type": context.get("version_type"),
        "scenario_code": context.get("scenario_code") or None,
    }
    # 집계 표는 전체 연구소 합이라 "지금 연구소"가 없다 — 그때는 모델이 연구소를 받아 와야 한다.
    if not out.get("lab_pk") and context.get("step") == "취합":
        out["lab_pk"] = context.get("lab_pk")
    return out


def _anomaly_empty_hint(name: str, args: dict[str, Any]) -> str | None:
    """검증 항목 저장인데 바꿀 내용이 하나도 없는 호출을 승인 전에 돌려보낸다(효과 없는 줄만 생기고
    사용자는 꺼졌다고 믿는다)."""
    if name != "set_anomaly_rule" or args.get("reset"):
        return None
    if any(args.get(k) is not None for k in ("pct", "amount", "ratio", "enabled", "label")):
        return None
    return (
        "set_anomaly_rule에 바꿀 내용이 없다 — 이대로 저장하면 아무것도 달라지지 않는다. '안 알려줘도 돼' · '빼줘' · "
        "'검사하지 마'는 enabled=false를, '다시 알려줘'는 enabled=true를, 기준을 달리하려면 pct · amount · ratio를 넣어 "
        "다시 불러라. 사용자의 말로 어느 쪽인지 알 수 없으면 추측하지 말고 되물어라."
    )


def _anomaly_target_hint(name: str, args: dict[str, Any]) -> str | None:
    """그 검사가 걸 수 없는 대상을 승인 전에 돌려보낸다(저장 단계 거절은 이미 승인한 뒤다)."""
    if name != "set_anomaly_rule":
        return None
    key = anomaly.RULE_ALIASES.get(str(args.get("rule_key") or "").strip(), str(args.get("rule_key") or "").strip())
    cat, col = str(args.get("category_key") or "").strip(), str(args.get("col_key") or "").strip()
    if key not in anomaly.RULE_SCOPE or not (cat or col):
        return None
    try:
        anomaly_rules.check_target(key, cat, col)
    except HTTPException as e:
        return f"{e.detail} 저장하지 말고 사용자에게 그대로 알린 뒤, 걸 수 있는 대상으로 바꿀지 전체 기준을 바꿀지 물어라."
    return None


# 사용자가 말한 기간 → 양식 열 자리. "12월" · "3분기" · "연간".
_PERIOD_WORDS = (
    (re.compile(r"(?<!\d)(1[0-2]|[1-9])\s*월"), lambda m: f"m{m.group(1)}"),
    (re.compile(r"(?<!\d)([1-4])\s*분기|(?<![A-Za-z0-9])[Qq]([1-4])(?!\d)|(?<!\d)([1-4])[Qq](?![A-Za-z])"),
     lambda m: "q" + next(g for g in m.groups() if g)),
    (re.compile(r"연간"), lambda m: "y"),
)


def _anomaly_period_hint(name: str, args: dict[str, Any]) -> str | None:
    """사용자가 특정 기간(12월 · 3분기 · 연간)을 말했는데 그 열을 빼고 온 검증 항목 저장을 승인 전에 돌려보낸다.
    열이 빠지면 시트 전체 기준이 바뀐다. 사용자의 말은 note로 온다."""
    if name != "set_anomaly_rule" or (args.get("col_key") or "").strip():
        return None
    said = str(args.get("note") or "")
    col = next((to(m) for rx, to in _PERIOD_WORDS for m in [rx.search(said)] if m), None)
    if col is None:
        return None
    key = anomaly.RULE_ALIASES.get(str(args.get("rule_key") or "").strip(), str(args.get("rule_key") or "").strip())
    if key not in anomaly.RULE_SCOPE:
        return None
    label, period = anomaly.DEFAULTS[key]["label"], anomaly.COL_LABELS[col]
    if col in anomaly.RULE_SCOPE[key][1]:
        return (
            f"사용자는 '{period}'을(를) 말했는데 col_key가 없다 — 이대로면 {period}만이 아니라 '{label}' 전체 기준이 바뀐다. "
            f"{period}에만 걸려면 col_key={col}을 넣어 다시 불러라. 전체를 바꾸려는 뜻인지 분명하지 않으면 되물어라."
        )
    return (
        f"'{label}'은(는) {period} 열에만 따로 걸 수 없는 검사다 — 이대로 저장하면 전체 기준이 바뀐다. 저장하지 말고, "
        f"{period}에만은 걸 수 없다고 알린 뒤 전체 기준을 바꿀지 사용자에게 물어라."
    )


def _write_block_hint(
    name: str, args: dict[str, Any], context: dict[str, Any], db: Session
) -> str | None:
    """쓰기 도구를 실행하기 전에 서버가 막아야 하는 것 전부. 하나라도 걸리면 그 사유를 돌려준다.

    공급자별 턴 루프가 각자 호출하므로 입구를 하나로 모은다."""
    return (
        _screen_write_hint(name, context)
        or _derived_row_block_hint(name, args, context)
        or _anchor_missing_hint(name, args)
        or _group_category_hint(name, args)
        or _guideline_dup_hint(name, args, db)
        or _anomaly_empty_hint(name, args)
        or _anomaly_period_hint(name, args)
        or _anomaly_target_hint(name, args)
    )


# 집계의 파생 행/열이 붙는 범위 — 연구소 하나가 아니라 "전체 연구소 합산"이다
# (overseas.py의 ALL_SCOPE와 같은 값이어야 한다).
ALL_SCOPE = "ALL"


def _force_all_scope(name: str, args: dict[str, Any]) -> dict[str, Any]:
    """파생 행/열의 lab_pk를 전체 합산 범위로 강제한다.

    연구소 하나에 붙인 파생 행은 화면 어디에도 안 나타난다(집계는 전체 합산만, 취합은 파생 행을 거른다)."""
    if name not in _DERIVED_ADD_TOOLS or not args.get("is_derived"):
        return args
    return {**args, "lab_pk": ALL_SCOPE}


def _inject_step(name: str, args: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    """삭제 도구에 현재 화면 단계(context['step'])를 끼워 넣는다 — 모델이 채우면 틀릴 수 있다."""
    if name not in _STEP_SCOPED_DELETE_TOOLS:
        return args
    step = context.get("step")
    return {**args, "step": step} if step else args


def _is_empty_list_result(text: str) -> bool:
    # 빈 리스트는 content 파트가 없어 빈 문자열로 온다. "[]"도 같이 받아준다.
    if text.strip() == "":
        return True
    try:
        return json.loads(text) == []
    except ValueError:
        return False


# 금액을 받는 쓰기 도구의 금액 인자. upsert_cost_extra의 value는 제외한다(추가 열은 금액이 아닐 수
# 있는 자유 칸이고 화면도 환산 없이 쓴다).
_USD_AMOUNT_ARGS = {"upsert_cost_entry": ("amount",), "upsert_extra_row": ("v",)}


def _to_stored_dollar(name: str, args: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    """사용자가 화면에서 읽은 단위로 말한 금액을 저장 단위($)로 환산한다. 화면 기본은 K$라 ×1000이고,
    "$로 보여줘" 상태($ 모드)면 화면 숫자가 이미 $라서 그대로 둔다.

    모델은 환산을 자주 틀려서 프롬프트는 '말한 숫자를 그대로 넣어라'로 두고 환산은 여기서만 한다."""
    if context.get("usd_unit") == "dollar":
        return args
    keys = _USD_AMOUNT_ARGS.get(name)
    if not keys:
        return args
    out = dict(args)
    for k in keys:
        v = out.get(k)
        if isinstance(v, list):
            out[k] = [(x * 1000 if isinstance(x, (int, float)) else x) for x in v]
        elif isinstance(v, (int, float)):
            out[k] = v * 1000
    return out


async def _tool_result_text(name: str, args: dict[str, Any], context: dict[str, Any]) -> tuple[str, bool]:
    if name == "stage_scenario_edit":
        hint = _stage_block_hint(context) or _stage_group_row_hint(name, args)
        if hint:
            return hint, True
    args = _inject_scenario(name, args, context)
    args = _force_all_scope(name, _to_stored_dollar(name, _inject_step(name, args, context), context))
    try:
        result = await mcp.call_tool(name, args)
    except Exception as exc:
        # 도구 안의 REST 호출이 400 등을 내면 여기서 잡아야 채팅 요청 전체가 500으로 죽지 않는다.
        # 모델이 고쳐 재시도하도록 is_error 결과로 돌려준다.
        cause = exc.__cause__ or exc
        if isinstance(cause, httpx.HTTPStatusError):
            detail = cause.response.text
            try:
                detail = cause.response.json().get("detail", detail)
            except ValueError:
                pass
            return f"도구 실행 실패 ({cause.response.status_code}): {detail}", True
        return f"도구 실행 중 오류: {cause}", True
    text = "".join(c.text for c in result.content if hasattr(c, "text"))
    if name.startswith("list_") and "lab_pk" in args and _is_empty_list_result(text):
        hint = await _lab_mismatch_hint(args, context)
        if hint:
            text = f"{text}\n\n{hint}"
    return text, bool(result.is_error)


# 쓰기 도구가 화면 코드(cur/prev/prior/plan)와 API 코드(forecast/actual)를 섞어 써서 둘 다 라벨을 붙인다.
_VERSION_LABELS = {"forecast": "속보", "actual": "실적", "cur": "당월 속보", "prev": "전실행", "prior": "전년 실적", "plan": "경영계획"}
_MATCH_FIELDS = {
    "vendor": "거래처", "text": "적요", "cost_center": "코스트센터",
    "project": "과제코드", "assignment": "지정(Assignment)",
}


def _anomaly_write_note(name: str, args: dict[str, Any], db: Session | None) -> str | None:
    """검증 항목 쓰기(추가 · 변경 · 삭제)의 승인 문장. 무엇이 바뀌는지는 DB를 봐야 알아서 모델 문장보다
    이쪽을 쓴다. 문장을 못 만들면 None."""
    if db is None:
        return None
    try:
        if name == "set_anomaly_rule":
            return anomaly_rules.change_note(
                db, AnomalyRuleIn(**{k: v for k, v in args.items() if k in AnomalyRuleIn.model_fields and v is not None})
            )
        if name == "delete_anomaly_rule_target":
            return anomaly_rules.delete_note(db, int(args["rule_id"]))
    except (KeyError, TypeError, ValueError):
        # 인자를 읽을 수 없는 호출이다 — 실행하면 서버가 사유와 함께 거절한다.
        return None
    return None


def _default_write_note(name: str, args: dict[str, Any]) -> str | None:
    """모델이 쓰기 도구 호출에 설명 문장을 빼먹었을 때 도구 이름·인자로 만드는 대체 문장
    (내용 없는 승인 버튼만 보이지 않게)."""
    g = args.get
    # 값 도구는 version_type(forecast|actual), 시트 행 도구는 version(cur|prev|prior|plan 자리)을 받는다.
    v = _VERSION_LABELS.get(g("version_type") or g("version"), g("version_type") or g("version"))
    if name == "upsert_cost_entry":
        category = CATEGORY_LABELS.get(g("category_key"), g("category_key"))
        return f"{g('lab_pk')} 연구소의 {v} 기준({g('yyyymm')}) {category} 항목 {g('month')}월 금액을 {g('amount')}로 변경합니다."
    if name == "upsert_extra_row":
        anchor = CATEGORY_LABELS.get(g("anchor_key"), g("anchor_key"))
        where = f" ('{anchor}' 아래)" if g("anchor_key") else ""
        if g("is_derived"):
            # 파생 행은 계산식을 저장하므로 무엇으로 계산하는지 한글명으로 보여준다.
            formula = g("formula") or {}
            materials = " · ".join(CATEGORY_LABELS.get(k, k) for k in formula.get("operands", []))
            how = "합계" if formula.get("op") == "sum_elementwise" else "나눈 값"
            return (
                f"전체 연구소 합산 기준 {v}({g('yyyymm')})에 '{g('label')}' 행을 추가합니다{where} — "
                f"{materials}을(를) 월별로 {how}으로 계산합니다(원본이 바뀌면 자동으로 다시 계산됩니다)."
            )
        return f"{g('lab_pk')} 연구소의 {v} 기준({g('yyyymm')})에 '{g('label')}' 행을 추가/수정합니다{where}."
    if name == "upsert_extra_col":
        if g("is_derived"):
            formula = g("formula") or {}
            months = formula.get("months", [])
            how = "합계" if formula.get("op") == "sum_months" else "평균"
            when = "+".join(f"{m}월" for m in months)
            return (
                f"전체 연구소 합산 기준 {v}({g('yyyymm')})에 '{g('label')}' 열을 추가합니다 — "
                f"각 행의 {when}을 {how}으로 계산합니다(원본이 바뀌면 자동으로 다시 계산됩니다)."
            )
        return f"{g('lab_pk')} 연구소의 {v} 기준({g('yyyymm')})에 '{g('label')}' 열을 추가합니다."
    if name == "delete_extra_row":
        return f"{g('lab_pk')} 연구소의 {v} 기준({g('yyyymm')}) 추가 행을 삭제합니다."
    if name == "upsert_cost_extra":
        return f"{g('lab_pk')} 연구소의 {v} 기준({g('yyyymm')})에 '{g('label')}' 열을 추가/수정합니다."
    if name == "delete_extra_col":
        return f"{g('lab_pk')} 연구소의 {v} 기준({g('yyyymm')}) '{g('label')}' 열을 삭제합니다."
    if name == "upsert_variance_reason":
        category = CATEGORY_LABELS.get(g("category_key"), g("category_key"))
        # 경영계획 사유는 차수마다 따로 저장된다 — 어느 차수에 쓰는지 밝혀야 다른 차수 사유로 오해하지 않는다.
        where = f"{int(g('yyyymm') or 0) // 100}년 경영계획 {g('version_code')} " if g("version_type") == "plan" else ""
        return f"{where}{g('lab_scope')}의 {category} 증감사유를 저장합니다: \"{g('reason_text')}\""
    if name == "upsert_sheet_row":
        return f"{g('lab_pk')} 연구소의 {v} 기준 시트 행을 추가/수정합니다."
    if name == "delete_sheet_row":
        return f"{g('lab_pk')} 연구소의 {v} 기준 시트 행을 삭제합니다."
    if name == "save_overseas_category":
        label = lambda k: "최상위(참고 행)" if not k else CATEGORY_LABELS.get(k, k)
        who = g("name") or CATEGORY_LABELS.get(g("code"), g("code"))
        if g("is_new"):
            return f"해외연구소 비용 계정 '{who}'({g('code')})를 {label(g('parent_code'))} 밑에 새로 만듭니다 — 지금 편성 중인 달부터 모든 연구소 양식에 들어갑니다."
        parts = []
        if g("to_top") or g("parent_code"):
            parts.append(f"상위 계정을 {label(None if g('to_top') else g('parent_code'))}(으)로 바꿉니다 — 지금 편성 중인 달부터 모든 연구소에 적용, 지난달 계층 · 소계는 그대로")
        if g("name"):
            parts.append(f"이름을 '{g('name')}'(으)로")
        if g("description"):
            parts.append(f"영문명을 '{g('description')}'(으)로")
        if g("is_active") is not None:
            parts.append("사용" if g("is_active") else "사용 중지(저장된 금액은 남음)")
        return f"해외연구소 비용 계정 '{who}': " + " · ".join(parts or ["변경 없음"])
    if name == "set_overseas_sheet":
        sheet = {"cost": "비용", "variance": "증감분석", "vendor": "외주용역비 내역"}.get(g("sheet"), g("sheet"))
        parts = []
        if g("sheet_name"):
            parts.append(f"시트명을 '{g('sheet_name')}'(으)로")
        if g("is_active") is not None:
            parts.append("양식에 다시 넣음" if g("is_active") else "사용 안 함(양식 · 업로드 현황에서만 빠지고 올린 값은 남음)")
        return f"업로드 양식 {sheet} 시트: " + " · ".join(parts or ["변경 없음"]) + " — 다음에 받는 양식부터 반영됩니다."
    if name == "save_extra_sheet":
        what = "만듭니다" if g("sheet_id") is None else "고칩니다"
        cols = " · ".join(g("columns") or [])
        return f"추가 시트 '{g('sheet_name')}'를 {what} — 머리글: {cols}. 지금 편성 중인 달 양식부터 적용됩니다."
    if name == "delete_extra_sheet":
        return f"추가 시트(id {g('sheet_id')})를 지금 편성 중인 달 양식부터 뺍니다. 지난달 양식 · 이미 올린 값은 남습니다."
    if name in ("upsert_form_col", "set_form_col_order", "delete_form_col"):
        sh = {"cost": "비용", "rsn": "증감분석", "outs": "외주용역"}.get(g("sheet") or "cost", g("sheet"))
    if name == "upsert_form_col":
        if g("rename_from"):
            return f"{sh} 시트 양식 열 '{g('rename_from')}' 이름을 '{g('label')}'(으)로 바꿉니다 — 그 열이 붙는 모든 달 양식에 적용, 이미 올린 값은 옛 이름 열로 남습니다."
        where = "모든 비용 · 파트 시트에 붙습니다" if sh == "비용" else f"{sh} 시트에 붙습니다"
        return f"{sh} 시트 양식에 '{g('label')}' 열을 맨 뒤에 붙입니다 — 지금 편성 중인 달 양식부터, {where}."
    if name == "set_form_col_order":
        return f"{sh} 시트 양식 열 순서를 " + " → ".join(g("labels") or []) + " 로 바꿉니다 — 그 열이 붙는 모든 달 양식에 적용됩니다."
    if name == "delete_form_col":
        return f"{sh} 시트 양식 열 '{g('label')}'을(를) 지금 편성 중인 달 양식부터 뺍니다. 지난달 양식 · 이미 올린 값은 남습니다."
    if name == "upsert_outs_row":
        what = " · ".join(x for x in (g("category"), g("project"), g("company"), g("description")) if x)
        if g("row_id") is not None:
            return f"외주용역 시트 양식 줄(id {g('row_id')})을 '{what}'(으)로 고칩니다 — 그 줄이 붙는 모든 달 양식에 적용됩니다."
        return f"외주용역 시트 양식 Total 줄 위에 '{what}' 줄을 붙입니다 — 지금 편성 중인 달 양식부터 적용됩니다."
    if name == "delete_outs_row":
        return f"외주용역 시트 양식 줄(id {g('row_id')})을 지금 편성 중인 달 양식부터 뺍니다. 지난달 양식은 남습니다."
    if name == "delete_lab_part":
        return f"파트 {g('pk')}를 지금 편성 중인 달부터 뺍니다 — 양식의 파트 시트와 연구소 목록의 파트가 같이 빠지고, 지난달 · 올린 값은 남습니다."
    if name == "upsert_common_code":
        return f"공통코드 '{g('group_code')}/{g('code')}'를 추가/수정합니다: {g('name')}"
    if name == "delete_common_code":
        return f"공통코드 '{g('group_code')}/{g('code')}'를 삭제합니다."
    if name == "open_version":
        return f"{int(g('yyyymm') or 0) // 100}년 {int(g('yyyymm') or 0) % 100}월 {_VERSION_LABELS.get(g('version_type'), g('version_type'))} 버전을 새로 엽니다(작성중)."
    if name == "update_version_status":
        type_label = _VERSION_LABELS.get(g("version_type"), g("version_type"))
        what = "완료(확정)로" if g("status") == "done" else "작성중으로(완료 취소)"
        return f"{int(g('yyyymm') or 0) // 100}년 {int(g('yyyymm') or 0) % 100}월 {type_label} 버전을 {what} 바꿉니다."
    if name == "upsert_guideline":
        # 지침은 적용 범위(계정 · 기능)가 승인 전에 보여야 한다.
        where = "전 계정" if not g("account_key") else f"{g('account_key')} 계정"
        scope = SCOPE_LABELS.get(g("applies_to"), g("applies_to"))
        return f"업무 지침을 등록합니다 — {where} · {scope}, [{g('topic')}] \"{g('text')}\""
    if name == "delete_guideline":
        where = "전 계정" if not g("account_key") else f"{g('account_key')} 계정"
        scope = SCOPE_LABELS.get(g("applies_to"), g("applies_to"))
        return f"업무 지침 [{g('topic')}]을 삭제합니다 — {where} · {scope}. 다음 요청부터 적용되지 않습니다."
    if name == "merge_rows":
        # 되돌릴 수 없는 작업이라 승인 카드에 "무엇이 사라지는지"가 반드시 보여야 한다.
        where = "모든 연구소"
        target = (
            CATEGORY_LABELS.get(g("target_key"), g("target_key"))
            if g("target_kind") == "category"
            else g("target_label")
        )
        names = " · ".join(f"'{x}'" for x in (g("source_labels") or []))
        if g("dry_run"):
            return f"{where}의 {v} 기준({g('yyyymm')}) {names} 행이 '{target}'에 합쳐지면 어떻게 되는지 미리 봅니다(저장하지 않습니다)."
        return (
            f"⚠ 연구소 전체에 적용됩니다. {where}의 {v} 기준({g('yyyymm')}) {names} 행을 '{target}'에 합쳐 넣고 "
            "원본 행을 삭제합니다 — 되돌릴 수 없습니다. 확정 상태면 작성 중으로 되돌립니다. 그래도 합칠까요?"
        )
    if name == "upsert_match_rule":
        # 규칙은 다음 달에도 자동 적용되니 비교 방식(같음 · 포함 · 시작)까지 승인 전에 보여야 한다.
        ops = {"equals": "같음", "contains": "포함", "starts_with": "~로 시작"}
        how = ops.get(g("match_op") or "", "포함" if g("match_field") == "text" else "같음")
        where = "제외(해외연구소 실적 아님)" if g("excluded") else g("scope_key")
        when = (
            f" {int(g('apply_yyyymm')) // 100}년 {int(g('apply_yyyymm')) % 100}월 AI 추천에 바로 적용하고,"
            if g("apply_yyyymm")
            else " 다음 매칭부터 적용하고,"
        )
        return (
            f"전표 매칭 규칙을 등록합니다 — {_MATCH_FIELDS.get(g('match_field'), g('match_field'))}"
            f"가 '{g('match_value')}'와 {how}이면 {where}로 붙입니다.{when} 담당자가 직접 고친 전표는 그대로 둡니다."
        )
    if name == "delete_sheet_rows_all":
        v = _VERSION_LABELS.get(g("version"), g("version"))
        return f"{g('lab_pk')} 연구소의 {v} 기준 '{g('sheet_key')}' 시트 행을 전부 삭제합니다."
    return None  # 알 수 없는 도구는 설명 없이 둔다


def _tool_result_message(provider: str, tool_use_id: str, text: str, is_error: bool) -> dict[str, Any]:
    # provider 인자는 공급자를 다시 늘릴 때 분기 자리로 쓴다.
    # if provider == "ollama":
    #     return {"role": "tool", "tool_call_id": tool_use_id, "content": text}
    #
    # return {
    #     "role": "user",
    #     "content": [{"type": "tool_result", "tool_use_id": tool_use_id, "content": text, "is_error": is_error}],
    # }
    #
    # 이 API는 role="tool"을 안 받아서(400) user role에 function_response part를 담아 보낸다.
    return {
        "role": "user",
        "content": [{"function_response": {"name": tool_use_id, "response": {"result": text, "is_error": is_error}}}],
    }


def _resolve_provider(provider: str | None) -> str:
    p = provider or settings.chat_provider
    if p != "gemini":
        raise HTTPException(status_code=400, detail=f"알 수 없는 provider: {p!r} (지금은 gemini만 가능)")
    return p


async def _run_turn(
    messages: list[dict[str, Any]],
    context: dict[str, Any],
    provider: str | None = None,
    depth: int = 0,
    guidelines: str = "",
    db: Session | None = None,
) -> ChatResponse:
    _resolve_provider(provider)
    # if resolved == "ollama":
    #     return await _run_turn_ollama(messages, context, depth)
    # return await _run_turn_anthropic(messages, context, depth)
    return await _run_turn_gemini(messages, context, depth, guidelines, db)


# ---------- 쓰지 않는 공급자 ----------
# 되살릴 때 같이 풀 곳: config.py의 설정, _tool_result_message · _run_turn의 분기, _resolve_provider의 허용
# 목록, ProviderInfo · /chat/providers, reason_translate.py의 호출 함수, 프런트 공급자 목록(core.js agProvider).
# # ---------- Anthropic (Claude API) ----------
#
#
# def _anthropic_client() -> anthropic.AsyncAnthropic:
#     if not settings.anthropic_api_key:
#         raise HTTPException(status_code=400, detail="ANTHROPIC_API_KEY가 설정되지 않았습니다. backend/.env에 넣어주세요.")
#     return anthropic.AsyncAnthropic(api_key=settings.anthropic_api_key)
#
#
# async def _anthropic_tools() -> list[dict[str, Any]]:
#     tools = await _mcp_tools()
#     return [{"name": t.name, "description": t.description or "", "input_schema": t.input_schema} for t in tools]
#
#
# async def _run_turn_anthropic(messages: list[dict[str, Any]], context: dict[str, Any], depth: int = 0) -> ChatResponse:
#     client = _anthropic_client()
#     try:
#         resp = await client.messages.create(
#             model=settings.anthropic_model,
#             max_tokens=1024,
#             system=build_system_prompt(context),
#             messages=messages,
#             tools=await _anthropic_tools(),
#         )
#     except anthropic.APIStatusError as e:
#         # Anthropic이 돌려준 에러(크레딧 부족, 키 무효, 레이트리밋 등)를 502로 그대로 노출 —
#         # 전역 예외 핸들러가 "Internal Server Error"로 뭉개버리면 사용자가 원인을 알 수 없다.
#         msg = (e.body or {}).get("error", {}).get("message") if isinstance(e.body, dict) else str(e)
#         raise HTTPException(status_code=502, detail=f"Anthropic API 오류: {msg or e}") from e
#     messages = messages + [{"role": "assistant", "content": [b.model_dump() for b in resp.content]}]
#
#     tool_use = next((b for b in resp.content if b.type == "tool_use"), None)
#     if tool_use is None:
#         text = "".join(b.text for b in resp.content if b.type == "text")
#         return ChatResponse(messages=[ChatMessage(**m) for m in messages], reply=text)
#
#     if _is_write_tool(tool_use.name):
#         block_hint = _write_block_hint(tool_use.name, tool_use.input, context)
#         if block_hint is not None:
#             if depth >= MAX_TURNS:
#                 return ChatResponse(messages=[ChatMessage(**m) for m in messages], reply=block_hint)
#             messages = messages + [_tool_result_message("anthropic", tool_use.id, block_hint, True)]
#             return await _run_turn_anthropic(messages, context, depth + 1)
#         note = "".join(b.text for b in resp.content if b.type == "text")
#         return ChatResponse(
#             messages=[ChatMessage(**m) for m in messages],
#             reply=note or _default_write_note(tool_use.name, tool_use.input),
#             pending=PendingTool(
#                 tool_use_id=tool_use.id, name=tool_use.name, input=tool_use.input,
#                 destructive=_is_destructive_tool(tool_use.name),
#             ),
#         )
#
#     if depth >= MAX_TURNS:
#         text, _ = await _tool_result_text(tool_use.name, tool_use.input, context)
#         return ChatResponse(
#             messages=[ChatMessage(**m) for m in messages],
#             reply="도구 호출이 너무 길어져서 중단했습니다. 마지막 조회 결과: " + text[:500],
#         )
#
#     # 읽기 도구는 사람 확인 없이 바로 실행하고, 결과를 다시 모델에 넣어 다음 턴을 이어간다.
#     result_text, is_error = await _tool_result_text(tool_use.name, tool_use.input, context)
#     messages = messages + [_tool_result_message("anthropic", tool_use.id, result_text, is_error)]
#     return await _run_turn_anthropic(messages, context, depth + 1)
#
#
# # ---------- Ollama (로컬 모델) ----------
#
#
# async def _ollama_tools() -> list[dict[str, Any]]:
#     tools = await _mcp_tools()
#     return [
#         {"type": "function", "function": {"name": t.name, "description": t.description or "", "parameters": t.input_schema}}
#         for t in tools
#     ]
#
#
# async def _run_turn_ollama(messages: list[dict[str, Any]], context: dict[str, Any], depth: int = 0) -> ChatResponse:
#     try:
#         async with httpx.AsyncClient(base_url=settings.ollama_base_url, timeout=180.0) as client:
#             resp = await client.post(
#                 "/api/chat",
#                 json={
#                     "model": settings.ollama_model,
#                     "stream": False,
#                     "messages": [{"role": "system", "content": build_system_prompt(context)}] + messages,
#                     "tools": await _ollama_tools(),
#                 },
#             )
#             resp.raise_for_status()
#             data = resp.json()
#     except httpx.ConnectError as e:
#         raise HTTPException(
#             status_code=502, detail="Ollama 서버에 연결할 수 없습니다. `ollama serve`가 떠 있는지 확인하세요."
#         ) from e
#     except httpx.HTTPStatusError as e:
#         raise HTTPException(status_code=502, detail=f"Ollama 오류: {e.response.text}") from e
#
#     msg = data.get("message", {})
#     tool_calls = msg.get("tool_calls") or []
#     assistant_entry: dict[str, Any] = {"role": "assistant", "content": msg.get("content") or ""}
#     if tool_calls:
#         assistant_entry["tool_calls"] = tool_calls
#     messages = messages + [assistant_entry]
#
#     if not tool_calls:
#         return ChatResponse(messages=[ChatMessage(**m) for m in messages], reply=msg.get("content") or "")
#
#     # Anthropic 경로와 동일하게, 한 턴엔 첫 번째 도구 호출만 처리한다.
#     call = tool_calls[0]
#     name = call["function"]["name"]
#     args = call["function"]["arguments"]
#     call_id = call.get("id") or name
#
#     if _is_write_tool(name):
#         block_hint = _write_block_hint(name, args, context, db) if db is not None else None
#         if block_hint is not None:
#             if depth >= MAX_TURNS:
#                 return ChatResponse(messages=[ChatMessage(**m) for m in messages], reply=block_hint)
#             messages = messages + [_tool_result_message("ollama", call_id, block_hint, True)]
#             return await _run_turn_ollama(messages, context, depth + 1)
#         return ChatResponse(
#             messages=[ChatMessage(**m) for m in messages],
#             reply=msg.get("content") or _default_write_note(name, args),
#             pending=PendingTool(
#                 tool_use_id=call_id, name=name, input=args, destructive=_is_destructive_tool(name)
#             ),
#         )
#
#     if depth >= MAX_TURNS:
#         text, _ = await _tool_result_text(name, args, context)
#         return ChatResponse(
#             messages=[ChatMessage(**m) for m in messages],
#             reply="도구 호출이 너무 길어져서 중단했습니다. 마지막 조회 결과: " + text[:500],
#         )
#
#     result_text, is_error = await _tool_result_text(name, args, context)
#     messages = messages + [_tool_result_message("ollama", call_id, result_text, is_error)]
#     return await _run_turn_ollama(messages, context, depth + 1)
#
#
# ---------- 모델 호출 ----------
# messages는 JSON으로 왕복하므로 part를 작은 dict로 펼쳐 담고, 호출 직전에만 Content/Part로 다시 조립한다.


def _gemini_client() -> genai.Client:
    if not settings.gemini_api_key:
        raise HTTPException(status_code=400, detail="GEMINI_API_KEY가 설정되지 않았습니다. backend/.env에 넣어주세요.")
    return genai.Client(api_key=settings.gemini_api_key)


async def _gemini_tool(context: dict[str, Any]) -> genai_types.Tool:
    tools = await _screen_mcp_tools(context)
    return genai_types.Tool(
        function_declarations=[
            genai_types.FunctionDeclaration(name=t.name, description=t.description or "", parameters_json_schema=t.input_schema)
            for t in tools
        ]
    )


def _gemini_part_to_dict(part: genai_types.Part) -> dict[str, Any]:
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


def _dict_to_gemini_part(d: dict[str, Any]) -> genai_types.Part:
    kwargs: dict[str, Any] = {}
    if d.get("thought_signature"):
        kwargs["thought_signature"] = base64.b64decode(d["thought_signature"])
    if "function_call" in d:
        return genai_types.Part(function_call=genai_types.FunctionCall(**d["function_call"]), **kwargs)
    if "function_response" in d:
        return genai_types.Part(function_response=genai_types.FunctionResponse(**d["function_response"]), **kwargs)
    return genai_types.Part(text=d.get("text", ""), **kwargs)


def _messages_to_gemini_contents(messages: list[dict[str, Any]]) -> list[genai_types.Content]:
    out = []
    for m in messages:
        content = m["content"]
        parts = content if isinstance(content, list) else [{"text": content}]
        out.append(genai_types.Content(role=m["role"], parts=[_dict_to_gemini_part(p) for p in parts]))
    return out


async def _run_turn_gemini(
    messages: list[dict[str, Any]],
    context: dict[str, Any],
    depth: int = 0,
    guidelines: str = "",
    # 쓰기 전 검사용 DB 세션. 직접 열지 않고 받아 쓴다(요청 트랜잭션 안에서 읽어야 한다).
    db: Session | None = None,
) -> ChatResponse:
    client = _gemini_client()
    try:
        resp = await client.aio.models.generate_content(
            model=settings.gemini_model,
            contents=_messages_to_gemini_contents(messages),
            config=genai_types.GenerateContentConfig(
            system_instruction=build_system_prompt(context, guidelines),
                tools=[await _gemini_tool(context)],
                automatic_function_calling=genai_types.AutomaticFunctionCallingConfig(disable=True),
                thinking_config=genai_types.ThinkingConfig(thinking_level="low"),
                max_output_tokens=1024,
            ),
        )
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Gemini API 오류: {e}") from e

    parts = resp.candidates[0].content.parts or []
    messages = messages + [{"role": "model", "content": [_gemini_part_to_dict(p) for p in parts]}]

    fn_call = next((p.function_call for p in parts if p.function_call is not None), None)
    if fn_call is None:
        # thought=True part는 내부 추론이라 답변에서 뺀다.
        text = "".join(p.text for p in parts if p.text and not p.thought)
        if not text.strip():
            # 빈 응답을 그대로 돌려주면 아무 반응이 없는 것처럼 보여서 재시도 문구를 준다.
            text = "모델이 빈 응답을 반환했습니다(일시적인 과부하일 수 있습니다). 다시 시도해 주세요."
        return ChatResponse(messages=[ChatMessage(**m) for m in messages], reply=text)

    name, args = fn_call.name, dict(fn_call.args or {})
    off_screen = _off_screen_hint(name, context)
    if off_screen is not None:
        if depth >= MAX_TURNS:
            return ChatResponse(messages=[ChatMessage(**m) for m in messages], reply=off_screen)
        messages = messages + [_tool_result_message("gemini", name, off_screen, True)]
        return await _run_turn_gemini(messages, context, depth + 1, guidelines, db)
    if _is_write_tool(name, args):
        block_hint = _write_block_hint(name, args, context, db) if db is not None else None
        if block_hint is not None:
            if depth >= MAX_TURNS:
                return ChatResponse(messages=[ChatMessage(**m) for m in messages], reply=block_hint)
            messages = messages + [_tool_result_message("gemini", name, block_hint, True)]
            return await _run_turn_gemini(messages, context, depth + 1, guidelines, db)
        note = "".join(p.text for p in parts if p.text and not p.thought)
        return ChatResponse(
            messages=[ChatMessage(**m) for m in messages],
            reply=(
                _anomaly_write_note(name, args, db)
                or _guideline_write_note(name, args, db)
                or note
                or _default_write_note(name, args)
            ),
            pending=PendingTool(
                tool_use_id=name, name=name, input=args, destructive=_is_destructive_tool(name)
            ),
        )

    if depth >= MAX_TURNS:
        text, _ = await _tool_result_text(name, args, context)
        return ChatResponse(
            messages=[ChatMessage(**m) for m in messages],
            reply="도구 호출이 너무 길어져서 중단했습니다. 마지막 조회 결과: " + text[:500],
        )

    result_text, is_error = await _tool_result_text(name, args, context)
    messages = messages + [_tool_result_message("gemini", name, result_text, is_error)]
    return await _run_turn_gemini(messages, context, depth + 1, guidelines, db)


# ---------- 엔드포인트 ----------


@router.get("/chat/providers", response_model=ProviderInfo)
async def chat_providers() -> ProviderInfo:
    # 쓰지 않는 공급자의 서버 확인 왕복은 하지 않는다(화면을 열 때마다 타임아웃을 걸 이유가 없다).
    return ProviderInfo(
        default=settings.chat_provider,
        # anthropic_available=bool(settings.anthropic_api_key),
        # ollama_available=ollama_available,
        gemini_available=bool(settings.gemini_api_key),
    )


def _chat_guidelines(context: dict[str, Any], db: Session) -> str:
    """지금 화면의 계정에 걸리는 대화용 지침(전 계정 공통 + 그 계정)을 프롬프트 블록으로 읽는다.

    방금 등록한 지침이 바로 다음 답변부터 적용되도록 캐시하지 않고 매 요청마다 읽는다."""
    return guidelines_text(db, account_key=context.get("key") or "", applies_to="chat")


@router.post("/chat", response_model=ChatResponse)
async def chat(body: ChatRequest, db: Session = Depends(get_db)) -> ChatResponse:
    messages = [m.model_dump() for m in body.messages]
    return await _run_turn(
        messages, body.context, body.provider, guidelines=_chat_guidelines(body.context, db), db=db
    )


@router.post("/chat/confirm", response_model=ChatResponse)
async def chat_confirm(body: ConfirmRequest, db: Session = Depends(get_db)) -> ChatResponse:
    provider = _resolve_provider(body.provider)
    messages = [m.model_dump() for m in body.messages]
    if body.approved:
        result_text, is_error = await _tool_result_text(body.pending.name, body.pending.input, body.context)
    else:
        result_text, is_error = "사용자가 이 작업을 취소했습니다.", True
    messages = messages + [_tool_result_message(provider, body.pending.tool_use_id, result_text, is_error)]
    # 지침을 승인 직후에 다시 읽는다 — 방금 승인한 지침이 바로 이 답변부터 걸려야 한다.
    return await _run_turn(
        messages, body.context, provider, guidelines=_chat_guidelines(body.context, db), db=db
    )
