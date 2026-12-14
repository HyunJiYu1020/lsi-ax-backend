"""업로드 값의 이상 감지 — 반영 전에 "이거 맞나요?"를 띄우는 판정.

막는 게 아니라 알리는 기능이다(공통 RULE: 반영은 막지 않음).

- jump(급변): 전실행 대비 ±N% 이상 또는 변동액 M 이상(둘 중 하나만 넘어도 알린다).
- missing_reason: 급변이 찍은 칸에 증감사유가 비어 있음.
- unit_suspect: 절대값이 너무 크거나 전 버전 대비 1000배·1/1000(K$ 칸에 $ 원본을 적은 사고).
- missing_cell: 숫자를 안 적은 칸. 0("안 썼다")과 빈칸("아직 안 냈다")은 다르다.
- new_category: 계정은 있는데 전실행에 값이 없던 경우(신규 계정이 아니다). 연간 칸에만 표시한다.
- missing_column: 양식의 기간 열이 파일에 아예 없음. 그 열의 칸은 빈칸 검사에서 뺀다.
- analysis_*: 증감분석 시트 PLAN · 전실행 · 당월 열 ≠ 본사 값. 연간은 12개월 합, 당월은 기준월
  한 칸과 맞댄다. 비교 기준은 서버가 정한다.

지적은 행이 아니라 칸에 붙인다(어디를 고쳐야 하는지 보이게). 월 번호: 1~12 달, 13~16 1Q~4Q, 17 연간.
기준값은 anomaly_rules에 두고, DEFAULTS는 기본 행이 없을 때의 출발값이자 "원래대로"의 목표값이다.
"""

from typing import Any

# 기준의 출발값. pct·amount·ratio 셋 중 그 기준이 쓰는 것만 채운다(안 쓰는 건 None).
# amount 단위는 저장 단위와 같은 $다.
DEFAULTS: dict[str, dict[str, Any]] = {
    "jump": {
        "label": "급변",
        "enabled": True,
        "pct": 10.0,  # 전실행 대비 ±10%
        "amount": 10_000.0,  # 또는 변동액 $10,000(=10K$) 이상
        "ratio": None,
        "desc": "전실행 대비 {pct}% 이상 또는 변동액 {amount} 이상",
    },
    # 인력(명) 행을 월 칸마다 전실행 인원과 맞댄다. amount는 이 항목만 명이다(COUNT_RULES).
    "hc_jump": {
        "label": "인력 증감",
        "enabled": True,
        "pct": 10.0,  # 전실행 대비 ±10%
        "amount": 1.0,  # 또는 1명 이상
        "ratio": None,
        "desc": "월 인원이 전실행 대비 {pct}% 이상 또는 {amount} 이상 차이",
    },
    "sum_mismatch": {
        "label": "합계 불일치",
        "enabled": True,
        "pct": None,
        "amount": 500.0,  # 소계와 하위 합의 차이 허용값($ — 0.5K$, 반올림 흡수)
        "ratio": None,
        "desc": "파일의 소계·합계 행과 하위 항목 합의 차이가 {amount} 초과",
    },
    "missing_reason": {
        "label": "사유 누락",
        "enabled": True,
        "pct": None,
        "amount": None,
        "ratio": None,
        "desc": "급변으로 걸린 항목에 증감사유가 비어 있음",
    },
    "unit_suspect": {
        "label": "단위 의심",
        "enabled": True,
        "pct": None,
        # 한 칸에 이 금액 이상이면 단위 오기로 본다. 실측 최대 1,000K$의 20배라 큰 정산은
        # 오경보가 안 나고 1000배 사고는 걸린다.
        "amount": 20_000_000.0,
        "ratio": 1000.0,  # 또는 전 버전 대비 1000배 · 1/1000
        "desc": "한 칸에 {amount} 이상, 또는 전 버전 대비 {ratio}배·1/{ratio}",
    },
    "missing_cell": {
        "label": "빈칸",
        "enabled": True,
        "pct": None,
        "amount": None,
        "ratio": None,
        "desc": "연구소가 숫자를 적지 않은 칸(0이 아니라 미제출)",
    },
    "period_mismatch": {
        "label": "기간 합 불일치",
        "enabled": True,
        "pct": None,
        # 월 합과 분기·연간 칸의 차이 허용값($ — 0.5K$, 반올림 흡수). 인력(명) 행은 COUNT_TOLERANCE.
        "amount": 500.0,
        "ratio": None,
        "desc": "월 1~12 합과 파일의 1Q~4Q·연간 칸 차이가 {amount} 초과",
    },
    "outs_cost": {
        "label": "외주용역 Total ≠ 비용 시트",
        "enabled": True,
        "pct": None,
        "amount": 500.0,
        "ratio": None,
        "desc": "외주용역 시트 Total 줄과 같은 파일 비용 시트 외주용역비 차이가 {amount} 초과",
    },
    "new_category": {
        # "신규 계정"이 아니다 — 계정은 있는데 전실행엔 값이 없던 경우다.
        "label": "전실행에 없던 값",
        "enabled": True,
        "pct": None,
        "amount": None,
        "ratio": None,
        "desc": "전실행에 값이 없던 계정에 값이 올라옴(금액 하한 없음)",
    },
    "analysis_prev": {
        "label": "증감분석 전실행 대조",
        "enabled": True,
        "pct": None,
        # "반올림 흡수" 허용값($ — 0.5K$). 연구소는 K$ 소수 한 자리로 적어 보내 바르게 옮겨도
        # 수백 달러가 남는다.
        "amount": 500.0,
        "ratio": None,
        "desc": "증감분석의 전실행 열과 본사 전실행 합계 차이가 {amount} 초과",
    },
    "analysis_plan": {
        "label": "증감분석 경영계획 대조",
        "enabled": True,
        "pct": None,
        # analysis_prev와 같은 "반올림 흡수" 허용값($ — 0.5K$).
        "amount": 500.0,
        "ratio": None,
        "desc": "증감분석의 PLAN 열과 본사 경영계획 금액 차이가 {amount} 초과",
    },
    "analysis_cur": {
        "label": "증감분석 당월 대조",
        "enabled": True,
        "pct": None,
        "amount": 500.0,
        "ratio": None,
        "desc": "증감분석의 당월 열과 같은 파일 비용 시트 금액 차이가 {amount} 초과",
    },
    "analysis_missing": {
        "label": "증감분석 당월 빈칸",
        "enabled": True,
        "pct": None,
        "amount": None,
        "ratio": None,
        "desc": "증감분석 당월 블록(PLAN·전실행·당월)에 빈칸이 있음",
    },
    "missing_column": {
        "label": "열 누락",
        "enabled": True,
        "pct": None,
        "amount": None,
        "ratio": None,
        "desc": "양식의 기간 열(1~12월 · 1Q~4Q · 연간) 중 파일에 없는 열",
    },
    # 1월 ~ 기준월 전달은 실적이 난 달이라 전실행과 같아야 정상이다. 다르면 막지 않고 알린다.
    "actual_changed": {
        "label": "실적 월 변경",
        "enabled": True,
        "pct": None,
        "amount": 1_000.0,  # 반올림 차이는 흡수(1K$)
        "ratio": None,
        "desc": "1월 ~ 전월(실적 월) 값이 전실행과 {amount} 넘게 다름",
    },
    "negative": {
        "label": "음수 값",
        "enabled": True,
        "pct": None,
        "amount": None,
        "ratio": None,
        "desc": "비용 입력 칸에 음수(영업외수지 제외)",
    },
    # 외주용역 목록을 건(과제 · 업체 · 내용) 단위로 전실행과 맞댄다. 신규 · 종료 건은 금액 하한 없이 알린다.
    "outs_prev": {
        "label": "외주용역 건별 변동",
        "enabled": True,
        "pct": 10.0,
        "amount": 1_000.0,
        "ratio": None,
        "desc": "외주용역 건별 전실행 대비 {pct}% 이상 또는 {amount} 이상 변동, 신규 · 종료 건",
    },
}

# 음수가 정상인 행 — 영업외수지는 수익이 비용보다 크면 음수로 온다. MARK UP(B)는 별도 입력값이다.
NEGATIVE_OK = frozenset({"nonop", "B", "pctU"})

# 월 번호로 쓰는 분기·연간 칸 위치(화면 17칸 표와 같은 순서). 13=1Q … 16=4Q, 17=연간.
PERIOD_MONTHS = (13, 14, 15, 16, 17)
PERIOD_LABELS = ("1Q", "2Q", "3Q", "4Q", "연간")

# 인력(명) 행의 기간 합 허용값. 금액 허용값($500)을 명수에 쓰면 500명 차이까지 묻힌다.
# 양식에 소수 한 자리까지 적혀 오므로 반올림만 흡수할 만큼 둔다.
COUNT_TOLERANCE = 0.5

# 양식이 반드시 갖는 기간 열 — 열 자리 키 → (월 번호, 사람이 읽는 이름).
# 키는 프런트(core.js ovParse의 hdr)와 overseas_cost_headers.col_key와 같은 규칙이다
# ("m1".."m12" · "q1".."q4" · "y"). 한쪽만 바꾸면 열 누락 검사가 조용히 틀어진다.
FORM_COLUMNS: tuple[tuple[str, int, str], ...] = tuple(
    [(f"m{m}", m, f"{m}월") for m in range(1, 13)]
    + [(f"q{q}", 12 + q, f"{q}Q") for q in range(1, 5)]
    + [("y", 17, "연간")]
)

RULE_KEYS = tuple(DEFAULTS)
# amount가 금액($)이 아니라 인원(명)인 항목
COUNT_RULES = frozenset({"hc_jump"})

# 기준이 보는 시트(화면 검증 항목 표의 '시트' 칸).
RULE_SHEETS: dict[str, str] = {
    "jump": "비용", "hc_jump": "비용", "sum_mismatch": "비용", "unit_suspect": "비용", "missing_cell": "비용",
    "new_category": "비용", "missing_column": "비용", "actual_changed": "비용", "negative": "비용",
    "period_mismatch": "비용 · 외주용역",
    "missing_reason": "증감분석", "analysis_prev": "증감분석", "analysis_plan": "증감분석",
    "analysis_cur": "증감분석", "analysis_missing": "증감분석",
    "outs_cost": "외주용역", "outs_prev": "외주용역",
}

MONTH_COLS = tuple(key for key, mon, _ in FORM_COLUMNS if mon <= 12)
PERIOD_COLS = tuple(key for key, mon, _ in FORM_COLUMNS if mon > 12)
COL_LABELS = {key: label for key, _, label in FORM_COLUMNS}
# 칸 번호(1~17) → 열 자리 키. 기준을 열에 좁혀 걸 때 그 칸이 어느 열인지 찾는다.
CELL_COL = {mon: key for key, mon, _ in FORM_COLUMNS}

# 조건 행을 좁혀 걸 수 있는 대상(기준 → (행 종류, 고를 수 있는 열)).
#   행 종류  "leaf" = 입력 계정, "group" = 소계·합계 행, "any" = 둘 다, "" = 행을 고를 수 없다
#   열       그 판정이 칸 단위로 보는 열만 — 행 단위로 판정하는 기준은 열이 없다
RULE_SCOPE: dict[str, tuple[str, tuple[str, ...]]] = {
    "jump": ("leaf", ()),
    "hc_jump": ("", MONTH_COLS),
    "missing_reason": ("leaf", ()),
    "new_category": ("leaf", ()),
    "sum_mismatch": ("group", MONTH_COLS + PERIOD_COLS),
    "missing_cell": ("leaf", MONTH_COLS + PERIOD_COLS),
    "unit_suspect": ("leaf", MONTH_COLS),
    "actual_changed": ("leaf", MONTH_COLS),
    "negative": ("leaf", MONTH_COLS),
    "period_mismatch": ("leaf", PERIOD_COLS),
    "analysis_prev": ("any", ()),
    "analysis_plan": ("any", ()),
    "analysis_cur": ("any", ()),
    "analysis_missing": ("any", ()),
    "missing_column": ("", ()),
    "outs_cost": ("", ()),
    "outs_prev": ("", ()),
}
RULE_VALUE_FIELDS = ("enabled", "pct", "amount", "ratio")

# 챗봇이 자연어를 이 키로 옮길 때 쓰는 별칭(도구 설명에도 같이 싣는다).
RULE_ALIASES = {
    "급변": "jump", "변동": "jump", "증감": "jump",
    "인력": "hc_jump", "인원": "hc_jump", "인원수": "hc_jump", "인력증감": "hc_jump", "인원증감": "hc_jump",
    "headcount": "hc_jump",
    "합계": "sum_mismatch", "합계불일치": "sum_mismatch", "소계": "sum_mismatch",
    "사유": "missing_reason", "사유누락": "missing_reason",
    "단위": "unit_suspect", "단위의심": "unit_suspect",
    "빈칸": "missing_cell", "미제출": "missing_cell", "널": "missing_cell",
    "기간": "period_mismatch", "분기": "period_mismatch", "연간": "period_mismatch",
    "신규": "new_category", "신규계정": "new_category", "새계정": "new_category",
    "증감전월": "analysis_prev", "전월대조": "analysis_prev",
    "증감경영계획": "analysis_plan", "경영계획대조": "analysis_plan", "plan대조": "analysis_plan",
    "증감당월대조": "analysis_cur", "당월대조": "analysis_cur", "비용시트대조": "analysis_cur",
    "증감당월": "analysis_missing", "당월빈칸": "analysis_missing",
    "외주대조": "outs_cost", "외주합계": "outs_cost", "외주용역대조": "outs_cost",
    "열": "missing_column", "열누락": "missing_column", "컬럼": "missing_column",
    "실적변경": "actual_changed", "과거실적": "actual_changed", "실적월": "actual_changed",
    "음수": "negative", "마이너스": "negative",
    "외주변동": "outs_prev", "외주건별": "outs_prev", "외주신규": "outs_prev", "외주종료": "outs_prev",
}


def merged_rules(rows: list[Any], overrides: dict[str, dict] | None = None) -> dict[str, dict]:
    """DB 행 + (이번 조회만 쓰는) 임시 override를 기본값 위에 얹어 최종 기준을 만든다.

    DB에 행이 없어도 기본값으로 동작한다(테이블이 비었다고 감지가 꺼지면 안 된다)."""
    out = {k: dict(v, sheet=RULE_SHEETS[k], scoped=[]) for k, v in DEFAULTS.items()}
    for r in rows or []:
        if r.rule_key not in out:
            continue
        # NULL 컬럼은 "안 건드렸다"는 뜻이라 기본값을 둔다 — 덮어쓰면 비율만 바꾼 사용자가
        # 금액 기준을 잃는다. 저장이 부분 갱신이라 읽기도 NULL을 "미설정"으로 읽어야 맞는다.
        patch = {"id": getattr(r, "id", None), "enabled": r.enabled}
        for field in ("pct", "amount", "ratio"):
            v = getattr(r, field)
            if v is not None:
                patch[field] = float(v)
        cat, col = getattr(r, "category_key", "") or "", getattr(r, "col_key", "") or ""
        if cat or col:
            # 조건 행. 안 채운 값(NULL)은 더 넓은 대상의 값을 물려받는다(rule_at).
            out[r.rule_key]["scoped"].append(
                {"category_key": cat, "col_key": col, "label": getattr(r, "label", "") or "", **patch}
            )
            continue
        # 이름 · 설명 · 시트는 테이블의 기본 행이 원본이다. 비어 있으면 위 DEFAULTS 글자를 쓴다.
        for field, attr in (("label", "label"), ("desc", "description"), ("sheet", "sheet")):
            if getattr(r, attr, ""):
                patch[field] = getattr(r, attr)
        out[r.rule_key].update(patch)
    # 임시 override는 전체 기준에만 얹는다 — 행·열 조건 행은 그 대상에 따로 정해 둔 값이라 그대로 둔다.
    for key, patch in (overrides or {}).items():
        if key in out and isinstance(patch, dict):
            out[key].update({k: v for k, v in patch.items() if k in RULE_VALUE_FIELDS})
    return out


def rule_at(rules: dict[str, dict], key: str, cat: str = "", cell: int | None = None) -> dict:
    """그 계정(cat) · 그 칸(cell: 1~12 월, 13~16 분기, 17 연간)에 걸리는 기준.

    전체 위에 조건 행을 넓은 것부터 얹어(열 → 행 → 행+열) 좁은 대상이 이긴다.
    조건 행이 안 채운 값은 아래 층의 값이 남는다."""
    base = rules[key]
    scoped = base.get("scoped")
    if not scoped:
        return base
    col = CELL_COL.get(cell, "") if cell else ""
    hit = [
        s for s in scoped
        if (not s["category_key"] or s["category_key"] == cat) and (not s["col_key"] or s["col_key"] == col)
    ]
    if not hit:
        return base
    out = dict(base)
    for s in sorted(hit, key=lambda s: (bool(s["category_key"]), bool(s["category_key"] and s["col_key"]))):
        out.update({k: s[k] for k in RULE_VALUE_FIELDS if k in s})
    return out


def any_on(rules: dict[str, dict], key: str) -> bool:
    """그 기준이 어느 대상에든 켜져 있는가. 전체는 꺼 두고 특정 행에만 켠 기준도 검사 대상이다."""
    return bool(rules[key]["enabled"]) or any(s.get("enabled") for s in rules[key].get("scoped") or ())


def _num(v: Any) -> float:
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def _over(diff: float, base: float, pct_limit: float, amt_limit: float) -> bool:
    """전실행 대비 변동이 기준을 넘었나(급변 · 인력 증감 · 외주용역 건별 변동) — 비율 또는 금액 중 하나만 넘어도 걸린다.
    기준값이 0 · 빈칸이면 그 기준은 쓰지 않고, 둘 다 비면 변동이 있기만 하면 걸린다. 전실행이 0이면 비율을 낼 수 없어
    금액 기준만 본다."""
    if diff == 0:
        return False
    pct_on, amt_on = pct_limit > 0, amt_limit > 0
    if not (pct_on or amt_on):
        return True
    if amt_on and abs(diff) >= amt_limit:
        return True
    return pct_on and base != 0 and abs(diff) / abs(base) * 100 >= pct_limit


def _total(months: list[Any]) -> float:
    return sum(_num(x) for x in months or [])


def _months_txt(cells: list[int]) -> str:
    """칸 번호를 사람이 읽는 이름으로. 1~12는 "3월", 13~16은 "1Q", 17은 "연간"."""
    names = [PERIOD_LABELS[c - 13] if c >= 13 else f"{c}월" for c in cells]
    return " · ".join(names[:6]) + (f" 외 {len(names) - 6}칸" if len(names) > 6 else "")


def _k(v: float) -> str:
    """금액 표기. 저장값은 $, 문장은 화면 표시 단위와 같은 K$로 적는다."""
    k = v / 1000
    return f"${k:,.1f}K" if abs(k) < 10 else f"${k:,.0f}K"


def _hc(v: float) -> str:
    """인력 표기. 금액(_k)으로 적으면 100명이 "$0.1K"로 나와 경고를 읽을 수가 없다."""
    return f"{v:,.1f}명".replace(".0명", "명")


def _seventeen(months: list[Any]) -> list[float | None]:
    """월 값(앞 12칸만) → 17칸(월 12 · 1Q~4Q · 연간). 분기·연간은 월 합으로 만든다 — 칸이 다 비면 None."""
    m = [None if v is None else _num(v) for v in list(months or [])[:12]]
    m += [None] * (12 - len(m))

    def part(xs: list[float | None]) -> float | None:
        got = [x for x in xs if x is not None]
        return sum(got) if got else None

    return m + [part(m[q * 3 : q * 3 + 3]) for q in range(4)] + [part(m)]


def detect(
    *,
    vals: dict[str, list[Any]],
    base_vals: dict[str, list[Any]] | None,
    sums: dict[str, list[Any]] | None,
    reasons: dict[str, str] | None,
    rules: dict[str, dict],
    group_calc: dict[str, tuple[str, ...]],
    label_of,
    leaves_of,
    periods: dict[str, list[Any]] | None = None,
    outs_rows: list[dict] | None = None,
    analysis: dict[str, dict[str, dict[str, Any]]] | None = None,
    # 증감분석 세 열을 맞대볼 본사 값: {"plan"|"prev"|"cur": {계정 → 12개월}}.
    # 안 준 열은 그 대조를 건너뛴다(호출하는 쪽이 skipped로 밝힌다).
    analysis_bases: dict[str, dict[str, list[Any]] | None] | None = None,
    basis_month: int | None = None,
    cols: list[str] | None = None,
    # 이 달 양식에 있는 기간 열 키 — [업로드 양식 관리]에서 1Q~4Q · 연간을 뺐으면 그 키가 없다. None이면 FORM_COLUMNS 전부.
    # 양식에 없는 열은 파일에 없어도 열 누락이 아니고, 그 칸은 빈칸 검사에서도 뺀다.
    want_cols: set[str] | None = None,
    count_keys: set[str] | None = None,
    # 같은 파일 비용 시트 값(계정 → 월). 외주용역 시트 Total 줄을 그 "outs" 줄과 맞댄다.
    cost_vals: dict[str, list[Any]] | None = None,
    # 외주용역 시트에 적혀 온 Total 줄 {"months": 12칸, "periods": 1Q~4Q·연간 5칸}.
    outs_file_total: dict | None = None,
    # 전실행 외주용역 건 목록 [{"key": (과제, 업체, 내용), "label": str, "months": 12칸}]. None이면 건별 비교를 건너뛴다.
    base_outs_rows: list[dict] | None = None,
    # 파일에 적혀 온 소계 행의 1Q~4Q·연간 칸(계정 → 5칸). 합계 불일치를 칸마다 볼 때 쓴다.
    sum_periods: dict[str, list[Any]] | None = None,
    # 1Q~4Q · 연간을 월 평균으로 내는 계정(나머지는 월 합). None이면 count_keys(인력)만 평균이다.
    avg_keys: set[str] | None = None,
) -> list[dict]:
    """findings 목록. 각 건은 화면이 그대로 띄울 수 있는 문장(message)과 칸 표시용 좌표를 갖는다.

    category_key·month로 칠할 칸을 정한다(month=None이면 그 행 전체). group_calc·label_of·leaves_of는
    계정 정의를 주입받는다. cols는 파일에 실제로 있던 기간 열 키 목록이고, 안 주면 열 누락 검사를 건너뛴다."""
    found: list[dict] = []
    base_vals = base_vals or {}
    sums = sums or {}
    reasons = reasons or {}

    def add(rule: str, cat: str, month: int | None, msg: str, **extra: Any) -> None:
        # months: 한 건으로 묶되 표시할 칸이 여럿일 때 쓴다(계정당 한 줄, 칸은 전부 표시).
        found.append(
            {
                "rule": rule,
                "rule_label": rules[rule]["label"],
                "category_key": cat,
                "category_label": label_of(cat),
                "month": month,
                "message": msg,
                **extra,
            }
        )

    def cells_of(months: list[Any]) -> list[int]:
        """값이 비어 있는(None) 칸 번호 목록. 0은 보고된 값이라 세지 않는다."""
        return [i + 1 for i, v in enumerate(months or []) if v is None]

    def at(key: str, cat: str = "", cell: int | None = None) -> dict:
        """그 계정 · 그 칸에 걸리는 기준(행·열 조건 행까지 얹은 값)."""
        return rule_at(rules, key, cat, cell)

    def on(key: str, cat: str = "", cell: int | None = None) -> bool:
        return bool(at(key, cat, cell)["enabled"])

    # cat -> 급변을 찍은 칸 (month, months). missing_reason이 같은 자리에 붙는다.
    jumped: dict[str, tuple[int | None, list[int]]] = {}
    if base_vals and any_on(rules, "jump"):
        for cat, months in vals.items():
            if cat in group_calc:  # 소계·합계 행은 하위 항목이 이미 걸리므로 중복으로 안 올린다
                continue
            if cat in (count_keys or ()):  # 인력(명) 행은 hc_jump가 본다 — 금액 하한으로는 걸리지 않는다
                continue
            jump = at("jump", cat)
            if not jump["enabled"]:
                continue
            pct_limit, amt_limit = _num(jump["pct"]), _num(jump["amount"])
            # 월 칸을 하나도 안 적은 행은 급변으로 보지 않는다(빈칸 ≠ 0). 그 행은 missing_cell이 맡는다.
            if all(m is None for m in (months or [])[:12]):
                continue
            cur, base = _total(months), _total(base_vals.get(cat))
            diff = cur - base
            if not _over(diff, base, pct_limit, amt_limit):
                continue
            if base == 0:
                # 전실행에 없던 값 — 비율을 낼 수 없어 금액만으로 알린다. 화면의 '신규'(계정 자체가
                # 없던 것)와 달라 문구에 "신규"를 쓰지 않는다. 값이 든 달 칸을 짚는다.
                hit = [i + 1 for i, m in enumerate((months or [])[:12]) if _num(m) != 0]
                jumped[cat] = (hit[0] if hit else None, hit)
                add("jump", cat, jumped[cat][0], f"전실행에 없던 항목에 {_k(cur)}가 올라왔습니다 (전실행 0)",
                    value=cur, base=base, months=hit)
                continue
            rate = diff / abs(base) * 100
            # 어느 달이 변동을 끌었는지 같이 집어준다.
            per = [(abs(_num(m) - _num((base_vals.get(cat) or [None] * 12)[i] if i < len(base_vals.get(cat) or []) else 0)), i) for i, m in enumerate(months or [])]
            top = max(per)[1] + 1 if per else None
            jumped[cat] = (top, [])
            add(
                "jump", cat, top,
                f"전실행 대비 {rate:+.1f}% ({_k(base)} → {_k(cur)}, {_k(diff)})",
                value=cur, base=base, rate=round(rate, 1),
            )

    # 인력(명) 행 — 월 칸마다 전실행 인원과 맞댄다. 인원은 달끼리 더하면 뜻이 없어 행 합으로 보지 않는다.
    # 전실행에 그 달 값이 없으면 0명으로 보고 인원 기준만 본다(비율을 낼 수 없다).
    if base_vals and count_keys and any_on(rules, "hc_jump"):
        for cat in sorted(set(count_keys) & set(vals)):
            base_m = list(base_vals.get(cat) or [])[:12]
            if not base_m:
                continue
            hit = []
            for i, c in enumerate((vals.get(cat) or [])[:12]):
                if c is None:
                    continue
                r = at("hc_jump", cat, i + 1)
                if not r["enabled"]:
                    continue
                b = _num(base_m[i]) if i < len(base_m) else 0.0
                d = _num(c) - b
                if not _over(d, b, _num(r["pct"]), _num(r["amount"])):
                    continue
                hit.append((i + 1, b, _num(c), d))
            if hit:
                txt = " · ".join(f"{m}월 {_hc(b)} → {_hc(c)} ({'+' if d > 0 else '-'}{_hc(abs(d))})" for m, b, c, d in hit[:4])
                more = f" 외 {len(hit) - 4}개월" if len(hit) > 4 else ""
                add("hc_jump", cat, hit[0][0], f"전실행 대비 인원 변동 — {txt}{more}", months=[m for m, *_ in hit])

    avg_keys = set(count_keys or ()) if avg_keys is None else set(avg_keys)

    def fold(span: list[float | None], key: str) -> float | None:
        """분기 · 연간 한 칸 — 평균 계정은 값이 있는 달의 평균(없으면 None), 나머지는 합."""
        if key in avg_keys:
            got = [_num(m) for m in span if m is not None]
            return sum(got) / len(got) if got else None
        return sum(_num(m) for m in span)

    sum_periods = sum_periods or {}
    if (sums or sum_periods) and any_on(rules, "sum_mismatch"):
        for cat in sorted(set(sums) | set(sum_periods)):
            if cat not in group_calc:
                continue

            def off_by(cell: int, gap: float) -> bool:
                """그 칸의 차이가 허용값을 넘는가. 그 칸에 기준이 꺼져 있으면 보지 않는다."""
                r = at("sum_mismatch", cat, cell)
                return bool(r["enabled"]) and abs(gap) > _num(r["amount"])

            months = sums.get(cat) or []
            pcells = sum_periods.get(cat) or []
            # 소계 칸을 하나도 안 적은 행은 건너뛴다 — 비워 보내는 것은 정상이다(빈칸 ≠ 0).
            # 일부만 적어 온 행은 그대로 검사한다.
            if all(m is None for m in months) and all(c is None for c in pcells):
                continue
            leaf_months = [vals.get(leaf) or [] for leaf in leaves_of(cat)]
            calc = [sum(_num(lm[i]) if i < len(lm) else 0.0 for lm in leaf_months) for i in range(12)]
            calc_per = [fold(calc[q * 3 : q * 3 + 3], cat) for q in range(4)] + [fold(calc, cat)]
            # 칸마다 맞대 본다(어긋난 칸만 칠한다). 적어 오지 않은 칸(None)은 건너뛴다.
            bad = [i + 1 for i, m in enumerate(months[:12]) if m is not None and off_by(i + 1, _num(m) - calc[i])]
            bad += [PERIOD_MONTHS[i] for i, c in enumerate(pcells[:5])
                    if c is not None and calc_per[i] is not None and off_by(PERIOD_MONTHS[i], _num(c) - calc_per[i])]
            reported = _total(months)
            computed = sum(calc)
            gap = reported - computed
            # 연간 칸을 안 적어 온 파일은 12개월 합으로 연간을 맞대 본다(적어 왔으면 위에서 그 칸으로 봤다).
            no_year = len(pcells) < 5 or pcells[4] is None
            if no_year and any(m is not None for m in months) and off_by(PERIOD_MONTHS[-1], gap):
                bad.append(PERIOD_MONTHS[-1])
            if bad:
                add(
                    # 대표 칸은 연간(17)이 어긋났으면 연간, 아니면 첫 칸이다.
                    "sum_mismatch", cat, PERIOD_MONTHS[-1] if PERIOD_MONTHS[-1] in bad else bad[0],
                    f"파일의 소계 {len(bad)}칸이 하위 항목 합과 다릅니다 ({_months_txt(bad)}) — "
                    f"파일 합계 {_k(reported)} · 하위 항목 합 {_k(computed)}",
                    value=reported, base=computed, months=bad,
                )

    if any_on(rules, "missing_reason"):
        for cat, (month, months) in sorted(jumped.items()):
            if on("missing_reason", cat) and not str(reasons.get(cat) or "").strip():
                # 급변과 같은 칸에 붙인다 — 어느 칸 때문에 사유가 필요한지 가리킨다.
                add("missing_reason", cat, month, "급변으로 걸렸는데 증감사유가 비어 있습니다",
                    **({"months": months} if months else {}))

    if any_on(rules, "unit_suspect"):
        for cat, months in vals.items():
            if cat in group_calc:
                continue
            for i, m in enumerate(months or []):
                us = at("unit_suspect", cat, i + 1)
                if not us["enabled"]:
                    continue
                big, ratio_limit = _num(us["amount"]), _num(us["ratio"])
                v = _num(m)
                if big and abs(v) >= big:
                    add("unit_suspect", cat, i + 1, f"{i + 1}월 값이 {_k(v)}입니다. 원 단위로 올린 건 아닌지 확인하세요", value=v)
                    break
                b = _num((base_vals.get(cat) or [])[i]) if i < len(base_vals.get(cat) or []) else 0.0
                if ratio_limit and b and v and (abs(v / b) >= ratio_limit or abs(b / v) >= ratio_limit):
                    # 방향을 나눠 적는다 — 작은 쪽을 배수로 찍으면 "0배"로 나온다.
                    times = (
                        f"{abs(v / b):,.0f}배" if abs(v / b) >= 1 else f"1/{abs(b / v):,.0f}"
                    )
                    add(
                        "unit_suspect", cat, i + 1,
                        f"{i + 1}월 값이 전 버전({_k(b)})의 {times}입니다. 단위를 확인하세요",
                        value=v, base=b,
                    )
                    break

    # 열 누락 — 없는 열은 아래 빈칸 검사에서 빼기 때문에 먼저 해서 그 달 번호를 모아 둔다.
    absent_months: set[int] = set()
    mcol = rules["missing_column"]
    if cols is not None:
        have = set(cols)
        missing = [(key, mon, label) for key, mon, label in FORM_COLUMNS if key not in have]
        gone = [x for x in missing if want_cols is None or x[0] in want_cols]
        # 빈칸으로 또 세면 계정 수만큼 같은 사건이 쌓인다(월 · 분기 · 연간 열 모두).
        absent_months = {mon for _, mon, _ in missing}
        if gone and mcol["enabled"]:
            add(
                "missing_column", "", None,
                f"양식의 기간 열 {len(gone)}개가 파일에 없습니다 ({' · '.join(label for _, _, label in gone)})"
                " — 그 열의 값은 비어 있는 것으로 들어갑니다",
                months=[mon for _, mon, _ in gone],
            )

    if any_on(rules, "missing_cell"):
        for cat, months in vals.items():
            if cat in group_calc:  # 소계는 하위 합으로 만드는 값이라 빈칸이라는 개념이 없다
                continue
            # 열이 없는 달은 빼고 센다 — 열 누락이 이미 올렸다.
            empty = [m for m in cells_of(months) if m not in absent_months and on("missing_cell", cat, m)]
            # 분기·연간 칸(13~17)도 센다(저장이 월 합으로 채우지 않는다). 열 목록 없이 periods만
            # 비어 있으면 안 보낸 것과 비워 보낸 것을 구분할 수 없어 세지 않는다.
            if periods or (periods is not None and cols is not None):
                cells = periods.get(cat) or []
                empty += [
                    m for i, m in enumerate(PERIOD_MONTHS)
                    if (cells[i] if i < len(cells) else None) is None and m not in absent_months
                    and on("missing_cell", cat, m)
                ]
            if empty:
                add(
                    "missing_cell", cat, None,
                    f"{len(empty)}개 칸이 비어 있습니다 ({_months_txt(empty)}) — 0이 아니라 미제출입니다",
                    months=empty,
                )

    if (periods or outs_rows) and any_on(rules, "period_mismatch"):
        def period_check(key: str, label: str, months: list[Any], cells: list[Any], row_label: str = "") -> None:
            """월 합 vs 분기·연간 칸. 빈 칸은 missing_cell이 맡으므로 건너뛴다.
            값은 고치지 않고 어긋난 칸만 짚는다(연구소가 보고한 분기값이 사라지면 안 된다)."""
            is_count = key in (count_keys or ())
            for idx, cell in enumerate(cells or []):
                if cell is None or idx >= len(PERIOD_MONTHS):
                    continue
                # 외주용역 업체 행은 계정이 아니라서 행 조건이 걸리지 않는다(열 조건만 탄다).
                pm = at("period_mismatch", "" if row_label else key, PERIOD_MONTHS[idx])
                if not pm["enabled"]:
                    continue
                row_tol, fmt = (COUNT_TOLERANCE, _hc) if is_count else (_num(pm["amount"]), _k)
                # 연간 칸도 1년치(1~12월)와 대조한다 — 기간을 늘려 받은 파일(24·36개월)도
                # 분기·연간 칸은 한 벌뿐이다.
                span = (months or [])[idx * 3 : idx * 3 + 3] if idx < 4 else (months or [])[:12]
                # 평균 계정(인력 등 — [업로드 양식 관리]에서 고른 방식)은 월 평균, 나머지는 월 합과 맞댄다.
                is_avg = key in avg_keys
                computed = fold(span, key)
                if computed is None:
                    continue
                gap = _num(cell) - computed
                if abs(gap) > row_tol:
                    add(
                        "period_mismatch", key, PERIOD_MONTHS[idx],
                        f"{row_label or label} {PERIOD_LABELS[idx]} 칸 {fmt(_num(cell))} ≠ 월 {'평균' if is_avg else '합'} {fmt(computed)} (차이 {fmt(gap)})",
                        value=_num(cell), base=computed, row_label=row_label,
                    )

        for cat, cells in (periods or {}).items():
            if cat in group_calc:
                continue
            period_check(cat, label_of(cat), vals.get(cat) or [], cells)
        for row in outs_rows or []:
            period_check("outs", label_of("outs"), row.get("months") or [], row.get("periods") or [], str(row.get("label") or ""))

    oc = rules["outs_cost"]
    if oc["enabled"] and outs_file_total and cost_vals and cost_vals.get("outs") is not None:
        tol = _num(oc["amount"])
        # Total 줄은 파일에 적힌 그대로 대조한다 — 연구소가 비운 칸은 건너뛴다(채워 넣어 비교하지 않는다).
        months = (list(outs_file_total.get("months") or []) + [None] * 12)[:12]
        periods = (list(outs_file_total.get("periods") or []) + [None] * 5)[:5]
        cost = _seventeen(cost_vals.get("outs") or [])
        for i, (t, c) in enumerate(zip(months + periods, cost)):
            if t is None:
                continue
            gap = _num(t) - _num(c)
            if abs(gap) > tol:
                n = i + 1
                name = f"{n}월" if n <= 12 else PERIOD_LABELS[n - 13]
                add(
                    "outs_cost", "outs", n,
                    f"외주용역 Total {name} {_k(_num(t))} ≠ 비용 시트 외주용역비 {_k(_num(c))} (차이 {_k(gap)})",
                    value=_num(t), base=_num(c), row_label="Total",
                )

    if base_vals and any_on(rules, "new_category"):
        for cat, months in vals.items():
            if cat in group_calc or not on("new_category", cat):
                continue
            # 급변이 같은 계정을 이미 올렸으면 또 올리지 않는다(같은 사실이 두 표시로 붙는다).
            # 급변 기준에 못 미쳐 급변이 그냥 보낸 것만 이쪽이 맡는다.
            if cat in jumped:
                continue
            if _total(months) and not _total(base_vals.get(cat)):
                add(
                    "new_category", cat, None,
                    f"전실행에는 값이 없던 계정입니다 ({_k(_total(months))}) — 이번에 쓰기 시작한 게 맞는지 확인하세요",
                    value=_total(months),
                )

    # ---------- 증감분석 세 열 대조 (PLAN · 전실행 · 당월) ----------
    # 연간 블록은 12개월 합, 당월 블록은 기준월 한 칸과 맞대본다. 판정이 같아 한 고리에서 돈다.
    # absent_zero: 본사 값에 그 계정이 없을 때 0으로 보고 비교할지.
    #   plan  → 0으로 본다(경영계획에 없는 계정은 0으로 편성한 것).
    #   prev  → 건너뛴다(new_category가 이미 알린다).
    #   cur   → 건너뛴다(비용 카드가 "파일에 이 행이 없습니다"로 이미 짚는다).
    ANALYSIS_COLS = (
        ("plan", "analysis_plan", "경영계획", True),
        ("prev", "analysis_prev", "전실행", False),
        ("cur", "analysis_cur", "비용 시트", False),
    )
    ABASES = analysis_bases or {}
    if analysis:
        for field, rule_key, base_name, absent_zero in ANALYSIS_COLS:
            src = ABASES.get(field)
            if src is None or not any_on(rules, rule_key):
                continue

            def _base_of(cat: str) -> list[Any] | None:
                """본사 쪽 12개월. 소계·합계 행은 저장하지 않으므로 하위 계정 합으로 만든다."""
                if cat in group_calc:
                    leaves = [src.get(leaf) for leaf in leaves_of(cat)]
                    if all(x is None for x in leaves):
                        return None
                    n = max((len(x or []) for x in leaves), default=12)
                    return [sum(_num((x or [None] * n)[i] if i < len(x or []) else None) for x in leaves) for i in range(n)]
                return src.get(cat)

            for cat, blocks in analysis.items():
                rule = at(rule_key, cat)
                if not rule["enabled"]:
                    continue
                tol_amt = _num(rule["amount"])
                months = _base_of(cat)
                if months is None and not absent_zero:
                    continue
                for block, blabel in (("y", "연간"), ("m", f"{basis_month}월" if basis_month else "당월")):
                    cell = ((blocks or {}).get(block) or {}).get(field)
                    if cell is None:
                        continue
                    if block == "y":
                        # 연간은 1~12월 합이다(24개월이 와도 1년치만 더한다).
                        computed = sum(_num(m) for m in (months or [])[:12])
                    elif basis_month:
                        computed = _num((months or [None] * 12)[basis_month - 1] if basis_month <= len(months or []) else None)
                    else:
                        # 기준월을 모르면 당월 블록은 건너뛴다.
                        continue
                    row_tol, fmt = (COUNT_TOLERANCE, _hc) if cat in (count_keys or ()) else (tol_amt, _k)
                    gap = _num(cell) - computed
                    if abs(gap) > row_tol:
                        add(
                            rule_key, cat, None,
                            f"증감분석 {blabel} 블록의 {base_name} 칸 {fmt(_num(cell))}"
                            f" ≠ 본사 {base_name} {fmt(computed)} (차이 {fmt(gap)})",
                            value=_num(cell), base=computed, block=block, fields=[field],
                        )

    if analysis and any_on(rules, "analysis_missing"):
        mon_txt = f"{basis_month}월" if basis_month else "당월"
        for cat, blocks in analysis.items():
            if not on("analysis_missing", cat):
                continue
            block = (blocks or {}).get("m") or {}
            empty = [k for k in ("plan", "prev", "cur") if block.get(k) is None]
            if empty and block:
                add(
                    "analysis_missing", cat, None,
                    f"증감분석 {mon_txt} 블록에 빈칸이 있습니다 ({' · '.join(empty)})",
                    block="m", fields=empty,
                )

    if base_vals and basis_month and basis_month > 1 and any_on(rules, "actual_changed"):
        for cat, months in vals.items():
            if cat in group_calc:
                continue
            base = base_vals.get(cat) or []
            is_count = cat in (count_keys or ())
            fmt = _hc if is_count else _k
            diffs = []
            for i in range(min(basis_month - 1, 12)):
                cur = (months or [None] * 12)[i] if i < len(months or []) else None
                if cur is None:  # 안 적은 칸은 빈칸(missing_cell)이 맡는다
                    continue
                ac = at("actual_changed", cat, i + 1)
                if not ac["enabled"]:
                    continue
                row_tol = COUNT_TOLERANCE if is_count else _num(ac["amount"])
                b = _num(base[i]) if i < len(base) else 0.0
                if abs(_num(cur) - b) > row_tol:
                    diffs.append((i + 1, b, _num(cur)))
            if diffs:
                add(
                    "actual_changed", cat, diffs[0][0],
                    "실적 월 값이 전실행과 다릅니다: "
                    + " · ".join(f"{m}월 {fmt(b)} → {fmt(c)}" for m, b, c in diffs[:4])
                    + (f" 외 {len(diffs) - 4}칸" if len(diffs) > 4 else ""),
                    months=[m for m, _, _ in diffs],
                )

    if any_on(rules, "negative"):
        for cat, months in vals.items():
            if cat in group_calc or cat in NEGATIVE_OK or cat in (count_keys or ()):
                continue
            neg = [i + 1 for i, v in enumerate((months or [])[:12])
                   if v is not None and _num(v) < 0 and on("negative", cat, i + 1)]
            if neg:
                add("negative", cat, neg[0], f"음수 값이 있습니다 ({_months_txt(neg)})", months=neg)

    op = rules["outs_prev"]
    if op["enabled"] and outs_rows and base_outs_rows is not None:
        pct_limit, amt_limit = _num(op["pct"]), _num(op["amount"])

        def by_key(rows: list[dict]) -> dict[tuple, tuple[str, float]]:
            # 같은 건을 두 줄로 나눠 보내도 한 건으로 묶는다(서버 vendor._item_key와 같은 짝짓기).
            out: dict[tuple, tuple[str, float]] = {}
            for r in rows:
                key = tuple(r.get("key") or ())
                if not any(key):
                    continue
                label, tot = out.get(key, (str(r.get("label") or ""), 0.0))
                out[key] = (label, tot + sum(_num(m) for m in (r.get("months") or [])[:12]))
            return out

        cur_k = by_key([
            {"key": ((r.get("project") or "").strip(), (r.get("company") or "").strip(), (r.get("description") or "").strip()),
             "label": r.get("label"), "months": r.get("months")}
            for r in outs_rows
        ])
        base_k = by_key(base_outs_rows)
        for key, (label, cur) in cur_k.items():
            if key not in base_k:
                if cur:
                    add("outs_prev", "outs", None, f"전실행에 없던 신규 건입니다 ({_k(cur)})",
                        value=cur, base=0.0, row_label=label, kind="new")
                continue
            base = base_k[key][1]
            diff = cur - base
            if not _over(diff, base, pct_limit, amt_limit):
                continue
            rate = f"{diff / abs(base) * 100:+.1f}% " if base else ""
            add("outs_prev", "outs", None, f"전실행 대비 {rate}({_k(base)} → {_k(cur)}, {_k(diff)})",
                value=cur, base=base, row_label=label, kind="change")
        for key, (label, base) in base_k.items():
            if key not in cur_k and base:
                add("outs_prev", "outs", None, f"전실행에 있던 건이 이번 파일에 없습니다 (종료 · 전실행 {_k(base)})",
                    value=0.0, base=base, row_label=label, kind="ended")

    # 심각도는 두지 않는다(낮은 등급은 아무도 안 본다). 화면이 rule로 묶어 보여준다.
    return found
