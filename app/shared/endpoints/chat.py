"""담당자용 플로팅 채팅창이 쓰는 엔드포인트. mcp_server.py의 MCPServer 인스턴스를
그대로 in-process로 재사용한다(스키마 재정의·서브프로세스 없이 mcp.list_tools()/call_tool() 직접 호출).
읽기 도구(list_*, get_*)는 바로 실행하고, 쓰기 도구(upsert_*, record_*, update_*, delete_*)는
/chat/confirm으로 사람이 승인해야 실행된다.

모델 호출은 app/shared/core/llm_client.py가 맡는다."""

import json
import re
from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.shared.core import anomaly, llm_client, number_check, sandbox, skills
from app.shared.core.chat_prompts import build_system_prompt, screen_id, screen_tools
from app.shared.core.chat_prompts_overseas import FORM_ADMIN_HIDDEN_TOOLS, FORM_ADMIN_TOOLS, screen_of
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
from app.accounts.overseas.schemas import AnomalyRuleIn, CostQuerySpec
from app.accounts.overseas.services import anomaly_rules, cost_metric, saved_query, upload_pending
from app.accounts.overseas.services.extra_rows import COL_FORMULA_OPS, LAB_TABLE_PAIRS
from app.accounts.overseas.services.labs import ALL_SCOPE
from app.accounts.overseas.services.aggregate import NO_ANCHOR, TOP_ANCHOR, TOP_REF_ANCHOR
from app.mcp_server import ANCHOR_KEYS, ANCHOR_REF_ONLY, CATEGORY_LABELS, mcp

router = APIRouter()

READ_PREFIXES = ("list_", "get_")
# list_*/get_* 패턴을 안 따르지만 저장된 데이터를 바꾸지 않는 도구 — 계산 · 보기 전환 · 번역 ·
# 후보 조회 · 미리 채우기라 승인 팝업 없이 바로 실행한다(매번 승인을 받으면 흐름이 끊긴다).
SAFE_NON_PREFIXED_TOOLS = {
    "calculate", "combine_series", "set_display_unit", "translate_reasons", "match_row_labels",
    "set_variance_filter",
    # 조회 결과를 격리된 곳에서 가공할 뿐 데이터를 바꾸지 않는다.
    "run_cost_analysis",
    # 스킬 설명서를 읽을 뿐이다.
    "load_skill",
    "pin_fx_currency",
    "set_row_visibility",
    "scan_anomalies",
    # 입력칸에 값을 채워 둘 뿐이고 창의 [저장]이 승인이다.
    "stage_scenario_edit",
    # [임금인상률] · [인력] 화면의 [+ 버전추가] · [저장]을 누른다 — 사용자가 화면 버튼을 누르는 것과 같다.
    "open_hr_version", "save_hr_version",
    # [업로드 미리보기] 창의 답 고르기 · 탭 열기 — 저장은 [원본 저장]이 한다.
    *upload_pending.SAFE_TOOLS,
}
# 데이터를 지우는 도구 — 되돌릴 방법이 없어서 쓰기 승인 위에 "정말 지울까요?"를 한 번 더 받는다.
DESTRUCTIVE_PREFIXES = ("delete_",)
MAX_TURNS = 10  # 도구 호출 연쇄의 무한 루프 방지 상한. 모자라면 못 구했다고 답하게 프롬프트로 막는다.


class ChatMessage(BaseModel):
    role: str  # "user" | "assistant" | "tool"
    content: Any  # llm_client.py의 메시지 모양 그대로 왕복


class PendingTool(BaseModel):
    tool_use_id: str
    name: str
    input: dict[str, Any]
    # True면 프런트가 승인 시 "정말 삭제하시겠습니까?"를 한 번 더 묻는다. 판단은 서버 한 곳에서 한다.
    destructive: bool = False


class ChatRequest(BaseModel):
    messages: list[ChatMessage]
    context: dict[str, Any] = {}


class ChatResponse(BaseModel):
    messages: list[ChatMessage]  # 누적 대화 — 프런트가 다음 요청에 그대로 되돌려준다
    reply: str | None = None
    pending: PendingTool | None = None


class ConfirmRequest(BaseModel):
    messages: list[ChatMessage]
    pending: PendingTool
    approved: bool
    context: dict[str, Any] = {}


class ProviderInfo(BaseModel):
    available: bool  # 모델 키가 설정돼 있는지


# dry_run=true면 저장 없이 미리보기만 돌려주는 도구들. 미리보기는 바로 실행하고 실제 실행만 승인받는다
# (안 그러면 두 번 승인하게 된다).
DRY_RUN_TOOLS = {"merge_rows"}


def _is_write_tool(name: str, args: dict[str, Any] | None = None) -> bool:
    if name in DRY_RUN_TOOLS and (args or {}).get("dry_run"):
        return False
    return not name.startswith(READ_PREFIXES) and name not in SAFE_NON_PREFIXED_TOOLS


def _is_destructive_tool(name: str, args: dict[str, Any] | None = None) -> bool:
    # 양식 계정 [행 삭제]는 save_overseas_category(removed=true)로 들어온다 — delete_* 와 같이 두 번 묻는다.
    if name == "save_overseas_category" and (args or {}).get("removed"):
        return True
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
    off = _switched_off()
    # 이 화면에 보일 스킬이 없으면 설명서 읽기 도구도 주지 않는다(부를 것이 없는 도구는 엉뚱한 호출만 부른다).
    if not skills.for_screen(screen_id(context)):
        off = off | {"load_skill"}
    tools = [t for t in await _mcp_tools() if t.name not in off]
    return tools if allowed is None else [t for t in tools if t.name in allowed]


def _switched_off() -> frozenset[str]:
    """이 서버에서 꺼 둔 기능의 도구 — 모델에게 주지 않는다. 가공(코드 실행)은 격리 수단이 켜진 서버에서만 준다."""
    return frozenset() if sandbox.available() else frozenset({"run_cost_analysis"})


def _off_screen_hint(name: str, context: dict[str, Any]) -> str | None:
    """이 화면에 주지 않은 도구를 부르면 실행하지 않는다.

    대화 기록에 남은 다른 화면 도구를 다시 부르면 사용자가 보지 않는 화면의 값을 바꾸게 된다."""
    allowed = screen_tools(context)
    if allowed is None or name in allowed:
        return None
    if name in FORM_ADMIN_TOOLS and not context.get("form_admin"):
        return (
            f"도구 실행 실패: '{name}'는 업로드 양식을 고치는 도구라 [업로드 양식 관리] 창에서만 쓴다. 재시도하지 말고, "
            "취합 화면에서 [업로드 양식 관리] 창을 연 뒤 다시 요청해 달라고 사용자에게 안내해라."
        )
    # [업로드 양식 관리] 창에서 뺀 연구소 추가 행 · 열 도구 — 집계 화면에 같은 도구가 있어 화면 안내로 보내면
    # 사용자를 엉뚱한 화면으로 보낸다. 창에서 말하는 행 · 열은 양식의 계정 행 · 열이라 양식 도구로 다시 부르게 한다.
    if context.get("form_admin") and name in FORM_ADMIN_HIDDEN_TOOLS:
        return (
            f"도구 실행 실패: [업로드 양식 관리] 창에서는 한 연구소의 추가 행 · 열 도구('{name}')를 쓰지 않는다. "
            "다른 화면으로 가라고 안내하지 말고 같은 요청을 양식 도구로 다시 불러라 — 계정 행 추가 · 옮기기 · 삭제는 "
            "save_overseas_category(새 행이면 is_new=true · name · description(Cost Element, 모르면 사용자에게 물어라)과 "
            "자리 parent_code · after_code · before_code 중 하나), "
            "양식 열은 upsert_form_col, 외주용역 시트 줄은 upsert_outs_row다."
        )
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


def _raw_extra_add_hint(name: str, args: dict[str, Any], context: dict[str, Any], db: Session) -> str | None:
    """비용 표의 추가 행 · 열(원시)은 업로드로만 생긴다 — 챗봇은 새로 만들지 않는다.

    집계 화면에는 계산 행 · 열 때문에 같은 도구가 있어, 원시(is_derived=False)로 부르면 여기서 막는다. 이미
    올라온 추가 행을 옮기거나 이름을 고치는 것 · 이미 있는 추가 열의 칸 값을 고치는 것은 화면 [수정]과 같아 둔다."""
    if name not in ("upsert_extra_row", "upsert_extra_col", "upsert_cost_extra") or args.get("is_derived"):
        return None
    from sqlalchemy import select
    from app.accounts.overseas.endpoints.collect import ACCOUNT_KEY
    from app.shared.models.common import CostEntry, ExtraCol
    lab_pk, vt, ym = args.get("lab_pk"), args.get("version_type"), args.get("yyyymm")
    if name == "upsert_extra_row":
        hit = db.scalar(select(CostEntry.id).where(
            CostEntry.account_key == ACCOUNT_KEY, CostEntry.scope_code == lab_pk, CostEntry.version_type == vt,
            CostEntry.yyyymm == ym, CostEntry.category_code == args.get("row_key"), CostEntry.label.is_not(None),
        ).limit(1))
    elif name == "upsert_cost_extra":
        hit = db.scalar(select(ExtraCol.id).where(
            ExtraCol.account_key == ACCOUNT_KEY, ExtraCol.scope_key == lab_pk, ExtraCol.version_type == vt,
            ExtraCol.yyyymm == ym, ExtraCol.label == args.get("label"), ExtraCol.is_derived.is_(False),
        ).limit(1))
    else:
        hit = None
    if hit is not None:
        return None
    what = "열" if name != "upsert_extra_row" else "행"
    return (
        f"도구 실행 실패: 비용 표에는 연구소가 올린 행 · 열만 보인다 — 챗봇이 비용 표에 추가 {what}을 새로 만들 수 없다. "
        "재시도하지 말고 이렇게 안내해라: 모든 연구소 양식에 넣을 계정 행 · 열이면 [업로드 양식 관리] 창에서 추가하고, "
        "연구소가 그 양식으로 다시 올리면 비용 표에 나타난다. 다른 값을 계산해서 보여 줄 행 · 열이면 집계 화면에서 "
        "계산 행 · 열로 만든다."
    )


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


def _calc_col_op_hint(name: str, args: dict[str, Any]) -> str | None:
    """계산 열의 계산 방법(formula.op)이 없거나 모르는 값이면 승인 카드 전에 돌려보낸다 — 빠진 채로 승인 카드를 만들면
    무엇을 계산하는지 엉뚱하게 적히고(비중을 '평균'으로), 서버는 승인 뒤에야 거절한다."""
    if name != "upsert_extra_col" or not args.get("is_derived"):
        return None
    op = (args.get("formula") or {}).get("op")
    if op in COL_FORMULA_OPS:
        return None
    return (
        f"도구 실행 실패: 계산 열의 formula.op가 {'없다' if not op else f'알 수 없는 값({op})이다'}. "
        "사용자가 말한 계산에 맞춰 sum_months(합) · avg_months(평균) · share_months(비중 %) 중 하나를 넣어 다시 불러라 — "
        "'비중 · 차지하는 비율 · %'는 share_months다."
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


def _derived_row_table_hint(name: str, args: dict[str, Any]) -> str | None:
    """집계의 계산 행을 어느 표 어디에 넣을지 정하지 않고 만들려 할 때 막는다.

    집계 ④ 전체 계정 화면은 표가 둘이다 — 위 표(전체 계정)와 아래 표(참고: IT 관련 비용 · 외주용역비).
    자리를 비우면 행이 어느 표에 생기는지 사용자가 알 수 없어서, 화면의 [+ 행 추가]처럼 표와 자리를 먼저 받는다.
    계산 행은 어느 합계에도 안 더해지므로 자리는 보이는 위치만 정한다."""
    if name != "upsert_extra_row" or not args.get("is_derived"):
        return None
    if str(args.get("anchor_key") or "").strip():
        return None
    return (
        "도구 실행 실패: 계산 행을 어느 표의 어디에 넣을지(anchor_key) 정하지 않았다. 집계 ④ 전체 계정 화면에는 "
        "표가 둘 있다 — '전체 계정' 표와 'IT 관련 비용 · 외주용역비' 표(참고 표). 재시도하지 말고 사용자에게 "
        "''전체 계정'과 'IT 관련 비용 · 외주용역비' 중 어느 표에, 어느 상위 계정의 하위 행으로 넣을까요? (말하지 않으면 그 표 맨 위)'를 **한 번에** 물어라 — 사용자에게는 '위 표 · 아래 표'가 아니라 이 표 이름으로 말해라(표 따로, 자리 따로 두 번 "
        "묻지 마라). 계산 행은 어느 합계에도 더해지지 않으니 자리는 보이는 위치만 정한다고 같이 알려라.\n"
        f"'IT 관련 비용 · 외주용역비' 표의 상위 계정: {ANCHOR_REF_ONLY}. 그 밖의 유효값은 '전체 계정' 표의 계정이다 — 유효값: {ANCHOR_KEYS}.\n"
        f"표만 말하고 상위 계정을 말하지 않았으면 그 표의 맨 위다 — '전체 계정' 표는 anchor_key='{TOP_ANCHOR}', "
        f"'IT 관련 비용 · 외주용역비' 표는 anchor_key='{TOP_REF_ANCHOR}'."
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
        or upload_pending.write_hint(name, args, context.get("upload_preview"))
        or _raw_extra_add_hint(name, args, context, db)
        or _derived_row_block_hint(name, args, context)
        or _calc_col_op_hint(name, args)
        or _anchor_missing_hint(name, args)
        or _derived_row_table_hint(name, args)
        or _group_category_hint(name, args)
        or _guideline_dup_hint(name, args, db)
        or _saved_query_dup_hint(name, args, db)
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


# 비용 기간 조회를 바탕으로 하는 도구 — 기준 버전을 화면 값으로 채우고, 경영계획 화면에서는 부르지 않는다.
_COST_QUERY_TOOLS = {"get_cost_table", "get_cost_metric", "run_cost_analysis"}


def _cost_table_hint(name: str, context: dict[str, Any]) -> str | None:
    """기간 조회는 기준 버전이 속보 · 실적이어야 한다 — 경영계획을 보는 중이면 부르지 않는다."""
    if name not in _COST_QUERY_TOOLS or context.get("key") != "overseas":
        return None
    if name in _switched_off():
        return "도구 실행 실패: 가공(코드 실행)이 이 서버에서 꺼져 있다. 재시도하지 말고, 가공은 지금 할 수 없다고 알려라."
    if context.get("yyyymm_api") and context.get("version_type"):
        return None
    return (
        "도구 실행 실패: 지금 화면은 경영계획 버전이라 기간 조회를 쓸 수 없다. 재시도하지 말고, 속보나 실적 버전으로 "
        "바꾼 뒤 다시 요청해 달라고 사용자에게 안내해라."
    )


def _cost_group_all_labs_hint(name: str, args: dict[str, Any], context: dict[str, Any]) -> str | None:
    """취합 화면에서 전체 연구소의 집계 행 합계는 기간 조회로 받는다 — 화면과 같은 함수가 낸 값이어야 한다.

    get_cost_group을 연구소 없이 부르면 올라온 행을 전부 더한다: 파트가 있는 연구소는 파트와 합계 행이 겹치고,
    다음 해 값까지 올린 연구소는 두 해가 더해져 화면의 전체 합계보다 커진다. 기간 조회를 쓸 수 없는 화면
    (경영계획 버전)에서는 돌려보낼 곳이 없어 그대로 둔다."""
    if name != "get_cost_group" or args.get("lab_pk") or screen_of(context) != "취합":
        return None
    if not (context.get("yyyymm_api") and context.get("version_type")):
        return None
    group = str(args.get("group_key") or "")
    # 리프가 하나뿐인 집계(외주용역비)는 비용표에 그 리프의 줄로만 나온다.
    leaves = GROUP_CALC.get(group) or ()
    key = leaves[0] if len(leaves) == 1 else group
    return (
        "도구 실행 실패: 연구소를 정하지 않은 get_cost_group은 화면의 전체 합계와 다른 값을 낸다(합계 행과 파트를 겹쳐 더한다). "
        f"전체 연구소 합계는 get_cost_table(categories=['{key}'], split='sum')로 받아라 — "
        "연구소마다 보려면 split='lab'이다. 연구소 하나의 값이 필요하면 lab_pk를 넣어 get_cost_group을 다시 불러라."
    )


def _inject_cost_table(name: str, args: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    """기간 조회의 기준 버전(기준월 · 속보/실적 · 시나리오)은 화면이 보낸 값으로 채운다 — 모델이 고르면 다른 달
    표를 읽고도 사용자는 지금 화면의 값으로 받아들인다. 취합에서 원본을 보는 중이면(scenario_code 빈 값) 원본이다."""
    if name not in _COST_QUERY_TOOLS or not (context.get("yyyymm_api") and context.get("version_type")):
        return args
    out = {**args, "yyyymm": context["yyyymm_api"], "version_type": context["version_type"]}
    if context.get("step") == "취합":
        out["scenario_code"] = context.get("scenario_code") or "ORG"
    return out


# 증감분석 화면의 비교 기준(전실행 · 경영계획 · 전년)을 받는 도구와, 표시 통화(원화 · 달러 · 현지통화)를 받는 도구.
_ANA_BASE_TOOLS = frozenset({
    "get_variance", "get_labor_split", "check_variance_reasons", "list_variance_drivers", "get_actual_first",
})
_ANA_CM_TOOLS = frozenset({"get_variance"})


def _inject_ana_view(name: str, args: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    """증감분석 화면에서 모델이 비교 기준 · 표시 통화를 빼고 부르면 화면에서 고른 값(ana_base · ana_cur)으로 채운다.
    사용자가 '경영계획 대비는?'처럼 따로 말해서 모델이 값을 넣었으면 그 값을 그대로 둔다."""
    if screen_of(context) != "증감분석":
        return args
    out = dict(args)
    if name in _ANA_BASE_TOOLS and not out.get("base_version") and context.get("ana_base") in ("prev", "plan", "prior"):
        out["base_version"] = context["ana_base"]
    if name in _ANA_CM_TOOLS and not out.get("cm") and context.get("ana_cur") in ("krw", "usd", "loc"):
        out["cm"] = context["ana_cur"]
    return out


def _inject_step(name: str, args: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    """삭제 도구에 현재 화면 단계(context['step'])를 끼워 넣는다 — 모델이 채우면 틀릴 수 있다."""
    if name not in _STEP_SCOPED_DELETE_TOOLS:
        return args
    step = context.get("step")
    return {**args, "step": step} if step else args


# 시트를 받는 양식 열 도구 — sheet를 빼고 부르면 도구 기본값(비용)이 아니라 사용자가 보는 시트로 채운다.
_SHEET_TOOLS = frozenset({"list_form_cols", "upsert_form_col", "set_form_col_order", "delete_form_col"})


def _inject_sheet(name: str, args: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    """양식 열 도구에 지금 보는 시트(context['sheet_kind'])를 끼워 넣는다 — 모델이 sheet를 빠뜨리면 도구 기본값인
    비용 시트로 가서, 증감분석 시트를 보던 사용자에게 비용 시트 열을 그 시트 열이라고 답한다. 모델이 시트를 적었으면
    (사용자가 다른 시트를 말한 경우) 그대로 둔다. 승인 문구와 실행이 같은 시트를 쓰도록 호출을 받자마자 채운다."""
    kind = context.get("sheet_kind")
    if name not in _SHEET_TOOLS or args.get("sheet") or kind not in ("cost", "rsn", "outs"):
        return args
    return {**args, "sheet": kind}


def _inject_agg_col_scope(name: str, args: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    """집계 화면의 계산 열(upsert_extra_col, is_derived)은 한 연구소가 아니라 표 하나에 붙는다 — 화면 [+ 열 추가]처럼
    lab_pk를 'ALL'로, 연구소별 표(①②③)를 보고 있으면 formula.table을 그 표로 채운다. 모델에게 맡기면 연구소를
    되묻거나 연구소 코드를 넣어, 그 연구소의 열로 저장돼 집계 표에 안 보인다."""
    # 계산식(formula.op)이 있으면 계산 행 · 열이다 — 모델이 is_derived를 빠뜨리면 원시 열로 읽혀 '비용 표에는 못
    # 만든다'로 막힌다. 화면은 계산을 고르면 늘 is_derived=True로 보낸다.
    if name in ("upsert_extra_col", "upsert_extra_row") and not args.get("is_derived") and (args.get("formula") or {}).get("op"):
        args = {**args, "is_derived": True}
    if name != "upsert_extra_col":
        return args
    if not args.get("is_derived") or context.get("step") != "집계":
        # 사람이 값을 넣는 원시 열은 연구소 하나의 열이다 — 비웠으면 화면에 떠 있는 연구소.
        return args if args.get("lab_pk") or not context.get("lab_pk") else {**args, "lab_pk": context["lab_pk"]}
    formula = dict(args.get("formula") or {})
    table = context.get("agg_table")
    if not formula.get("table") and table in LAB_TABLE_PAIRS:
        formula["table"] = LAB_TABLE_PAIRS[table]
    return {**args, "lab_pk": ALL_SCOPE, "formula": formula}


def _result_text(parts: list[str], is_error: bool) -> str:
    """도구 결과를 모델에 줄 글로 바꾼다. 목록을 돌려주는 도구는 원소마다 파트가 하나씩 와서, 이어 붙이면
    "{..}{..}"가 되고 빈 목록은 빈 문자열이 된다 — 모델이 빈 결과를 '답이 없다'로 읽고 다른 인자로 다시 불러
    엉뚱한 목록을 답한다. 그래서 여러 파트는 JSON 배열로 묶고, 빈 결과는 "[]"로 준다."""
    if is_error:
        return "".join(parts)
    if not parts:
        return "[]"
    if len(parts) == 1:
        return parts[0]
    try:
        return json.dumps([json.loads(t) for t in parts], ensure_ascii=False, indent=1)
    except ValueError:
        return "\n".join(parts)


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


def _hr_screen_hint(name: str, args: dict[str, Any], context: dict[str, Any]) -> str | None:
    """[임금인상률] · [인력] 화면 버튼 도구를 누르기 전에 화면 상태로 막을 것."""
    ver = context.get("hr_version") or ""
    if name == "open_hr_version" and context.get("hr_unsaved") and not args.get("discard_unsaved"):
        return (
            f"도구 실행 실패: 지금 열린 버전 '{ver}'에 저장 안 한 변경이 있다. 재시도하지 말고 먼저 저장할지 "
            "버릴지 물어라. 버리겠다고 하면 discard_unsaved=true로 다시 불러라."
        )
    if name == "save_hr_version":
        if not ver:
            return "도구 실행 실패: 화면에 열린 버전이 없다. 먼저 버전을 추가해 달라고 안내해라."
        if not context.get("hr_rows"):
            return f"도구 실행 실패: '{ver}' 표가 비어 있다. 엑셀 내용을 붙여넣은 뒤 다시 저장해 달라고 안내해라."
        if not context.get("hr_unsaved"):
            return f"도구 실행 실패: '{ver}'에 바뀐 내용이 없어 저장할 것이 없다. 사용자에게 그렇게 말해라."
    return None


async def _tool_result_text(name: str, args: dict[str, Any], context: dict[str, Any]) -> tuple[str, bool]:
    if name == "stage_scenario_edit":
        hint = _stage_block_hint(context) or _stage_group_row_hint(name, args)
        if hint:
            return hint, True
    hint = (
        _hr_screen_hint(name, args, context)
        or _cost_table_hint(name, context)
        or _cost_group_all_labs_hint(name, args, context)
    )
    if hint:
        return hint, True
    args = upload_pending.inject(name, _inject_scenario(name, args, context), context)
    args = _inject_ana_view(name, _inject_cost_table(name, args, context), context)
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
    text = _result_text([c.text for c in result.content if hasattr(c, "text")], bool(result.is_error))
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


def _saved_query_spec(args: dict[str, Any]) -> CostQuerySpec | None:
    try:
        return CostQuerySpec(**{k: v for k, v in args.items() if k in CostQuerySpec.model_fields and v is not None})
    except ValueError:
        return None  # 조건이 틀렸으면 실행 때 서버가 이유를 돌려준다


def _saved_query_dup_hint(name: str, args: dict[str, Any], db: Session) -> str | None:
    """같은 이름의 조회가 이미 있으면 **승인 카드를 띄우기 전에** 되묻게 한다.

    POST /overseas/cost-queries의 409는 승인 뒤에 걸려 두 번 승인하게 되므로 여기서 먼저 묻는다."""
    if name != "save_cost_query" or args.get("overwrite"):
        return None
    prev = saved_query.find(db, str(args.get("name") or ""))
    if prev is None:
        return None
    return (
        f"'{prev.name}' 조회가 이미 있다 — 지금 저장된 조건: {prev.summary}. 저장하지 말고, 이 조건을 사용자에게 알린 뒤 "
        "새 조건으로 바꿀지 다른 이름으로 저장할지 물어라. 바꾸겠다고 하면 overwrite=true로 다시 불러라."
    )


def _said_by_user(messages: list[dict[str, Any]]) -> str:
    """대화에서 사용자가 직접 친 글만 모은다(도구 결과도 user role로 오가지만 글이 아니라 뺀다)."""
    out = []
    for m in messages:
        if m.get("role") != "user":
            continue
        content = m.get("content")
        parts = content if isinstance(content, list) else [{"text": content}]
        out += [
            str(p["text"])
            for p in parts
            if isinstance(p, dict) and p.get("text") and not str(p["text"]).startswith(NUMBER_CHECK_TAG)
        ]
    return "\n".join(out)


# 서버가 답을 돌려보내며 붙이는 글의 머리말. 사용자 글과 같은 자리(user role)에 들어가므로 이 머리말로 가린다.
NUMBER_CHECK_TAG = "[서버 검사]"
# 한 질문에서 답을 돌려보내는 횟수. 넘으면 그 답은 버리고 안내만 보낸다.
NUMBER_CHECK_RETRIES = 2
NUMBER_CHECK_FAILED = (
    "답에 서버 계산으로 확인되지 않는 숫자가 있어 보여드리지 않습니다. "
    "연구소 · 계정 · 기간을 구체적으로 적어 다시 질문해 주세요."
)


def _is_number_check(message: dict[str, Any]) -> bool:
    content = message.get("content")
    parts = content if isinstance(content, list) else [{"text": content}]
    return message.get("role") == "user" and any(
        isinstance(p, dict) and str(p.get("text") or "").startswith(NUMBER_CHECK_TAG) for p in parts
    )


def _server_values(messages: list[dict[str, Any]], context: dict[str, Any], guidelines: str) -> list[Any]:
    """답의 숫자를 대조할 원본 — 도구 결과, 사용자가 친 글, 화면이 보낸 값, 등록된 지침. 모델이 쓴 글과 도구 인자는
    넣지 않는다(모델이 만든 숫자라 근거가 못 된다)."""
    out: list[Any] = [context, guidelines, _said_by_user(messages)]
    for m in messages:
        if m.get("role") != "user" or not isinstance(m.get("content"), list):
            continue
        for p in m["content"]:
            if isinstance(p, dict) and "function_response" in p:
                out.append((p["function_response"] or {}).get("response"))
    return out


def _number_check_hint(
    reply: str, messages: list[dict[str, Any]], context: dict[str, Any], guidelines: str
) -> str | None:
    """답에 서버가 내지 않은 숫자가 있으면 돌려보낼 글을 만든다 — 계산은 서버 도구만 한다.

    해외연구소 취합 화면에서만 건다(다른 화면은 도구가 달라 따로 맞춰야 한다)."""
    if screen_of(context) != "취합":
        return None
    missing = number_check.unverified(reply, _server_values(messages, context, guidelines))
    if not missing:
        return None
    return (
        f"{NUMBER_CHECK_TAG} 방금 답은 사용자에게 보내지 않았다. 답에 쓴 숫자 가운데 도구 결과에 없는 것이 있다: "
        f"{', '.join(missing[:20])}. 네가 머리로 계산했거나 지어낸 숫자다. 이 숫자가 필요하면 서버에서 계산하고"
        "(평균 · 인당 값 · 비중 · 증감률은 get_cost_metric, 그 밖의 합 · 차이는 calculate), "
        "그 결과에 나온 숫자를 그대로 옮겨 적어 다시 답해라(K$ ↔ $ 환산과 반올림만 된다 — 억 · 만 단위로 바꾸거나 "
        "어림수로 고쳐 쓰지 마라). 서버에서 계산할 수 없는 숫자는 빼고 답해라."
    )


def _number_checks_this_question(messages: list[dict[str, Any]]) -> int:
    """사용자의 마지막 질문 뒤로 답을 돌려보낸 횟수."""
    count = 0
    for m in reversed(messages):
        if _is_number_check(m):
            count += 1
        elif _said_by_user([m]):
            break
    return count


def _squash(text: str) -> str:
    return re.sub(r"[\s'\"‘’“”]", "", text)


def _saved_query_name_hint(name: str, args: dict[str, Any], messages: list[dict[str, Any]]) -> str | None:
    """조회 이름은 사용자가 말한 것만 쓴다 — 모델이 지은 이름으로 저장되면 나중에 그 이름으로 찾지 못한다.

    프롬프트로만 시키면 조건을 줄여 이름을 짓고 저장하므로, 이름이 사용자 글에 없으면 승인 카드 전에 멈춘다."""
    if name != "save_cost_query":
        return None
    want = _squash(str(args.get("name") or ""))
    if want and want in _squash(_said_by_user(messages)):
        return None
    return (
        "사용자가 조회 이름을 말하지 않았다 — 이름을 지어 저장하지 마라. 저장하지 말고, 어떤 이름으로 저장할지 사용자에게 물어라. "
        "사용자가 이름을 말하면 그 이름 그대로 다시 불러라."
    )


def _last_said_by_user(messages: list[dict[str, Any]]) -> str:
    """사용자가 마지막으로 친 글(도구 결과는 뺀다)."""
    for m in reversed(messages):
        text = _said_by_user([m])
        if text:
            return text
    return ""


def _cost_average_hint(name: str, args: dict[str, Any], messages: list[dict[str, Any]]) -> str | None:
    """평균을 물었는데 조회 도구로 받으면 모델이 합계를 평균이라 답하거나 월 값을 머리로 나눈다 — 금액의 분기 · 연간 값은
    합계라서 조회 결과에 평균이 없다. 프롬프트로만 시키면 가끔 그러므로 표준 계산식 도구로 돌려보낸다.
    인력만 묻는 연 · 분기 조회는 값이 이미 평균이라 그대로 둔다."""
    if name != "get_cost_table":
        return None
    if "평균" not in _last_said_by_user(messages):
        return None
    cats = [str(c).removeprefix("k:") for c in args.get("categories") or []]
    if cats and all(c in ("hc", "인력") for c in cats) and args.get("grain") in ("year", "quarter"):
        return None
    return (
        "사용자는 평균을 물었다. 이 조회의 분기 · 연간 금액은 합계이고 평균은 들어 있지 않다 — 월 값을 네가 나누지도 마라. "
        "같은 연구소 · 계정 · 연도 조건으로 get_cost_metric(metric='average')를 불러라(해외-23). 월평균인지 연평균인지 "
        "사용자가 말하지 않았으면 basis를 비워서 불러라."
    )


def _asked_before_last_reply(tag: str, messages: list[dict[str, Any]]) -> bool:
    """사용자의 마지막 글이 서버가 낸 물음(tag가 든 도구 결과)에 대한 답인가 — 그 물음과 마지막 글 사이에 사용자의
    다른 글이 없어야 한다."""
    seen_last = False
    for m in reversed(messages):
        if _said_by_user([m]):
            if seen_last:
                return False
            seen_last = True
            continue
        content = m.get("content")
        if seen_last and m.get("role") == "user" and isinstance(content, list) and any(
            isinstance(p, dict) and tag in str((p.get("function_response") or {}).get("response") or "") for p in content
        ):
            return True
    return False


def _metric_scope(args: dict[str, Any]) -> tuple[Any, ...]:
    return (args.get("metric"), args.get("basis"), args.get("split") or "sum", tuple(sorted(args.get("labs") or [])))


def _metric_done_before(args: dict[str, Any], messages: list[dict[str, Any]]) -> bool:
    """이 대화에서 같은 계산 · 기준 · 범위로 이미 계산했나 — '이거 엑셀로 줘'처럼 이어서 물으면 다시 묻지 않는다.
    서버가 물음을 돌려준 호출(계산하지 않은 것)은 세지 않는다."""
    want = _metric_scope(args)
    for i, m in enumerate(messages[:-1]):
        if m.get("role") != "model" or not isinstance(m.get("content"), list):
            continue
        for p in m["content"]:
            call = p.get("function_call") if isinstance(p, dict) else None
            if not call or call.get("name") not in ("get_cost_metric", "run_cost_analysis"):
                continue
            if _metric_scope(call.get("args") or {}) != want:
                continue
            reply = messages[i + 1].get("content")
            text = str(reply)
            if isinstance(reply, list) and "function_response" in text and "[basis-ask:" not in text and "도구 실행 실패" not in text:
                return True
    return False


def _cost_metric_basis_hint(name: str, args: dict[str, Any], messages: list[dict[str, Any]]) -> str | None:
    """표준 계산식의 기준과 범위는 사용자가 고른다 — 모델이 골라 넣으면 사용자는 어느 식 · 어느 범위로 계산됐는지 모른 채
    숫자를 받는다.

    프롬프트로만 시키면 묻지 않고 하나를 골라 부르므로, 서버가 판정한다. 기준: 고를 것이 여럿인데 사용자가 그 기준을
    말하지 않았다. 범위: 사용자가 전체 · 연구소별 · 연구소 이름을 말하지 않았다. 서버의 물음에 답한 직후면 묻지 않는다."""
    metric, basis = args.get("metric"), args.get("basis")
    if name not in ("get_cost_metric", "run_cost_analysis") or metric not in cost_metric.METRICS:
        return None
    if _asked_before_last_reply(cost_metric.ASK_TAG.format(metric=metric), messages):
        return None
    if _metric_done_before(args, messages):
        return None
    text = _squash(_last_said_by_user(messages))
    opts = cost_metric.options(metric, args.get("from_year"), args.get("to_year"), args.get("split") or "sum", args.get("labs"))
    chosen = basis in {b.key for b in opts} and (len(opts) == 1 or cost_metric.said(metric, basis, text))
    need_basis = len(opts) > 1 and not chosen
    need_scope = not cost_metric.scope_said(text)
    if not need_basis and not need_scope:
        return None
    return cost_metric.ask_text(metric, opts if need_basis else [], ask_scope=need_scope)


def _saved_query_write_note(name: str, args: dict[str, Any], db: Session | None) -> str | None:
    """조회 저장 · 삭제의 승인 카드 문장 — 무엇이 저장되고 무엇이 저장되지 않는지를 서버가 적는다."""
    if name == "save_cost_query":
        spec = _saved_query_spec(args)
        if spec is None:
            return None
        prev = saved_query.find(db, str(args.get("name") or "")) if db is not None else None
        head = (
            f"조회 '{prev.name}'의 조건을 바꿉니다 — 지금: {prev.summary} → 바뀔 조건: {saved_query.summary(spec)}."
            if prev is not None
            else f"조회 '{str(args.get('name') or '').strip()}'을(를) 저장합니다 — {saved_query.summary(spec)}."
        )
        return head + " 버전은 저장하지 않습니다: 열 때마다 화면이 보는 버전으로 다시 읽습니다."
    if name == "delete_cost_query":
        return f"저장한 조회 '{args.get('name')}'을(를) 삭제합니다. 조회 조건만 지워지고 비용 값은 그대로입니다."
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
            if formula.get("op") == "share_elementwise":
                base = CATEGORY_LABELS.get(formula.get("base") or "tot", formula.get("base") or "tot")
                return (
                    f"전체 연구소 합산 기준 {v}({g('yyyymm')})에 '{g('label')}' 행을 추가합니다{where} — "
                    f"{materials}이(가) {base}에서 차지하는 비중(%)을 월별로 계산합니다"
                    "(원본이 바뀌면 자동으로 다시 계산됩니다)."
                )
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
            where_tbl = "집계 연구소별 표" if formula.get("table") else "집계 전체 계정 표"
            if formula.get("op") == "share_months":
                base = "그 표의 합계 줄" if formula.get("table") else CATEGORY_LABELS.get(formula.get("base") or "tot", formula.get("base") or "tot")
                return (
                    f"{where_tbl}({v} {g('yyyymm')})에 '{g('label')}' 열을 추가합니다 — "
                    f"각 행의 {when} 합이 {base}에서 차지하는 비중(%)을 계산합니다(원본이 바뀌면 자동으로 다시 계산됩니다)."
                )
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
        if g("after_code"):
            where = f"'{label(g('after_code'))}' 바로 다음 줄(같은 상위 계정)"
        elif g("before_code"):
            where = f"'{label(g('before_code'))}' 바로 앞 줄(같은 상위 계정)"
        elif g("to_top"):
            where = "최상위(참고 행) 맨 아래"
        elif g("parent_code"):
            where = f"'{label(g('parent_code'))}'의 하위 계정 맨 아래"
        else:
            where = ""
        if g("removed"):
            return f"해외연구소 비용 계정 '{who}'를 지금 편성 중인 달 양식부터 뺍니다 — 하위 계정이 있으면 그 자리로 한 단계 올라가고, 지난달 값은 남습니다."
        if g("is_new"):
            return f"해외연구소 비용 계정 '{who}'를 {where}에 새로 만듭니다 — 지금 편성 중인 달부터 모든 연구소 양식에 들어갑니다."
        parts = []
        if where:
            parts.append(f"{where}(으)로 옮깁니다 — 지금 편성 중인 달부터 모든 연구소에 적용, 지난달 계층 · 소계는 그대로")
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
        at = (f"'{g('after_label')}' 열 바로 오른쪽에" if g("after_label")
              else f"'{g('before_label')}' 열 바로 왼쪽에" if g("before_label") else "맨 뒤에")
        return f"{sh} 시트 양식에 '{g('label')}' 열을 {at} 붙입니다 — 지금 편성 중인 달 양식부터, {where}."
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
    if name == "upsert_lab" and (g("new_parts") or g("part_names")):
        what = [f"파트 '{q.get('name')}' 추가" for q in g("new_parts") or []]
        what += [f"파트 {code} 이름을 '{nm}'(으)로 변경" for code, nm in (g("part_names") or {}).items()]
        return f"{g('name')}({g('lab_code')}) 연구소: " + " · ".join(what) + " — 지금 편성 중인 달부터 적용되고, 파트명이 업로드 양식의 파트 시트명이 됩니다."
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


async def _run_turn(
    messages: list[dict[str, Any]],
    context: dict[str, Any],
    depth: int = 0,
    guidelines: str = "",
    # 쓰기 전 검사용 DB 세션. 직접 열지 않고 받아 쓴다(요청 트랜잭션 안에서 읽어야 한다).
    db: Session | None = None,
) -> ChatResponse:
    turn = await llm_client.chat_turn(
        messages,
        build_system_prompt(context, guidelines, skills.prompt_block(skills.for_screen(screen_id(context)))),
        await _screen_mcp_tools(context),
    )
    messages = messages + [turn.message]

    if turn.call is None:
        text = turn.text
        if not text.strip():
            # 빈 응답을 그대로 돌려주면 아무 반응이 없는 것처럼 보여서 재시도 문구를 준다.
            text = "모델이 빈 응답을 반환했습니다(일시적인 과부하일 수 있습니다). 다시 시도해 주세요."
        check = _number_check_hint(text, messages[:-1], context, guidelines)
        if check is not None:
            if depth < MAX_TURNS and _number_checks_this_question(messages) < NUMBER_CHECK_RETRIES:
                return await _run_turn(messages + [{"role": "user", "content": check}], context, depth + 1, guidelines, db)
            # 확인하지 못한 답은 대화 기록에도 남기지 않는다 — 남으면 다음 질문에서 모델이 그 숫자를 다시 쓴다.
            text = NUMBER_CHECK_FAILED
            messages = messages[:-1] + [{"role": "model", "content": [{"text": text}]}]
        return ChatResponse(messages=[ChatMessage(**m) for m in messages], reply=text)

    call_id, name, args = turn.call
    args = _inject_agg_col_scope(name, _inject_sheet(name, args, context), context)
    off_screen = _off_screen_hint(name, context)
    if off_screen is not None:
        if depth >= MAX_TURNS:
            return ChatResponse(messages=[ChatMessage(**m) for m in messages], reply=off_screen)
        messages = messages + [llm_client.tool_result_message(call_id, off_screen, True)]
        return await _run_turn(messages, context, depth + 1, guidelines, db)
    if _is_write_tool(name, args):
        block_hint = _saved_query_name_hint(name, args, messages) or (
            _write_block_hint(name, args, context, db) if db is not None else None
        )
        if block_hint is not None:
            if depth >= MAX_TURNS:
                return ChatResponse(messages=[ChatMessage(**m) for m in messages], reply=block_hint)
            messages = messages + [llm_client.tool_result_message(call_id, block_hint, True)]
            return await _run_turn(messages, context, depth + 1, guidelines, db)
        return ChatResponse(
            messages=[ChatMessage(**m) for m in messages],
            reply=(
                upload_pending.write_note(name, args, context.get("upload_preview"))
                or _anomaly_write_note(name, args, db)
                or _guideline_write_note(name, args, db)
                or _saved_query_write_note(name, args, db)
                or turn.text
                or _default_write_note(name, args)
            ),
            pending=PendingTool(
                tool_use_id=call_id,
                name=name,
                input=upload_pending.pin_file(name, args, context.get("upload_preview")),
                destructive=_is_destructive_tool(name, args),
            ),
        )

    average_hint = _cost_average_hint(name, args, messages) or _cost_metric_basis_hint(name, args, messages)
    if average_hint is not None and depth < MAX_TURNS:
        messages = messages + [llm_client.tool_result_message(call_id, average_hint, True)]
        return await _run_turn(messages, context, depth + 1, guidelines, db)

    if depth >= MAX_TURNS:
        text, _ = await _tool_result_text(name, args, context)
        return ChatResponse(
            messages=[ChatMessage(**m) for m in messages],
            reply="도구 호출이 너무 길어져서 중단했습니다. 마지막 조회 결과: " + text[:500],
        )

    result_text, is_error = await _tool_result_text(name, args, context)
    messages = messages + [llm_client.tool_result_message(call_id, result_text, is_error)]
    return await _run_turn(messages, context, depth + 1, guidelines, db)


# ---------- 엔드포인트 ----------


@router.get("/chat/providers", response_model=ProviderInfo)
async def chat_providers() -> ProviderInfo:
    return ProviderInfo(available=llm_client.is_configured())


def _chat_guidelines(context: dict[str, Any], db: Session) -> str:
    """지금 화면의 계정에 걸리는 대화용 지침(전 계정 공통 + 그 계정)을 프롬프트 블록으로 읽는다.

    방금 등록한 지침이 바로 다음 답변부터 적용되도록 캐시하지 않고 매 요청마다 읽는다."""
    return guidelines_text(db, account_key=context.get("key") or "", applies_to="chat")


@router.post("/chat", response_model=ChatResponse)
async def chat(body: ChatRequest, db: Session = Depends(get_db)) -> ChatResponse:
    messages = [m.model_dump() for m in body.messages]
    return await _run_turn(messages, body.context, guidelines=_chat_guidelines(body.context, db), db=db)


@router.post("/chat/confirm", response_model=ChatResponse)
async def chat_confirm(body: ConfirmRequest, db: Session = Depends(get_db)) -> ChatResponse:
    messages = [m.model_dump() for m in body.messages]
    if body.approved:
        result_text, is_error = await _tool_result_text(body.pending.name, body.pending.input, body.context)
    else:
        result_text, is_error = "사용자가 이 작업을 취소했습니다.", True
    messages = messages + [llm_client.tool_result_message(body.pending.tool_use_id, result_text, is_error)]
    # 지침을 승인 직후에 다시 읽는다 — 방금 승인한 지침이 바로 이 답변부터 걸려야 한다.
    return await _run_turn(messages, body.context, guidelines=_chat_guidelines(body.context, db), db=db)
