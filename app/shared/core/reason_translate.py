"""해외연구소 증감사유(연구소가 영문으로 써 보낸 회신) → 보고용 한국어.

번역 결과는 text_translations에 원문과 짝지어 캐시한다 — 같은 원문은 계속 같은 한국어로 보이게 한다.
"""

import json
import re
from typing import Any

# 쓰지 않는 공급자 — 되살릴 때 같이 푼다.
# import anthropic
import httpx
from fastapi import HTTPException
from google import genai
from google.genai import types as genai_types

from app.shared.core.config import settings

# 한 번에 번역할 문장 수 상한. 한꺼번에 다 보내면 응답이 토큰 한도에 걸려 잘린다.
MAX_TEXTS = 40
# 원문 1건 길이 상한. overseas_reason_rows.remark_* 가 String(500)이다.
MAX_LEN = 500

# 용어 고정 — "같은 뜻을 매달 같은 단어로 쓰게" 하는 데만 쓴다. 보고서에 실리는 말이라 담당자 표현으로 적는다.
GLOSSARY: list[tuple[str, str]] = [
    ("basic salary", "기본급"),
    ("salary others", "기타 급여"),
    ("merit increase", "정기 인상분"),
    ("annual salary increase", "연봉 인상"),
    ("MBO accrual / bonus accrual", "MBO 충당금 / 상여 충당금"),
    ("retention bonus", "리텐션 보너스"),
    ("social security expense", "사회보험료"),
    ("health insurance premium", "건강보험료"),
    ("401K matching", "401K 매칭"),
    ("hire / new hires", "채용 / 신규 채용"),
    ("resignation", "퇴직"),
    ("headcount", "인원"),
    ("training / conference fee", "교육 / 컨퍼런스 참가비"),
    ("business trip", "출장"),
    ("depreciation", "상각비"),
    ("capex", "투자 집행"),
    ("office lease / rent", "임차료"),
    ("tape-out", "Tape-out"),
    ("evaluation board / sample", "평가 보드 / 샘플"),
    ("consulting / legal service", "컨설팅 / 법무 용역"),
    ("recruiting agency fee", "채용 대행 수수료"),
    ("SW license (EDA)", "SW 라이선스(EDA)"),
    ("cloud usage", "클라우드 사용량"),
    ("outsourcing", "외주용역"),
    ("design service", "설계 용역"),
    ("verification", "검증"),
    ("true-up", "정산"),
    ("refund", "환급"),
    ("reversal", "환입"),
    ("postponed / delayed to next year", "차년도 이연"),
]

_RULES = (
    "너는 반도체 해외연구소가 본사로 보낸 비용 증감사유(영문 회신)를 한국어 보고 문구로 옮긴다.\n"
    "규칙:\n"
    "1. 보고용 명사형 간결체로 쓴다 — 예: 'higher basic salary from new hires' → '신규 채용에 따른 기본급 증가'. "
    "'~했습니다'·'~입니다' 같은 서술형으로 풀지 마라. 문장 끝에 마침표를 붙이지 마라.\n"
    "2. 금액·비율·인원은 원문 표기를 그대로 유지한다 — '$449K'는 '$449K', 'avg 6%'는 '평균 6%', '2 engineers'는 '2명'. "
    "단위를 환산하거나(K$ → 억원 등) 숫자를 바꾸거나 없는 숫자를 만들지 마라.\n"
    "3. 한 칸에 사유가 둘 이상이면 ① ② ③ ④로 끊어서 한 줄로 붙인다 — "
    "예: '증가 사유: ① 기타 급여 $449K ② 인원 증가에 따른 기본급 $173K'.\n"
    "4. Increase/Decrease(또는 higher/lower, more/less)의 방향은 반드시 보존한다 — 증가를 감소로 옮기면 보고가 틀어진다.\n"
    "5. 월·분기 표기는 '4월'·'3분기'·'하반기'처럼 한국어로 옮긴다. 고유명사(IRS, CA State, ACAS, GPU, HBM4, "
    "401K, MBO, EDA, Tape-out 등)와 과제명·장비명은 원문 그대로 둔다.\n"
    "6. 원문에 없는 원인·금액·추측을 덧붙이지 마라. 요약이 필요하면 빼는 쪽으로 줄이고, 지어내지 마라.\n"
    "7. 영문이 아니라 이미 한국어인 원문은 손대지 말고 그대로 돌려준다.\n"
    "8. 뜻을 알 수 없어 번역할 수 없으면 그 항목만 null로 둔다 — 억지로 번역하지 마라.\n"
    "용어는 아래 표를 따른다(같은 뜻이면 매달 같은 단어로 써야 한다):\n"
    + "\n".join(f"- {en} → {ko}" for en, ko in GLOSSARY)
)

_OUTPUT_RULE = (
    '응답은 JSON 배열 하나만 출력한다 — 설명·머리말·코드펜스 없이 [{"i": 0, "ko": "..."}, ...] 형식. '
    "i는 입력 번호 그대로, ko는 번역문(번역 불가면 null)이다. 입력 개수와 출력 개수가 같아야 한다."
)


def normalize(text: str) -> str:
    """캐시 키와 LLM 입력에 같이 쓰는 정규화 — 공백 차이로 같은 문장을 두 번 번역하지 않게 한다."""
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _prompt(texts: list[str], guidelines: str = "") -> str:
    listed = "\n".join(f"{i}. {t}" for i, t in enumerate(texts))
    # 지침은 용어표 뒤에 둔다 — 담당자 지침이 용어표를 덮어쓸 수 있어야 한다. 규칙 1~8보다는 뒤다.
    extra = (
        f"\n담당자가 등록한 번역 지침(위 용어표보다 우선한다):\n{guidelines}\n" if guidelines else ""
        )
    return (
        f"{_RULES}\n\n{_OUTPUT_RULE}\n{extra}\n번역할 원문 {len(texts)}건:\n{listed}"
        )


def _parse(raw: str, count: int) -> list[str | None]:
    """가장 바깥 대괄호 구간만 떼어 읽는다(모델이 앞뒤 설명·코드펜스를 붙일 때가 있다).
    읽어낸 번호(i)만 채우고 나머지는 None — 빠진 건 다음 호출에서 다시 묻는다."""
    out: list[str | None] = [None] * count
    start, end = raw.find("["), raw.rfind("]")
    if start < 0 or end < start:
        return out
    try:
        items = json.loads(raw[start : end + 1])
    except json.JSONDecodeError:
        return out
    if not isinstance(items, list):
        return out
    for item in items:
        if not isinstance(item, dict):
            continue
        idx = item.get("i")
        if not isinstance(idx, int):
            # i가 없으면 버린다. 배열 순서로 때우면 순서가 섞였을 때 다른 연구소 칸에 들어가도 알 수 없다.
            continue
        ko = item.get("ko")
        if 0 <= idx < count and isinstance(ko, str) and ko.strip():
            out[idx] = normalize(ko)
    return out


def resolve_provider(provider: str | None) -> str:
    p = provider or settings.chat_provider
    if p != "gemini":
        raise HTTPException(status_code=400, detail=f"알 수 없는 provider: {p!r} (지금은 gemini만 가능)")
    return p


def engine_label(provider: str) -> str:
    """어느 모델이 번역했는지 행마다 남긴다 — 특정 모델이 낸 번역만 골라 다시 돌릴 때 필요하다."""
    model = {
        # "anthropic": settings.anthropic_model,
        "gemini": settings.gemini_model,
        # "ollama": settings.ollama_model,
    }[provider]
    return f"{provider}:{model}"[:40]


# 쓰지 않는 공급자 호출(되살릴 때 푼다).
# async def _call_anthropic(prompt: str) -> str:
#     if not settings.anthropic_api_key:
#         raise HTTPException(status_code=400, detail="ANTHROPIC_API_KEY가 설정되지 않았습니다. backend/.env에 넣어주세요.")
#     client = anthropic.AsyncAnthropic(api_key=settings.anthropic_api_key)
#     try:
#         resp = await client.messages.create(
#             model=settings.anthropic_model,
#             max_tokens=4096,
#             messages=[{"role": "user", "content": prompt}],
#         )
#     except anthropic.APIStatusError as e:
#         msg = (e.body or {}).get("error", {}).get("message") if isinstance(e.body, dict) else str(e)
#         raise HTTPException(status_code=502, detail=f"Anthropic API 오류: {msg or e}") from e
#     return "".join(b.text for b in resp.content if b.type == "text")
#
#
async def _call_gemini(prompt: str) -> str:
    if not settings.gemini_api_key:
        raise HTTPException(status_code=400, detail="GEMINI_API_KEY가 설정되지 않았습니다. backend/.env에 넣어주세요.")
    client = genai.Client(api_key=settings.gemini_api_key)
    try:
        resp = await client.aio.models.generate_content(
            model=settings.gemini_model,
            contents=prompt,
            config=genai_types.GenerateContentConfig(
                response_mime_type="application/json",
                thinking_config=genai_types.ThinkingConfig(thinking_level="low"),
                max_output_tokens=4096,
            ),
        )
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Gemini API 오류: {e}") from e
    parts = (resp.candidates[0].content.parts if resp.candidates else None) or []
    return "".join(p.text for p in parts if p.text and not p.thought)


# 쓰지 않는 공급자 호출(되살릴 때 푼다).
# async def _call_ollama(prompt: str) -> str:
#     try:
#         async with httpx.AsyncClient(base_url=settings.ollama_base_url, timeout=180.0) as client:
#             resp = await client.post(
#                 "/api/chat",
#                 json={
#                     "model": settings.ollama_model,
#                     "stream": False,
#                     "messages": [{"role": "user", "content": prompt}],
#                 },
#             )
#             resp.raise_for_status()
#             data: dict[str, Any] = resp.json()
#     except httpx.ConnectError as e:
#         raise HTTPException(
#             status_code=502, detail="Ollama 서버에 연결할 수 없습니다. `ollama serve`가 떠 있는지 확인하세요."
#         ) from e
#     except httpx.HTTPStatusError as e:
#         raise HTTPException(status_code=502, detail=f"Ollama 오류: {e.response.text}") from e
#     return (data.get("message") or {}).get("content") or ""
#
#
async def translate_batch(
    texts: list[str], provider: str | None = None, guidelines: str = ""
) -> list[str | None]:
    """정규화된 원문 리스트 → 같은 순서의 번역문 리스트(번역 못 한 건은 None).

    공급자 오류는 HTTPException으로 올려보낸다(원인이 보여야 담당자가 손쓴다). guidelines는
    호출부가 DB에서 읽어 넘기는 번역 지침이다."""
    if not texts:
        return []
    p = resolve_provider(provider)
    prompt = _prompt(texts, guidelines)
    raw = await _call_gemini(prompt)
    return _parse(raw, len(texts))


# ---------- 보고용 사유 초안 ----------
# 초안은 번역문에 증감액·증감률을 붙여 보고서에 실릴 한 줄로 만든다. 숫자는 다시 계산하지 않고
# 받아 쓴다 — 다시 계산하면 사유 문장과 바로 옆 칸 숫자가 어긋날 수 있다.
_DRAFT_RULES = (
    "너는 반도체 해외연구소 비용 증감사유를 본사 보고용 한 줄로 정리한다.\n"
    "규칙:\n"
    "1. 보고용 명사형 간결체 한 줄로 쓴다 — '~했습니다'로 풀지 말고, 문장 끝에 마침표를 붙이지 마라.\n"
    "2. 주어진 증감액·증감률을 문장에 반드시 넣되, 준 숫자를 그대로 쓰고 다시 계산하거나 바꾸지 마라.\n"
    "3. 원인은 회신 원문에 적힌 것만 쓴다. 원문에 없는 원인·금액·추측을 덧붙이지 마라 — "
    "원문이 비어 있거나 원인을 알 수 없으면 원인 없이 증감 사실만 적어라.\n"
    "4. 원인이 둘 이상이면 ① ② ③으로 끊어 한 줄로 붙인다.\n"
    "5. 회신 원문의 금액 표기($449K 등)는 원인 설명 안에서는 그대로 두고, 전체 증감액은 준 원화 값을 쓴다.\n"
    "6. 고유명사(IRS, 401K, MBO, Tape-out, GPU 등)와 과제명·장비명은 원문 그대로 둔다.\n"
    "7. 한 줄(120자 이내)로 끝내라.\n"
    "용어는 아래 표를 따른다:\n" + "\n".join(f"- {en} → {ko}" for en, ko in GLOSSARY)
)

_DRAFT_OUTPUT_RULE = (
    '응답은 JSON 객체 하나만 출력한다 — 설명·머리말·코드펜스 없이 {"ko": "..."} 형식. '
    "ko는 사유 한 줄이고, 쓸 수 없으면 null이다."
)


def _amount_text(diff: float | None, diff_pct: float | None) -> str:
    """증감액(원)을 억원 표기로 바꾼 설명 줄. 단위 환산을 모델에 맡기면 틀려서 미리 환산한다."""
    if diff is None:
        return "증감액: 알 수 없음"
    direction = "증가" if diff > 0 else "감소" if diff < 0 else "동일"
    parts = [f"증감액: {abs(diff) / 1e8:,.1f}억원 {direction}"]
    if diff_pct is not None:
        parts.append(f"증감률: {diff_pct:+.1f}%")
    return " · ".join(parts)


def _draft_prompt(
    source_ko: str,
    source_text: str,
    diff: float | None,
    diff_pct: float | None,
    guidelines: str = "",
    examples: list[tuple[str, str]] | None = None,
) -> str:
    body = source_ko or source_text or ""
    # 지침과 예시는 규칙 뒤·자료 앞 — 안전 규칙을 덮어쓰지 않으면서 "이렇게 써라"로 읽힌다.
    extra = ""
    if guidelines:
        extra += (
            "\n담당자가 등록한 작성 지침(위 규칙과 어긋나지 않는 범위에서 반드시 따라라):\n"
            f"{guidelines}\n"
            )
        if examples:
            # 담당자가 초안을 실제로 고쳐 쓴 사례 — 지침으로는 안 잡히는 말투가 여기서 전해진다.
            pairs = "\n".join(f"- 초안: {d}\n 담당자 확정: {f}" for d, f in examples)
            extra += (
                "\n담당자가 지난번 초안을 고쳐 쓴 사례(말투·표현을 여기에 맞춰라. "
                "내용·숫자는 가져오지 마라 — 다른 달의 다른 계정 사례다):\n"
                f"{pairs}\n"
                )
    return (
        f"{_DRAFT_RULES}\n\n{_DRAFT_OUTPUT_RULE}\n"
        f"{extra}\n"
        f"회신 원문(번역): {body or '(없음)'}\n"
        f"회신 원문(원본): {source_text or '(없음)'}\n"
        f"{_amount_text(diff, diff_pct)}"
    )


def _parse_draft(raw: str) -> str | None:
    """초안은 1건이라 객체로 받는다. 가장 바깥 중괄호 구간만 떼어 읽는다(_parse와 같은 이유)."""
    start, end = raw.find("{"), raw.rfind("}")
    if start < 0 or end < start:
        return None
    try:
        item = json.loads(raw[start : end + 1])
    except json.JSONDecodeError:
        return None
    ko = item.get("ko") if isinstance(item, dict) else None
    return normalize(ko) if isinstance(ko, str) and ko.strip() else None


async def draft_reason(
    source_ko: str,
    source_text: str = "",
    diff: float | None = None,
    diff_pct: float | None = None,
    provider: str | None = None,
    guidelines: str = "",
    examples: list[tuple[str, str]] | None = None,
) -> str | None:
    """번역문 + 증감 숫자 → 보고용 사유 초안 한 줄(만들 수 없으면 None).

    초안은 캐시하지 않는다 — 증감액이 달라지면 문장도 달라져야 한다.
    guidelines·examples(작성 지침 · 지난 수정 사례)는 호출부가 DB에서 읽어 넘긴다."""
    if not (source_ko or source_text):
        return None
    p = resolve_provider(provider)
    prompt = _draft_prompt(source_ko, source_text, diff, diff_pct, guidelines, examples)
    raw = await _call_gemini(prompt)
    return _parse_draft(raw)


# ---------- 회신 사유 묶음 요약 ----------
# 요약은 한 연구소의 여러 계정 회신을 가로질러 읽는다. 캐시하지 않는다 — 원문 묶음이 필터마다
# 달라지고, 번역 캐시에 섞으면 회신이 한 줄뿐인 연구소에서 번역 칸에 요약이 보이게 된다.
_SUMMARY_RULES = (
    "너는 반도체 해외연구소가 본사로 보낸 비용 증감사유(계정별 회신)를 담당자가 먼저 읽을 요약으로 정리한다.\n"
    "규칙:\n"
    "1. 3~5줄로 끝낸다. 각 줄은 '계정명: 원인(금액)' 꼴의 명사형 간결체로 쓰고, 문장 끝에 마침표를 붙이지 마라.\n"
    "2. 금액이 큰 계정, 또는 여러 계정에 걸쳐 같은 원인이 반복되는 것부터 앞에 놓는다.\n"
    "3. 같은 원인이 여러 계정에 걸쳐 있으면 한 줄로 묶어라 — 예: '인건비·복리후생: 신규 채용 3명 반영'.\n"
    "4. 금액·비율·인원은 원문 표기를 그대로 쓴다($449K는 $449K). 단위를 환산하거나 합산하지 마라 — "
    "여러 계정의 금액을 네가 더하면 환율이 섞여 화면 숫자와 어긋난다.\n"
    "5. 원문에 없는 원인·금액·추측을 덧붙이지 마라. 줄일 때는 빼는 쪽으로 줄여라.\n"
    "6. 증가/감소 방향은 반드시 보존한다.\n"
    "7. 고유명사(IRS, 401K, MBO, Tape-out, GPU 등)와 과제명·장비명은 원문 그대로 둔다.\n"
    "용어는 아래 표를 따른다:\n" + "\n".join(f"- {en} → {ko}" for en, ko in GLOSSARY)
)

_SUMMARY_OUTPUT_RULE = (
    '응답은 JSON 객체 하나만 출력한다 — 설명·머리말·코드펜스 없이 {"lines": ["...", "..."]} 형식. '
    "lines는 요약 줄의 배열(3~5개)이고, 요약할 내용이 없으면 빈 배열이다."
)


def _summary_prompt(items: list[tuple[str, str]], scope_label: str) -> str:
    listed = "\n".join(f"- {label}: {text}" for label, text in items)
    where = f"\n대상: {scope_label}" if scope_label else ""
    return f"{_SUMMARY_RULES}\n\n{_SUMMARY_OUTPUT_RULE}\n{where}\n회신 원문 {len(items)}건:\n{listed}"


def _parse_summary(raw: str) -> list[str]:
    """요약은 줄 배열 하나라 객체로 받는다(_parse_draft와 같은 이유로 바깥 중괄호 구간만 떼어 읽는다)."""
    start, end = raw.find("{"), raw.rfind("}")
    if start < 0 or end < start:
        return []
    try:
        item = json.loads(raw[start : end + 1])
    except json.JSONDecodeError:
        return []
    lines = item.get("lines") if isinstance(item, dict) else None
    if not isinstance(lines, list):
        return []
    return [normalize(x) for x in lines if isinstance(x, str) and x.strip()]


async def summarize_reasons(
    items: list[tuple[str, str]], scope_label: str = "", provider: str | None = None
) -> list[str]:
    """(계정명, 회신 원문) 묶음 → 담당자가 먼저 읽을 요약 3~5줄(만들 수 없으면 빈 배열).

    번역문이 아니라 원문을 넘긴다 — 한 번 더 옮기면 원문에서 멀어진다."""
    items = [(normalize(label), normalize(text)) for label, text in items if normalize(text)]
    if not items:
        return []
    p = resolve_provider(provider)
    prompt = _summary_prompt(items, scope_label)
    raw = await _call_gemini(prompt)
    return _parse_summary(raw)
