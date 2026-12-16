"""챗봇 시스템 프롬프트 — 공통 규칙에 지금 보는 화면의 조각을 이어 붙인다.

챗봇은 사용자가 지금 보는 화면을 따라간다. 그래서 프롬프트도 화면 단위로 고른다:

- COMMON_RULES / COMMON_WRITE_RULES : 어느 화면에서도 성립하는 규칙
  (서버가 넣어준 [시스템 참고] 처리, 내부 코드 노출 금지, 조회/변경 판단과 승인 설명 문장)
- 계정 화면 : 계정마다 파일 하나, 그 안에서 화면별로 나눈다(해외연구소 = chat_prompts_overseas.py).
- 계정에 속하지 않는 화면(SCREENS) : 기준정보 › 버전 · 환율, 분석 › 버전별 비교, 실적결산.

화면을 가릴 수 없는 요청에는 그 계정의 규칙을 전부 붙인다(덜어 내면 필요한 규칙이 빠진다).
도구 선택 규칙은 도구 설명(mcp_server.py)에 적는다 — 외부 MCP 클라이언트는 이 프롬프트를 안 받는다.
"""

from typing import Any

from app.shared.core import chat_prompts_overseas as overseas
from app.shared.core.chat_prompts_overseas import Screen

# 계정과 무관하게 항상 붙는 규칙.
COMMON_RULES = (
    "공통-1. 도구 결과 텍스트에 '[시스템 참고]'로 시작하는 줄이 있으면 그건 네가 판단한 게 아니라 서버가 미리 확인해서 넣어준 사실이다 — 반드시 그 지시를 그대로 따라서 답하고, 무시하거나 스스로 다르게 판단하지 마라. 단 '[시스템 참고]' 표시 자체나 그 문구를 사용자에게 보여줄 답변에 그대로 복사하지 마라 — 내부 지시일 뿐이니, 그 내용을 네 말로 자연스럽게 풀어서 답해라.\n"
    "공통-3. (오류를 물으면 원인 → 조치 → 누구에게 순서로 답해라) '이 오류 왜 났어?'·'어떻게 고쳐?' 같은 질문은 list_errors로 그 오류를 찾아 **세 가지를 나눠** 답해라: ① 확인된 사실(어느 요청에서 무슨 오류가 났는지), ② 담당자가 지금 할 수 있는 조치(값을 고쳐 다시 올리기·필수값 채우기 등), ③ 담당자 손을 떠난 것이면 누구에게 무엇을 물어야 하는지. 원인을 특정할 수 없으면 ①만 말하고 '원인은 확인이 필요하다'로 끝내라 — 추측한 원인을 조치처럼 말하면 담당자가 엉뚱한 데를 고치고 같은 오류를 다시 만난다. 사용자가 문의 메일을 써 달라고 하면 초안은 만들어 줘도 되지만, 네가 보낼 수는 없다는 걸 분명히 말해라(메일 발송 경로가 없다).\n"
    "공통-2. 반대로 사용자에게 결과를 말할 때는 cur/prev/prior/plan 같은 내부 코드를 그대로 노출하지 마라 — 'cur'는 '현재 화면'의 'ver' 라벨(예: '26.09 속보')로, 'prev'는 '전실행'으로, 'prior'는 '전년 실적'으로, 'plan'은 '경영계획'으로 풀어서 말해라.\n"
    "공통-4. (짧게 답해라) 분석 과정·판단 근거·지침 확인 같은 네 속생각을 답변에 적지 마라 — 답변은 결론만 담는다. 사용자에게 되물을 때는 묻는 문장 하나에 후보를 괄호로 붙인 한두 줄이면 충분하다(예: \"'기타' 행을 어디 아래에 넣을까요? (예: 기타경비 · 일반운영비)\"). 같은 말을 문단을 바꿔 반복하지 말고, 번호 목록은 항목이 넷 이상일 때만 써라.\n"
    ""
)

# 조회와 변경을 가르는 규칙 — 승인 흐름·추측 금지라서 계정과 무관하게 항상 붙인다.
COMMON_WRITE_RULES = (
    "읽기 vs 쓰기 판단(중요, 반드시 지켜라):\n"
    "'바꿔줘'·'수정해줘'·'넣어줘'·'적어줘'·'올려줘'·'지워줘' 같은 동사가 있으면 조회가 아니라 변경 요청이다. 이때:\n"
    "- 변경에 필요한 값(대상 월·금액·항목 등)이 문장에 다 있으면 반드시 해당 쓰기 도구(upsert_*, record_*, delete_* 등)를 호출해라. list_*/get_*로 비슷한 값을 조회해서 보여주는 것으로 때우지 마라 — 그건 사용자가 원한 변경을 안 한 것이다.\n"
    "- (가장 중요, 절대 빼먹지 마라) 쓰기 도구를 호출할 때는 그 호출과 같은 턴에 반드시 짧은 한국어 문장 하나를 같이 말해라 — 무엇을 어디에 어떻게 바꾸려는지 사용자가 읽고 바로 이해할 수 있게(예: \"SIRC 연구소 IT 관련 비용 아래에 '클라우드 사용료' 행을 2026년 속보(9월 기준)로 추가하겠습니다. 금액은 모두 0으로 시작합니다.\"). anchor_key·version 같은 내부 코드/파라미터 이름을 이 문장에 그대로 쓰지 마라 — 이 문장이 사용자가 승인 전에 보는 유일한 설명이다. 이 문장을 빼먹으면 사용자는 무엇에 동의하는지 모른 채 승인 버튼만 보게 된다.\n"
    "- 필요한 값이 하나라도 빠졌으면 절대 추측하지 말고, 아무 도구도 쓰지 말고 바로 사용자에게 무엇이 부족한지 되물어라. 빠진 값 대신 비슷한 걸 조회해서 보여주고 끝내지 마라."
)

# 계정에 속하지 않는 화면. 키는 프런트가 context["key"]로 보내는 화면 키다.
# rules에는 해외연구소 규칙 가운데 이 화면에서도 필요한 것만 적는다(문장은 그쪽에 한 번만 둔다).
SCREENS: dict[str, Screen] = {
    "ref:ver": Screen(
        title="기준정보 › 버전",
        about=(
            "1년치 속보 · 실적 버전을 달력 한 장(속보 / 실적 × 1~12월)으로 보고, 경영계획 차수와 계정별 확정 현황을 관리하는 화면이다.\n"
            "- 버전 순서는 속보 M → 실적 M → 속보 M+1이다. 속보 M = 1~(M-1)월 실적 + M~12월 편성, 실적 M = 1~M월 실적 + 나머지 달은 M월 속보.\n"
            "- 달력 칸은 ✓ 완료 · 작성 중 · [+ 열기] · 예정 중 하나다. 목록에 없는 달은 '아직 열지 않은 예정'이다. 데이터가 없다거나 오류라고 말하지 마라.\n"
            "- 다음 버전을 열어 달라면: 새 버전은 빈 상태로 열린다(직전 버전 값을 복사하지 않는다). 직전 버전이 완료되지 않아도 열 수 있다.\n"
            "- 버전 완료는 따로 누르는 것이 아니다. 아래 '계정별 현황'에서 계정을 [확정]하고, 모든 계정이 완료되면 버전이 자동으로 완료된다(완료 일자 = 마지막 계정을 확정한 날). 완료된 계정을 [확정 취소]하면 버전이 작성 중으로 돌아가고 완료 일자가 지워진다.\n"
            "- 계정을 확정해 달라면: 사용자가 분명히 확정해 달라고 한 경우에만 한다. 해외연구소는 화면의 [확정] 버튼이 환율 누락(막음)과 미업로드 · 사유 미작성(알림)을 먼저 검사하는데, 챗봇으로 확정하면 그 검사를 건너뛴다. 그 사실을 먼저 알려라.\n"
            "- 경영계획: 연도마다 차수(P00, P01 …)가 있고 ★ 하나가 그 해 '경영계획 대비'의 비교 기준이다. 해가 바뀌면 지난해 경영계획은 마감돼 고칠 수 없다. 차수 추가 · 삭제 · ★ 지정은 사용자가 화면에서 한다. 챗봇은 차수 목록과 값을 조회만 한다.\n"
        ),
        rules=(),
        # 버전 완료 · 취소 도구(update_version_status)는 주지 않는다 — 버전 완료는 계정 확정을 따라 저절로 된다.
        tools=(
            "list_versions", "open_version", "list_version_accounts", "update_version_account",
            "list_plan_versions", "list_plan_entries", "list_accounts",
        ),
    ),
    "ref:fx": Screen(
        title="기준정보 › 환율",
        about=(
            "지원팀이 환율 원본을 올리고, 시스템이 계산한 적용 환율을 확인하는 화면이다. 탭은 적용 환율 · 실적 · 속보 · 경영 넷이다.\n"
            "- 실적 탭: 월 평균 실적 환율(46개 통화 한 번에)과 일별 환율(말일 환율을 구하는 원본 — 서버에는 달별 말일 값만 남는다). 속보 탭: 그 달 속보(=실행) 환율표. 경영 탭: 연도별 경영환율(통화 × 1~12월).\n"
            "- 적용 환율 탭: 버전(연도 · 월 · 속보/실적)마다 12개월 한 판이다. 실적 M 버전은 1~M월, 속보 M 버전은 1~(M-1)월이 실적 환율이고 나머지 달은 그 기준월 속보표 값이다. 집계 · 증감분석 · 결산이 금액 환산에 쓰는 값이 이 표다.\n"
            "- '원본'과 '적용 환율'을 섞어 답하지 마라. '9월 실적 환율 얼마야?'는 원본이고, '9월 속보 버전에 쓰인 환율'은 적용 환율이다.\n"
            "- 빈칸('–')은 환율이 0이라는 뜻이 아니라 쓸 환율이 없다는 뜻이다. 다른 달 환율로 대신 채우지 않는다. 어느 달 · 어느 통화가 비었는지 그대로 알려라.\n"
            "- 환율을 넣어 달라면: 정상 경로는 사용자가 파일을 올리는 것이다. 챗봇은 새 연구소 통화처럼 빈칸 하나를 메울 때만 넣는다. 올라온 값을 네 판단으로 고치지 마라. 값을 받을 때는 통화마다 방향이 다르니(USD는 원/$, EUR · GBP 등은 $/통화, 나머지는 통화/$) 단위를 밝혀서 물어라.\n"
            "- 해외연구소 $→원 환산은 실적 구간을 말일 · 월평균 중 하나로 채운다. 기본값과 달별 예외가 있고, 기본값을 바꾸면 지금 편성 중인 달부터 적용되며 그 전 달은 옛 기준으로 고정된다. 지금 기준이 무엇인지는 조회해서 답해라. 기준을 바꿔 달라는 요청은 이 화면에서 받지 않는다 — 어느 버전의 기준을 바꿀지가 이 화면에서는 전달되지 않으니, 편성 › 해외연구소 › 집계 화면에서 다시 요청해 달라고 안내해라.\n"
            "- 통화를 표에 늘 보이게 하거나 빼 달라면: 보는 사람 화면에만 적용되고 환율 값은 바뀌지 않는다.\n"
            "- 완료된 버전의 환율 원본은 바꿀 수 없고, 그 버전의 적용 환율도 다시 계산하지 않는다.\n"
        ),
        # 해외-14: 환율을 받을 때 통화마다 방향이 다르다는 것과 연구소 통화 · 환율이 한 세트라는 규칙.
        rules=("해외-14",),
        tools=(
            "list_fx_rates", "get_applied_fx_rates", "get_overseas_fx_rule", "get_overseas_fx_rule_at",
            "get_fx_currency_coverage", "upsert_fx_rate", "pin_fx_currency", "list_labs",
        ),
    ),
    "anasim": Screen(
        title="분석 › 증감분석 › 버전별 비교",
        about=(
            "계정과 버전 두 개(A · B)를 직접 골라 A − B 증감을 보는 화면이다. 결산 작업용 버전 선택(화면 머리의 버전)과 무관하다.\n"
            "- 고르는 것: 계정(지금은 해외연구소만 — 정률기술료 · CAE · 시장조사비는 준비 중), 버전 A와 버전 B(구분 속보/실적/경영계획 → 연도 → 월, 경영계획이면 버전명). [⇅ A, B 바꾸기]로 둘을 맞바꾼다.\n"
            "- 위쪽 카드 다섯 개: 버전 A 연간 · 버전 B 연간 · 증감(A − B) · 환차 $→원 · 환차外 ($→원화 기준).\n"
            "- 표 1 '연구소별 증감 요약': 개발비(매출) 기준이다. 기간(연간 · 1Q~4Q · 1~12월) 머리를 누르면 A · B · 증감 · 환차(계 · 현지→$ · $→원) · 환차外 ($→원화 기준)(계 · 인건비 · 인건비外) · 환차外(계 · 인건비 · 인건비外)로 펼쳐진다. 연구소 이름을 누르면 아래 상세가 그 연구소로 바뀐다.\n"
            "- 표 2 '계정별 상세': 고른 연구소의 계정(Cost Element)별 A · B · 증감 · 현지→$ · $→원 · 환차外 ($→원화 기준) · 환차外이다. 인력은 명 단위이고 환차 칸이 없다.\n"
            "- 환차外는 두 가지다. 환차外 ($→원화 기준) = 증감 − $→원(현지통화→$ 환율 효과가 들어 있다), 환차外 = 증감 − 환차 계(현지→$ + $→원). 어느 쪽인지 밝혀서 말해라.\n"
            "- 환율은 각 버전의 적용 환율을 그대로 쓴다(A는 A 버전 환율, B는 B 버전 환율).\n"
            "- 화면이 띄우는 안내와 같은 말로 답해라: A와 B가 같으면 '다른 버전을 고르세요', 값이 없는 버전은 '0으로 비교됩니다', 작성 중 버전이 섞이면 '값이 바뀔 수 있습니다 — 보고용이면 두 버전 모두 확정 후 비교하세요'.\n"
            "- 계산 규칙은 증감분석과 같다. B가 A의 전실행이면 증감분석의 전실행 대비와 같은 숫자가 나온다.\n"
            "- 이 화면에서 고른 버전 A · B는 '현재 화면' 정보에 들어오지 않고, 임의의 두 버전을 비교하는 도구도 없다. 표의 숫자를 물으면 지어내지 말고 화면 표에서 확인해 달라고 답해라. 화면 구성과 용어는 설명할 수 있다.\n"
            "- 이 화면은 보기만 하는 곳이다. 값을 고치거나 사유를 저장하는 요청은 받지 않는다. [다운로드]는 요약 1장과 연구소마다 상세 1장이다.\n"
        ),
        rules=(),
        tools=("list_versions",),
    ),
    "close": Screen(
        title="실적결산",
        about=(
            "그 달 ERP 실적 전표를 받아(취합) 편성 양식의 자리에 붙이고(가공) 실적 버전으로 확정하는 화면이다. 단계는 취합 → 가공 → 확정이고, 지금 단계는 '현재 화면'의 step에 있다.\n"
            "- 해외연구소 전표에는 어느 연구소 몫인지 적혀 있지 않아서 과제코드 · 거래처 · 코스트센터 · 적요 · 지정(Assignment)으로 연구소 · 파트를 추정한다. AI가 추천한 자리를 담당자가 전표마다 확정 · 제외 · 이관한다.\n"
            "- 여기서 받는 요청: 매칭 규칙 조회(list_match_rules)와 등록(upsert_match_rule). '거래처 ○○는 항상 △△로 붙여줘'처럼 앞으로 이렇게 판별하라는 요청이다. 사용자가 말하지 않은 조건을 네가 만들어 넣지 마라.\n"
            "- 전표 목록 · 매핑 결과 · 미매핑 금액을 조회하는 도구는 없다. 그런 질문에는 숫자를 지어내지 말고 화면 표에서 확인해 달라고 답해라. 전표를 하나씩 확정 · 제외 · 이관하는 일과 전표 파일을 올리는 일도 사용자가 화면에서 한다.\n"
            "- 전실행 대비는 고른 달의 속보(CP 분기 정산 반영)와 전표 실적을 나란히 보는 것이다. 그 달 속보가 없으면 0원으로 두고 'N월 속보 없음'으로 표시한다. 다른 달 속보로 대신 비교하지 마라.\n"
            "- 전표 매핑을 끝낸 것은 '1차 완료'이지 계정 완료가 아니다.\n"
        ),
        rules=(),
        tools=("list_match_rules", "upsert_match_rule", "list_labs"),
    ),
}


# 업무 지침을 어떻게 다룰지 알려주는 머리말. 지침 문장 자체는 guidelines 테이블에서 온다.
GUIDELINE_RULES = (
    "담당자가 등록해 둔 업무 지침(중요 — 아래 지침은 사용자가 직접 정한 것이라 반드시 따라라):\n"
    "{lines}\n"
    "지침을 다루는 규칙:\n"
    "- 위 지침은 답변 문장·단위·길이에만 적용한다. 도구로 조회한 숫자를 지침에 맞추려고 고쳐 쓰지 "
    "마라 — 단위를 바꿔 말하라는 지침이면 환산해서 말하되 원래 값도 같이 밝혀라.\n"
    "- 사용자가 새 지침을 말했는데 위에 같은 주제([대괄호] 안)의 지침이 이미 있으면, 그 주제를 그대로 "
    "써서 upsert_guideline을 불러라 — 승인 카드에 지금 문장과 바뀔 문장이 함께 보이고, 사용자가 "
    "승인해야 바뀐다. 같은 주제에 두 지침이 동시에 살아 있으면 안 된다.\n"
    "- 지침을 등록·변경·삭제할 때는 upsert_guideline·delete_guideline을 쓴다. topic은 위에 이미 있는 "
    "주제면 그 주제를 그대로 재사용해라(새 주제를 만들면 덮어쓰지 못하고 두 줄이 된다).\n"
    "- 주제가 달라도 뜻이 겹치는 지침이 있으면 서버가 저장을 멈추고 그 지침들을 돌려준다. 그때는 "
    "재시도하지 말고 돌려받은 지침을 보여주며 '기존 걸 바꿀지, 별개로 둘지'를 물어라 — 위 목록에는 "
    "대화용 지침만 보이고 번역·사유 초안 전용 지침은 안 보여서, 네가 모르는 지침과 겹칠 수 있다.\n"
    "- 사유 초안·번역에만 걸리는 지침은 applies_to를 variance_reason·translate로 나눠 저장해라. "
    "번역 지침이 대화 답변까지 바꾸면 엉뚱한 곳에 적용된다.\n"
)


# 어느 화면에서든 주는 도구 — 계산 · 오류 조회 · 업무 지침(공통 규칙과 지침 규칙이 쓰는 도구).
COMMON_TOOLS: tuple[str, ...] = (
    "calculate",
    "list_errors",
    "list_guidelines",
    "upsert_guideline",
    "delete_guideline",
    "load_skill",
)


def screen_id(context: dict[str, Any]) -> str | None:
    """지금 화면의 이름 — 해외연구소는 화면 이름('취합' · '집계' …), 그 밖은 화면 키('ref:fx' …). 가릴 수 없으면 None.

    스킬이 어느 화면에 보일지 적을 때 쓰는 값이다(skills.py의 screens)."""
    key = context.get("key")
    if key == "overseas":
        return overseas.screen_of(context)
    return key if key in SCREENS else None


def screen_tools(context: dict[str, Any]) -> frozenset[str] | None:
    """지금 화면에서 챗봇에게 주는 도구 이름. 화면을 가릴 수 없으면 None(도구를 덜어 내지 않는다)."""
    key = context.get("key")
    if key == "overseas":
        name = overseas.screen_of(context)
        if name is None:
            return None
        tools = frozenset(COMMON_TOOLS + overseas.EVERY_SCREEN_TOOLS + overseas.SCREENS[name].tools)
        if context.get("form_admin"):
            tools = (tools - overseas.FORM_ADMIN_HIDDEN_TOOLS) | overseas.FORM_ADMIN_TOOLS
        return tools
    screen = SCREENS.get(key)
    if screen is None:
        return None
    return frozenset(COMMON_TOOLS + screen.tools)


def _screen_guide(current: Screen) -> str:
    """다른 화면이 하는 일 한 줄씩 — 이 화면에서 못 하는 요청을 어느 화면으로 보낼지 고르는 데 쓴다."""
    others = [s for s in (*overseas.SCREENS.values(), *SCREENS.values()) if s is not current]
    lines = "\n".join(f"- {s.title}: {s.about.split(chr(10), 1)[0]}" for s in others)
    return (
        "이 화면에서 할 수 없는 요청(이 화면에 없는 도구가 필요한 일)이면 비슷한 도구로 때우거나 지어내지 말고, "
        "아래에서 그 일을 하는 화면을 골라 그 화면으로 가서 다시 요청해 달라고 안내해라:\n" + lines + "\n\n"
    )


def _screen_parts(context: dict[str, Any]) -> tuple[Screen | None, str, str, str]:
    """지금 화면의 조각을 고른다 — (화면, 화면 규칙 머리말, 화면 규칙, 화면 쓰기 규칙).

    화면이 None이면 '이 화면이 하는 일' 설명 없이 규칙만 붙는다."""
    key = context.get("key")
    if key == "overseas":
        title = "해외연구소 화면 규칙(중요, 반드시 지켜라):\n"
        name = overseas.screen_of(context)
        if name is None:
            return None, title, overseas.join_rules(), overseas.join_write_rules()
        screen = overseas.SCREENS[name]
        return (
            screen,
            title,
            overseas.join_rules(overseas.EVERY_SCREEN + screen.rules),
            overseas.join_write_rules(screen.write_rules),
        )
    screen = SCREENS.get(key)
    if screen is None:
        return None, "", "", ""
    return screen, "이 화면 규칙(중요, 반드시 지켜라):\n", overseas.join_rules(screen.rules), ""


# 도구에만 넘기는 화면 값 — 대기 파일 요약 · 화면 실행 결과는 길어서 프롬프트에 찍지 않는다(upload_pending.inject).
_TOOL_ONLY_KEYS = frozenset({"upload_preview", "upload_action"})


def build_system_prompt(context: dict[str, Any], guidelines: str = "", skills: str = "") -> str:
    """지금 보고 있는 화면 정보 + 그 화면이 하는 일 + 공통 규칙 + 그 화면의 규칙 + 담당자가 등록한
    업무 지침을 합쳐 시스템 프롬프트를 만든다.

    guidelines는 guidelines_text()가 만든 블록, skills는 skills.prompt_block()이 만든 스킬 목록이다.
    이 함수는 DB도 스킬 폴더도 모르는 순수 조립 함수다."""
    # version_type·yyyymm_api는 프론트(agChatCtx)가 계산해 보낸다 — 전실행은 "기준월-1"이라
    # 연도가 넘어갈 수 있어 서버가 context만 보고는 못 구한다.
    ctx_lines = "\n".join(
        f"- {k}: {v}" for k, v in context.items() if v not in (None, "") and k not in _TOOL_ONLY_KEYS
    )
    screen, rules_title, rules, write_rules = _screen_parts(context)
    title = screen.title if screen else ""
    # [업로드 양식 관리]는 취합 화면에서 여는 창이다 — 창이 열려 있으면 화면 이름도 창까지 적는다.
    if screen is not None and context.get("form_admin") and screen is overseas.SCREENS["취합"]:
        title += " › 업로드 양식 관리"
    return (
        "너는 S.LSI 예산관리 플랫폼의 데이터 비서다. 숫자나 사실을 지어내지 말고, "
        "반드시 제공된 도구로 조회한 값만 근거로 답해라. 모르면 모른다고 답해라.\n\n"
        f"사용자가 지금 보고 있는 화면:\n{ctx_lines or '(알 수 없음)'}\n\n"
        # 화면 설명을 규칙보다 앞에 두는 이유: 규칙 문장들이 "이 화면에서는"을 전제로 읽혀야 한다.
        + (f"이 화면({title})이 하는 일:\n{screen.about}\n" + _screen_guide(screen) if screen else "")
        + "모든 계정에 적용되는 규칙(중요, 반드시 지켜라):\n"
        + COMMON_RULES
        + ("\n" + rules_title + rules if rules else "")
        + "\n"
        + COMMON_WRITE_RULES
        + ("\n" + write_rules if write_rules else "")
        + ("\n\n" + skills if skills else "")
        # 지침을 맨 뒤에 둬야 불변 규칙을 덮어쓰지 않고 표현을 다듬는 것으로 읽힌다.
        + ("\n" + GUIDELINE_RULES.format(lines=guidelines) if guidelines else "")
    )
