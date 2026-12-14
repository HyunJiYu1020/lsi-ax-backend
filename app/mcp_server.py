"""해외연구소 CRUD API(app/accounts/overseas/endpoints/ · app/shared/endpoints/)를 MCP 도구로 감싸는 로컬(stdio) 서버.

백엔드는 CRUD만 맡고, 이 서버는 그 HTTP API를 호출하는 얇은 어댑터다.
실행: `uv run python -m app.mcp_server` (FastAPI 서버가 먼저 떠 있어야 한다).
"""

import asyncio
import os
import re
from typing import Any

import httpx
from mcp.server.mcpserver import MCPServer

from app.accounts.overseas.services.aggregate import ANCHORABLE, TOP_ANCHOR, TOP_REF_ANCHOR, TOT_TREE
from app.accounts.overseas.cost_groups import CATEGORY_LABELS, COST_GROUP_DEFS, GROUP_CALC, resolve_leaves
from app.accounts.overseas.services.cost_adjust import forecast_months
from app.accounts.overseas.services import cost_metric
from app.accounts.overseas.services.cost_sandbox import HWPX_GUIDE, INPUT_GUIDE, PDF_GUIDE
from app.accounts.overseas.services import upload_pending

API_BASE = os.environ.get("SLSI_API_BASE", "http://localhost:8000/api/v1")

mcp = MCPServer("slsi-overseas", instructions="S.LSI 해외연구소 예산 데이터를 조회·수정하는 도구 모음.")

# 도구 호출마다 새 커넥션을 맺지 않도록 프로세스 생애 동안 하나만 재사용한다.
_client = httpx.AsyncClient(base_url=API_BASE, timeout=10.0)

# overseas.html의 OV_EL과 1:1로 맞춰야 한다.
# hc(인력)만 단위가 명(名)이고 나머지는 전부 $다(저장 단위 — 화면은 K$로 보여준다).
COST_CATEGORY_KEYS = (
    "hc(인력, 단위 명) · sal(급여) · bonus(상여) · welf(복리후생) · edu(교육훈련비) · travel(출장비) · "
    "dep(감가상각비) · amort(무형자산상각) · rent(임차료) · repair(수선비) · ins(보험료) · "
    "supp(개발소모품비) · test(인증테스트비) · ord(경상연구비) · comm(지급수수료) · it(전산비) · "
    "cons(일반소모품) · util(수도광열비) · car(차량유지비) · tel(통신비) · pub(도서인쇄비) · oth(잡비) · "
    "conv(회의비) · event(행사비) · social(교제비) · misc(기타경비) · tax(조세공과) · nonop(영업외수지)"
)

# upsert_extra_row의 anchor_key 유효값 — core.js OV_EL의 키. COST_CATEGORY_KEYS(위)의 리프 계정
# 전부 + 그룹 헤더(hr·asset·direct·gen·mgr·itx, 그룹 전체 맨 뒤에 붙음) + IT/외주 전용 계정.
ANCHOR_KEYS = (
    COST_CATEGORY_KEYS + " · hr(인원성경비, 그룹) · asset(자산성경비, 그룹) · direct(직접개발비, 그룹) · "
    "gen(일반운영비, 그룹) · mgr(통제성경비, 그룹) · itx(IT 관련 비용, 그룹) · eda(EDA Tool) · "
    "emu(Emulator) · swl(SW/License구매) · svr(SVR/Storage임대) · itoth(IT 기타) · outs(외주용역비) · "
    "__none__(합산 제외 — 표시만 하고 어느 합계에도 안 들어감)"
)

# 추가 행을 붙여도 개발비 총계에 안 잡히는 자리(집계표의 참고 행 — 총계 트리 밖).
# 분류가 바뀌면 따라가도록 실제 트리에서 뽑는다.
_REF_ONLY_ANCHORS = tuple(sorted(k for k in ANCHORABLE if k not in TOT_TREE and k != "pct"))
ANCHOR_REF_ONLY = " · ".join(f"{k}({CATEGORY_LABELS[k]})" for k in _REF_ONLY_ANCHORS)

# 계정 한글명·집계 그룹 정의는 cost_groups.py가 단일 원본이다. chat.py가 CATEGORY_LABELS를
# 여기서 import해 쓰므로 이름을 그대로 재노출한다.
_resolve_leaves = resolve_leaves


async def _get(path: str, params: dict[str, Any] | None = None) -> Any:
    r = await _client.get(path, params={k: v for k, v in (params or {}).items() if v is not None})
    r.raise_for_status()
    return r.json()


async def _put(path: str, body: dict[str, Any]) -> Any:
    # None은 "안 보냄"으로 취급 — null로 보내면 int 스키마 필드 검증에서 막힌다.
    r = await _client.put(path, json={k: v for k, v in body.items() if v is not None})
    r.raise_for_status()
    return r.json()


async def _post(path: str, body: dict[str, Any]) -> Any:
    r = await _client.post(path, json=body)
    r.raise_for_status()
    return r.json()


async def _delete(path: str, params: dict[str, Any]) -> Any:
    r = await _client.delete(path, params=params)
    r.raise_for_status()
    return r.json()


@mcp.tool()
async def list_labs(as_of: int) -> Any:
    """해외연구소(연구소·파트) 기준정보 목록을 반환한다. 연구소가 늘어나면 이 목록도 같이 늘어난다.

    as_of(YYYYMM 6자리 정수, 예: 202609)는 필수다 — 기준정보는 달마다 값이 있어서, 그 달에 쓰던 기준정보를
    돌려준다. 기준정보를 바꿔도 지난 달은 바뀌기 전 값으로 계산되므로, "지난달 보고서에서 그 연구소 통화가
    뭐였나"면 그 달을 넣어라. 사용자가 달을 말하지 않았으면 사용자가 보고 있는 편성 월을
    넣고, 그것도 모르면 몇 월 기준인지 물어라."""
    return await _get("/overseas/labs", {"as_of": as_of})


@mcp.tool(
    description=(
        "연구소 하나를 추가하거나 수정한다 — 다른 연구소는 전혀 건드리지 않는다. 수정은 list_labs로 찾은 "
        "그 연구소의 lab_code를 넣고, 새 연구소는 lab_code를 비워라(서버가 이름과 상관없는 번호 LAB21로 만든다 — "
        "연구소명은 나중에 바뀔 수 있어 코드를 이름에서 만들지 않는다). name·currency·is_active를 넣어라.\n"
        "(헷갈리기 쉬움) 사용자가 '연구소'를 추가·수정해달라고 하면 표의 행(upsert_extra_row)이 아니라 "
        "이 도구다 — '베트남 연구소 추가해줘. 통화는 VND'처럼 통화나 사용 여부를 같이 말하면 확실히 "
        "이 도구다. 통화만 바꿔달라고 해도 이 도구를 쓴다(이름은 list_labs로 확인해서 그대로 넣어라). "
        "새 연구소를 추가하기 전에는 list_labs로 같은 이름의 연구소가 이미 있는지 반드시 먼저 확인해라. "
        "그 연구소가 어떤 시트(비용·증감사유·외주용역)를 내는지 바꾸는 건 이 도구가 아니라 "
        "upsert_lab_sheet/delete_lab_sheet다.\n"
        "기준정보는 지금 편성 기준월에만 저장된다(몇 월부터인지는 서버가 정한다). 지난 달은 조회 전용이라 "
        "바뀌기 전 값으로 그대로 남는다(통화를 바꿔도 지난달 보고 숫자가 소급해서 달라지지 않는다). "
        "사용자가 '예전 것도 다 바꿔줘'라고 해도 지난 달은 고칠 수 없다고 알려라.\n"
        "(통화를 넣거나 바꿀 때는 환율을 같이 챙겨라) 연구소 통화는 환율표와 따로 관리돼서, 환율이 "
        "없는 통화로 등록해도 아무것도 막히지 않는다 — 집계가 멈추는 게 아니라 조용히 환산을 "
        "건너뛴다. 그래서 통화를 처음 넣거나 바꾸는 요청이면 먼저 get_fx_currency_coverage로 그 "
        "통화 환율이 있는지 확인하고, 없으면 연구소 등록안과 함께 '환율도 같이 입력해야 한다'고 "
        "알려라. 저장 후 응답에 fx_warning이 들어 있으면(서버가 확인한 사실이다) 그 내용을 반드시 "
        "사용자에게 전하고 환율 입력을 요청해라 — 받은 값은 upsert_fx_rate로 넣는다. 연구소 등록 "
        "자체는 환율이 없어도 성공하니, 등록에 실패했다고 말하지 마라.\n"
        "(파트) 파트 추가 · 파트명 변경도 이 도구다. 먼저 list_labs로 그 연구소 행들을 봐라 — part_code가 "
        "TOTAL이 아닌 행이 있으면 파트가 나뉜 연구소이고, part_code가 비어 있는 한 행뿐이면 파트가 없는 "
        "연구소다. 파트가 없는 연구소에는 파트를 붙일 수 없다(그 연구소 비용이 어느 파트 것인지 나눌 수 "
        "없어서다) — 호출하지 말고 그렇게 설명해라. 파트를 붙일 때는 lab_code · name · currency · "
        "is_active를 list_labs에 나온 지금 값 그대로 넣고 new_parts=[{\"name\": 파트명, \"is_active\": true}]를 "
        "더한다. 파트코드는 서버가 P1 · P2 …로 만든다. 파트명을 바꿀 때는 part_names={파트코드: 새 파트명}. "
        "파트명은 업로드 양식의 파트 비용 시트명이 되므로 같은 연구소의 다른 파트명 · 시트명과 겹치면 거부된다. "
        "파트를 빼는 것은 delete_lab_part다."
    )
)
async def upsert_lab(
    name: str,
    currency: str,
    lab_code: str | None = None,
    is_active: bool = True,
    new_parts: list[dict[str, Any]] | None = None,
    part_names: dict[str, str] | None = None,
) -> Any:
    body: dict[str, Any] = {"lab_code": lab_code, "name": name, "currency": currency, "is_active": is_active}
    if new_parts:
        body["new_parts"] = new_parts
    if part_names:
        body["part_names"] = part_names
    return await _put("/overseas/labs/one", body)


@mcp.tool()
async def delete_lab(lab_code: str) -> Any:
    """연구소 하나를 삭제한다(다른 연구소는 안 건드림). 그 연구소의 비용 데이터는 안 지워지고 집계에서만 빠진다."""
    return await _delete("/overseas/labs/one", {"lab_code": lab_code})


@mcp.tool()
async def list_lab_sheets(lab_code: str | None = None) -> Any:
    """연구소(lab_code)별 워크북 시트 구성(비용|증감분석|외주용역비 내역)을 조회한다.
    대부분 3개 시트지만 SARC(+ACL)는 비용 시트만 있다. lab_code 생략 시 전체."""
    return await _get("/overseas/lab-sheets", {"lab_code": lab_code})


@mcp.tool(
    description=(
        "연구소(lab_code)에 시트 하나를 배정한다(업로드 양식에 새 시트 종류를 추가할 때 씀). "
        "sheet_key가 아직 없는 새 종류(예: '인건비')면 먼저 upsert_common_code"
        "(group_code='OVERSEAS_SHEET_TYPE', code=sheet_key, name=표시할 한글 이름)로 그 시트 종류를 "
        "등록한 다음 이 도구를 불러야 한다 — 등록 안 된 sheet_key를 넣으면 거부된다. "
        "이 도구는 '그 연구소가 이 시트를 쓴다'는 배정만 하는 것이고, 실제 시트 내용(행)은 "
        "list_sheet_rows/upsert_sheet_row로 따로 채운다."
    )
)
async def upsert_lab_sheet(lab_code: str, sheet_key: str, sheet_order: int = 0) -> Any:
    return await _put("/overseas/lab-sheets", {"lab_code": lab_code, "sheet_key": sheet_key, "sheet_order": sheet_order})


@mcp.tool()
async def delete_lab_sheet(lab_code: str, sheet_key: str) -> Any:
    """연구소에서 시트 배정을 뗀다(그 시트에 이미 채운 행 데이터는 지워지지 않고 남는다)."""
    return await _delete("/overseas/lab-sheets", {"lab_code": lab_code, "sheet_key": sheet_key})


NO_VALUE_NOTE = "값 없음 — 모든 달이 빈칸이다(0이 아니다). 0으로 답하지 말고 값이 없다고 알려라."


def _compute_stats(months: dict[str, float | None]) -> dict[str, Any]:
    """월별 금액에서 sum/avg/max/min/전월대비 증감률을 직접 계산해 넣는다 — LLM이 월별 숫자를 직접
    더하거나 어느 게 최댓값인지 훑다가 생기는 오차를 원천적으로 없애려는 목적.

    빈칸(None)인 달은 0으로 치지 않고 건너뛴다 — 0으로 치면 평균이 낮아진다. 통계는 값이 있는 달만으로 내고,
    어느 달이 비었는지 blank_months로 알린다. 달은 있는데 전부 빈칸이면 통계를 내지 않는다(sum · avg가 null)."""
    periods = sorted(int(p) for p in months)
    filled = [p for p in periods if months[str(p)] is not None]
    if periods and not filled:
        return {"sum": None, "avg": None, "mom_pct_change": {}, "blank_months": periods, "note": NO_VALUE_NOTE}
    vals = [months[str(p)] for p in filled]
    stats: dict[str, Any] = {
        "sum": round(sum(vals), 2),
        "avg": round(sum(vals) / len(vals), 2) if vals else 0.0,
    }
    if filled:
        max_p = max(filled, key=lambda p: months[str(p)])
        min_p = min(filled, key=lambda p: months[str(p)])
        stats["max"] = {"month": max_p, "amount": months[str(max_p)]}
        stats["min"] = {"month": min_p, "amount": months[str(min_p)]}
    mom: dict[str, float] = {}
    for prev_p, cur_p in zip(periods, periods[1:]):
        prev_v, cur_v = months[str(prev_p)], months[str(cur_p)]
        # 앞뒤 달 가운데 하나라도 빈칸이면 전월 대비를 내지 않는다.
        if prev_v is not None and cur_v is not None and prev_v != 0:
            mom[str(cur_p)] = round((cur_v - prev_v) / abs(prev_v) * 100, 2)
    stats["mom_pct_change"] = mom  # 그 달이 "전월 대비 몇 % 증감"인지, period(월) -> % 로
    if len(filled) < len(periods):
        stats["blank_months"] = [p for p in periods if months[str(p)] is None]
        stats["note"] = "빈칸인 달(blank_months)은 합계 · 평균에서 뺐다 — 평균은 값이 있는 달 수로 나눈 값이다."
    return stats


def _sum_leaves_by_month(rows: list[dict[str, Any]], leaves: set[str]) -> dict[str, float | None]:
    """집계 행의 월별 값 = 그 달 리프 계정의 합. 빈칸인 리프는 건너뛰고, 그 달 리프가 전부 빈칸이면 그 달도 빈칸이다."""
    months: dict[str, float | None] = {}
    for r in rows:
        if r["category_key"] not in leaves:
            continue
        key = str(r["month"])
        months.setdefault(key, None)
        if r["amount"] is not None:
            months[key] = round((months[key] or 0.0) + r["amount"], 2)
    return months


def _summarize_cost_entries(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """월별 12행을 (lab_pk, version_type, category_key, yyyymm) 묶음 1행으로 접어 통계를 계산한다. 이 한
    헤더(연구소×버전×계정×연월) 안에서 끝나는 통계는 여기서 다 계산해주고, 헤더를 넘나드는 비교(다른
    연구소·다른 연월과 비교 등)만 calculate 도구로 넘기면 된다."""
    groups: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    for r in rows:
        key = (r["lab_pk"], r["version_type"], r["category_key"], r["yyyymm"])
        g = groups.setdefault(
            key,
            {
                "lab_pk": r["lab_pk"], "version_type": r["version_type"], "category_key": r["category_key"],
                "yyyymm": r["yyyymm"], "year": r["year"], "months": {},
            },
        )
        g["months"][str(r["month"])] = r["amount"]
    out = []
    for g in groups.values():
        g.update(_compute_stats(g["months"]))
        # 실제 실행되는 조회를 사람이 읽을 SQL로 보여준다. 바인드 변수 대신 리터럴로 꽂아야
        # 무슨 값으로 조회했는지 한눈에 보인다.
        g["query"] = (
            "SELECT ced.period, ced.amount\n"
            "FROM cost_entries ce JOIN cost_entry_details ced ON ced.cost_entry_id = ce.id\n"
            "  JOIN cost_scenarios cs USING (account_key, yyyymm, version_type, scenario_code)\n"
            f"WHERE ce.account_key = 'overseas' AND ce.scope_code = '{g['lab_pk']}'\n"
            f"  AND ce.version_type = '{g['version_type']}' AND ce.category_code = '{g['category_key']}'\n"
            f"  AND ce.yyyymm = {g['yyyymm']} AND cs.is_final AND ced.period_type = 'MONTH'\n"
            "ORDER BY ced.period;"
        )
        out.append(g)
    return out


@mcp.tool(
    description=(
        "비용 데이터를 조회한다. version_type: forecast(속보)|actual(실적). "
        'yyyymm: 이 비용 헤더가 편성된 기준 연월 YYYYMM 6자리 정수(필수, 예: 202609). '
        f'lab_pk 예: "SARC:CPU", "SSIR". category_key(전체 목록, 헷갈리지 말 것): {COST_CATEGORY_KEYS}. '
        "주의: forecast와 actual은 서로 다른 헤더라 같은 yyyymm이라도 따로 조회해야 한다 — forecast는 "
        "그 시점에 전망한 1~12월 전체, actual은 그때까지 마감 확정된 달만 있다. "
        "결과의 'sum'(합계)·'avg'(월평균)·'max'/'min'({month, amount})·'mom_pct_change'(월:전월대비 "
        "%, 그 헤더 안의 통계)는 서버가 이미 계산해서 넣은 값이다 — months 안의 숫자들을 직접 다시 "
        "더하거나, 어느 게 최댓값인지 비교하거나, 증감률을 계산하지 말고 이 필드들을 그대로 써라(직접 "
        "계산하면 틀리기 쉽다). 이 헤더를 넘어서는 비교(다른 연구소·다른 연월·다른 계정과 비교)만 "
        "calculate 도구로 계산해라. "
        "주의: '개발비'·'인건비' 등 그리드 '구분'에 보이는 집계 행은 category_key 하나로 바로 조회되지 "
        "않는다 — 여러 리프 계정의 합이다. 이런 집계는 여기서 직접 더하지 말고 반드시 get_cost_group "
        "도구를 써라(리프를 빠뜨리거나 잘못 더할 위험이 없게 서버가 계산해서 돌려준다)."
    )
)
async def list_cost_entries(
    yyyymm: int,
    version_type: str,
    lab_pk: str | None = None,
    category_key: str | None = None,
) -> Any:
    rows = await _get(
        "/overseas/cost-entries",
        {"yyyymm": yyyymm, "version_type": version_type, "lab_pk": lab_pk, "category_key": category_key},
    )
    return _summarize_cost_entries(rows)


@mcp.tool(
    description=(
        "'개발비'·'인건비' 등 그리드 '구분'에 보이는 집계 행(여러 리프 계정의 합) 하나를 조회한다. "
        f"group_key 유효값과 정의: {COST_GROUP_DEFS}. 리프 계정을 직접 list_cost_entries로 일일이 "
        "조회해서 손으로 더하지 마라(리프를 빠뜨리거나 계산이 틀리기 쉽다) — 이 도구가 내부적으로 "
        "모든 리프를 가져와 정확히 더해서 돌려준다. 반환값은 list_cost_entries와 같은 모양"
        "(months·sum·avg·max·min·mom_pct_change)이며 이 필드들도 서버가 이미 계산한 값이니 그대로 "
        "써라. '인당 개발비'처럼 다른 집계(예: hc)로 나눠야 하면, 이 도구로 분자를 구하고 "
        "list_cost_entries(category_key='hc')로 분모를 구한 뒤 combine_series(op=div_elementwise)로 "
        "나눠라(직접 나누지 마라)."
    )
)
async def get_cost_group(group_key: str, yyyymm: int, version_type: str, lab_pk: str | None = None) -> Any:
    if group_key not in GROUP_CALC:
        return {"error": f"알 수 없는 group_key: {group_key!r} (유효값: {', '.join(GROUP_CALC)})"}
    leaves = set(_resolve_leaves(group_key))
    rows = await _get("/overseas/cost-entries", {"yyyymm": yyyymm, "version_type": version_type, "lab_pk": lab_pk})
    months = _sum_leaves_by_month(rows, leaves)
    result: dict[str, Any] = {
        "lab_pk": lab_pk, "version_type": version_type, "group_key": group_key, "yyyymm": yyyymm, "months": months,
        "leaves_summed": sorted(leaves),
    }
    result.update(_compute_stats(months))
    return result


async def _lab_series(yyyymm: int, version_type: str, lab_pk: str, category_key: str | None, group_key: str | None) -> dict[str, Any]:
    if group_key:
        leaves = set(_resolve_leaves(group_key))
        rows = await _get("/overseas/cost-entries", {"yyyymm": yyyymm, "version_type": version_type, "lab_pk": lab_pk})
        months = _sum_leaves_by_month(rows, leaves)
    else:
        rows = await _get(
            "/overseas/cost-entries",
            {"yyyymm": yyyymm, "version_type": version_type, "lab_pk": lab_pk, "category_key": category_key},
        )
        months = {str(r["month"]): r["amount"] for r in rows}
    result: dict[str, Any] = {"lab_pk": lab_pk, "months": months}
    result.update(_compute_stats(months))
    return result


@mcp.tool(
    description=(
        "여러 연구소의 같은 계정(category_key)·집계(group_key)를 한 번에 비교한다. "
        "'연구소별로', '전체 연구소', '연구소마다' 같은 요청은 list_cost_entries/get_cost_group을 "
        "연구소 수만큼 따로따로 부르지 말고 반드시 이 도구 하나로 받아라 — 연구소가 10곳 넘는 상태에서 "
        "하나씩 따로 부르면 도구 호출 한도에 걸려 응답이 중간에 끊기거나, 모델이 나머지 연구소 값을 "
        "실제로 조회하지 않고 지어내서(예: 전부 0으로) 답하는 사고로 이어진다(실제로 발생한 사례). "
        "category_key(리프 계정)·group_key(집계 행, 예: outs처럼 하위가 없으면 category_key) 중 "
        f"정확히 하나만 넣어라. group_key 유효값: {', '.join(GROUP_CALC)}. lab_pks를 생략하면 "
        "list_labs의 활성 연구소 전체를 대상으로 한다. 반환은 연구소당 1개씩 담긴 리스트고, 각 항목은 "
        "list_cost_entries와 같은 모양(months·sum·avg·max·min·mom_pct_change, 서버가 이미 계산한 값)"
        "이다 — 숫자를 다시 더하거나 비교하지 말고 그대로 써라. 어떤 연구소에 그 yyyymm·version_type 데이터가 "
        "아예 없으면 months가 빈 배열(sum=avg=0)로 돌아오는데, 이건 '그 연구소는 데이터가 없다'는 "
        "뜻이지 조회를 안 한 게 아니다 — 돌려받지 못한 연구소가 있을 수는 없으니(이 도구는 넣은 "
        "lab_pks 전부를 항상 다 조회해서 돌려준다), 반환된 리스트에 없는 연구소를 네가 따로 0으로 "
        "지어내 추가하지 마라."
    )
)
async def list_cost_across_labs(
    yyyymm: int, version_type: str, category_key: str | None = None, group_key: str | None = None,
    lab_pks: list[str] | None = None,
) -> Any:
    if bool(category_key) == bool(group_key):
        return {"error": "category_key와 group_key 중 정확히 하나만 넣어라"}
    if group_key and group_key not in GROUP_CALC:
        return {"error": f"알 수 없는 group_key: {group_key!r} (유효값: {', '.join(GROUP_CALC)})"}
    if not lab_pks:
        labs = await _get("/overseas/labs", {"as_of": yyyymm})
        # 합계 행(part_code="TOTAL")은 제외한다 — 파트와 같이 돌려주면 연구소별 합계가 이중으로 세어진다.
        # lab_pks를 직접 넣은 경우에는 넣은 그대로 조회한다.
        lab_pks = [
            lab["pk"] for lab in labs
            if lab.get("is_active", True) and (lab.get("part_code") or "").upper() != "TOTAL"
        ]
    return await asyncio.gather(*(_lab_series(yyyymm, version_type, pk, category_key, group_key) for pk in lab_pks))


# 모델에게 돌려주는 칸 수 상한. 수천 칸을 넘기면 모델이 옮겨 적다가 숫자를 틀린다 — 넘으면 값 없이 좁히라고 답한다.
COST_TABLE_MAX_CELLS = 1200


@mcp.tool(
    description=(
        "취합 비용표를 여러 해 · 여러 연구소 · 여러 계정으로 한 번에 조회한다(읽기 전용). '24년부터 26년까지', "
        "'작년이랑 올해', '연구소별 3개년 인건비'처럼 한 해를 넘는 기간이나 표를 통째로 볼 때 쓴다. "
        "yyyymm · version_type · scenario_code는 화면이 보는 버전으로 서버가 채운다(네가 정하지 않는다). "
        "from_year · to_year: 조회할 연도 범위(예: 2024, 2026). 비우면 화면 버전의 해 하나. "
        "version_types: 버전마다 펼치기 — ['forecast'](속보) · ['actual'](실적) · ['forecast', 'actual'](둘 다). 주면 "
        "범위 안 달마다(화면 버전의 달까지) 그 버전을 하나씩 읽어 버전마다 그 해 1~12월 · 1~4Q · 연간을 옆으로 잇는다"
        "(grain은 쓰이지 않는다). 비우면 해마다 버전 하나다. "
        "grain: month(월) | quarter(분기) | year(연) — 물은 단위에 맞춰 골라라. 분기 · 연간 값은 서버가 계산한다"
        "(인력은 평균, 금액은 합계 — 금액의 평균이 아니다. 평균 · 인당 값 · 비중 · 증감률은 get_cost_metric으로 구한다). "
        "연구소: labs에 연구소 코드('SARC') · 파트 pk('SARC:CPU') · 'ALL'을 나열하거나, labs를 비우고 split을 "
        "sum(전체 연구소 한 묶음, 기본) | lab(연구소마다) | part(파트마다)로 줘라. "
        f"categories: 계정 키 목록 — {COST_CATEGORY_KEYS} · 집계 행({', '.join(GROUP_CALC)}) · tot(개발비(매출)) · "
        "B(MARK UP) · pct(%). 표에 보이는 줄 이름(추가 행 이름 포함)으로 적어도 된다. 비우면 표의 모든 줄이라 "
        "칸이 많아진다 — 물은 계정만 넣어라. "
        "value: final(최종 = 원본 + 조정, 기본) | orig(원본) | adjust(조정값만). "
        "결과: sources = 해마다 읽은 버전(label · has_data · note) — 화면 버전이 담은 해는 화면 버전, 그보다 앞선 "
        "해는 그 해 12월 실적이다(version_types를 주면 펼친 버전마다 하나). has_data=false인 해(버전)는 값이 전부 null이고 "
        "note가 이유다 — 버전마다 펼칠 때는 그 버전의 열이 아예 없다. rows[].values = "
        "기간 키('2025' · '2025-Q1' · '2025-01' · 버전마다면 '202503-forecast-01' · '202503-forecast-Q1' · '202503-forecast-Y') → 값. format이 usd면 $ 단위(K$ 아님), hc면 명, pct면 %. "
        "null은 0이 아니라 '올라온 값이 없음'이다. too_large=true가 오면 값이 없다 — message대로 좁혀 다시 불러라. "
        "saved: 저장한 조회 이름. 주면 그 조회의 조건(연도 · 단위 · 연구소 · 계정 · 값)으로 읽는다 — 이때 grain 등 "
        "나머지 조건 인자는 쓰이지 않는다."
    )
)
async def get_cost_table(
    yyyymm: int,
    version_type: str,
    grain: str = "year",
    from_year: int | None = None,
    to_year: int | None = None,
    labs: list[str] | None = None,
    split: str = "sum",
    categories: list[str] | None = None,
    value: str = "final",
    scenario_code: str | None = None,
    saved: str | None = None,
    version_types: list[str] | None = None,
) -> Any:
    name, query, error = await _cost_query_body(
        yyyymm, version_type, scenario_code, saved,
        {"from_year": from_year, "to_year": to_year, "grain": grain, "labs": labs or None, "split": split,
         "categories": categories or None, "value": value, "version_types": version_types or None},
    )
    if error:
        return {"error": error}
    out = await _post("/overseas/cost-query", query)
    head = {"query": query, "summary": out["summary"], "scenario_code": out["scenario_code"], "sources": out["sources"]}
    if name:
        head["saved"] = name
    if out["n_cells"] > COST_TABLE_MAX_CELLS:
        return {
            **head, "too_large": True, "n_rows": len(out["series"]), "n_periods": len(out["periods"]),
            "message": (
                f"{len(out['series'])}줄 × {len(out['periods'])}기간 = {out['n_cells']}칸이라 한 번에 읽을 수 없다"
                f"(상한 {COST_TABLE_MAX_CELLS}칸). categories로 계정을 고르거나, 연구소를 줄이거나, grain을 quarter · year로 "
                "바꿔 다시 불러라. 표 전체를 보려는 요청이면 좁히지 말고, 답 아래 [결과 보기]에서 전체 표와 엑셀을 받을 수 "
                "있다고 안내해라(화면이 이 조건으로 다시 조회해 보여준다)."
            ),
        }
    keys = [p["key"] for p in out["periods"]]
    return {
        **head,
        "unit": "format: usd = $ 단위(K$ 아님) · hc = 명 · pct = %. null = 올라온 값이 없음(0이 아니다).",
        "rows": [
            {
                "scope": r["scope"], "lab": r["scope_label"], "key": r["key"], "label": r["label"], "format": r["format"],
                "values": {k: (None if v is None else round(v, 2)) for k, v in zip(keys, r["values"])},
            }
            for r in out["series"]
        ],
    }


async def _cost_query_body(
    yyyymm: int, version_type: str, scenario_code: str | None, saved: str | None, spec: dict[str, Any]
) -> tuple[str | None, dict[str, Any], str | None]:
    """조회 조건을 API 본문으로 — (저장한 조회 이름, 본문, 실패 안내). saved를 주면 저장한 조건이 spec을 대신한다."""
    name = None
    if saved:
        found = await _saved_query(saved)
        if found is None:
            return None, {}, await _no_saved_query(saved)
        name, spec = found["name"], found["spec"]
    query = {
        k: v for k, v in {"yyyymm": yyyymm, "version_type": version_type, "scenario_code": scenario_code, **spec}.items()
        if v is not None
    }
    return name, query, None


@mcp.tool(
    description=(
        "취합 비용표 조회 결과를 파이썬 코드로 가공한다(읽기 전용 — 데이터는 바뀌지 않는다). 정렬 · 걸러내기 · 피벗 · "
        "모양 바꾸기처럼 조회 값을 다시 엮어야 하는 요청, 그리고 원하는 모양의 엑셀 · 그림 · PDF · PPT · "
        "한글(hwpx) 파일을 만들어 달라는 요청에 쓴다. 값을 그대로 보는 요청은 get_cost_table, 평균 · 인당 값 · 비중 · "
        "증감률을 숫자로 답하는 요청은 get_cost_metric이다. "
        "metric · basis(· sort · by_year): 파일 · 그림에 평균 · 인당 값 · 비중 · 증감률이 들어가야 하면 get_cost_metric과 "
        "같은 값을 넣어라(sort를 주면 metric.csv가 그 순서로 온다 — 코드에서 다시 정렬하지 말고 파일 순서를 그대로 써라) — 서버가 계산한 결과가 ../in/metric.csv(scope, lab, key, label, format, period, value, 계산에 넣은 값들, "
        "note)와 ../in/metric.json으로 같이 온다. 코드에서 이 계산을 직접 하지 말고 그 파일의 value를 그대로 써라. basis는 "
        "사용자가 고른 것만 넣는다(get_cost_metric 설명과 같다). "
        "조회 조건 인자(from_year · to_year · grain · labs · split · categories · value · saved)는 get_cost_table과 같고, "
        "yyyymm · version_type · scenario_code는 서버가 화면 값으로 채운다. 서버가 그 조건으로 조회한 결과를 파일로 넘기고 "
        "code를 격리된 곳에서 한 번 실행한다. "
        f"code: {INPUT_GUIDE} "
        "쓸 수 있는 것: 파이썬 표준 라이브러리 · pandas · openpyxl · matplotlib(한글 글꼴이 설정돼 있다 — 글꼴 설정을 바꾸지 마라) · "
        "python-pptx · python-hwpx · reportlab. "
        f"{HWPX_GUIDE} "
        f"{PDF_GUIDE} "
        "네트워크 · 다른 파일 · DB에는 닿지 않는다. 20초 안에 끝나야 한다. "
        "결과: ok · output(코드가 print한 글) · error(실패했을 때의 오류 글) · files(만든 파일 이름과 크기) · "
        "sources(해마다 읽은 버전). ok=false면 error를 보고 코드를 고쳐 다시 불러라. "
        "skill: load_skill로 읽은 스킬의 파일(양식 · 코드)을 쓸 때만 그 스킬 이름을 넣는다 — 그 파일들이 조회 결과와 같은 "
        "../in/ 폴더에 놓인다."
    )
)
async def run_cost_analysis(
    code: str,
    yyyymm: int,
    version_type: str,
    grain: str = "year",
    from_year: int | None = None,
    to_year: int | None = None,
    labs: list[str] | None = None,
    split: str = "sum",
    categories: list[str] | None = None,
    value: str = "final",
    scenario_code: str | None = None,
    saved: str | None = None,
    skill: str | None = None,
    metric: str | None = None,
    basis: str | None = None,
    sort: str | None = None,
    by_year: bool = False,
) -> Any:
    name, query, error = await _cost_query_body(
        yyyymm, version_type, scenario_code, saved,
        {"from_year": from_year, "to_year": to_year, "grain": grain, "labs": labs or None, "split": split,
         "categories": categories or None, "value": value},
    )
    if error:
        return {"error": error}
    pick = None
    if metric:
        basis, ask = _metric_basis(metric, basis, query)
        if ask:
            return {"error": ask}
        pick = {"metric": metric, "basis": basis, "sort": sort or None, "by_year": by_year}
    out = await _post("/overseas/cost-analysis", {"query": query, "code": code, "skill": skill or None, "metric": pick})
    result: dict[str, Any] = {
        "query": query, "summary": out["summary"], "sources": out["sources"], "ok": out["ok"], "output": out["stdout"],
        "files": out["files"],
    }
    if name:
        result["saved"] = name
    if not out["ok"]:
        result["error"] = "20초 안에 끝나지 않아 멈췄다." if out["timed_out"] else out["stderr"][-3000:]
    if out["dropped"]:
        result["dropped"] = out["dropped"]
    return result


def _metric_basis(metric: str, basis: str | None, query: dict[str, Any]) -> tuple[str | None, str | None]:
    """표준 계산식의 기준 — (쓸 기준, 사용자에게 물으라는 글). 고를 것이 하나뿐이면 그것을 쓰고, 여럿인데 기준이
    없거나 이 조건에서 못 쓰는 기준이면 계산하지 않고 보기를 돌려준다."""
    if metric not in cost_metric.METRICS:
        return None, f"알 수 없는 metric: {metric!r} (유효값: {', '.join(cost_metric.METRICS)})"
    opts = cost_metric.options(
        metric, query.get("from_year"), query.get("to_year"), query.get("split") or "sum", query.get("labs"))
    if len(opts) == 1:
        return opts[0].key, None
    if basis in {b.key for b in opts}:
        return basis, None
    return None, cost_metric.ask_text(metric, opts)


@mcp.tool(
    description=(
        "취합 비용표의 평균 · 인당 값 · 비중 · 증감률을 서버가 정해 둔 식으로 계산한다(읽기 전용). '월평균' · '23~26년 평균' · "
        "'인당 인건비' · '연구소별 인건비 비중' · '전년 대비 증감률'처럼 이 네 가지를 숫자로 묻는 질문은 전부 이 도구다 — "
        "get_cost_table 값을 calculate로 나누거나 코드로 계산하지 마라. 연구소가 여럿이어도 한 번에 계산한다. "
        "metric: average(평균) | per_head(인당 값) | share(비중) | change(증감률). "
        "basis: 어느 식으로 계산할지 — **사용자가 말했거나 물어서 고른 것만** 넣는다. 사용자가 말하지 않았으면 비워서 불러라: "
        "서버가 계산하지 않고 물을 보기를 돌려주니 그 보기를 사용자에게 그대로 물어라(네가 고르지 마라). "
        "average: month(월평균) | year(연평균) · per_head: avg_hc(평균 인원 기준) | last_hc(연말 인원 기준) · "
        "share: labs(전체 연구소 합계 중 연구소 비중) | A(개발비 중 계정 비중) | tot(개발비(매출) 중 계정 비중) · "
        "change: prev_year(전년 대비) | prev_month(전월 대비). 고를 것이 하나뿐인 조건(예: 한 해의 평균 = 월평균)은 서버가 채운다. "
        "조회 조건(from_year · to_year · labs · split · categories · value · saved)은 get_cost_table과 같고 grain은 식이 정한다. "
        "categories는 꼭 넣어라(물은 계정만). 연구소: 사용자가 연구소를 말했으면 labs, '연구소별'이면 split='lab', 전체 합이면 "
        "split='sum' — 전체 합인지 연구소별인지 알 수 없으면 부르기 전에 물어라. "
        "sort: desc(높은 순) | asc(낮은 순) — 마지막 기간의 값으로 줄을 세운다. by_year: 평균을 해마다 따로 낼 때 true"
        "(false면 조회한 기간 전체가 한 값). yyyymm · version_type · scenario_code는 서버가 화면 값으로 채운다. "
        "결과: basis_label · formula(쓴 식) · unit · sources(해마다 읽은 버전) · rows[].cells[] = period · value(계산한 값, "
        "null이면 계산하지 않은 것 — note가 이유) · inputs(계산에 넣은 값) · explain(서버가 쓴 설명). 답에는 value와 inputs의 "
        "숫자를 그대로 옮겨 적고, 답 끝에 explain 문장을 고치지 말고 그대로 붙여라(기준 · 읽은 버전 · 빠진 칸을 네 말로 바꾸지 마라)."
    )
)
async def get_cost_metric(
    metric: str,
    yyyymm: int,
    version_type: str,
    basis: str | None = None,
    from_year: int | None = None,
    to_year: int | None = None,
    labs: list[str] | None = None,
    split: str = "sum",
    categories: list[str] | None = None,
    value: str = "final",
    scenario_code: str | None = None,
    saved: str | None = None,
    sort: str | None = None,
    by_year: bool = False,
) -> Any:
    name, query, error = await _cost_query_body(
        yyyymm, version_type, scenario_code, saved,
        {"from_year": from_year, "to_year": to_year, "labs": labs or None, "split": split,
         "categories": categories or None, "value": value},
    )
    if error:
        return {"error": error}
    basis, ask = _metric_basis(metric, basis, query)
    if ask:
        return {"ask_user": ask}
    out = await _post("/overseas/cost-metric", {
        **query, "metric": metric, "basis": basis, "sort": sort or None, "by_year": by_year})
    if sum(len(r["cells"]) for r in out["rows"]) > COST_TABLE_MAX_CELLS:
        return {
            "too_large": True,
            "message": "칸이 너무 많아 한 번에 읽을 수 없다. 연구소나 연도 범위를 줄여 다시 불러라.",
        }
    notes: list[str] = []
    for r in out["rows"]:
        for c in r["cells"]:
            if c["note"] and c["note"] not in notes:
                notes.append(c["note"])
            if not c["note"]:
                del c["note"]
    if name:
        out["saved"] = name
    # 답에 붙일 설명은 서버가 쓴다 — 모델이 버전 · 빠진 달을 옮기며 다른 달로 바꿔 적는 일이 있다.
    years = " · ".join(
        f"{x['year']}년 {x['label']}" + ("" if x["has_data"] else "(데이터 없음)") for x in out["sources"])
    out["explain"] = " ".join(
        [f"계산 기준: {out['basis_label']} = {out['formula']}.", f"읽은 버전: {years}."]
        + [f"{n}" for n in notes[:5]]
    )
    return out


async def _saved_query(name: str) -> dict[str, Any] | None:
    """이름으로 저장한 조회를 찾는다(앞뒤 빈칸만 떼고 글자 그대로 비교)."""
    want = name.strip()
    return next((q for q in await _get("/overseas/cost-queries") if q["name"] == want), None)


async def _no_saved_query(name: str) -> str:
    names = " · ".join(q["name"] for q in await _get("/overseas/cost-queries"))
    return f"'{name}' 조회가 없다. 저장된 조회: {names or '없음'}. 지어내지 말고 사용자에게 이름을 확인해라."


@mcp.tool(
    description=(
        "저장한 조회 목록 — 이름, 조건을 한 줄로 푼 글(summary), 조건(spec). '저장한 조회 뭐 있어?'에 쓴다. "
        "저장한 조회를 열 때는 get_cost_table(saved=이름)을 불러라."
    )
)
async def list_cost_queries() -> Any:
    return await _get("/overseas/cost-queries")


@mcp.tool(
    description=(
        "조회 조건에 이름을 붙여 저장한다('이 조회 저장해줘' · '매달 보게 저장해둬'). 조건 인자는 get_cost_table과 같다 — "
        "방금 조회한 조건을 저장하려면 그 결과의 query에서 from_year · to_year · grain · labs · split · categories · "
        "value · version_types를 그대로 옮겨라. 기준 버전(yyyymm · version_type · scenario_code)은 저장하지 않는다 — 열 때 화면이 보는 "
        "버전으로 다시 읽는다. name은 사용자가 말한 이름 그대로 넣고, 말하지 않았으면 부르지 말고 이름을 물어라. "
        "같은 이름이 이미 있으면 409로 실패한다 — 그때는 지금 저장된 조건을 사용자에게 알리고 바꿀지 물은 뒤, "
        "바꾸겠다고 하면 overwrite=true로 다시 불러라."
    )
)
async def save_cost_query(
    name: str,
    grain: str,
    from_year: int | None = None,
    to_year: int | None = None,
    labs: list[str] | None = None,
    split: str = "sum",
    categories: list[str] | None = None,
    value: str = "final",
    overwrite: bool = False,
    version_types: list[str] | None = None,
) -> Any:
    spec = {
        k: v for k, v in {
            "from_year": from_year, "to_year": to_year, "grain": grain, "labs": labs or None, "split": split,
            "categories": categories or None, "value": value, "version_types": version_types or None,
        }.items() if v is not None
    }
    return await _post("/overseas/cost-queries", {"name": name, "spec": spec, "overwrite": overwrite})


@mcp.tool(description="저장한 조회 하나를 이름으로 지운다. 조회 조건만 지워지고 비용 값은 그대로다.")
async def delete_cost_query(name: str) -> Any:
    found = await _saved_query(name)
    if found is None:
        return {"error": await _no_saved_query(name)}
    r = await _client.delete(f"/overseas/cost-queries/{found['id']}")
    r.raise_for_status()
    return {"deleted": found["name"]}


@mcp.tool(
    description=(
        "비용 데이터 한 칸(연구소×버전×계정×연월×월)을 넣거나 덮어쓴다. amount 단위는 hc(인력)만 명(名)이고 "
        f"나머지는 전부 $다(저장 단위 — 화면은 K$로 보여준다. 사용자가 K$로 말했으면 서버가 ×1000해서 "
        f"저장하니 네가 미리 곱하지 마라). category_key(전체 목록, 헷갈리지 말 것): {COST_CATEGORY_KEYS}. "
        'yyyymm은 이 헤더의 편성 기준 연월 YYYYMM 6자리 정수(예: 202609). month는 보통 1~12(그 연도 1~12월)이지만, '
        "기간을 12개월 너머로 늘려 받는 경우엔 13부터 그다음 연도 1월(13=다음해 1월, 24=다음해 12월), "
        "25부터 또 그다음 연도로 — 12개씩 다음 해로 이어진다."
    )
)
async def upsert_cost_entry(
    lab_pk: str, version_type: str, category_key: str, yyyymm: int, month: int, amount: float
) -> Any:
    return await _put(
        "/overseas/cost-entries",
        {
            "lab_pk": lab_pk,
            "version_type": version_type,
            "category_key": category_key,
            "yyyymm": yyyymm,
            "month": month,
            "amount": amount,
        },
    )


@mcp.tool()
async def list_variance_reasons(
    yyyymm: int, base_version: str, version_type: str = "forecast", stage: str = "",
    period: str = "y", lab_scope: str = "ALL", version_code: str = "",
) -> Any:
    """해외연구소 증감분석에 담당자가 저장한 증감사유를 조회한다(화면의 '증감사유' 칸과 같은 값).
    yyyymm: 편성 기준연월 YYYYMM 정수(예 202609) — '현재 화면' 정보의 'yyyymm' 값.
    base_version: prev(전실행)|prior(전년)|plan(경영계획). version_type: forecast|actual|plan. stage: 실적이면 first|second, 속보·경영계획은 빈 값.
    경영계획 버전의 사유는 version_type=plan, yyyymm=계획 연도*100+1(2027년 계획 → 202701), version_code=차수(P00 · P02)
    자리에 있다 — 같은 연도라도 차수마다 따로 저장된다. 속보·실적은 version_code를 비운다.
    period: y(연간)|q1~q4|m1~m12. lab_scope는 연구소 코드, category_key는 비용항목 키다 — 연구소별 요약 표의
    사유는 그 연구소의 합계 줄이라 category_key="tot"이다."""
    return await _get(
        "/overseas/variance-reasons",
        {
            "yyyymm": yyyymm, "base_version": base_version, "version_type": version_type,
            "stage": stage, "period": period, "lab_scope": lab_scope, "version_code": version_code,
        },
    )


@mcp.tool()
async def upsert_variance_reason(
    yyyymm: int, base_version: str, category_key: str, reason_text: str,
    version_type: str = "forecast", stage: str = "", period: str = "y", lab_scope: str = "ALL",
    version_code: str = "",
) -> Any:
    """해외연구소 증감분석의 증감사유 한 칸을 저장한다(화면에서 [증감사유 저장]을 누른 것과 같다).
    자리는 list_variance_reasons와 같다 — 연구소별 요약 표의 사유면 lab_scope=연구소 코드, category_key="tot".
    경영계획 버전이면 version_type=plan, yyyymm=계획 연도*100+1, version_code=차수(P00 · P02)로 준다."""
    return await _put(
        "/overseas/variance-reasons",
        {
            "yyyymm": yyyymm, "base_version": base_version, "version_type": version_type,
            "version_code": version_code,
            "stage": stage, "period": period, "lab_scope": lab_scope, "category_key": category_key,
            "reason_text": reason_text, "commit": True,
        },
    )


@mcp.tool(
    description=(
        "연구소가 영문으로 보낸 증감사유를 한국어 보고 문구로 번역한다(원문은 그대로 보관된다). "
        "같은 원문은 한 번만 번역해서 저장해 두고 다음부터는 저장된 번역을 쓰므로, 같은 문장을 다시 "
        "넣어도 번역이 달라지지 않는다. texts에 원문을 그대로 넣어라(여러 건 한 번에, 최대 40건). "
        "번역을 못 한 건은 결과의 ko가 null로 온다 — 그때는 지어내지 말고 원문을 그대로 전하고 "
        "번역하지 못했다고 말해라. 이미 한국어로 적힌 사유는 번역할 필요가 없으니 넣지 마라."
    )
)
async def translate_reasons(texts: list[str], refresh: bool = False) -> Any:
    """증감사유 영문 원문 → 한국어. refresh=True면 저장된 번역을 무시하고 다시 번역한다."""
    return await _post("/overseas/reason-translate", {"texts": texts, "refresh": refresh})


@mcp.tool(
    description=(
        "지금까지 저장된 증감사유 원문 · 한국어 번역 쌍을 최근 순으로 조회한다. "
        "q를 주면 원문 · 번역 양쪽에서 그 말이 들어간 것만 찾는다(오역을 찾을 때 쓴다)."
    )
)
async def list_reason_translations(q: str | None = None, limit: int = 200) -> Any:
    """저장된 증감사유 번역 목록(원문 + 번역 + 번역한 모델)."""
    return await _get("/overseas/reason-translations", {"q": q, "limit": limit})


@mcp.tool(
    description=(
        "업로드 파일의 행 이름이 이미 있는 행과 같은 행인지 맞춰본다('Travel Expense' → 고정 계정 "
        "출장비('Travel Exp')). 돌려주는 값에서 resolved가 있으면 사람이 전에 확정해 둔 답이고, "
        "suggestions는 후보일 뿐이다 — 후보를 보고 네가 대신 확정하지 마라. 반드시 사용자에게 "
        "\"같은 행인가요?\"를 묻고, 답을 들은 뒤에만 upsert_row_alias로 저장해라. "
        "yyyymm은 YYYYMM 6자리 정수(예: 202609), version_type은 forecast|actual."
    )
)
async def match_row_labels(labels: list[str], yyyymm: int, version_type: str | None = None) -> Any:
    """업로드 행 이름 → 이미 있는 행 후보 찾기(합치지는 않는다)."""
    return await _post("/overseas/row-match", {"labels": labels, "yyyymm": yyyymm, "version_type": version_type})


@mcp.tool()
async def list_row_aliases() -> Any:
    """사람이 답해 둔 행 이름 매핑 전체(어떤 이름을 어느 행과 같다고 했는지)."""
    return await _get("/overseas/row-aliases", {})


@mcp.tool(
    description=(
        "\"이 행 이름은 저 행과 같다\"는 사용자의 답을 저장한다(다음 업로드부터 안 묻는다). "
        "target_kind: category(고정 계정과 같은 행 — target_key에 비용항목 키), "
        "extra_row(이미 있는 추가 행과 같은 행 — target_label에 그 행의 정식 이름), "
        "distinct(별개 행이라고 답했을 때 — 이것도 저장해야 다시 묻지 않는다). "
        "사용자가 직접 답한 경우에만 호출해라 — 후보 점수가 높다는 이유로 네가 정하면 안 된다."
    )
)
async def upsert_row_alias(alias_label: str, target_kind: str, target_key: str = "", target_label: str = "") -> Any:
    """업로드 행 이름 매핑 저장(덮어쓰기)."""
    return await _put(
        "/overseas/row-aliases",
        {"alias_label": alias_label, "target_kind": target_kind, "target_key": target_key, "target_label": target_label},
    )


@mcp.tool()
async def delete_row_alias(alias_label: str) -> Any:
    """저장된 행 이름 매핑을 지운다 — 다음 업로드에서 그 이름을 다시 물어본다(잘못 답한 걸 되돌릴 때)."""
    return await _delete("/overseas/row-aliases", {"alias_label": alias_label})


@mcp.tool(
    description=(
        "**이미 적재된** 추가 행의 금액을 다른 행으로 합쳐 옮긴다 — \"'Other'랑 'Misc' 행은 기타경비로 "
        "합쳐줘\"처럼 이번 달에 이미 들어간 값까지 합쳐 달라는 요청에 쓴다.\n"
        "upsert_row_alias와 **짝이지만 다르다**: 별칭은 앞으로 올라올 파일의 이름을 맞추고(다음 "
        "업로드부터), 이 도구는 이미 들어간 금액을 옮긴다(이번 달). 둘 다 필요하면 "
        "upsert_row_alias를 먼저 부르고 이 도구를 뒤에 불러라 — 별칭은 지울 수 있지만 합치기는 "
        "되돌릴 수 없어서, 사용자가 \"앞으로만 적용해\"를 고를 수 있어야 한다.\n"
        "**dry_run=true로 먼저 불러서 사용자에게 보여주고 확인을 받아라.** 합치면 원본 행이 지워져서 "
        "'Other'가 얼마였는지 영구히 사라진다. 확인 뒤에만 dry_run=false로 다시 불러라.\n"
        "yyyymm·version_type은 '현재 화면' 정보에 나온 값을 그대로 써라. 지나간 달은 서버가 거절한다 — "
        "이미 보고된 숫자를 뒤에서 바꾸게 되기 때문이고, 그때는 '그 달 파일을 다시 업로드하세요'로 안내해라.\n"
        "target_kind: category(고정 계정으로 합침 — target_key에 비용항목 키, 기타경비는 misc) | "
        "extra_row(이미 있는 추가 행으로 합침 — target_label에 그 행의 정식 이름). 집계로 계산되는 "
        "그룹 행(개발비(A)·일반운영비 등)에는 합칠 수 없다.\n"
        "합치기는 **항상 모든 연구소**에 적용된다(연구소마다 자기 행을 자기 대상 행으로 합친다 — 연구소를 섞어 "
        "더하지 않는다). 한 연구소만 합칠 수는 없다 — 사용자가 특정 연구소만 말했으면 미리보기를 보여 주며 "
        "'모든 연구소에 적용된다'고 먼저 알리고 그래도 합칠지 물어라."
    )
)
async def merge_rows(
    yyyymm: int,
    version_type: str,
    source_labels: list[str],
    target_kind: str,
    target_key: str = "",
    target_label: str = "",
    dry_run: bool = True,
) -> Any:
    return await _post(
        "/overseas/row-merge",
        {
            "yyyymm": yyyymm, "version_type": version_type, "source_labels": source_labels,
            "target_kind": target_kind, "target_key": target_key, "target_label": target_label,
            "dry_run": dry_run,
        },
    )


# ---------- 스킬 ----------
# 스킬 목록은 서버가 시스템 프롬프트에 싣는다(chat.py). 설명서 본문은 이 도구로 필요할 때만 읽는다.


@mcp.tool(
    description=(
        "스킬의 설명서를 읽는다(읽기 전용). 시스템 프롬프트의 '쓸 수 있는 스킬'에 있는 스킬을 쓰기 전에 반드시 먼저 부른다. "
        "name: 그 목록의 맨 앞 이름(영문 · 숫자 · 하이픈)을 그대로. "
        "결과: guide(설명서 — 이대로 따른다) · files(이 스킬에 딸린 양식 · 코드 파일 이름). "
        "files가 있으면 run_cost_analysis를 부를 때 skill에 같은 이름을 넣어야 코드가 그 파일을 ../in/에서 읽을 수 있다."
    )
)
async def load_skill(name: str) -> Any:
    return await _get(f"/skills/{name}")


# ---------- 업무 지침 ----------
# 저장한 지침은 서버가 매 요청의 시스템 프롬프트에 넣는다(chat.py). list_guidelines는 목록을 물을 때 쓴다.


@mcp.tool(
    description=(
        "지금 걸려 있는 업무 지침 목록(담당자가 말로 등록해 둔 것). account_key를 주면 그 계정 "
        "지침 + 전 계정 공통 지침을 같이 돌려준다. applies_to: all(어디서나) | chat(대화 답변) | "
        "variance_reason(증감사유 초안) | translate(회신 번역)."
    )
)
async def list_guidelines(account_key: str = "", applies_to: str = "all") -> Any:
    return await _get("/guidelines", {"account_key": account_key, "applies_to": applies_to})


@mcp.tool(
    description=(
        "업무 지침을 등록한다(\"사유는 3줄 이내로 써\" · \"금액은 억원으로 써\"). 다음 요청부터 "
        "답변에 적용된다.\n"
        "topic: 지침의 주제를 짧게(\"금액 단위\" · \"사유 길이\"). **같은 주제면 덮어쓴다** — "
        "시스템 프롬프트의 '담당자가 등록해 둔 업무 지침'에 이미 있는 주제면 그 주제를 글자 그대로 "
        "재사용해라. 새 주제를 지어내면 덮어쓰지 못하고 같은 주제 지침이 두 줄이 된다.\n"
        "text: 지침 문장 그대로. 이 문장이 프롬프트에 들어간다.\n"
        "account_key: 그 계정에만 걸 지침이면 계정 키(해외연구소는 \"overseas\"), 전 계정 공통이면 "
        "비워 둔다 — 금액 단위·사유 길이처럼 보고서 전체의 약속은 비워 두는 게 맞다.\n"
        "applies_to: all(어디서나) | chat(대화 답변만) | variance_reason(증감사유 초안만) | "
        "translate(회신 번역만). 사유 작성 규칙은 variance_reason, 번역 용어는 translate로 나눠라 — "
        "all로 두면 번역 지침이 집계표 질문 답변까지 바꾼다.\n"
        "이미 같은 주제의 지침이 걸려 있으면 그 주제 · account_key · applies_to를 그대로 넣어 불러라 "
        "(덮어쓴다 — 범위가 다르면 덮어쓰지 못하고 서버가 저장을 멈춘다). 기존 문장이 사라지니 "
        "사용자가 기존 문장을 보고 승인하게 해라.\n"
        "confirm_new_topic: 기본값 false로 두고 부른다. 주제는 다른데 뜻이 겹치는 지침이 이미 있으면 "
        "서버가 저장하지 않고 그 지침들을 돌려주니, 사용자에게 보여주며 '기존 걸 바꿀지 / 별개로 "
        "둘지'를 물어라. 별개로 두겠다는 답을 받은 **뒤에만** true로 다시 불러라 — 묻지 않고 true로 "
        "부르면 뜻이 겹치는 지침이 쌓여서 답변 단위·형식이 매번 달라진다."
    )
)
async def upsert_guideline(
    topic: str,
    text: str,
    account_key: str = "",
    applies_to: str = "all",
    confirm_new_topic: bool = False,
) -> Any:
    return await _put(
        "/guidelines",
        {
            "topic": topic, "text": text, "account_key": account_key, "applies_to": applies_to,
            "source": "chat", "confirm_new_topic": confirm_new_topic,
        },
    )


@mcp.tool(
    description=(
        "등록해 둔 업무 지침을 지운다 — 다음 요청부터 적용되지 않는다. topic·account_key·"
        "applies_to가 등록할 때와 같아야 지워진다(시스템 프롬프트에 보이는 주제를 그대로 써라)."
    )
)
async def delete_guideline(topic: str, account_key: str = "", applies_to: str = "all") -> Any:
    return await _delete(
        "/guidelines", {"topic": topic, "account_key": account_key, "applies_to": applies_to}
    )


# ---------- 실적결산 전표 매칭 규칙 ----------
# 담당자가 정한 규칙이다. 서버가 스스로 만들지 않는다 — 한 달만 예외로 옮긴 전표도 반복처럼 보인다.


@mcp.tool(
    description=(
        "실적결산 전표 매칭 규칙 목록(담당자가 승인한 '앞으로 이렇게' 규칙). rejected=true인 행은 "
        "규칙이 아니라 '이 제안은 거절했다'는 기록이라 매칭에 쓰이지 않는다."
    )
)
async def list_match_rules(account_key: str = "overseas") -> Any:
    return await _get("/close/match-rules", {"account_key": account_key})


@mcp.tool(
    description=(
        "실적결산 전표 매칭 규칙을 등록한다 — \"CP는 Assignment가 'CP-'로 시작하는 걸로 판별해줘\" "
        "같은 요청에 쓴다. 다음 매칭부터 적용된다.\n"
        "match_field: vendor(거래처) | text(적요) | cost_center(코스트센터) | project(과제코드) | "
        "assignment(ERP 지정 필드).\n"
        "match_op: equals(같음) | contains(포함) | starts_with(~로 시작). 생략하면 필드 기본값"
        "(text는 contains, 나머지는 equals)이다. \"'CP-'로 시작하는\"은 starts_with다 — equals로 "
        "걸면 다음 과제번호에는 안 걸리고, contains로 걸면 'NON-CP-'까지 걸린다.\n"
        "scope_key: 붙일 연구소 pk(list_labs의 값만 써라). excluded=true면 '이 조건은 해외연구소 "
        "실적이 아니다'라는 제외 규칙이라 scope_key를 비워야 한다 — 둘 중 하나만 지정한다.\n"
        "apply_yyyymm(적용할 결산 연월 YYYYMM 6자리 정수, 예: 202609)을 주면 그 달의 AI 추천에 바로 적용한다(담당자가 직접 "
        "고친 전표는 건드리지 않는다). 안 주면 다음 매칭부터 적용된다.\n"
        "규칙은 AI 추천을 이긴다 — 사용자가 말하지 않은 조건을 네가 만들어 넣지 마라."
    )
)
async def upsert_match_rule(
    match_field: str,
    match_value: str,
    match_op: str = "",
    scope_key: str = "",
    excluded: bool = False,
    note: str = "",
    account_key: str = "overseas",
    apply_yyyymm: int | None = None,
) -> Any:
    return await _post(
        "/close/match-rules",
        {
            "account_key": account_key, "match_field": match_field, "match_value": match_value,
            "match_op": match_op, "scope_key": scope_key, "excluded": excluded, "note": note,
            "apply_yyyymm": apply_yyyymm,
        },
    )


@mcp.tool(
    description=(
        "연구소가 편성 화면에서 직접 추가한 행(계정에 없는 비용 항목)을 조회한다. "
        'yyyymm: v(12개월치 값, $)가 속한 편성 기준 연월 YYYYMM 6자리 정수(필수, 예: 202609). '
        "version_type: forecast(속보)|actual(실적) — '현재 화면' 정보에 나온 값을 그대로 써라."
    )
)
async def list_extra_rows(
    yyyymm: int, version_type: str | None = None, lab_pk: str | None = None
) -> Any:
    rows = await _get(
        "/overseas/extra-rows",
        {"yyyymm": yyyymm, "version_type": version_type, "lab_pk": lab_pk},
    )
    # label_en은 커스텀 행에 영문명을 안 붙이면 항상 빈 문자열이라 LLM에 보여줄 필요가 없다.
    return [{k: v for k, v in row.items() if k != "label_en" or v} for row in rows]


@mcp.tool(
    description=(
        "추가 행 하나를 넣거나 덮어쓴다. 행은 두 종류이고, 어느 쪽이냐에 따라 넣는 값이 다르다.\n"
        "① 원시 행(is_derived=False, 기본): 연구소가 실제로 보고한 비용. v에 월별 값을 넣는다"
        "(보통 12개월, 기간을 12개월 너머로 늘려 받는 경우엔 12의 배수(24·36…)도 된다). "
        "이 값은 '개발비(A)' 합계에 자동으로 더해진다.\n"
        "② 파생 행(is_derived=True): 다른 계정을 합산·비율 계산해서 만든 값(예: '인당인건비' = "
        "인건비 ÷ 인력). v를 넣지 말고 formula(계산식)를 넣어라 — 서버가 조회할 때마다 그 계산식을 "
        "지금 저장된 원본 값으로 다시 계산한다. 그래서 나중에 인건비가 업로드로 바뀌면 이 행도 "
        "자동으로 따라 바뀐다(네가 숫자를 미리 계산해서 v에 박아 넣으면 그 숫자는 곧 낡아버리니 "
        "그렇게 하지 마라 — combine_series로 값을 구해서 v에 넣는 방식은 파생 행에는 쓰지 않는다). "
        'formula 모양: {"op":"div_elementwise","operands":["labor","hc"]} — operands는 계정 키 목록이고 '
        "월별로(같은 달끼리) 계산한다. op: sum_elementwise(2개 이상을 더함) | sub_elementwise"
        "(정확히 2개, [피감수, 감수] — 예: '인건비외' = [A, labor]) | mul_elementwise(정확히 2개, "
        "[피승수, 승수]) | div_elementwise(정확히 2개, [분자, 분모]) | share_elementwise(비중 % — "
        "operands(1개 이상)를 더한 값 ÷ base × 100. formula에 base(100%로 삼을 기준 행의 계정 키, "
        "생략하면 tot=개발비(매출))를 같이 넣는다. 예: '인건비 비중' = "
        '{"op":"share_elementwise","operands":["labor"],"base":"tot"}. 분기 · 연간 칸도 그 기간의 '
        "합끼리 나눈다. 금액 계정만 쓴다 — 인력(hc)은 비중의 재료가 아니다). "
        "operands에는 집계 그룹 키(labor=인건비, A=개발비 등)도 쓸 수 있고 "
        "서버가 리프까지 알아서 전개한다. 파생 행은 '개발비(A)' 합계에 더해지지 않는다. "
        "is_derived=True는 사용자가 지금 '집계' 탭을 보고 있을 때만 받아준다 — 다른 탭이면 거부되니 "
        "거부 사유를 그대로 사용자에게 설명해라.\n"
        "저장하면 응답의 basis에 '인건비 1,000 ÷ 인력 10 = 100' 식의 근거가 월별·연간으로 들어온다 — "
        "사용자에게 이 행을 설명할 때 그 값을 근거로 그대로 보여줘라.\n"
        "(헷갈리기 쉬움) 이 도구는 표 안의 '행'을 만드는 것이다 — 사용자가 '연구소'를 추가·수정· "
        "삭제해달라고 한 거면 이 도구가 아니라 upsert_lab/delete_lab이다.\n"
        "(행인지 열인지) 사용자가 '행'·'열'을 말하지 않고 '~추가해줘'라고만 했으면 단정하지 마라 — 어디 아래에 넣을지 묻는 질문에 \"열(칼럼)로 추가하려던 거면 '열로'라고 말해달라\"를 한 줄로 같이 붙여서 **한 번에** 물어라(행/열 따로, 자리 따로 두 번 묻지 마라). '열'·'칼럼'이라고 말했으면 이 도구가 아니라 upsert_extra_col이다.\n"
        "(이미 있는 행을 다른 항목 아래로 옮기기) 같은 row_key로 다시 부르되 **v를 아예 넣지 "
        "마라** — 그러면 저장된 금액은 손대지 않은 채 행이 통째로 옮겨간다(금액도 그 행을 따라가서 "
        "새 상위 항목의 합계에 잡힌다). 금액을 다시 넣으면 안 된다: "
        "화면이 $ 단위로 보고 있으면 서버가 받은 금액을 1000으로 나누기 때문에(해외-6), "
        "조회해서 받은 값을 그대로 되보내면 금액이 1000배 작아진다. 옮길 행의 row_key는 "
        "list_extra_rows로 찾아라.\n"
        "row_key는 처음 만들 때는 새 id를 하나 지어서 쓰면 된다. "
        'yyyymm: "현재 화면" 정보의 편성 기준 연월(YYYYMM 6자리 정수)을 그대로 써라. '
        "anchor_key(원시 행 · 파생 행 모두 필수): 파생 행은 집계 ④ 전체 계정 화면의 두 표 — '전체 계정' 표와 "
        f"'IT 관련 비용 · 외주용역비' 표(참고 표, 자리: {ANCHOR_REF_ONLY}) — 중 어디에 보일지를 이 값이 정한다(합계에는 안 더해진다). "
        f"그 표의 맨 위는 '{TOP_ANCHOR}'(전체 계정 표) · '{TOP_REF_ANCHOR}'(IT 관련 비용 · 외주용역비 표)이고, 상위 계정(그룹 키)을 넣으면 "
        "그 계정의 하위 행으로 놓인다. "
        f"원시 행은 그 행이 어느 항목 아래에 들어가는지 — 유효값: {ANCHOR_KEYS}. "
        "사용자가 '~계정 아래에'라고 말하면 그 키를 넣어라. **말하지 않았으면 비워 두지 말고 "
        "먼저 어디에 넣을지 물어라** — 비워서 호출하면 거부된다. 비어 있는 행은 표에서는 맨 "
        "끝에 붙지만 집계에서는 기타경비로 합산돼서, 사용자는 자기가 생각한 자리에 들어간 "
        "줄 알고 있는데 숫자는 다른 항목에 잡힌다. 물을 때는 행 이름에 어울리는 후보를 두셋 "
        "짚어서 제시해라. 사용자가 '아무 데나'라고 하면 misc(기타경비)로 넣으면 된다.\n"
        f"(어느 합계에 잡히는지는 자리가 정한다) 추가 행은 자기가 붙은 자리의 합계에 더해진다 — "
        "전산비 아래면 전산비 → 일반운영비 → 개발비로 타고 올라가고, "
        f"{ANCHOR_REF_ONLY}(집계표의 참고 행) 아래면 그 줄 합계까지만 간다. 참고 행은 이미 다른 "
        "분류에 잡힌 금액을 다른 각도로 묶어 보여주는 줄이라 개발비 합계에 안 올라가기 "
        "때문이다. 개발비 합계에도 잡혀야 하는 금액이면 참고 행이 아니라 실제 비용 분류를 "
        "골라야 한다 — 후보를 제시할 때 이 차이를 같이 말해라."
    )
)
async def upsert_extra_row(
    lab_pk: str, version_type: str, row_key: str, label: str, yyyymm: int, v: list[float] | None = None,
    anchor_key: str | None = None, is_derived: bool = False, formula: dict[str, Any] | None = None,
) -> Any:
    return await _put(
        "/overseas/extra-rows",
        {
            # v를 None 그대로 넘긴다(_put이 빼 준다) — v 생략은 "저장된 금액은 손대지 않는다"는 뜻이고,
            # []로 보내면 "12개월치여야 한다"로 막혀 행 옮기기가 안 된다.
            "lab_pk": lab_pk, "version_type": version_type, "row_key": row_key, "label": label, "yyyymm": yyyymm,
            "v": v, "anchor_key": anchor_key, "is_derived": is_derived, "formula": formula,
            # 챗봇 경로임을 알린다 — 이름이 이미 있는 행과 겹치면 서버가 막는다.
            "source": "chat",
        },
    )


@mcp.tool(
    description=(
        "추가 행을 삭제한다(그 행에 달린 메모도 같이 지워진다). 원시 행은 '취합' 탭에서만, 파생 행은 "
        "'집계' 탭에서만 지울 수 있다 — 지금 탭이 맞지 않으면 거부되니, 거부 사유를 그대로 사용자에게 "
        "설명하고 해당 탭으로 이동한 뒤 다시 요청해달라고 해라."
    )
)
async def delete_extra_row(
    lab_pk: str, version_type: str, row_key: str, yyyymm: int, step: str | None = None
) -> Any:
    # step(지금 보고 있는 탭)은 네가 채우지 않아도 된다 — 서버가 화면 정보에서 알아서 채운다.
    return await _delete(
        "/overseas/extra-rows",
        {"lab_pk": lab_pk, "version_type": version_type, "row_key": row_key, "yyyymm": yyyymm, "step": step},
    )


@mcp.tool(
    description=(
        "연구소가 편성 화면 그리드에 직접 추가한 열(행×월이 아니라 행×열 구조의 숫자 값. 화면의 "
        "'+ 열 추가' 버튼과 같은 기능)을 조회한다. label 자체가 열 식별자다(별도 id 없음). "
        'yyyymm: YYYYMM 6자리 정수 필수. version_type: forecast(속보)|actual(실적) — "현재 화면" 정보의 '
        "version_type 값을 그대로 써라."
    )
)
async def list_extra_cols(yyyymm: int, version_type: str | None = None, lab_pk: str | None = None) -> Any:
    return await _get("/overseas/extra-cols", {"yyyymm": yyyymm, "version_type": version_type, "lab_pk": lab_pk})


@mcp.tool(
    description=(
        "추가 열의 칸(행×열) 값을 조회한다. row_key가 그 칸이 속한 행(고정 계정 key 또는 "
        "upsert_extra_row로 만든 추가 행의 row_key), label이 열 이름이다. yyyymm/version_type은 "
        "list_extra_cols와 동일."
    )
)
async def list_cost_extras(yyyymm: int, version_type: str | None = None, lab_pk: str | None = None) -> Any:
    return await _get("/overseas/cost-extras", {"yyyymm": yyyymm, "version_type": version_type, "lab_pk": lab_pk})


@mcp.tool(
    description=(
        "그리드에 열 하나를 만들거나 고친다 — 화면의 '+ 열 추가' 버튼과 같은 결과를 만드는 도구다"
        "('표에 열을 추가해달라'·'칼럼 추가해줘'는 전부 이 도구다). 열도 두 종류다.\n"
        "① 원시 열(is_derived=False, 기본): 사람이 칸마다 값을 직접 넣는 열. 이 도구로 열만 만들고, "
        "칸 값은 upsert_cost_extra로 따로 넣는다.\n"
        "② 파생 열(is_derived=True): 월을 가로로 묶어 계산하는 열(예: '3분기 합계' = 7+8+9월). "
        'formula를 넣어라 — {"op":"sum_months","months":[7,8,9]}. op: sum_months(그 달들을 더함) | '
        "avg_months(그 달들의 평균) | share_months(비중 % — 각 행의 그 달들 합 ÷ 기준 행의 그 달들 합 × 100. "
        "④ 전체 계정 표에서는 formula.base(기준 행의 계정 키, 생략하면 tot=개발비(매출))로 기준을 고르고, "
        "연구소별 표에서는 그 표의 합계 줄이 기준이라 base를 넣지 않는다). "
        "어느 표의 열인지는 formula.table로 정한다 — 비우면 집계 ④ 전체 계정 표의 열이고, 연구소별 표"
        "(집계 ① 개발비 · ② 개발비(CP_PL) · ③ 인건비(CP_PL))의 열이면 '현재 화면'의 agg_table 값을 "
        '그대로 넣는다(예: 연구소별 연간 비중 = {"op":"share_months","months":[1,2,3,4,5,6,7,8,9,10,11,12],'
        '"table":"t2u"}). 연구소별 표의 열은 달러 표 · 원화 표에 같이 보인다. '
        "칸 값은 저장하지 않고 각 행의 월별 값에서 조회할 때마다 다시 "
        "계산하므로, 원본이 업로드로 바뀌면 자동으로 따라 바뀐다(네가 미리 더한 숫자를 넣지 마라). "
        "파생 열에는 upsert_cost_extra로 칸 값을 직접 넣을 수 없다(거부된다). is_derived=True는 "
        "사용자가 '집계' 탭을 보고 있을 때만 받아준다. 집계의 계산 열은 한 연구소가 아니라 지금 보는 표에 붙는다 — "
        "lab_pk는 비워라(서버가 화면처럼 채운다), 어느 연구소냐고 묻지 마라.\n"
        "label이 열 이름이자 식별자라 이름 자체를 바꾸는 기능은 없다(바꾸려면 delete_extra_col로 옛 "
        '이름을 지우고 새 이름으로 다시 추가). yyyymm: "현재 화면" 정보의 yyyymm_api 값을 그대로 써라.\n'
        "fmt는 칸을 **그리는 방법**이다(값은 원문 그대로 저장된다): raw(그대로 · 기본) | "
        "pct_ratio(소수를 백분율로, 0.825 → 82.5%) | pct_plain(이미 퍼센트로 적힌 숫자에 기호만, "
        "82.5 → 82.5%). 사용자가 '사용률을 %로 보이게 해줘'처럼 **보이는 방식**을 말할 때만 바꿔라 — "
        "저장된 값을 네가 ×100 해서 덮어쓰지 마라(원문이 사라진다). 글자 값은 형식과 무관하게 그대로다."
    )
)
async def upsert_extra_col(
    version_type: str, yyyymm: int, label: str, lab_pk: str = "",
    is_derived: bool = False, formula: dict[str, Any] | None = None, fmt: str = "raw",
) -> Any:
    return await _put(
        "/overseas/extra-cols",
        {
            "lab_pk": lab_pk, "version_type": version_type, "yyyymm": yyyymm, "label": label,
            "is_derived": is_derived, "formula": formula, "fmt": fmt,
        },
    )


@mcp.tool(
    description=(
        "원시 열의 칸(행×열) 하나에 값을 넣거나 덮어쓴다. 열이 아직 없으면 원시 열로 자동 등록된다"
        "(그래서 '빈 열 하나만 만들어줘'도 이 도구로 되지만, 어느 행에 넣을지 정해지지 않았으면 "
        "upsert_extra_col로 열만 만드는 게 더 깔끔하다). "
        f"row_key: 값을 넣을 행(고정 계정 key — 유효값: {ANCHOR_KEYS} — 또는 custom row_key). "
        "생략하면 'hc'(인력) 행에 들어간다. 파생 열에는 쓸 수 없다(계산식 결과와 수동 입력이 섞이면 "
        '어느 쪽이 참인지 알 수 없어져서 거부된다). yyyymm: "현재 화면" 정보의 yyyymm_api 값을 쓴다. '
        "value는 숫자와 글자를 다 받는다(추가 열은 금액·비율·메모가 섞이는 자유 칸이다) — 사용자가 "
        "말한 값을 그대로 넣어라. 숫자로 읽히는 값은 숫자로, 나머지는 글자 원문으로 저장된다."
    )
)
async def upsert_cost_extra(
    lab_pk: str, version_type: str, yyyymm: int, label: str, row_key: str = "hc", value: float | str = 0
) -> Any:
    return await _put(
        "/overseas/cost-extras",
        {"lab_pk": lab_pk, "version_type": version_type, "row_key": row_key, "yyyymm": yyyymm, "label": label, "value": value},
    )


@mcp.tool(
    description=(
        "추가 열을 삭제한다 — 그 열(label)이 달린 모든 행의 칸을 한꺼번에 지운다(열 자체가 없어진다). "
        "원시 열은 '취합' 탭에서만, 파생 열은 '집계' 탭에서만 지울 수 있다 — 지금 탭이 맞지 않으면 "
        "거부되니 거부 사유를 그대로 사용자에게 설명해라. 집계의 파생 열은 lab_pk로 어느 표의 열인지 "
        "가린다: ④ 전체 계정 표의 열은 'ALL', 연구소별 표의 열은 'ALL:<표 키>'(예: 'ALL:t2u' — "
        "list_extra_cols가 돌려준 lab_pk를 그대로 써라)."
    )
)
async def delete_extra_col(
    lab_pk: str, version_type: str, label: str, yyyymm: int, step: str | None = None
) -> Any:
    # step(지금 보고 있는 탭)은 네가 채우지 않아도 된다 — 서버가 화면 정보에서 알아서 채운다.
    return await _delete(
        "/overseas/extra-cols",
        {"lab_pk": lab_pk, "version_type": version_type, "label": label, "yyyymm": yyyymm, "step": step},
    )


@mcp.tool()
async def list_vendor_rows(
    lab_code: str | None = None, version_type: str = "forecast", version_code: str | None = None
) -> Any:
    """외주용역 상세(업체·과제별 월 금액)를 조회한다. 연구소 단위 시트라 lab_code는 파트 없는
    연구소 코드("SARC")를 쓴다. m은 1~12월 금액 배열이고, 비용 시트의 외주용역비(outs)와 합계가
    맞아야 한다(화면의 대사). version_type: forecast(속보) | actual(실적) | plan(경영계획).
    경영계획 외주용역은 yyyymm=계획 연도*100+1, version_code=차수(P00 · P02)로 담겨 있다 — version_code를 주면
    그 차수만 읽는다. 각 행의 yyyymm · version_code로 어느 버전 것인지 밝혀라."""
    return await _get(
        "/overseas/vendor-rows", {"lab_code": lab_code, "version_type": version_type, "version_code": version_code}
    )


@mcp.tool()
async def list_sheet_rows(version: str | None = None, lab_pk: str | None = None, sheet_key: str | None = None) -> Any:
    """구조가 아직 확정되지 않은 새 시트의 원본 행을 조회한다. data는 그 시트의 헤더열 이름 -> 값으로
    이루어진 자유 형식 JSON이다. 외주용역은 열이 확정돼 전용 테이블로 옮겼으니 list_vendor_rows를 쓸 것."""
    return await _get("/overseas/sheet-rows", {"version": version, "lab_pk": lab_pk, "sheet_key": sheet_key})


@mcp.tool()
async def upsert_sheet_row(
    lab_pk: str, version: str, sheet_key: str, row_key: str, data: dict[str, Any], sort_order: int = 0
) -> Any:
    """구조 미정 시트의 행 하나를 넣거나 덮어쓴다.
    row_key는 처음 만들 때는 새 id(업로드 시 행 순서 등)를 지어서 쓰면 된다."""
    return await _put(
        "/overseas/sheet-rows",
        {"lab_pk": lab_pk, "version": version, "sheet_key": sheet_key, "row_key": row_key, "sort_order": sort_order, "data": data},
    )


@mcp.tool()
async def delete_sheet_row(lab_pk: str, version: str, sheet_key: str, row_key: str) -> Any:
    """구조 미정 시트의 행 하나를 삭제한다."""
    return await _delete(
        "/overseas/sheet-rows", {"lab_pk": lab_pk, "version": version, "sheet_key": sheet_key, "row_key": row_key}
    )


@mcp.tool()
async def list_common_codes(group_code: str | None = None, is_active: bool | None = None) -> Any:
    """전사 공통코드를 조회한다. group_code 예: ACCOUNT_STATUS, VERSION_STATUS, OVERSEAS_CATEGORY,
    OVERSEAS_SHEET_TYPE, OVERSEAS_FX_RULE. group_code 생략 시 전체."""
    return await _get("/common-codes", {"group_code": group_code, "is_active": is_active})


def _cat_dfs(rows: list[dict[str, Any]]) -> list[str]:
    """계정 코드를 [업로드 양식 관리] 표에 그려지는 순서(부모 → 자식, 형제는 sort_order 순)로 늘어놓는다."""
    codes = {r["code"] for r in rows}
    ordered = sorted(rows, key=lambda r: (r.get("sort_order") or 0, r["code"]))
    out: list[str] = []

    def walk(c: str, depth: int) -> None:
        out.append(c)
        if depth < 10:
            for k in ordered:
                if k["parent_code"] == c and k["code"] != c:
                    walk(k["code"], depth + 1)

    for r in ordered:
        if not r["parent_code"] or r["parent_code"] not in codes:
            walk(r["code"], 0)
    return out


@mcp.tool()
async def save_overseas_category(
    code: str = "",
    name: str | None = None,
    description: str | None = None,
    parent_code: str | None = None,
    to_top: bool = False,
    after_code: str | None = None,
    before_code: str | None = None,
    is_active: bool | None = None,
    is_new: bool = False,
    removed: bool = False,
) -> Any:
    """해외연구소 비용 계정(업로드 양식의 계정 행) 하나를 만들거나 · 옮기거나 · 고치거나 · 지운다 — [업로드 양식 관리]
    화면의 [+ 계정 추가] · 끌어 옮기기 · [행 삭제]와 같은 저장이다. 준 값만 바꾸고 나머지는 지금 값 그대로 둔다.
    code · parent_code · after_code · before_code에는 계정 코드 대신 화면에 보이는 구분(한글명)이나 Cost Element를
    그대로 넣어도 된다 — 사용자가 'ㅇㅇ 행 삭제해줘'라고 하면 code='ㅇㅇ', removed=true로 부른다. 코드를 몰라도 묻지 마라.
    상위 계정 · 순서 · 추가 · 삭제는 **지금 편성 중인 달부터** 모든 연구소에 적용되고 지난달 계층 · 소계는 그대로다.

    자리(위치)와 계층(상위 계정)은 다른 인자다:
    - after_code = 그 행 **바로 다음 줄**에 놓는다(그 행과 같은 상위 계정 · 같은 들여쓰기). 그 행이 소계면 그 하위 줄들이
      다 끝난 다음이다. before_code = 그 행 바로 앞 줄.
    - parent_code = 그 소계의 **하위 계정**으로 넣는다(한 단계 들여쓰기). after_code · before_code 없이 주면 그 소계의
      맨 아래 하위로 간다. 상위는 소계(하위가 있는 계정)만 된다 — 하위 없는 계정 밑으로는 못 넣는다.
    - to_top=true면 최상위(개발비 합계 밖 참고 행)로 뺀다.
    after_code · before_code와 parent_code를 같이 주면 그 행의 상위가 parent_code와 같아야 한다.

    새 계정(is_new=true)은 name(구분, 한글명) · description(Cost Element, 영문명) · 자리(parent_code · after_code ·
    before_code 중 하나)가 모두 필수다 — 사용자가 Cost Element를 말하지 않았으면 지어내지 말고 먼저 물어라.
    code는 받지 않는다(서버가 Cost Element로 약자를 만든다). removed=true면 그 달 양식부터 뺀다(지난달 값은 남는다) — 하위가 있는
    소계를 지우면 하위 계정들이 지운 행 자리로 한 단계 올라간다. is_active=false는 모든 달에서 숨기는 사용 중지다.
    리프 밑 · 자기 하위 밑 · 빈 소계가 생기는 이동은 서버가 막고 이유를 돌려준다."""
    rows = await _get("/overseas/categories")
    by = {r["code"]: dict(r) for r in rows}
    label = lambda c: (by.get(c) or {}).get("name") or c
    # 사용자는 화면에 보이는 이름(구분 · Cost Element)으로 말한다 — 코드 대신 이름이 와도 계정을 찾는다.
    if not is_new and code:
        code = _cat_resolve(by, code, "계정")
    parent_code = _cat_resolve(by, parent_code, "상위 계정") if parent_code else parent_code
    after_code = _cat_resolve(by, after_code, "자리로 준 계정") if after_code else after_code
    before_code = _cat_resolve(by, before_code, "자리로 준 계정") if before_code else before_code
    if after_code and before_code:
        raise ValueError("after_code와 before_code는 하나만 준다.")
    anchor = after_code or before_code
    if anchor and parent_code and by[anchor]["parent_code"] != parent_code:
        raise ValueError(
            f"'{label(anchor)}' 바로 {'다음' if after_code else '앞'} 줄은 '{label(by[anchor]['parent_code'])}'의 하위 자리라 "
            f"상위 계정 '{label(parent_code)}'와 맞지 않습니다 — 자리(after_code)와 상위(parent_code) 중 하나만 정해 주세요."
        )

    key = code or "__new__"
    if is_new:
        if not anchor and parent_code is None and not to_top:
            raise ValueError("새 계정은 자리(parent_code · after_code · before_code 중 하나)를 정해야 한다.")
        if not (description or "").strip():
            raise ValueError("새 계정은 Cost Element(영문명)가 필수다 — 지어내지 말고 사용자에게 물어봐라.")
        cur = {"code": key, "name": name or "", "description": description, "parent_code": None,
               "sort_order": 0, "is_active": True if is_active is None else is_active}
        by[key] = cur
    elif code not in by:
        raise ValueError(f"없는 비용 계정 코드입니다: {code} — 새로 만들려면 is_new=true")
    cur = by[key]
    orig = {c: (r["parent_code"], r.get("sort_order") or 0) for c, r in by.items() if c != "__new__"}
    for k, v in (("name", name), ("description", description), ("is_active", is_active)):
        if v is not None:
            cur[k] = v

    order = _cat_dfs([r for c, r in by.items() if c != "__new__"])
    moved = is_new or to_top or bool(anchor) or (parent_code is not None and parent_code != cur["parent_code"])
    sub = [c for c in order if c != key and _cat_under(by, c, key)]
    if anchor and (anchor == key or anchor in sub):
        raise ValueError(f"'{label(key)}'를 자기 자신이나 자기 하위 줄 옆으로는 옮길 수 없습니다.")
    lifted: list[str] = []
    if removed:
        # 지우는 소계의 하위는 그 자리로 한 단계 올라간다(화면 [행 삭제]와 같다).
        lifted = [c for c, r in by.items() if r["parent_code"] == key]
        for c in lifted:
            by[c]["parent_code"] = cur["parent_code"]
    elif moved:
        new_parent = None if to_top else by[anchor]["parent_code"] if anchor else parent_code if parent_code is not None else cur["parent_code"]
        cur["parent_code"] = new_parent
        order = [c for c in order if c != key and c not in sub]
        if anchor:
            span = [c for c in order if c == anchor or _cat_under(by, c, anchor)]
            at = order.index(span[-1]) + 1 if after_code else order.index(anchor)
        else:
            sibs = [c for c in order if by[c]["parent_code"] == new_parent]
            last = sibs[-1] if sibs else new_parent
            if last:
                span = [c for c in order if c == last or _cat_under(by, c, last)]
                at = order.index(span[-1]) + 1
            else:
                at = len(order)
        order[at:at] = [key] + sub
    if key not in order:
        order.append(key)

    body: list[dict[str, Any]] = []
    for i, c in enumerate(order):
        r = by[c]
        so = (i + 1) * 10 if (moved or removed) else (r.get("sort_order") or 0)
        mine = c == key
        if mine or (r["parent_code"], so) != orig.get(c):
            body.append({
                "code": "" if c == "__new__" else c, "name": r["name"], "description": r.get("description"),
                "parent_code": r["parent_code"], "sort_order": so, "is_active": r["is_active"],
                "is_new": mine and is_new, "removed": mine and removed,
            })
    r = await _client.put("/overseas/categories", json=body)
    r.raise_for_status()
    out = r.json()
    if is_new and not code:
        hit = next((x for x in out if x["code"] not in by), None)
    else:
        hit = next((x for x in out if x["code"] == code), None)
    if hit is None:
        return out
    return dict(hit, lifted=[label(c) for c in lifted]) if lifted else hit


def _cat_resolve(by: dict[str, dict[str, Any]], key: str, what: str) -> str:
    """계정 코드 · 구분(한글명) · Cost Element(영문명) 중 무엇이 와도 그 계정의 코드를 돌려준다(대소문자 · 띄어쓰기 무시).
    이름이 둘 이상에 맞으면 고르지 않고 후보를 돌려준다."""
    if key in by:
        return key
    norm = lambda v: re.sub(r"\s+", "", str(v or "")).lower()
    k = norm(key)
    hits = [c for c, r in by.items() if k in (norm(c), norm(r.get("name")), norm(r.get("description")))]
    if len(hits) == 1:
        return hits[0]
    if hits:
        names = ", ".join(f"{by[c].get('name')}({by[c].get('description') or c})" for c in hits)
        raise ValueError(f"'{key}'에 맞는 {what}이 여럿입니다: {names} — 어느 것인지 사용자에게 물어라.")
    near = [r.get("name") for c, r in by.items() if k and (k in norm(r.get("name")) or k in norm(r.get("description")))]
    tail = f" 비슷한 계정: {', '.join(near[:5])}" if near else ""
    raise ValueError(f"{what} '{key}'가 이 달 양식에 없습니다.{tail}")


def _cat_under(by: dict[str, dict[str, Any]], c: str, top: str) -> bool:
    """c가 top의 (손)자식인가."""
    p, guard = by[c]["parent_code"], 0
    while p and guard < 20:
        if p == top:
            return True
        p, guard = (by.get(p) or {}).get("parent_code"), guard + 1
    return False


_SHEET_CODES = {"cost": "비용", "variance": "증감분석", "vendor": "외주용역비 내역"}


@mcp.tool()
async def set_overseas_sheet(sheet: str, sheet_name: str | None = None, is_active: bool | None = None) -> Any:
    """[업로드 양식 관리] 기본 시트의 시트명 · 사용 여부를 바꾼다. sheet: cost(비용, 기본 이름 Format) |
    variance(증감분석, Analysis) | vendor(외주용역비 내역, LIST of Outsourcing Expenses).
    is_active=false면 '사용 안 함' — 내려받는 양식 · 업로드 현황에서만 빠지고 이미 올린 값은 지우지 않는다.
    비용 시트는 계산의 바탕이라 끌 수 없다. 시트명은 31자까지, [ ] : * ? / \\ 는 못 쓴다. 다음에 받는 양식부터 반영된다."""
    if sheet not in _SHEET_CODES:
        raise ValueError(f"sheet는 {', '.join(_SHEET_CODES)} 중 하나입니다: {sheet}")
    cur = {r["code"]: r for r in await _get("/common-codes", {"group_code": "OVERSEAS_SHEET_TYPE"})}
    name = (sheet_name if sheet_name is not None else (cur.get(sheet) or {}).get("description")) or ""
    return await _put_list("/overseas/sheet-names", [{"code": sheet, "sheet_name": name, "is_active": is_active}])


async def _put_list(path: str, body: list[dict[str, Any]]) -> Any:
    r = await _client.put(path, json=body)
    r.raise_for_status()
    return r.json()


@mcp.tool()
async def list_extra_sheets(yyyymm: int | None = None) -> Any:
    """[업로드 양식 관리] 추가 시트(계산에 쓰지 않는 자유 양식 시트) 목록 — id · 시트명 · 머리글(columns).
    yyyymm을 안 주면 지금 편성 중인 달 양식."""
    return await _get("/overseas/extra-sheets", {"yyyymm": yyyymm})


@mcp.tool()
async def save_extra_sheet(sheet_name: str, columns: list[str], sheet_id: int | None = None) -> Any:
    """추가 시트를 만들거나(sheet_id 없음) 고친다(sheet_id = list_extra_sheets의 id). columns는 머리글 글자를 왼쪽부터
    다 적는다 — 월은 JAN~DEC 12칸, 분기는 1Q~4Q, 연간은 '연간'. 예: ["구분","항목","내용","JAN",…,"DEC","1Q","2Q","3Q","4Q","연간","비고"].
    지금 편성 중인 달 양식부터 적용되고 지난달 양식 · 올린 값은 그대로다. 기본 시트(Format · Analysis 등)와 같은 이름은 못 쓴다."""
    body = {"sheet_name": sheet_name, "columns": columns}
    if sheet_id is None:
        return await _post("/overseas/extra-sheets", body)
    return await _put(f"/overseas/extra-sheets/{sheet_id}", body)


@mcp.tool()
async def delete_extra_sheet(sheet_id: int) -> Any:
    """추가 시트를 지금 편성 중인 달 양식부터 뺀다(sheet_id = list_extra_sheets의 id). 지난달 양식 · 이미 올린 값은 남는다."""
    r = await _client.delete(f"/overseas/extra-sheets/{sheet_id}")
    r.raise_for_status()
    return r.json()


@mcp.tool()
async def list_form_cols(yyyymm: int | None = None, sheet: str = "cost") -> Any:
    """업로드 양식 시트에서 월(12월) 오른쪽에 오는 열(왼쪽부터) — id · sheet · fixed_key · label · 순서. A열부터
    12월까지(구분 · Cost Element · 월, 증감분석은 연간/당월 블록 전부, 외주용역은 Category ~ Dec)는 자리가 고정이라
    목록에 없다. fixed_key가 있으면 양식에 처음부터 있던 열(1Q · 2Q · 3Q · 4Q · 연간 · 비고)이고, 없으면 [+ 열 추가]로
    붙인 열이다. 목록의 열은 모두 순서를 바꾸고 뺄 수 있다. sheet: cost(비용 — 모든 비용 · 파트 시트 공통) |
    rsn(증감분석) | outs(외주용역) | all(세 시트 모두). sheet를 비우면 사용자가 지금 보는 시트다 — 사용자가 시트를 말했을 때만
    적어라. 답할 때는 결과 줄의 sheet 값으로 어느 시트 열인지 말해라. yyyymm을 안 주면 지금 편성 중인 달 양식."""
    sheet = await _sheet_key(sheet)
    return await _get("/overseas/form-cols", {"yyyymm": yyyymm, "sheet": sheet})


# 처음부터 있던 열을 사람이 부르는 다른 이름 — '1분기 뒤에' · '비고 앞에'처럼 말해도 그 열을 찾는다.
_FORM_COL_ALIAS = {
    **{f"q{i}": (f"{i}분기", f"q{i}") for i in range(1, 5)}, "y": ("연간", "합계", "total"),
    "memo": ("비고", "remarks", "remark"),
}
# 고정 칸(A열 ~ 12월)의 끝 — '월 뒤에' · '12월 다음에'는 목록 맨 앞 자리다.
_MONTH_END = ("월", "월열", "12월", "dec", "jan~dec", "1~12월", "월별")


def _find_form_col(cols: list[dict[str, Any]], label: str) -> dict[str, Any] | None:
    norm = lambda x: "".join(str(x).split()).lower()
    n = norm(label)
    return next((c for c in cols if norm(c["label"]) == n), None) or next(
        (c for c in cols if c.get("fixed_key") and n in _FORM_COL_ALIAS.get(c["fixed_key"], ())), None
    )


_SHEET_KO = {"cost": "비용", "rsn": "증감분석", "outs": "외주용역"}
# 사람이 시트를 부르는 이름 → 양식 열 API의 sheet 값. 파트 시트도 비용 시트다.
_SHEET_ALIAS = {
    **{k: "cost" for k in ("cost", "비용", "비용시트", "format", "파트", "파트시트", "total")},
    **{k: "rsn" for k in ("rsn", "증감분석", "증감분석시트", "증감", "analysis", "variance")},
    **{k: "outs" for k in ("outs", "외주용역", "외주용역시트", "외주용역비내역", "외주", "vendor", "listofoutsourcingexpenses")},
    "all": "all",
}


async def _sheet_key(sheet: str | None) -> str:
    """'비용' · 'Format' · '증감분석 시트'처럼 사람이 부르는 시트 이름도 cost · rsn · outs로 바꾼다 — 그대로 넘기면 API가
    거절하고, 모델이 그 거절을 '열이 없다'로 읽는다. 바꾼 시트명(공통코드)도 알아듣는다."""
    n = "".join(str(sheet or "cost").split()).lower()
    if n in _SHEET_ALIAS:
        return _SHEET_ALIAS[n]
    codes = {"cost": "cost", "variance": "rsn", "vendor": "outs"}
    for r in await _get("/common-codes", {"group_code": "OVERSEAS_SHEET_TYPE"}):
        if "".join(str(r.get("description") or "").split()).lower() == n and r.get("code") in codes:
            return codes[r["code"]]
    raise ValueError(f"sheet '{sheet}'를 알 수 없습니다 — cost(비용 · 파트 시트) · rsn(증감분석) · outs(외주용역) 중 하나로 다시 불러라.")


async def _form_col_miss(label: str, sheet: str, cols: list[dict[str, Any]]) -> str:
    """그 시트에 없는 열 — 다른 시트에 있으면 어느 시트인지 알려 sheet를 고쳐 다시 부르게 한다."""
    have = ', '.join(c['label'] for c in cols) or '(없음)'
    msg = f"'{label}' 열이 이 달 양식의 {_SHEET_KO.get(sheet, sheet)} 시트(sheet={sheet})에 없습니다 — 그 시트의 12월 오른쪽 열: {have}."
    other = [k for k in _SHEET_KO if k != sheet and _find_form_col(await _get("/overseas/form-cols", {"sheet": k}), label)]
    if other:
        msg += (f" 그 열은 {' · '.join(f'{_SHEET_KO[k]} 시트(sheet={k})' for k in other)}에 있다 — 사용자가 보는 시트('현재 화면'의 "
                "form_admin)를 확인해 sheet를 고쳐 다시 불러라. 열이 없다고 답하거나 다른 시트를 권하지 마라.")
    return msg


async def _form_col_id(label: str, sheet: str = "cost") -> int:
    sheet = await _sheet_key(sheet)
    cols = await _get("/overseas/form-cols", {"sheet": sheet})
    hit = _find_form_col(cols, label)
    if hit is None:
        raise ValueError(await _form_col_miss(label, sheet, cols))
    return hit["id"]


@mcp.tool()
async def upsert_form_col(
    label: str, rename_from: str | None = None, sheet: str = "cost",
    after_label: str | None = None, before_label: str | None = None,
) -> Any:
    """양식 시트(sheet: cost 비용 | rsn 증감분석 | outs 외주용역 — 비우면 사용자가 지금 보는 시트)에 열을 붙이거나(rename_from 없음) 이름을
    바꾼다(rename_from = 지금 이름). 새 열은 after_label(그 열 바로 오른쪽) · before_label(그 열 바로 왼쪽)로 자리를
    정하고, 둘 다 없으면 맨 뒤에 붙는다. 자리로는 list_form_cols의 열(1Q · 연간 · 비고 · 붙인 열)을 주고, '월 뒤에'
    (12월 바로 오른쪽)면 after_label='12월'을 준다. A열 ~ 12월 사이에는 넣지 못한다.
    뺀 열의 이름(1Q ~ 4Q · 연간 · 비고)을 label로 주면 그 열이 다시 들어간다. 처음부터 있던 열은 이름을 바꿀 수 없다.
    지금 편성 중인 달 양식부터 붙는다. 이름 변경은 그 열이 붙는 모든 달 양식에 같이 바뀌고, 이미 올린 값은 옛 이름
    열로 남는다. 그 시트에 이미 있는 열 이름이나 업로드가 다른 뜻으로 읽는 머리글(월 · PLAN · M2609A 꼴 · Total 등)은 못 쓴다."""
    sheet = await _sheet_key(sheet)
    if rename_from:
        return await _put(f"/overseas/form-cols/{await _form_col_id(rename_from, sheet)}", {"label": label})
    if after_label and before_label:
        raise ValueError("after_label과 before_label은 하나만 준다.")
    anchor = after_label or before_label
    hit = None
    first = False
    if anchor:
        before = await _get("/overseas/form-cols", {"sheet": sheet})
        if "".join(anchor.split()).lower() in _MONTH_END:
            if before_label:
                raise ValueError("A열 ~ 12월은 자리가 고정이라 그 사이에는 열을 넣을 수 없습니다 — 12월 오른쪽부터 넣을 수 있습니다.")
            first = True
        else:
            hit = _find_form_col(before, anchor)
            if hit is None:
                raise ValueError(await _form_col_miss(anchor, sheet, before))
    out = await _post("/overseas/form-cols", {"label": label, "sheet": sheet})
    if hit is None and not first:
        return out
    norm = lambda x: "".join(str(x).split()).lower()
    new = next((c for c in out if c["id"] not in {x["id"] for x in before}), None) or next(
        c for c in out if norm(c["label"]) == norm(label))
    ids = [c["id"] for c in out if c["id"] != new["id"]]
    at = 0 if first else ids.index(hit["id"]) + (1 if after_label else 0)
    ids[at:at] = [new["id"]]
    r = await _client.put("/overseas/form-cols/order", json={"ids": ids, "sheet": sheet})
    r.raise_for_status()
    return r.json()


@mcp.tool()
async def set_form_col_order(labels: list[str], sheet: str = "cost") -> Any:
    """양식 시트(sheet: cost · 기본 | rsn | outs)에서 12월 오른쪽 열의 순서를 바꾼다 — list_form_cols의 열을 왼쪽부터
    **빠짐없이** 적는다(A열 ~ 12월은 고정이라 적지 않는다). 그 열이 붙는 모든 달 양식에 같이 적용된다."""
    sheet = await _sheet_key(sheet)
    ids = [await _form_col_id(l, sheet) for l in labels]
    r = await _client.put("/overseas/form-cols/order", json={"ids": ids, "sheet": sheet})
    r.raise_for_status()
    return r.json()


@mcp.tool()
async def delete_form_col(label: str, sheet: str = "cost") -> Any:
    """양식 시트(sheet: cost · 기본 | rsn | outs)의 12월 오른쪽 열(1Q ~ 4Q 각각 · 연간 · 비고 · 붙인 열)을 지금 편성
    중인 달 양식부터 뺀다 — 업로드는 그 칸이 없어도 읽는다. A열 ~ 12월은 못 뺀다. 지난달 양식 · 이미 올린 값은
    남는다. 이번 달에 만든 열이면 아예 없앤다."""
    sheet = await _sheet_key(sheet)
    r = await _client.delete(f"/overseas/form-cols/{await _form_col_id(label, sheet)}")
    r.raise_for_status()
    return r.json()


@mcp.tool()
async def list_outs_rows(yyyymm: int | None = None) -> Any:
    """외주용역 시트 양식에 미리 적어 둔 줄(Total 줄 위) — id · category · project · company · description · 순서.
    yyyymm을 안 주면 지금 편성 중인 달 양식."""
    return await _get("/overseas/outs-rows", {"yyyymm": yyyymm})


@mcp.tool()
async def upsert_outs_row(
    category: str = "", project: str = "", company: str = "", description: str = "", row_id: int | None = None
) -> Any:
    """외주용역 시트 양식에 줄을 미리 적어 둔다(row_id 없음 — 맨 아래, Total 줄 위에 붙는다) 또는 고친다(row_id =
    list_outs_rows의 id). Category · Project name · Name of Company/Institution · Description / Purpose만 적고, 월 금액은
    연구소가 채운다. 지금 편성 중인 달 양식부터 붙는다. 네 칸 중 하나는 적어야 하고, Total · 합계로 시작하면 안 된다."""
    body = {"category": category, "project": project, "company": company, "description": description}
    if row_id is not None:
        return await _put(f"/overseas/outs-rows/{row_id}", body)
    return await _post("/overseas/outs-rows", body)


@mcp.tool()
async def delete_outs_row(row_id: int) -> Any:
    """외주용역 시트 양식의 미리 적어 둔 줄(row_id = list_outs_rows의 id)을 지금 편성 중인 달 양식부터 뺀다.
    지난달 양식은 남고, 이번 달에 만든 줄이면 아예 없앤다."""
    r = await _client.delete(f"/overseas/outs-rows/{row_id}")
    r.raise_for_status()
    return r.json()


@mcp.tool(
    description=(
        "기준정보 › 연구소 › [임금인상률] · [인력] 화면에서 [+ 버전추가]를 누른 것과 같다 — 빈 새 버전을 화면에 연다. "
        "저장은 하지 않는다. 값은 사용자가 엑셀에서 복사해 화면에 붙여넣고, 그다음 '저장해줘'라고 하면 "
        "save_hr_version으로 저장한다. version_name: 사용자가 말한 버전명 그대로(말하지 않았으면 물어라). "
        "지금 열린 버전에 저장 안 한 변경이 있으면 거부된다 — 저장할지 버릴지 물어서 버리겠다고 하면 "
        "discard_unsaved=true로 다시 불러라. 답변에는 '엑셀 내용을 붙여넣은 뒤 저장해 달라고 하면 된다'를 꼭 말해라."
    )
)
async def open_hr_version(version_name: str, discard_unsaved: bool = False) -> Any:
    name = version_name.strip()
    if not name:
        raise ValueError("버전명이 비어 있다. 사용자에게 버전명을 물어라.")
    return {"opened": True, "version_name": name, "saved": False, "next": "엑셀 붙여넣기 → 저장"}


@mcp.tool(
    description=(
        "기준정보 › 연구소 › [임금인상률] · [인력] 화면의 [저장]을 누른다 — 지금 화면에 열린 버전(표에 붙여넣거나 "
        "고친 내용 그대로)을 저장한다. 표 값을 챗봇이 만들거나 고치지 않는다. 저장 결과(성공 · 실패 사유)는 "
        "화면 표 위에 뜨므로 답변에는 '저장을 눌렀다, 결과는 표 위 문구를 확인해 달라'고 말해라. "
        "저장했다고 단정하지 마라."
    )
)
async def save_hr_version() -> Any:
    return {"save_requested": True}


@mcp.tool()
async def delete_lab_part(pk: str) -> Any:
    """파트 하나(pk 예: "SARC:P1" — list_labs의 pk)를 지금 편성 중인 달부터 뺀다 — 양식의 파트 시트와 기준정보 › 연구소 목록의
    파트가 같이 빠진다. 지난달 기준정보 · 이미 올린 값은 남는다. 총계(TOTAL)와 마지막 남은 파트는 뺄 수 없다."""
    return await _delete("/overseas/labs/part", {"pk": pk})


@mcp.tool()
async def upsert_common_code(
    group_code: str,
    code: str,
    name: str,
    parent_code: str | None = None,
    sort_order: int = 0,
    is_active: bool = True,
    description: str | None = None,
) -> Any:
    """공통코드 하나를 넣거나 덮어쓴다. 해외연구소 비용 계정(OVERSEAS_CATEGORY)은 여기서 못 고친다 —
    save_overseas_category를 쓴다(상위 계정 · 순서가 달별 이력이라 검사 · 적용 시점이 따로 있다)."""
    return await _put(
        "/common-codes",
        {
            "group_code": group_code,
            "code": code,
            "name": name,
            "parent_code": parent_code,
            "sort_order": sort_order,
            "is_active": is_active,
            "description": description,
        },
    )


@mcp.tool()
async def delete_common_code(group_code: str, code: str) -> Any:
    """공통코드 하나를 삭제한다."""
    return await _delete("/common-codes", {"group_code": group_code, "code": code})


@mcp.tool(
    description=(
        "특정 기준(yyyymm·version_type·rule)의 월별(1~12) 적용 환율을 조회한다. yyyymm은 편성 기준연월 "
        "YYYYMM 정수(예 202609)다. "
        "rule: avg(월평균 환율 적용, 기본값) | last(말일 환율 적용). version_type: forecast(속보)|actual(실적)."
    )
)
async def get_applied_fx_rates(yyyymm: int, version_type: str = "forecast", rule: str = "avg") -> Any:
    return await _get(
        "/fx/applied",
        {"yyyymm": yyyymm, "version_type": version_type, "rule": rule},
    )


@mcp.tool(
    description=(
        "해외연구소 실적 구간 환산 기준(말일 vs 월평균)의 현재 상태를 조회한다. 'default'는 예외가 "
        "없는 모든 달이 쓰는 기본값(avg|last)이고, 'overrides'는 그 달만 기본값과 다르게 쓰기로 한 "
        "월 단위 예외 목록(yyyymm·rule, yyyymm은 YYYYMM 정수)이다 — 어떤 달의 실제 기준은 '그 달 예외가 있으면 그 rule, "
        "없으면 default'다. '지금 무슨 기준이야?', '9월엔 뭘로 봤어?' 같은 질문에 이 도구로 답해라."
    )
)
async def get_overseas_fx_rule() -> Any:
    return await _get("/fx/overseas-rule", {})


@mcp.tool(
    description=(
        "해외연구소 실적 구간 환산 기준(말일 vs 월평균)을 **한 달**만 조회한다. '10월 적용 환율 기준이 뭐야?', "
        "'12월은 평균이야 말일이야?' 같은 질문에 이 도구로 바로 답해라. yyyymm은 YYYYMM 정수(예: 202610). "
        "응답의 rule은 avg(월평균)|last(말일), is_override는 그 달 예외인지(아니면 기본값을 따른다), note는 "
        "사람이 읽는 한 줄이다. 기준 전체(기본값과 예외 목록)가 필요하면 get_overseas_fx_rule을 써라."
    )
)
async def get_overseas_fx_rule_at(yyyymm: int) -> Any:
    return await _get("/fx/overseas-rule/at", {"yyyymm": yyyymm})


@mcp.tool(
    description=(
        "특정 기준(yyyymm·version_type·rule)의 적용 환율을 실적·속보 환율 원본에서 다시 "
        "계산해본다 — 저장하지 않는다(dry-run). '말일 대신 월평균 환율을 쓰면 어떻게 되는지 보여줘' "
        "처럼 실제로 바꾸기 전에 먼저 숫자를 보여줄 때 반드시 이 도구부터 써라(바로 "
        "recompute_applied_fx_rates로 저장하지 마라 — 사용자가 전후 숫자를 보고 승인할 기회가 "
        "없어진다). rule: avg(월평균) | last(말일)."
    )
)
async def get_fx_rate_preview(yyyymm: int, version_type: str = "forecast", rule: str = "avg") -> Any:
    return await _post(
        "/fx/applied/recompute",
        {"yyyymm": yyyymm, "version_type": version_type, "rule": rule, "dry_run": True},
    )


@mcp.tool(
    description=(
        "특정 기준(yyyymm·version_type·rule)의 적용 환율을 실적·속보 환율 원본에서 다시 "
        "계산해 저장하고, 해외연구소 화면이 그 기준을 실제로 쓰도록 설정도 같이 저장한다. 어느 쪽이든 "
        "새로고침해도 유지되는 진짜 저장이다(미리보기가 아니다) — 차이는 '다음 달'에만 있다:\n"
        "- set_as_default=False('이번 한 번만'): yyyymm의 그 달에만 이 rule을 쓰는 예외를 넣는다. "
        "기본값은 그대로라 다음 달부터는 원래 쓰던 기준이 그대로 적용된다.\n"
        "- set_as_default=True('앞으로 계속'): 기본값 자체를 이 rule로 바꾼다 — 다음 달부터도 "
        "자동으로 이 기준이 적용된다. 지금 편성 기준월보다 이전 달들은 바뀌기 전 기준으로 고정되므로 "
        "이미 마감된 과거 숫자는 소급해서 바뀌지 않는다.\n"
        "사용자가 '이번만'인지 '앞으로 계속'인지로 이 값을 결정해라. 어느 쪽인지 불분명하면 호출하지 "
        "말고 먼저 확인해라 — 한번 승인받았다고 영구 전환까지 동의한 건 아니다. 지금 기준이 뭔지, "
        "어떤 달에 예외가 걸려 있는지는 get_overseas_fx_rule로 조회할 수 있다. 이 도구를 호출하기 "
        "전에 반드시 get_fx_rate_preview로 먼저 전후 숫자를 보여주고 승인을 받은 뒤 호출해라."
    )
)
async def recompute_applied_fx_rates(
    yyyymm: int, version_type: str = "forecast", rule: str = "avg", set_as_default: bool = False
) -> Any:
    result = await _post(
        "/fx/applied/recompute",
        {"yyyymm": yyyymm, "version_type": version_type, "rule": rule},
    )
    if set_as_default:
        await _put("/fx/overseas-rule/default", {"rule": rule})
    else:
        await _put("/fx/overseas-rule/override", {"yyyymm": yyyymm, "rule": rule})
    return result


@mcp.tool(
    description=(
        "19개 비용계정 전체의 편성 진행 상태를 조회한다(대시보드 카드와 같은 내용) — '어느 계정이 아직 "
        "미제출이야?'·'지금 몇 개 계정이 작성완료야?' 같은 질문에 쓴다.\n"
        "각 계정마다: key(계정 코드) · name(계정명) · status(상태 코드)와 status_label(그 한글명 — "
        "답변에는 코드가 아니라 이 라벨을 써라) · owner(편성 주체) · memo(비고)가 들어 있다.\n"
        "status_label을 세어서 답할 때는 네가 직접 세지 말고 개수가 많으면 calculate(op='count')를 써라."
    )
)
async def list_accounts() -> Any:
    return await _get("/accounts")


@mcp.tool(
    description=(
        "계정 하나의 편성 상태(status)나 비고(memo)를 바꾼다 — '감가상각비 제출완료로 바꿔줘'·"
        "'생소비 비고에 ~라고 적어줘' 같은 요청에 쓴다. 바꾸고 싶은 것만 넣어라(안 넣은 쪽은 그대로 "
        "둔다 — 비고만 고치려면 status를 넣지 마라).\n"
        "status 가능한 값: drafting(작성중) · drafted(작성완료) · not_submitted(미제출) · "
        "submitted(제출완료) · reviewed(검토완료) · rejected(반려). 사용자가 한글로 말한 상태를 이 "
        "코드로 바꿔서 넣어라(등록되지 않은 값을 넣으면 400으로 거부된다).\n"
        "key는 계정 코드다 — 한글 계정명으로 들었으면 list_accounts로 그 계정의 key를 먼저 확인해라"
        "(지어내지 마라). 이건 그 계정 담당자 화면에 그대로 보이는 값이니, 사용자가 분명히 바꿔달라고 "
        "한 계정만 건드려라."
    )
)
async def update_account(key: str, status: str | None = None, memo: str | None = None) -> Any:
    return await _put(f"/accounts/{key}", {"status": status, "memo": memo})


@mcp.tool(
    description=(
        "환율 원본(기준정보 › 환율 화면에 올라온 값)을 조회한다 — '9월 실적 환율 얼마야?'·'USD 속보 "
        "환율 보여줘'·'경영계획 환율 올라왔어?' 같은 질문에 쓴다. 네 종류가 같이 돌아온다:\n"
        "- actual: 연월별 실적 환율. avg(월평균)와 eom(말일)이 따로 들어 있다(서로 다른 파일로 "
        "올라오니 한쪽만 있을 수 있다).\n"
        "- forecast: 연월별 속보(=실행) 환율.\n"
        "- plan: 연도별 경영계획 환율(통화당 1~12월 배열).\n"
        "이건 '원본 입력값'이다 — 해외연구소 화면이 실제로 쓰는 '적용 환율'(기준시점에 따라 실적·속보를 "
        "조합한 값)은 get_applied_fx_rates로 따로 조회해라. 둘을 섞어 답하지 마라.\n"
        "actual·forecast의 키는 연월 YYYYMM(\"202609\"), plan의 키는 연도다. "
        "yyyymm(YYYYMM 정수)을 주면 그 연월만(실적·속보), year를 주면 그 연도만 걸러서 돌려준다 — 생략하면 "
        "전체라서 양이 많으니 되도록 좁혀서 불러라."
    )
)
async def list_fx_rates(yyyymm: int | None = None, year: str | None = None) -> Any:
    state = await _get("/fx/state")
    if yyyymm:
        key = str(yyyymm)
        state = {
            "actual": {k: v for k, v in state.get("actual", {}).items() if k == key},
            "forecast": {k: v for k, v in state.get("forecast", {}).items() if k == key},
            "plan": {k: v for k, v in state.get("plan", {}).items() if k == key[:4]},
        }
    elif year:
        state = {
            "actual": {k: v for k, v in state.get("actual", {}).items() if k.startswith(year)},
            "forecast": {k: v for k, v in state.get("forecast", {}).items() if k.startswith(year)},
            "plan": {k: v for k, v in state.get("plan", {}).items() if k == year},
        }
    return state


@mcp.tool(
    description=(
        "그 해 CP 계약(기준정보 › CP 계약)을 조회한다 — '올해 CP 계약 얼마야?'·'CP 분기 정산 "
        "얼마 들어가?' 같은 질문에 쓴다. POC(프로젝트)별 계약액과 연 합계, 그리고 분기 하나치"
        "(연 계약액 ÷ 4 — 3 · 6 · 9 · 12월에 들어간다)가 같이 온다.\n"
        "as_of(YYYYMM 정수)는 **현재 화면 정보의 'cp_as_of' 값을 그대로 써라**(네가 계산하지 마라). "
        "계약은 버전 시점별로 보관되기 때문이다 — 9월에 계약액을 바꿔도 8월 이하 버전은 바뀌기 전 "
        "금액으로 분기 정산액이 계산된다. 엉뚱한 시점을 넣으면 사용자가 보고 있는 화면과 다른 "
        "계약을 말하게 된다.\n"
        "registered=false는 '계약액이 0원'이 아니라 '그 시점에 계약이 등록되지 않았다'는 뜻이다 — "
        "0원이라고 답하지 말고 '등록되지 않았다(그래서 CP 정산 칸이 빈칸이고 합계에서 빠진다)'고 "
        "설명해라.\n"
        "금액은 **$ 단위**다 — 5,200,000이면 5.2M$다(비용 데이터 저장 단위와 같다). 집계 표의 CP "
        "정산 칸은 같은 금액을 K$로(÷1000) 보여주므로, 집계 숫자와 비교해 말할 때 단위를 섞지 마라."
    )
)
async def get_cp_contract(year: int, as_of: int) -> Any:
    return await _get("/overseas/cp-contract", {"year": year, "as_of": as_of})


@mcp.tool(
    description=(
        "CP 계약의 **금액만** 바꾼다 — 'CP 2026 계약액 5.2M$로 바꿔줘' 같은 요청에 쓴다. 지금 올라와 "
        "있는 계약을 그대로 두고 금액 항목만 같은 비율로 움직인다(인원·맨먼스는 안 건드린다). "
        "계약 파일 자체를 새로 올리는 건 이 도구가 아니라 화면의 업로드다.\n"
        "둘 중 **하나만** 넣어라(둘 다 넣거나 둘 다 빼면 400으로 거부된다):\n"
        "- year_total: 그 해 연 계약 총액을 이 값으로. POC가 여러 개면 **지금 비중대로 나눠 가진다**.\n"
        "- poc_proj(+poc_type) + poc_total: POC 하나의 계약액만 이 값으로.\n"
        "(중요) 사용자가 연 합계만 말했는데 POC가 2개 이상이면, 비중대로 나눈다는 사실을 먼저 "
        "밝히고 어느 POC를 바꾸려는 건지 확인해라 — 실제로는 특정 POC의 계약이 바뀐 경우가 많고, "
        "그때 비중대로 나누면 안 바뀐 POC의 계약액까지 같이 움직인다. POC가 1개뿐이면 그냥 진행해도 "
        "된다. 먼저 get_cp_contract로 POC가 몇 개인지 확인해라.\n"
        "(금액 단위) CP 계약은 **$ 단위 그대로** 저장한다 — 비용 데이터도 같은 $ 단위다. 5.2M$는 "
        "5200이 아니라 **5200000**이다. 집계 표가 K$로 보여주는 건 화면이 1000으로 나눠서 "
        "그런 것이고, 여기 넣는 값은 계약서에 적힌 $ 금액 그대로다. 이 값은 화면 표시 단위"
        "(해외-6의 usd_unit)와도 무관하다 — 화면이 K$ 모드든 $ 모드든 계약서 금액을 그대로 "
        "넣어라. 지금 금액이 얼마인지 모르겠으면 get_cp_contract로 먼저 확인해라(그 응답도 "
        "$ 단위라 자릿수를 맞춰 보면 바로 안다).\n"
        "지금 편성 기준월에만 저장되고(몇 월부터인지는 서버가 정한다), 이미 마감한 지난 버전의 분기 "
        "정산액은 바뀌지 않는다. 지난 달 계약은 고칠 수 없다(조회 전용).\n"
        "응답에는 before/after와 note(전후 요약)가 들어 있다. 사용자에게는 note를 그대로 옮기지 말고 "
        "'얼마에서 얼마로, 분기 정산은 얼마에서 얼마로, 언제 버전부터'를 네 말로 풀어서 전해라."
    )
)
async def update_cp_contract_amount(
    year: int,
    year_total: float | None = None,
    poc_proj: str | None = None,
    poc_total: float | None = None,
    poc_type: str | None = None,
) -> Any:
    body: dict[str, Any] = {"year": year}
    for key, value in (
        ("year_total", year_total), ("poc_proj", poc_proj), ("poc_total", poc_total),
        ("poc_type", poc_type),
    ):
        if value is not None:
            body[key] = value
    return await _put("/overseas/cp-contract-amount", body)


def _norm(s: str) -> str:
    return "".join(str(s or "").split()).lower()


@mcp.tool(
    description=(
        "취합 화면의 비용 표 금액을 바꿔 달라는 요청에 쓴다 — 'CP 인건비 3월 120으로 바꿔줘', "
        "'SARC CPU 출장비 1~3월 50씩'. **저장하지 않는다**: 지금 고른 시나리오 표를 [수정] 모드로 켜고 "
        "그 달의 조정 칸을 채워 둘 뿐이고(조정 = 말한 금액 − 원본, 화면이 계산), 사용자가 창에서 [저장]을 눌러야 "
        "반영된다. 원본은 고치지 않는다. 실적이 들어온 달은 조정할 수 없다(속보 M월이면 M~12월, 실적 M월이면 M+1~12월만).\n"
        "- lab_pk: 연구소(파트까지, 예: 'CP' · 'SARC:CPU'). 비우면 지금 보고 있는 연구소다.\n"
        "- row: 바꿀 줄 — 계정 키(sal) · 계정 이름(인건비) · 추가 행 이름 어느 것이든 된다. "
        "소계 · 비율 줄은 고칠 수 없다(하위 항목을 물어라).\n"
        "- months: 바꿀 달(1~12) 목록. amounts: 같은 길이의 금액 목록, 한 개면 모든 달에 같은 값.\n"
        "- amounts는 그 달의 **최종 금액**이다. **사용자가 말한 숫자 그대로** 넣어라(화면 단위 — K$ 화면이면 K$, 인력은 명). "
        "1000을 곱하거나 나누지 마라.\n"
        "yyyymm · version_type · scenario_code는 넣지 마라 — 서버가 지금 화면에서 채운다. 시나리오를 "
        "고르지 않고 원본을 보고 있으면 실패하니, 그때는 위 시나리오 칩에서 시나리오를 고르라고 안내해라.\n"
        "답변에는 어느 시나리오의 어느 칸을 채웠는지와 '[저장]을 눌러야 반영된다'를 꼭 말해라."
    )
)
async def stage_scenario_edit(
    row: str,
    months: list[int],
    amounts: list[float],
    lab_pk: str | None = None,
    yyyymm: int | None = None,
    version_type: str | None = None,
    scenario_code: str | None = None,
) -> Any:
    if not scenario_code:
        raise ValueError("시나리오를 고르지 않았다(원본은 고치지 않는다). 위 시나리오 칩에서 시나리오를 고른 뒤 다시 요청하라고 안내해라.")
    if not lab_pk:
        raise ValueError("연구소를 정하지 못했다. 어느 연구소(파트)인지 사용자에게 물어라.")
    if not months or any(not isinstance(m, int) or not 1 <= m <= 12 for m in months):
        raise ValueError("months는 1~12월 숫자 목록이어야 한다.")
    if yyyymm and version_type:
        ok = {m + 1 for m in forecast_months(yyyymm, version_type)}
        if any(m not in ok for m in months):
            rng = f"{min(ok)}~12월" if ok else "없음"
            raise ValueError(f"실적이 들어온 달은 시나리오에서 바꿀 수 없다(조정은 전망 달 {rng}에만). 사용자에게 그렇게 안내해라.")
    if len(amounts) == 1:
        amounts = amounts * len(months)
    if len(amounts) != len(months):
        raise ValueError("amounts는 months와 같은 길이이거나 한 개여야 한다.")
    table = await _get(
        "/overseas/cost-scenarios/table",
        {"yyyymm": yyyymm, "version_type": version_type, "scenario_code": scenario_code, "lab_pk": lab_pk},
    )
    want = _norm(row)
    hits = [r for r in table["rows"] if _norm(r["key"]) == want or _norm(r["label"]) == want]
    if not hits:
        names = " · ".join(r["label"] for r in table["rows"] if r["editable"])
        raise ValueError(f"'{row}' 줄이 {lab_pk} 표에 없다. 고칠 수 있는 줄: {names}")
    # 같은 이름이 소계와 입력 줄에 다 있으면 입력 줄을 고친다.
    r = next((h for h in hits if h["editable"]), hits[0])
    if not r["editable"]:
        leaves = " · ".join(CATEGORY_LABELS.get(k, k) for k in resolve_leaves(r["key"])) if r["key"] in GROUP_CALC else ""
        raise ValueError(
            f"'{r['label']}'는 소계 · 비율 줄이라 고칠 수 없다 — 어느 하위 항목에 넣을지 물어라"
            + (f"(하위 항목: {leaves})." if leaves else ".")
        )
    return {
        "lab_pk": lab_pk,
        "scenario_code": scenario_code,
        "scenario_name": table["scenario_name"],
        "key": r["key"],
        "label": r["label"],
        "months": months,
        "amounts": amounts,
        "saved": False,
        "note": "수정 모드의 조정 칸에 채워 두기만 했다(조정 = 금액 − 원본) — 사용자가 [저장]을 눌러야 시나리오에 반영된다.",
    }


# ---------- 업로드 미리보기(올려 두고 아직 저장하지 않은 파일) ----------
# 대기 파일은 브라우저에만 있다. preview · result는 서버(chat.py)가 화면 값으로 채운다 — 모델은 넣지 않는다.
_UP_FILL = "preview · result는 넣지 마라 — 서버가 지금 화면에서 채운다."
_UP_FILE = "file: 대기 파일 이름(일부나 연구소 이름도 된다). 파일이 하나뿐이면 비워도 된다."


@mcp.tool(
    description=(
        "취합 화면에 올려 두고 아직 [원본 저장]하지 않은 업로드 파일을 조회한다 — '올린 파일 어때?' · '이상값 뭐 걸렸어?' · "
        "'이 빨간 칸 왜 그래?' · '연구소 맞게 잡혔어?' · '계정 목록에 없는 행 있어?'. 저장된 값을 검사하는 scan_anomalies와 다르다 — "
        "대기 파일 질문에는 이 도구를 써라.\n"
        "응답 files[]: file · lab_code/lab_name(저장될 연구소) · lab_confirmed(false면 파일명에서 연구소를 못 찾아 임의로 잡은 것) · "
        "sheets(시트 탭) · findings(걸린 검증 항목: sheet · label · message · row · months, findings_total이 전체 건수) · "
        "calc(소계 · 분기 · 연간이 계산값과 다른 시트 — applied=false면 [계산값으로 반영] 전이라 저장이 막힌다) · "
        "unmatched(계정 목록에 없는 행: choices = 같은 행 후보, picked = 고른 답, auto = 전에 답해 둔 매핑, anchor = 새 행 자리) · "
        "missing_rows(파일에 없던 행) · lost_sheets(파일에 없던 시트) · overwrite(저장하면 덮어쓰는 것). "
        "follow는 저장하면 시나리오 최종값이 바뀐다는 안내, blocked는 저장을 막는 잠금 사유다.\n"
        "message를 그대로 인용해라. 걸린 게 없다고 할 때 files가 비었는지(올린 파일이 없음)와 findings가 비었는지를 구분해라.\n"
        + _UP_FILE + " " + _UP_FILL
    )
)
async def get_upload_preview(file: str | None = None, preview: dict[str, Any] | None = None) -> Any:
    return upload_pending.summary(preview, file)


@mcp.tool(
    description=(
        "[업로드 미리보기] 창을 열어 그 파일 · 시트 탭을 보여 준다 — '미리보기 열어줘' · 'SARC 파일 증감분석 시트 보여줘'. "
        "화면만 바꾸고 저장하지 않는다. 답변이 끝난 뒤 화면에 반영된다.\n"
        + _UP_FILE + " sheet: 시트 탭 이름(비우면 첫 시트). " + _UP_FILL
    )
)
async def show_upload_preview(
    file: str | None = None, sheet: str | None = None, preview: dict[str, Any] | None = None,
) -> Any:
    return upload_pending.show(preview, file, sheet)


@mcp.tool(
    description=(
        "대기 파일을 저장할 연구소를 정한다 — 창의 [연구소] 칸을 고르거나 [OO 맞습니다]를 누르는 것과 같다. "
        "'SARC 맞아' · '이 파일은 SRA야'. 파일명에서 연구소를 못 찾은 파일(lab_confirmed=false)은 이걸 해야 저장할 수 있다. "
        "엉뚱한 연구소로 잡으면 두 연구소 값이 다 틀어지니, 사용자가 연구소를 말하지 않았으면 지금 잡힌 연구소를 알려 주고 맞는지 물어라. "
        "저장하지 않는다 — [원본 저장] 때 반영된다.\n"
        + _UP_FILE + " lab: 연구소 코드나 이름. " + _UP_FILL
    )
)
async def set_upload_lab(lab: str, file: str | None = None, preview: dict[str, Any] | None = None) -> Any:
    return upload_pending.set_lab(preview, file, lab)


@mcp.tool(
    description=(
        "대기 파일에서 계정 목록에 없는 행에 답한다 — 창의 [같은 행: …] / [새 행으로] 버튼과 새 행 자리 칸과 같다.\n"
        "- same_as: 같은 행이면 후보(get_upload_preview의 unmatched.choices) 중 하나의 이름. 'Cloud fee는 전산비랑 같은 거야'.\n"
        "- as_new=true: 다른 행이다(새 추가 행으로 들어간다). anchor_key로 어느 항목 아래에 둘지 같이 정해라 — "
        "정하지 않으면 파일에서 놓여 있던 블록, 없으면 기타경비로 합산된다. 자리를 말하지 않았으면 물어라.\n"
        f"- anchor_key 유효값: {ANCHOR_KEYS}.\n"
        "같은 행 답은 [원본 저장] 때 매핑으로 저장돼 다음 업로드부터 묻지 않는다. 지금은 화면 답만 바뀐다.\n"
        + _UP_FILE + " label: 파일에 적힌 행 이름. " + _UP_FILL
    )
)
async def pick_upload_row(
    label: str,
    file: str | None = None,
    same_as: str | None = None,
    as_new: bool = False,
    anchor_key: str | None = None,
    preview: dict[str, Any] | None = None,
) -> Any:
    return upload_pending.pick_row(preview, file, label, same_as, as_new, anchor_key)


@mcp.tool(
    description=(
        "[계산값으로 반영]을 누른다 — 파일의 소계 · 1Q~4Q · 연간 칸이 하위 합 · 월 합과 다를 때 그 칸을 계산값으로 바꾼다. "
        "바꾸기 전에는 [원본 저장]이 막힌다. 단위가 튀는 값 등 다른 검사에 걸린 칸은 파일 값 그대로다. 저장하지 않는다.\n"
        "file을 비우면 해당하는 모든 대기 파일에 누른다. " + _UP_FILL
    )
)
async def use_calc_values(file: str | None = None, preview: dict[str, Any] | None = None) -> Any:
    return upload_pending.calc_cards(preview, file)


@mcp.tool(
    description=(
        "[원본 저장]을 누른다 — 지금 보는 버전에 올려 둔 대기 파일 전부를 원본으로 저장한다(파일 하나만 고를 수 없다). "
        "승인 카드에 파일별 경고(이상값 · 덮어쓰기 · 연구소 미확인)가 서버 문장으로 나온다. "
        "연구소를 확인하지 않은 파일이나 [계산값으로 반영] 전 시트가 있으면 화면이 저장을 막는다 — 그 사유를 그대로 전하고, "
        "set_upload_lab · use_calc_values로 먼저 풀지 사용자에게 물어라. "
        "저장하면 그 달 시나리오의 최종값(새 원본 + 조정값)도 바뀌고, 다음 버전 업로드라면 전실행이 잠긴다.\n"
        "실행 결과(result)의 text가 경고를 담고 있으면 그대로 전해라. " + _UP_FILL
    )
)
async def save_upload_originals(preview: dict[str, Any] | None = None, result: dict[str, Any] | None = None) -> Any:
    return upload_pending.outcome("save_upload_originals", result)


@mcp.tool(
    description=(
        "[이 파일 버리기]를 누른다 — 잘못 올린 대기 파일을 치운다. 파일(워크북) 단위라 그 파일의 시트 카드가 모두 사라진다. "
        "저장되지 않은 파일이라 되돌릴 수 없고 다시 올려야 한다. 이미 저장한 원본은 이걸로 지우지 못한다.\n"
        + _UP_FILE + " " + _UP_FILL
    )
)
async def discard_upload_file(
    file: str | None = None, preview: dict[str, Any] | None = None, result: dict[str, Any] | None = None,
) -> Any:
    return upload_pending.outcome("discard_upload_file", result)


@mcp.tool(
    description=(
        "[전체 버리기]를 누른다 — 지금 보는 버전에 올려 둔 대기 파일 전부를 한 번에 치운다. "
        "'다 버려줘'·'전부 지워줘'처럼 파일을 고르지 않고 모두 버리라고 할 때 쓴다(파일 하나는 discard_upload_file). "
        "저장되지 않은 파일이라 되돌릴 수 없고 다시 올려야 한다. 이미 저장한 원본은 이걸로 지우지 못한다.\n" + _UP_FILL
    )
)
async def discard_all_upload_files(preview: dict[str, Any] | None = None, result: dict[str, Any] | None = None) -> Any:
    return upload_pending.outcome("discard_all_upload_files", result)


@mcp.tool(
    description=(
        "그 해에 그 통화의 환율이 환율표에 들어와 있는지 확인한다 — '인도 연구소 추가, 통화는 INR'·"
        "'TDC 통화를 TWD로 바꿔줘'처럼 **연구소 통화를 새로 잡거나 바꾸기 전에 반드시 먼저 불러라**.\n"
        "왜 중요한가: 환율이 없는 통화로 연구소를 잡아도 아무것도 막히지 않는다. 집계가 멈추는 게 "
        "아니라 조용히 환산을 건너뛰어서, 숫자는 서는데 환산이 빠진 숫자가 된다. 화면에 경고도 안 "
        "나오니 사람이 알아챌 방법이 없다.\n"
        "응답: registered(그 해에 실적·속보 중 하나라도 있나) · forecast_months/actual_avg_months"
        "(환율이 있는 달) · rate_unit(입력해야 하는 값의 단위) · note(그대로 읽어도 되는 요약).\n"
        "registered가 false면 사용자에게 환율 입력을 요청해라 — 이때 rate_unit을 반드시 같이 "
        "보여줘라(아래 upsert_fx_rate 설명 참고). 받은 값은 upsert_fx_rate로 넣는다."
    )
)
async def get_fx_currency_coverage(currency: str, year: int) -> Any:
    return await _get("/fx/currency-coverage", {"currency": currency, "year": year})


@mcp.tool(
    description=(
        "환율 원본 한 칸(연월 × 통화 × 종류)을 넣거나 덮어쓴다. 정상 경로는 기준정보 › 환율 화면의 "
        "파일 업로드이고, 이 도구는 '새 연구소 통화 환율이 아직 없다'처럼 빈칸 하나를 메우는 "
        "용도다 — 올라온 환율을 네 판단으로 고치는 데 쓰지 마라.\n"
        "(가장 틀리기 쉬운 곳) rate에 넣는 값은 **원/통화가 아니다**. 업로드 엑셀과 같은 형태이고 "
        "통화마다 방향이 다르다: USD는 원/$(1,350), EUR·GBP·AUD·NZD는 $/통화(1.16), 나머지는 "
        "통화/$(INR이면 95.3, JPY면 158). 그 통화가 어느 쪽인지는 get_fx_currency_coverage의 "
        "rate_unit에 적혀 있다. 사용자에게 환율을 물을 때 '{통화} 환율 얼마예요?'라고만 묻지 말고 "
        "반드시 그 단위를 밝혀서 물어라(예: 'INR/$ 기준으로 얼마인가요? 달러당 루피 값입니다') — "
        "원/루피(약 14)를 받아서 그대로 넣으면 환산 금액이 7배 가까이 틀어지고, 숫자가 서기 때문에 "
        "아무도 모른다. 사용자가 단위를 밝히지 않고 숫자만 말했고 그 값이 단위에 비해 터무니없으면 "
        "저장하지 말고 어느 기준인지 되물어라.\n"
        "yyyymm은 넣을 연월 YYYYMM 6자리 정수(202609)다. "
        "kind: forecast(속보=실행, 기본값) | actual_avg(실적 월평균) | actual_eom(실적 말일) | "
        "plan(경영). 새 연구소·새 통화를 등록하면서 넣는 건 보통 지금 편성 중인 기준월의 "
        "forecast다 — 속보는 '그 달 이하의 가장 최근 값'을 이후 달에도 그대로 쓰기 때문에, 기준월 "
        "한 달만 넣어도 그 달부터 연말까지 환산된다(과거 달은 실적이라 따로 올라와야 한다).\n"
        "저장하면 적용 환율 표가 다시 만들어져 집계에 바로 반영된다. 응답은 '이제 그 통화가 어느 "
        "달까지 채워졌는지'(get_fx_currency_coverage와 같은 모양)이니, 아직 비는 달이 있으면 그걸 "
        "사용자에게 알려라."
    )
)
async def upsert_fx_rate(yyyymm: int, currency: str, rate: float, kind: str = "forecast") -> Any:
    return await _put(
        "/fx/rate", {"yyyymm": yyyymm, "currency_code": currency, "kind": kind, "rate": rate}
    )


@mcp.tool(
    description=(
        "속보·실적 버전의 진행 상태(기준정보 › 경영계획 연간 달력)를 조회한다 — '9월 실적 마감됐어?'·"
        "'올해 어디까지 확정됐어?' 같은 질문에 쓴다. version_type: forecast(속보) | actual(실적), "
        "status: drafting(작성중) | done(완료)이고 completed면 confirmed_at(확정일)이 들어 있다. "
        "yyyymm은 그 버전의 연월 YYYYMM 6자리 정수(202609)다. year를 주면 그 연도 열두 달만 온다.\n"
        "(아주 중요) 이 목록에 없는 (yyyymm,version_type)는 '아직 열지 않은 = 예정'이라는 뜻이다 — 행이 없는 게 "
        "정상이니 '데이터가 없다'거나 '오류'라고 답하지 말고 '아직 시작 안 됐다(예정)'로 설명해라."
    )
)
async def list_versions(year: int | None = None) -> Any:
    return await _get("/versions", {"year": year})


@mcp.tool(
    description=(
        "그 연월의 속보·실적 버전을 새로 연다(작성중 상태로 만든다). yyyymm: 연월 YYYYMM 6자리 정수(예: 202609). "
        "version_type: forecast(속보) | actual(실적). 이미 열려 있으면 400 에러가 나니, 모르겠으면 먼저 list_versions로 확인해라 "
        "— 에러가 나면 재시도하지 말고 이미 열려 있다고 사용자에게 설명해라.\n"
        "'완료/확정'으로 바꾸는 건 이 도구가 아니라 update_version_status다."
    )
)
async def open_version(yyyymm: int, version_type: str) -> Any:
    return await _post("/versions", {"yyyymm": yyyymm, "version_type": version_type})


@mcp.tool(
    description=(
        "열려 있는 버전을 작성중 ↔ 완료로 바꾼다. status: done(완료 — 확정일이 오늘로 찍힌다) | "
        "drafting(완료 취소 — 확정일이 지워진다). yyyymm: 연월 YYYYMM 6자리 정수(예: 202609). "
        "version_type: forecast(속보) | actual(실적).\n"
        "아직 열지 않은 연월이면 404가 난다 — 그때는 open_version으로 먼저 열어야 한다고 설명해라. "
        "완료 처리는 '그 달 숫자를 확정한다'는 뜻이라, 사용자가 분명히 완료·확정해달라고 한 경우에만 "
        "status='done'으로 불러라."
    )
)
async def update_version_status(yyyymm: int, version_type: str, status: str) -> Any:
    return await _put(f"/versions/{yyyymm}/{version_type}", {"status": status})


@mcp.tool(
    description=(
        "그 버전에서 '계정 확정'이 된 계정들을 조회한다(계정별 상태 · 확정 시각 · 확정 당시 단서). "
        "목록에 없는 계정은 아직 작성 중이라는 뜻이다 — 행이 없는 게 정상이니 '데이터 없음'이라고 "
        "답하지 마라. note에 '미업로드 2개 포함 확정'처럼 적혀 있으면, 그 계정 총액이 전체 합계가 "
        "아니라는 뜻이니 금액을 말할 때 그 사실을 같이 전해라."
    )
)
async def list_version_accounts(yyyymm: int, version_type: str) -> Any:
    """버전×계정의 계정 확정 상태 목록. yyyymm: 연월 YYYYMM(202609), version_type: forecast|actual."""
    return await _get(f"/versions/{yyyymm}/{version_type}/accounts", {})


@mcp.tool(
    description=(
        "한 계정의 '계정 확정'을 처리하거나 취소한다. status: done(확정 — 확정 시각이 찍힌다) | "
        "drafting(확정 취소 — 확정 시각과 note가 지워진다). account_key는 계정 코드(overseas 등).\n"
        "해외연구소는 화면에서 확정 전에 환율 누락·미업로드를 검사한다 — 네가 이 도구로 바로 확정하면 "
        "그 검사를 건너뛴다. 그래서 사용자가 분명히 확정해달라고 한 경우에만 부르고, 미업로드가 있는 "
        "걸 알고 있다면 note에 '미업로드 N개 포함 확정'처럼 남겨라."
    )
)
async def update_version_account(yyyymm: int, version_type: str, account_key: str, status: str, note: str = "") -> Any:
    """계정 확정 / 확정 취소. yyyymm: 연월 YYYYMM(202609)."""
    return await _put(f"/versions/{yyyymm}/{version_type}/accounts/{account_key}", {"status": status, "note": note})


@mcp.tool()
async def list_anomaly_rules() -> Any:
    """업로드 값 검증 항목 목록(급변 · 합계 불일치 · 빈칸 등)과 지금 값. desc 문장을 그대로 인용해서 설명해라.
    항목마다 기본 줄(target='전체') 하나가 오고, 특정 계정 행 · 기간 열에만 건 조건 줄(target='급여 행' 등)이 그 뒤에 온다.
    기본 줄의 row_kind · col_opts가 그 항목에 조건을 붙일 수 있는 대상이다(둘 다 비면 붙일 수 없다)."""
    return await _get("/overseas/anomaly-rules", {})


def _anomaly_rule_line(r: dict[str, Any]) -> dict[str, Any]:
    return {k: r.get(k) for k in ("id", "label", "target", "desc", "enabled")}


def _anomaly_change_result(before: list[dict], after: list[dict], category_key: str, col_key: str) -> dict[str, Any]:
    """저장 전후 목록을 견줘 무엇이 일어났는지(추가 · 변경 · 그대로)를 결과에 적는다 — 목록만 돌려주면 모델이
    새 줄이 생긴 것도 "변경했다"고 말한다. 줄은 (검사 종류, 계정 행, 기간 열)로 가린다."""
    def key(r: dict) -> tuple:
        return (r["rule_key"], r.get("category_key") or "", r.get("col_key") or "")

    old = {key(r): r for r in before}
    mine = [r for r in after if (r.get("category_key") or "", r.get("col_key") or "") == (category_key, col_key)]
    added = next((r for r in mine if key(r) not in old), None)
    if added:
        return {"result": "검증 항목을 추가했습니다", "item": _anomaly_rule_line(added)}
    changed = next((r for r in mine if old[key(r)] != r), None)
    if changed:
        return {
            "result": "검증 항목 기준을 변경했습니다",
            "before": _anomaly_rule_line(old[key(changed)]), "item": _anomaly_rule_line(changed),
        }
    return {"result": "바뀐 것이 없습니다 — 이미 그 기준입니다"}


@mcp.tool(
    description=(
        "이상 감지 기준을 바꾼다(해외연구소 전체 공통, 저장된다). rule_key: jump(급변 — 금액 계정) | "
        "hc_jump(인력 증감 — 인력 행의 월 인원) | sum_mismatch(합계 불일치) | missing_reason(사유 누락) | "
        "unit_suspect(단위 의심) — '급변'·'인력'·'합계'·'사유'·'단위' 같은 한국어도 받는다. "
        "hc_jump의 amount는 금액이 아니라 인원(명)이다 — '인원 2명 넘게 바뀌면 알려줘'는 rule_key=hc_jump, amount=2.\n"
        "보낸 항목만 바뀐다: 비율만 바꿔달라면 pct만 넣어라(amount까지 보내면 사용자가 말하지 않은 "
        "금액 기준이 덮인다). 끄려면 enabled=false, 기본값으로 되돌리려면 reset=true. "
        "source='chat', note에는 사용자가 한 말을 그대로 넣어라(변경 이력에 남는다).\n"
        "특정 계정 행 · 기간 열에만 다르게 걸려면 category_key(계정 키: sal · travel …) · col_key(m1~m12 월 · "
        "q1~q4 분기 · y 연간)를 넣어라 — '급여는 5% 넘으면 알려줘'는 rule_key=jump, category_key=sal, pct=5다. "
        "그 대상의 조건이 없으면 새로 생기고, 안 보낸 값은 전체 기준을 따른다. 항목마다 걸 수 있는 대상이 "
        "다르다(list_anomaly_rules의 row_kind · col_opts) — 못 거는 대상은 서버가 400으로 거절한다. "
        "조건을 없애려면 delete_anomaly_rule_target을 써라(조건에는 reset을 쓰지 않는다). "
        "조건에 이름을 붙여 달라면 label에 넣어라('급여 급변') — 화면 검증 항목 표에 그 이름의 줄로 보인다.\n"
        "결과의 result가 일어난 일이다('검증 항목을 추가했습니다' · '검증 항목 기준을 변경했습니다' · '바뀐 것이 없습니다') — "
        "그 말 그대로 답하고 item의 label · target · desc로 무엇인지 덧붙여라.\n"
        "'이번만 50%로 봐줘'처럼 한 번만 보려는 요청에는 이 도구를 쓰지 마라 — scan_anomalies의 "
        "overrides를 써라(저장되지 않는다)."
    )
)
async def set_anomaly_rule(
    rule_key: str,
    pct: float | None = None,
    amount: float | None = None,
    ratio: float | None = None,
    enabled: bool | None = None,
    reset: bool = False,
    note: str = "",
    category_key: str = "",
    col_key: str = "",
    label: str | None = None,
) -> Any:
    """이상 감지 기준 변경(저장)."""
    before = await _get("/overseas/anomaly-rules", {})
    after = await _put(
        "/overseas/anomaly-rules",
        {
            "rule_key": rule_key, "category_key": category_key, "col_key": col_key, "label": label,
            "pct": pct, "amount": amount, "ratio": ratio,
            "enabled": enabled, "reset": reset, "source": "chat", "note": note,
        },
    )
    return _anomaly_change_result(before, after, category_key.strip(), col_key.strip())


@mcp.tool(
    description=(
        "특정 계정 행 · 기간 열에 걸어 둔 검증 조건 하나를 지운다(그 대상은 다시 전체 기준을 따른다). "
        "rule_id는 list_anomaly_rules가 준 조건 줄의 id다(target이 '전체'가 아닌 줄). 기본 검증 항목은 "
        "지울 수 없다 — 안 쓰려면 set_anomaly_rule의 enabled=false다. note에는 사용자가 한 말을 그대로 넣어라."
    )
)
async def delete_anomaly_rule_target(rule_id: int, note: str = "") -> Any:
    """행·열 검증 조건 삭제."""
    gone = next((r for r in await _get("/overseas/anomaly-rules", {}) if r.get("id") == rule_id), None)
    await _delete(f"/overseas/anomaly-rules/{rule_id}", {"source": "chat", "note": note})
    return {"result": "검증 항목을 삭제했습니다", "deleted": _anomaly_rule_line(gone) if gone else {"id": rule_id}}


@mcp.tool()
async def list_anomaly_rule_history(limit: int = 50) -> Any:
    """이상 감지 기준 변경 이력(최근 순, before/after). "언제 급변 기준이 올라갔나"를 되짚을 때 쓴다."""
    return await _get("/overseas/anomaly-rules/history", {"limit": limit})


@mcp.tool(
    description=(
        "저장된 값에 이상 감지 기준을 걸어 본다(아무것도 저장하지 않는다). lab_pk는 연구소 pk 또는 "
        "'ALL', version_type은 forecast|actual, yyyymm은 \"YYYYMM\". 급변·단위(배수)의 비교 상대인 전실행은 "
        "서버가 정한다(속보는 전월 실적, 실적은 같은 달 속보) — 실제로 비교한 버전은 응답의 base_label에 "
        "온다. 전실행에 값이 없으면 다른 버전으로 대신하지 않고 그 검사를 건너뛰며 skipped에 "
        "그 사실이 담겨 온다. 그때 findings가 비었다고 '이상 없음'이라고 답하지 마라.\n"
        "overrides로 이번 조회에만 다른 기준을 쓸 수 있다(예: {\"jump\": {\"pct\": 50}}) — "
        "'이번만 50%로 봐줘'가 이 경로다. 반영을 막는 기능이 아니라 알리는 기능이다."
    )
)
async def scan_anomalies(
    lab_pk: str,
    version_type: str,
    yyyymm: int,
    overrides: dict[str, Any] | None = None,
) -> Any:
    """이상 감지 검사(저장된 값 기준)."""
    return await _post(
        "/overseas/anomaly-scan",
        {
            "lab_pk": lab_pk, "version_type": version_type, "yyyymm": yyyymm, "overrides": overrides,
        },
    )


@mcp.tool()
async def list_carry_defs() -> Any:
    """집계에서 만든 파생 행·열 중 '다음 버전에도 유지'로 승인된 것들(kind: row|col)."""
    return await _get("/overseas/carry-defs", {})


@mcp.tool(
    description=(
        "집계 파생 행·열의 '다음 버전에도 유지'를 설정하거나(carry=true) 해제한다(carry=false). "
        "kind: row(파생 행 — def_key는 row_key) | col(파생 열 — def_key는 열 이름). "
        "유지로 설정하면 새 버전을 열 때 그 계산 행·열이 자동으로 만들어진다(값은 그 버전 숫자로 "
        "다시 계산된다). 그 달만 보려고 만든 지표에까지 걸면 매달 끌려다니니, 사용자가 '계속 보겠다'고 "
        "한 것만 설정해라."
    )
)
async def set_carry_def(kind: str, def_key: str, label: str = "", carry: bool = True) -> Any:
    """파생 행·열의 다음 버전 유지 설정."""
    return await _put("/overseas/carry-defs", {"kind": kind, "def_key": def_key, "label": label, "carry": carry})


@mcp.tool(
    description=(
        "경영계획 버전 목록(연도별 P00·P01…)을 조회한다. is_confirmed는 확정 여부, is_final은 그 연도의 "
        "'대비 기준이 되는 공식 버전'인지다(연도당 하나). '올해 경영계획 몇 차까지 있어?'·'확정된 "
        "경영계획 어느 거야?' 같은 질문에 쓴다."
    )
)
async def list_plan_versions(year: int | None = None) -> Any:
    return await _get("/management-plan/versions", {"year": year})


@mcp.tool(
    description=(
        "경영계획(management_plan_entries)에 저장된 월별 금액을 조회한다. 해외연구소 화면의 'plan'"
        "(경영계획) 값이 여기 있다 — list_cost_entries는 forecast/actual만 다루므로 경영계획 값을 "
        "물어보면 이 도구를 써야 한다.\n"
        "account_key는 계정 코드(해외연구소는 'overseas'), scope_key는 그 계정 안의 행 식별자"
        "(해외연구소는 연구소 pk, 예: 'SARC:CPU'), category_key는 비용항목 키다. version_code(차수 P00·P01…)를 생략하면 "
        "그 연도의 모든 차수가 섞여 돌아오니, 보통 list_plan_versions로 차수를 확인한 뒤 지정해라.\n"
        "결과는 (항목 × 월)당 1행이고 amount는 그 달 금액이다 — 합계·평균은 서버가 넣어주지 않으니 "
        "직접 더하지 말고 calculate 도구에 숫자를 넘겨 계산해라."
    )
)
async def list_plan_entries(
    year: int | None = None, version_code: str | None = None, account_key: str | None = None,
    scope_key: str | None = None, category_key: str | None = None,
) -> Any:
    return await _get(
        "/management-plan/entries",
        {"year": year, "version_code": version_code, "account_key": account_key, "scope_key": scope_key,
         "category_key": category_key},
    )


@mcp.tool()
async def delete_sheet_rows_all(lab_pk: str, version: str, sheet_key: str) -> Any:
    """구조 미정 시트의 그 연구소·버전 행을 전부 지운다(시트를 다시 업로드하기 전 비울 때 씀).
    행 하나만 지우는 건 delete_sheet_row다 — 이 도구는 그 시트 전체를 비우니 주의해서 써라."""
    return await _delete(
        "/overseas/sheet-rows/all", {"lab_pk": lab_pk, "version": version, "sheet_key": sheet_key}
    )


_DISPLAY_UNITS = {
    "dollar": "dollar", "$": "dollar", "usd": "dollar", "d": "dollar",
    "kdollar": "kdollar", "k$": "kdollar", "k": "kdollar", "kusd": "kdollar", "thousand": "kdollar",
}
# 원화 칸의 표시 단위. 달러 칸(위)과 다른 축이라 한쪽을 바꿔도 다른 쪽은 그대로다.
_KRW_UNITS = {
    "won": 1, "원": 1, "1": 1,
    "million": 1_000_000, "백만원": 1_000_000, "백만": 1_000_000, "mn": 1_000_000,
    "eok": 100_000_000, "억원": 100_000_000, "억": 100_000_000,
}
_KRW_UNIT_NAMES = {1: "원", 1_000_000: "백만원", 100_000_000: "억원"}


@mcp.tool(
    description=(
        "적용 환율 화면에 **그 통화를 늘 보이게 하거나 뺀다** — '앞으로 TWD도 기본으로 보여줘'·"
        "'JPY는 이제 안 봐도 돼' 같은 요청에 쓴다. 화면의 [통화 추가] 드롭다운·📌 고정과 같은 결과다.\n"
        "show=true면 추가, false면 뺀다. currency는 3자리 통화 코드(TWD·JPY…)다.\n"
        "**보는 사람 화면에만 적용되고 다음 접속에도 남는다** — 다른 담당자 화면은 안 바뀐다. "
        "환율 값이나 환산 결과는 건드리지 않는다(무엇을 보여줄지만 고른다).\n"
        "그 통화에 환율이 아직 없으면 줄은 생기지만 칸이 빈다 — get_fx_currency_coverage로 먼저 "
        "확인하고, 없으면 환율부터 넣자고 안내해라(해외-14 규칙과 같은 이유)."
    )
)
async def pin_fx_currency(currency: str, show: bool = True) -> Any:
    code = str(currency or "").strip().upper()
    if not (len(code) == 3 and code.isalpha()):
        raise ValueError("currency는 3자리 통화 코드여야 한다(예: TWD).")
    return {
        "currency": code,
        "show": bool(show),
        "scope": "적용 환율 화면의 기본 표시 통화(보는 사람 화면에만)",
        "persists": True,
        "note": "환율 값은 바뀌지 않는다 — 무엇을 보여줄지만 고른다",
    }


@mcp.tool(
    description=(
        "증감분석 화면에서 **작은 변동을 숨긴다** — '증감률 10% 이상만 보여줘'·'1억 넘는 것만' 같은 "
        "요청에 쓴다. 화면 표와 [다운로드]에 같은 기준이 걸린다.\n"
        "pct: 증감률(%) 기준. amount: 증감액(원) 기준. 둘 다 주면 **둘 다 넘는 것만** 남는다.\n"
        "기준은 연간 증감으로 본다 — 월별로 보면 어느 한 달만 튀어도 남아서 '주요 변동'이 아니게 된다. "
        "합계 행은 기준과 상관없이 항상 보인다(합계가 사라지면 표를 읽을 수 없다).\n"
        "pct=0·amount=0으로 부르면 필터를 끄고 전부 다시 보여준다.\n"
        "화면에서 **숨기는 것뿐이고 저장된 값은 그대로다** — 답변에 그 점을 같이 알려줘라. "
        "사유 작성 대상을 고르는 기준(check_variance_reasons의 threshold_pct)과는 다른 설정이다."
    )
)
async def set_variance_filter(pct: float = 0, amount: float = 0) -> Any:
    if pct < 0 or amount < 0:
        raise ValueError("pct·amount는 0 이상이어야 한다(0이면 그 기준은 안 쓴다).")
    on = bool(pct or amount)
    return {
        "pct": pct, "amount": amount, "enabled": on,
        "scope": "증감분석 화면의 연구소별 증감 요약 표 + 엑셀 다운로드",
        "basis": "연간 증감",
        "note": "화면에서 숨기는 것뿐이고 저장된 값은 바뀌지 않는다" if on else "필터를 껐다 — 전부 보인다",
    }


@mcp.tool(
    description=(
        "비용 표와 증감분석 계정별 상세에서 **행 하나를 보기에서 뺀다** — '복리후생 숨겨줘'·'출장비는 "
        "빼고 보여줘'·'다시 보여줘' 같은 요청에 쓴다.\n"
        "rows: 계정 이름이나 키를 배열로 준다(예: [\"복리후생\"] · [\"welf\",\"travel\"]). "
        f"키 목록: {COST_CATEGORY_KEYS}\n"
        "show: false(기본)면 숨기고, true면 다시 보여준다. 전부 다시 보이게 하려면 숨겼던 행을 "
        "rows에 담아 show=true로 불러라.\n"
        "합계 행(개발비·인건비처럼 하위 행을 더한 행)은 숨기지 않는다 — 하위 행이 남은 채 합계만 "
        "사라지면 표를 읽을 수 없다. 그런 행을 지목하면 화면은 그대로 둔다.\n"
        "화면에서 **숨기는 것뿐이고 저장된 값도 합계도 그대로다** — 답변에 그 점을 같이 알려줘라. "
        "행을 **지우는** 도구(delete_extra_row)와 혼동하지 마라: 그건 연구소가 직접 추가한 행 전용이고 "
        "금액이 사라진다. 사용자가 '숨겨'·'빼고 보여줘'라고 하면 이 도구다."
    )
)
async def set_row_visibility(rows: list[str], show: bool = False) -> Any:
    if not rows:
        raise ValueError("rows에 계정 이름이나 키를 하나 이상 담아라(예: [\"복리후생\"]).")
    return {
        "rows": rows,
        "show": bool(show),
        "scope": "해외연구소 비용 표 + 증감분석 계정별 상세(보는 사람 화면에만)",
        "note": "화면에서 빼는 것뿐이고 저장된 값도 합계도 바뀌지 않는다",
    }


@mcp.tool(
    description=(
        "화면의 금액 표시 단위를 바꾼다 — 화면 표시만 바꾸는 도구다. 저장된 데이터는 건드리지 않는다.\n"
        "**달러 칸과 원화 칸은 서로 다른 축이다**(해외연구소 표에는 둘이 같이 있다). 사용자가 말한 "
        "쪽만 바꿔라:\n"
        "- unit: dollar($ 단위, 저장값 그대로) | kdollar(K$ 단위, 화면 기본) — 'K$ 말고 $로 보여줘'·'천 달러 말고 달러로'\n"
        "- krw_unit: 원 | 백만원 | 억원 — '단위는 백만원으로 바꿔줘'·'억원으로 보여줘'\n"
        "둘 다 생략하면 아무것도 안 바뀐다. 원화 단위만 바꿀 때는 unit을 넣지 마라(달러 칸이 같이 바뀐다).\n"
        "엑셀로 받을 때는 이 설정과 무관하게 원래 금액이 내려간다 — 표시 단위는 화면에만 적용된다.\n"
        "이 호출 자체가 화면 표를 즉시 그 단위로 다시 그린다 — 환산한 숫자를 챗창에 나열하지 마라. "
        "답변에는 (1) 화면 표시만 바뀌었고 저장된 값은 그대로라는 점, (2) 새로고침하면 K$ 표시로 "
        "돌아간다는 점을 꼭 같이 알려줘라.\n"
        "단위를 바꿔달라는 요청에 upsert_* 같은 쓰기 도구로 저장된 숫자를 1000배 해서 덮어쓰지 마라 "
        "— 그건 되돌리기 어려운 데이터 손상이다."
    )
)
async def set_display_unit(unit: str | None = None, krw_unit: str | None = None) -> Any:
    out: dict[str, Any] = {"resets_on_reload": True, "download_unit": "원래 금액(표시 단위와 무관)"}
    if unit:
        resolved = _DISPLAY_UNITS.get(str(unit).strip().lower())
        if resolved is None:
            raise ValueError("unit은 dollar($ 단위) 또는 kdollar(K$ 단위)만 쓸 수 있다.")
        out["display_unit"] = resolved
        out["dollar_scope"] = "해외연구소 화면의 달러 금액 칸"
        # 저장값이 $라서 $ 모드는 그대로 보여주고(배수 1), K$ 모드가 1000으로 나눈다.
        out["factor"] = 1 if resolved == "dollar" else 0.001
        out["stored_unit"] = "$ (저장된 데이터는 바뀌지 않음)"
    if krw_unit:
        won = _KRW_UNITS.get(str(krw_unit).strip().lower())
        if won is None:
            raise ValueError("krw_unit은 원 | 백만원 | 억원만 쓸 수 있다.")
        out["krw_unit"] = won
        out["krw_unit_name"] = _KRW_UNIT_NAMES[won]
        out["krw_scope"] = "화면 전체의 원화 금액 칸"
    if len(out) == 2:
        raise ValueError("unit(달러 칸) 또는 krw_unit(원화 칸) 중 하나는 지정해야 한다.")
    return out


@mcp.tool(
    description=(
        "외주용역비를 과제(Project) 단위로 묶어서 돌려준다 — '과제 기준으로 분석해줘'·'과제별로 "
        "얼마 쓰는지 보여줘'·'어느 과제가 제일 큰지' 같은 요청에 쓴다.\n"
        "(아주 중요) 과제 기준 분석은 외주용역비에서만 된다. 비용 데이터(cost_entries)의 키는 "
        "연월·계정과목·연구소·버전·계정이고 과제 칸이 아예 없어서, 급여·출장비·감가상각비 같은 다른 "
        "계정은 어느 과제 것인지 알 방법이 없다. 그러니 이 도구 결과를 '개발비를 과제별로 나눴다'고 "
        "말하지 마라 — 반드시 '외주용역비 기준'이라고 범위를 밝혀서 답해라(응답의 scope_note 참고). "
        "사용자가 개발비 전체를 과제별로 보고 싶어 하면, 비용 수집 양식에 과제 칸이 없어서 지금은 "
        "외주용역비까지만 가능하다고 설명해라.\n"
        "version: cur(당월 속보, 기본값) | prev(전실행) | prior(전년 실적) | plan(경영계획). "
        "base_version을 같이 주면 그 기준과 비교해서 과제별 증감과 상태(신규·종료·변동·동일)까지 "
        "낸다. 단 비교 기준 데이터가 저장돼 있지 않으면 compared=false로 돌아오고 diff·base_amount·"
        "status가 0이 아니라 null이다 — 이건 '증감이 0'이 아니라 '증감을 알 수 없다'는 뜻이다. "
        "그때는 절대 '증감 없음'이라고 답하지 말고, 금액만 답한 뒤 비교할 데이터가 없어 증감은 못 "
        "구했다고 note 내용대로 설명해라. "
        "lab_code로 연구소 하나만 볼 수 있고(파트 없는 코드, 예: 'SARC'), period는 y(연간, 기본값)|"
        "q1~q4|m1~m12다.\n"
        "금액 단위는 백만원이다(화면 외주용역 표와 같다) — K$나 원으로 바꿔 말하지 마라."
    )
)
async def list_vendor_by_project(
    version: str = "cur", base_version: str | None = None,
    lab_code: str | None = None, period: str = "y",
) -> Any:
    return await _get(
        "/overseas/vendor-by-project",
        {"version": version, "base_version": base_version, "lab_code": lab_code, "period": period},
    )


@mcp.tool(
    description=(
        "인건비 증감을 인원 효과 · 단가 효과로 나눈 금액을 조회한다 — '인원 때문이야 단가 때문이야?', "
        "'SARC 인원 효과 얼마야?'처럼 금액을 말로 듣고 싶어 할 때 쓴다(화면에 펼쳐주기만 하면 될 때는 "
        "화면에는 그 줄이 없으니 숫자는 말로 답해라).\n"
        "base_version: prev(전실행, 기본값) | prior(전년 실적) | plan(경영계획). period: y(연간, 기본값)|q1~q4|m1~m12. "
        "lab_scope: 'ALL'(전체 연구소, 기본값) 또는 연구소 코드('SARC'면 파트 합계) 또는 pk('SARC:CPU'). "
        "yyyymm은 편성 기준연월 YYYYMM 정수(예 202609)다.\n"
        "반환값은 전부 원 단위고 인원만 명이다: hc_effect(인원 효과) · rate_effect(단가 효과) · "
        "unsplit(인력을 안 낸 연구소 몫) · fx_outside(세 값의 합 = 화면 인건비 행의 환차外 금액) · "
        "per_head_base/per_head_cur(인당 인건비, 원/명) · labs(연구소별 같은 항목).\n"
        "이 값들은 환율이 움직여서 변한 몫(환차)을 뺀 뒤 나눈 것이다 — list_cost_entries로 받은 "
        "인건비·인력을 네가 직접 나눠서 답하지 마라(환차가 섞여 화면과 어긋난다). 반드시 이 도구 "
        "결과를 그대로 써라.\n"
        "경영계획 대비(plan)는 경영 환율로 환산해 나눈다. 전년 실적(prior) 데이터가 없는 환경에서는 "
        "404가 나는데, 그때는 지어내지 말고 '그 비교 기준은 저장된 데이터가 없다'고 답해라.\n"
        "yyyymm·version_type에는 '현재 화면' 정보의 'fx_yyyymm'·'fx_version_type' 값을 그대로 넣어라 — "
        "사용자가 과거 버전(예: 26.08 실적)을 보고 있을 때 이걸 빼면 지금 편성 중인 속보의 분해가 "
        "돌아와서, 화면에 보이는 숫자와 다른 금액을 말하게 된다. 응답의 yyyymm·version_type·base_label로 "
        "어느 버전의 분해를 받았는지 확인하고, 화면과 다르면 그 사실을 밝혀라."
    )
)
async def get_labor_split(
    yyyymm: int | None = None, base_version: str = "prev", period: str = "y", lab_scope: str = "ALL",
    version_type: str = "forecast",
) -> Any:
    return await _get(
        "/overseas/labor-split",
        {
            "yyyymm": yyyymm, "base_version": base_version, "period": period,
            "lab_scope": lab_scope, "version_type": version_type,
        },
    )


@mcp.tool(
    description=(
        "연구소별 인건비율(인건비 ÷ 개발비(매출))을 조회한다 — '인건비율 얼마야?', 'SARC 인건비율', "
        "'인건비 비중 높은 연구소'처럼 비율을 물을 때 쓴다. 집계 화면의 인건비율 팝업과 같은 값이다.\n"
        "version: cur(보고 있는 버전, 기본값) | prev(전실행) | prior(전년 실적) | plan(경영계획). "
        "period: y(연간, 기본값)|q1~q4|m1~m12. yyyymm(편성 기준연월 YYYYMM 정수)·version_type에는 '현재 화면' 정보의 "
        "'fx_yyyymm'·'fx_version_type' 값을 그대로 넣어라(빼면 지금 편성 중인 속보 기준이 온다).\n"
        "기준은 원화 환산 + CP는 계약 금액을 분기 말(3·6·9·12월)에 넣은 값이고, 분기·연간은 월별 "
        "비율을 평균 내지 않고 **기간 합계끼리** 나눈 값이다 — list_cost_entries로 받은 금액을 네가 "
        "직접 나눠서 답하지 마라(환산·CP 정산이 빠져 화면과 어긋난다).\n"
        "ratio가 null인 줄은 분모(개발비)가 0이거나 아직 안 올라와서 비율을 낼 수 없는 것이다 — "
        "절대 '0%'라고 말하지 마라. 올라온 연구소만 들어간다(rows의 첫 줄 lab_code='ALL'이 전체)."
    )
)
async def get_labor_ratio(
    yyyymm: int | None = None, version: str = "cur", period: str = "y",
    version_type: str = "forecast",
) -> Any:
    return await _get(
        "/overseas/labor-ratio",
        {
            "yyyymm": yyyymm, "version": version, "period": period,
            "version_type": version_type,
        },
    )




@mcp.tool(
    description=(
        "숫자 모음에 대한 정확한 산술 계산. list_cost_entries의 sum/avg가 없는 계산(최댓값·최솟값· "
        "증감률 등)은 모델이 직접 더하거나 나누지 말고 반드시 이 도구를 써라 — 숫자가 몇 개든 모델이 "
        "직접 계산하면 오차가 날 수 있다. op: sum(합계) | avg(평균) | max(최댓값) | min(최솟값) | "
        "count(개수) | pct_change(증감률 %, numbers는 [이전값, 이후값] 두 개여야 함) | "
        "sub(빼기, numbers는 [피감수, 감수] 두 개여야 함 — 예: '인건비외' = [총계, 인건비]) | "
        "mul(곱하기, numbers 2개 이상의 곱) | "
        "div(나누기, numbers는 [분자, 분모] 두 개여야 함 — 예: '인당 개발비' 연간 하나만 필요하면 "
        "[개발비 합계, 인력 합계]). 월별로 12개를 한 번에 계산해야 하면 이 도구 대신 combine_series를 써라."
    )
)
async def calculate(numbers: list[float], op: str) -> Any:
    if not numbers:
        return {"error": "numbers가 비었다"}
    if op == "sum":
        return {"result": round(sum(numbers), 4)}
    if op == "avg":
        return {"result": round(sum(numbers) / len(numbers), 4)}
    if op == "max":
        return {"result": max(numbers)}
    if op == "min":
        return {"result": min(numbers)}
    if op == "count":
        return {"result": len(numbers)}
    if op == "pct_change":
        if len(numbers) != 2:
            return {"error": "pct_change는 numbers가 [이전값, 이후값] 두 개여야 한다"}
        before, after = numbers
        if before == 0:
            return {"error": "이전값이 0이라 증감률을 계산할 수 없다"}
        return {"result": round((after - before) / abs(before) * 100, 2)}
    if op == "sub":
        if len(numbers) != 2:
            return {"error": "sub는 numbers가 [피감수, 감수] 두 개여야 한다"}
        return {"result": round(numbers[0] - numbers[1], 4)}
    if op == "mul":
        if len(numbers) < 2:
            return {"error": "mul은 numbers가 2개 이상이어야 한다"}
        product = 1.0
        for v in numbers:
            product *= v
        return {"result": round(product, 4)}
    if op == "div":
        if len(numbers) != 2:
            return {"error": "div는 numbers가 [분자, 분모] 두 개여야 한다"}
        num, den = numbers
        if den == 0:
            return {"error": "분모가 0이라 나눌 수 없다"}
        return {"result": round(num / den, 4)}
    return {"error": f"알 수 없는 op: {op} (sum|avg|max|min|count|pct_change|sub|mul|div 중 하나)"}


@mcp.tool(
    description=(
        "길이가 같은 12개월 숫자 배열(각 list_cost_entries 결과의 'months'를 월(1~12) 순서로 늘어놓은 "
        "것) 여러 개를 월별로(같은 달끼리) 묶어 계산한다. 그리드의 집계 행(예: '개발비(A)' = 여러 "
        "계정의 월별 합)이나 비율 행(예: '인당 개발비' = 개발비 ÷ 인력, 월별로 나눠야 함)을 만들 때 "
        "쓴다 — calculate는 숫자를 한 줄로 뭉쳐서 계산해 월별 구분이 안 된다. "
        "op: sum_elementwise(series 2개 이상을 같은 달끼리 더함) | "
        "sub_elementwise(series가 정확히 2개 — series[0] − series[1]) | "
        "mul_elementwise(series가 정확히 2개 — series[0] × series[1]) | "
        "div_elementwise(series가 정확히 2개 — series[0] ÷ series[1]을 같은 달끼리 나눔). "
        "결과 배열을 upsert_extra_row의 v에 그대로 넣으면 된다."
    )
)
async def combine_series(series: list[list[float]], op: str) -> Any:
    if len(series) < 1:
        return {"error": "series가 비었다"}
    lengths = {len(s) for s in series}
    if len(lengths) != 1:
        return {"error": "series 안의 배열들 길이가 서로 다르다 — 모두 같은 길이(보통 12개월)여야 한다"}
    n = lengths.pop()
    if op == "sum_elementwise":
        if len(series) < 2:
            return {"error": "sum_elementwise는 series가 2개 이상이어야 한다"}
        return {"result": [round(sum(s[i] for s in series), 4) for i in range(n)]}
    if op == "sub_elementwise":
        if len(series) != 2:
            return {"error": "sub_elementwise는 series가 정확히 2개([피감수 배열, 감수 배열])여야 한다"}
        return {"result": [round(a - b, 4) for a, b in zip(*series)]}
    if op == "mul_elementwise":
        if len(series) != 2:
            return {"error": "mul_elementwise는 series가 정확히 2개([피승수 배열, 승수 배열])여야 한다"}
        return {"result": [round(a * b, 4) for a, b in zip(*series)]}
    if op == "div_elementwise":
        if len(series) != 2:
            return {"error": "div_elementwise는 series가 정확히 2개([분자 배열, 분모 배열])여야 한다"}
        num, den = series
        return {"result": [round(a / b, 4) if b != 0 else None for a, b in zip(num, den)]}
    return {
        "error": f"알 수 없는 op: {op} "
        "(sum_elementwise|sub_elementwise|mul_elementwise|div_elementwise 중 하나)"
    }


@mcp.tool(
    description=(
        "해외연구소 계정별 증감분석 표를 그대로 조회한다 — 'SARC 인건비 왜 늘었어?'·'전년 대비 "
        "출장비 얼마나 늘었어?'처럼 증감의 원인·금액을 묻는 질문에 쓰는 근거 데이터다.\n"
        "(절대 하지 마라) list_cost_entries·list_cost_across_labs로 두 버전 금액을 받아서 네가 빼는 "
        "방식으로 증감을 답하지 마라 — 그 차이에는 환율이 움직여서 변한 몫(환차)이 섞여 있어서 "
        "사용자가 보는 화면 표와 다른 숫자가 나온다. 이 도구는 그 둘을 갈라서 준다.\n"
        "yyyymm(편성 기준연월 YYYYMM 정수, 예 202609)에는 '현재 화면' 정보의 'yyyymm' 키 값을 넣어라. "
        "version_type: forecast(속보, 기본값) | actual(실적). base_version: prev(전실행, 기본값) | prior(전년) | "
        "plan(경영계획). period: y(연간, 기본값)|h1(상반기)|h2(하반기)|q1~q4|m1~m12. lab_scope: 'ALL'(전체, 기본값) | 연구소 "
        "코드('SARC'면 파트 합계) | pk('SARC:CPU'). plan_version_code: 경영계획 대비에 쓸 차수(생략하면 ★ 기본 차수).\n"
        "행마다 오는 값(금액은 cm 통화 — 기본 원, hc는 명, pct는 %): base(비교 기준) · cur(지금 버전) · diff(증감) · "
        "diff_pct(증감률 %, 기준이 0이면 null) · fx(환차 계) · fx_local(환차 현지→$) · fx_usd(환차 $→원) · "
        "fx_outside(화면 이름 '환차外' = 증감 − 환차 계) · fx_outside_usd_basis(화면 이름 '환차外 ($→원화 기준)' = "
        "증감 − $→원, 현지→$ 효과가 들어 있다). 답할 때 두 값을 화면 이름 그대로 불러라. 행마다 diff = fx + fx_outside가 성립한다. 환차는 $→원을 먼저 뗀다"
        "($→원 = 당월 $ × 원/$ 변화, 현지→$ = 현지환율 변화분 × 비교 원/$).\n"
        "답할 때 반드시 환차와 환차外를 갈라서 말해라 — '환율 때문에 얼마, 실제 비용 증가로 얼마'가 "
        "이 질문의 핵심이다. USD가 아닌 통화를 쓰는 연구소만 fx_local이 0이 아니고, USD 연구소는 "
        "현지→$ 단계가 없어 항상 0이다. base_label은 '25.12 실적'처럼 실제 비교 대상이니 그 말을 써라 "
        "('prev' 같은 내부 코드를 노출하지 마라).\n"
        "cm(표시 통화): krw(원, 기본값) | usd($) | loc(연구소 현지통화 — 환차 없이 증감 전부가 환차外, 통화가 다른 "
        "연구소를 묶으면 mixed_currency=true라 합계를 말하지 마라). 응답의 currency가 금액의 통화다. 사용자가 통화를 "
        "말하지 않으면 '현재 화면'의 ana_cur 값을 넣어라.\n"
        "인건비가 왜 늘었는지를 인원/단가로 더 쪼개야 하면 이 도구 다음에 get_labor_split을 써라.\n"
        "경영계획은 경영 환율로 환산해 환차를 가른다. 비교 기준에 "
        "저장된 데이터가 없으면 404가 나는데, 그때는 숫자를 지어내지 말고 그대로 설명해라."
    )
)
async def get_variance(
    yyyymm: int | None = None,
    version_type: str = "forecast",
    base_version: str = "prev",
    period: str = "y",
    lab_scope: str = "ALL",
    plan_version_code: str | None = None,
    cm: str = "krw",
) -> Any:
    return await _get(
        "/overseas/variance",
        {
            "yyyymm": yyyymm, "version_type": version_type,
            "base_version": base_version, "period": period, "lab_scope": lab_scope, "plan_version_code": plan_version_code,
            "cm": cm,
        },
    )


@mcp.tool(
    description=(
        "증감분석 화면의 비교 기준 세 칸이 실제로 무엇과 비교하는지 조회한다 — '전실행이 뭐랑 "
        "비교하는 거야?'·'경영계획 몇 차 기준이야?'처럼 비교 대상 자체를 묻는 질문에 쓴다.\n"
        "비교 기준은 이름만으로 뜻이 통하지 않는다: 전실행은 직전 버전이라 1월 속보에서는 전년 12월 "
        "실적이고(연도를 넘어간다), 실적 버전에서는 같은 달 속보다. 전년은 전년 12월 실적이다. 그 버전에 "
        "데이터가 없으면 다른 버전으로 대신하지 않는다(그 기준으로는 증감을 낼 수 없다). 네가 '기준월 - 1'로 추측하지 말고 반드시 이 도구로 확인해라.\n"
        "yyyymm(편성 기준연월 YYYYMM 정수, 예 202609)에는 '현재 화면' 정보의 'yyyymm' 값을 넣어라. "
        "version_type: forecast(기본값) | actual | plan. plan_version_code: 속보·실적이면 경영계획 대비에 쓸 차수, "
        "version_type=plan이면 지금 보고 있는 차수(생략하면 ★ 기본 차수).\n"
        "bases 배열의 각 항목: key(prev|prior|plan) · label(전실행|전년|경영계획) · resolved_label(실제 "
        "비교 대상, 예 '25.12 실적') · has_data(그 버전에 데이터가 있는지) · fallback_note(데이터가 "
        "없어 증감을 낼 수 없을 때의 안내 문장). plan_revisions는 경영계획 차수 목록이고 ★(is_final)이 기본값이다.\n"
        "사용자에게 말할 때는 resolved_label을 그대로 써라. has_data가 false면 그 기준으로는 증감을 "
        "낼 수 없다는 뜻이니, fallback_note를 풀어서 설명하고 숫자를 지어내지 마라."
    )
)
async def get_variance_basis(
    yyyymm: int | None = None, version_type: str = "forecast", plan_version_code: str | None = None
) -> Any:
    return await _get(
        "/overseas/variance-basis",
        {"yyyymm": yyyymm, "version_type": version_type, "plan_version_code": plan_version_code},
    )


@mcp.tool(
    description=(
        "연구소 합계 증감률이 큰데 증감사유가 비어 있거나, 사유를 저장한 뒤 금액이 바뀌어 재확인이 필요한 "
        "연구소를 조회한다 — '확정해도 돼?'·'사유 안 쓴 데 있어?'처럼 확정 전 점검을 묻는 질문에 쓴다.\n"
        "사유는 증감분석 화면이 연구소마다 한 칸씩 적는 문장이다(계정별 사유 칸은 없다). lab_scope=ALL이면 "
        "모든 연구소, 연구소 코드를 주면 그 연구소만 본다. 실적 버전은 화면과 같이 2차 자리의 사유를 본다.\n"
        "경영계획 버전이면 version_type=plan, yyyymm=계획 연도*100+1(202701), version_code=차수(P00 · P02)로 준다.\n"
        "기준이 둘이고 **둘 다 넘을 때만** 걸린다: threshold_pct(증감률 %, 기본 10)와 "
        "threshold_amount(증감액, 원 단위, 기본 0 = 금액으로는 안 걸러냄). '1억 이상 변동만 사유 "
        "써줘'는 threshold_amount=100000000으로 좁히는 요청이다. 금액만으로 보고 싶다면(비율이 "
        "작아도 금액이 크면 걸리게) threshold_pct=0을 같이 넣어라.\n"
        "missing은 사유가 아예 없는 연구소, "
        "stale은 사유는 있지만 저장 뒤 금액이 바뀐 연구소(화면에 '재확인 필요'로 뜬다)다. 각 항목의 "
        "label이 연구소명, lab_code가 연구소 코드, diff · diff_pct가 연구소 합계 증감(원 · %)이다. "
        "비교 기준 금액이 0인 연구소는 증감률을 낼 수 없어 목록에서 빠진다.\n"
        "이 결과로 확정을 막지 마라(서버도 막지 않는다). '이대로 확정하면 이 연구소들이 사유 없이 "
        "보고된다'고 알려주고 결정은 사용자가 하게 해라. 사유를 네가 지어내서 저장하지 마라 — "
        "사유는 연구소 회신을 근거로 담당자가 쓰는 문장이다."
    )
)
async def check_variance_reasons(
    yyyymm: int | None = None,
    version_type: str = "forecast",
    base_version: str = "prev",
    period: str = "y",
    lab_scope: str = "ALL",
    threshold_pct: float = 10.0,
    threshold_amount: float = 0.0,
    version_code: str = "",
) -> Any:
    return await _get(
        "/overseas/variance-reason-check",
        {
            "yyyymm": yyyymm, "version_type": version_type, "version_code": version_code,
            "base_version": base_version, "period": period, "lab_scope": lab_scope,
            "threshold_pct": threshold_pct, "threshold_amount": threshold_amount,
        },
    )


@mcp.tool(
    description=(
        "증감분석 화면에 '증감 동인' 분해 표를 붙인다 — '인건비를 인력수 × 인당 단가로 쪼개서 "
        "보여줘'처럼 어떤 계정의 증감을 구성 요소로 갈라 보고 싶다는 요청에 쓴다.\n"
        "금액이 아니라 계산식(factors)을 저장한다 — 연구소가 파일을 다시 올리면 동인 금액도 따라 "
        "바뀌어야 하기 때문이다. 네가 combine_series로 숫자를 구해서 그 숫자를 넣지 마라.\n"
        "factors 한 줄 모양: {\"label\":\"인당 인건비\", \"op\":\"div_elementwise\", "
        "\"operands\":[\"labor\",\"hc\"], \"unit\":\"krw\"}. op: ref(그 항목 그대로, operands 1개) | "
        "div_elementwise(나누기, operands 정확히 2개 [분자, 분모]) | sub(첫 항목 − 나머지) | sum(합). "
        "operands에는 계정 키와 집계 그룹 키(labor·A·tot 등)를 쓸 수 있다. unit: krw | usd | hc | pct.\n"
        "driver_key는 같은 버전 안에서 유일한 영문 식별자(예 'labor_hc_rate')로 네가 정해라. "
        "target_key는 분해 대상 계정 키(labor 등)다.\n"
        "(반드시 지켜라) 처음 붙일 때는 carry_over=False로 두고, 사용자에게 '이 표를 다음 버전에도 "
        "유지할까요?'라고 물어라. 승인하면 같은 driver_key로 carry_over=True로 다시 호출해라. "
        "묻지 않고 True로 저장하면, 그 달만 보려던 분해가 매달 따라붙는다.\n"
        "yyyymm(편성 기준연월 YYYYMM 정수)·version_type에는 '현재 화면' 정보의 'yyyymm'·version_type 값을 그대로 넣어라 — 다른 버전에 붙으면 "
        "사용자 화면에는 아무것도 안 생긴 것처럼 보인다."
    )
)
async def upsert_variance_driver(
    yyyymm: int,
    driver_key: str,
    title: str,
    target_key: str,
    factors: list[dict[str, Any]],
    version_type: str = "forecast",
    lab_scope: str = "ALL",
    requested_text: str = "",
    carry_over: bool = False,
) -> Any:
    return await _put(
        "/overseas/variance-drivers",
        {
            "yyyymm": yyyymm, "version_type": version_type, "lab_scope": lab_scope,
            "driver_key": driver_key, "title": title, "target_key": target_key, "factors": factors,
            "requested_text": requested_text, "carry_over": carry_over,
        },
    )


@mcp.tool(
    description=(
        "이 버전에 붙어 있는 증감 동인 분해 표들과 그 계산 결과(기준·당월·증감·근거)를 조회한다. "
        "'동인 표 뭐 붙어 있어?'·'인당 단가 효과 얼마야?' 같은 질문에 쓰고, 새 표를 붙이기 전에 "
        "같은 분해가 이미 있는지 확인할 때도 쓴다(중복으로 붙이지 않도록).\n"
        "created_here=false인 표는 이전 버전에서 carry_over로 따라온 것이다 — 그건 이 버전에서 지울 수 "
        "없으니, 끊고 싶다면 그 표를 만든 버전(created_basis)에서 carry_over를 끄라고 안내해라.\n"
        "rows의 basis_text에 '인당 인건비 = 인건비 ÷ 인력 = 184,761,819'처럼 계산 근거가 들어 있으니 "
        "숫자만 말하지 말고 이 근거를 같이 보여줘라."
    )
)
async def list_variance_drivers(
    yyyymm: int | None = None,
    version_type: str = "forecast",
    lab_scope: str = "ALL",
    base_version: str = "prev",
    period: str = "y",
) -> Any:
    return await _get(
        "/overseas/variance-drivers",
        {
            "yyyymm": yyyymm, "version_type": version_type, "lab_scope": lab_scope,
            "base_version": base_version, "period": period,
        },
    )


@mcp.tool(
    description=(
        "실적 1차 분석(ERP 약식) 표를 조회한다 — 연구소 총액만 있고 계정 상세·외주용역은 없다"
        "(ERP가 그것까지 주지 않는다. 계정별로 보려면 2차(PL) 쪽인 get_variance를 써라).\n"
        "행마다: currency(현지통화) · local_amount(현지통화 총액) · usd_amount($) · krw_amount(원) · "
        "base_krw(비교 기준, 원) · diff · fx_local(환차 현지→$) · fx_usd(환차 $→원) · "
        "fx_outside(환차外 = 증감 − 환차 계) · fx_outside_usd_basis(환차外 ($→원화 기준) = 증감 − $→원) · "
        "reason_text(1차 사유). 1차 사유는 2차 사유와 별도로 저장된다.\n"
        "stage.close_first_done이 false면 실적결산 1차가 아직 안 끝나서 가져올 ERP 값이 없다는 뜻이다. "
        "stage.first_locked가 true면 [1차 고정] 상태라 값·사유를 고칠 수 없다 — 그때 수정 요청이 오면 "
        "먼저 고정을 해제해야 한다고 설명해라(네가 임의로 해제하지 마라).\n"
        "합계의 현지통화 칸은 통화가 섞여 뜻이 없어 비어 있다 — 0으로 읽거나 합산해서 말하지 마라.\n"
        "yyyymm: 실적 대상 연월 YYYYMM 6자리 정수(예: 202609)."
    )
)
async def get_actual_first(yyyymm: int, base_version: str = "prev") -> Any:
    return await _get(
        "/overseas/actual-first",
        {"yyyymm": yyyymm, "base_version": base_version},
    )


@mcp.tool(
    description=(
        "실적 2차(PL) 화면 맨 위의 '1차 → 2차 변동'을 조회한다 — '1차랑 2차 왜 달라?'·'1차 대비 "
        "얼마 바뀌었어?' 같은 질문에 쓴다.\n"
        "1차는 ERP 약식이고 2차는 PL이라 금액이 다른 게 정상이다. 환산은 양쪽 모두 그 달 실적 환율을 "
        "써서 환율 차이가 아니라 금액 차이만 남긴다.\n"
        "has_first=false면 1차 데이터가 없어(실적결산 1차 미완료) 변동을 낼 수 없다 — 그때는 0이라고 "
        "답하지 말고 1차가 없다고 그대로 말해라.\n"
        "yyyymm: 실적 대상 연월 YYYYMM 6자리 정수(예: 202609)."
    )
)
async def get_actual_stage_shift(yyyymm: int) -> Any:
    return await _get("/overseas/actual-stage-shift", {"yyyymm": yyyymm})


@mcp.tool()
async def list_errors(
    status_code: int | None = None,
    path: str | None = None,
    log_level: str | None = None,
    limit: int = 100,
) -> Any:
    """API 서버 로그를 최신순으로 조회한다. 미처리 500(log_level="ERROR")과 서버가 의도적으로
    거절한 4xx(log_level="WARNING")가 같이 쌓이므로, 한쪽만 보려면 log_level로 거른다.
    "저장이 안 된다"는 문의에는 WARNING을 먼저 봐라 — 거절 이유(error_message)와 보낸
    값(params)이 같이 남아 있다."""
    return await _get(
        "/errors", {"status_code": status_code, "path": path, "log_level": log_level, "limit": limit}
    )


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
