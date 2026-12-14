"""연구소가 직접 추가한 행(extra-rows) 읽기 + 파생 행 계산식 평가.

추가 행은 집계 합계에 얹히는 값이라(화면 ovCustExtra) 집계·취합·요약이 모두 같은 규칙으로
읽어야 한다.

파생 행(is_derived)은 월 값을 저장하지 않고 계산식만 저장한다 — 원본이 업로드로 바뀌면 파생값도
따라 바뀌어야 하므로 읽을 때마다 다시 평가한다(저장된 숫자는 금방 낡는다).
"""

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.accounts.overseas.cost_groups import AGGREGATE_ROWS, CATEGORY_LABELS, CATEGORY_LABELS_EN, GROUP_CALC, resolve_leaves, category_label
from app.shared.core import row_match
from app.shared.core.values import n
from app.accounts.overseas.models import OverseasLab
from app.shared.core.periods import ym_year
from app.db.session import FINAL_VIEW
from app.shared.models.common import CostEntry, CostEntryDetail
from app.accounts.overseas.schemas import ExtraRowIn, ExtraRowOut
from app.accounts.overseas.services.entries import entry_months_bulk
from app.accounts.overseas.services.labs import ACCOUNT_KEY, ALL_SCOPE, summable_pks

# 근거 문장에 쓰는 연산 기호 — 사용자에게 "인건비 ÷ 인력"처럼 보여주기 위함.
OP_SYMBOL = {
    "sum_elementwise": " + ", "sub_elementwise": " − ",
    "mul_elementwise": " × ", "div_elementwise": " ÷ ",
}

# 환율을 곱하지 않는 재료 — 인력(명)·비율(%)이다. 금액이 아닌 값에 원/$를 곱하면 뜻이 깨진다
# (인력 10명 × 1,300 = 13,000은 아무것도 아니다). 단위는 집계표 행 정의에 이미 적혀 있다.
NON_MONEY_KEYS = frozenset(key for key, _level, unit, _memo in AGGREGATE_ROWS if unit != "krw")


def check_lab_pk(db: Session, pk: str, allow_all: bool = False) -> str:
    """scope_code(=연구소 pk)가 overseas_labs에 실재하는지 검증한다. DB가 FK로 못 막아주는 부분이라 여기서 확인.
    allow_all=True면 전체 합산 범위("ALL")도 받아준다(집계 화면의 파생 행 전용). 연구소별 표(집계 ①②③)에 붙인
    계산 열은 표마다 따로 둔다 — "ALL:<표 키>"(lab_table_scope)."""
    if allow_all and (pk == ALL_SCOPE or pk in LAB_TABLE_SCOPES):
        return pk
    if not db.scalar(select(OverseasLab.id).where(OverseasLab.pk == pk)):
        raise HTTPException(status_code=400, detail=f"알 수 없는 연구소 코드: {pk}")
    return pk

def check_version_type(version_type: str) -> str:
    if version_type not in ("forecast", "actual"):
        raise HTTPException(status_code=400, detail='version_type은 "forecast" 또는 "actual"이어야 합니다.')
    return version_type

def operand_months(key: str, by_category: dict[str, list[float]], width: int) -> list[float]:
    """계정 키 하나를 월 배열로 바꾼다. 집계 그룹(인건비 등)이면 리프까지 전개해서 월별로 더한다."""
    out = [0.0] * width
    for leaf in resolve_leaves(key):
        for i, v in enumerate(by_category.get(leaf, [])[:width]):
            out[i] += v
    return [round(v, 4) for v in out]

def months_by_category(db: Session, lab_pk: str, version_type: str, yyyymm: int) -> dict[str, list[float]]:
    """그 연구소·버전·연월에 저장된 모든 행의 월별 값을 category_code -> 월 배열로 모아 온다.
    파생 행(is_derived)은 제외한다 — 파생값을 다시 파생의 재료로 쓰면 평가가 꼬이고 순환할 수 있다.
    lab_pk가 ALL_SCOPE면 전체 연구소를 계정별로 합산한다(집계 화면의 파생 행이 쓰는 범위) —
    비율은 연구소별로 따로 계산해서 더하면 뜻이 없어지므로, 재료를 먼저 다 더한 뒤 계산해야 한다."""
    stmt = select(CostEntry).where(
        CostEntry.account_key == ACCOUNT_KEY,
        CostEntry.version_type == version_type,
        CostEntry.yyyymm == yyyymm,
        CostEntry.is_derived.is_(False),
    )
    if lab_pk != ALL_SCOPE:
        stmt = stmt.where(CostEntry.scope_code == lab_pk)
    else:
        # 전체 합산에서는 합계 시트(SARC:TOTAL)를 뺀다 — 안 빼면 SARC가
        # CPU+GPU+TOTAL로 두 번 세어져, 재료가 그 연구소만큼 부풀고 합계·차이 파생 행이 그대로
        # 틀린다(집계표는 전부터 빼고 있어서 같은 급여 행인데 표와 파생 행 숫자가 달랐다).
        # 빼는 판정은 집계표와 같은 한 곳에서 온다(labs.is_summable).
        stmt = stmt.where(
            CostEntry.scope_code.in_(summable_pks(db, yyyymm))
        )
    # 파생 행의 재료는 확정 버전의 최종값이다(집계 화면이 쓰는 값).
    entries = list(db.scalars(stmt.execution_options(**{FINAL_VIEW: True})))
    months_by_entry = entry_months_bulk(db, entries)
    out: dict[str, list[float]] = {}
    for e in entries:
        acc = out.setdefault(e.category_code, [])
        for i, v in enumerate(months_by_entry[e.id]):
            # 파생 행의 재료 — 미등록은 0으로 보고 더한다(있는 값만 더하는 것과 결과가 같다).
            if i < len(acc):
                acc[i] += n(v)
            else:
                acc.append(n(v))
    return out

def eval_row_formula(by_category: dict[str, list[float]], formula: dict) -> tuple[list[float], dict]:
    """파생 행의 계산식을 지금 저장된 원본 값으로 평가해 (월별 값, 근거)를 돌려준다.
    근거는 "인건비 1,000 ÷ 인력 10 = 100"처럼 사용자·챗봇에게 그대로 보여줄 수 있는 형태로 만든다.
    by_category는 months_by_category 결과 — 파생 행이 여러 개일 때 매번 다시 조회하지 않도록
    호출부에서 (연구소·버전·연월)당 한 번만 구해서 넘긴다."""
    op, operand_keys = formula["op"], formula["operands"]
    # 재료들의 월 개수가 다를 수 있어(어떤 계정만 24개월치가 들어온 경우) 가장 긴 쪽에 맞춘다.
    width = max((len(v) for v in by_category.values()), default=12) or 12
    series = [operand_months(k, by_category, width) for k in operand_keys]
    if op == "share_elementwise":
        return _eval_share(by_category, formula, operand_keys, series, width)

    values: list[float] = []
    for i in range(width):
        if op == "sum_elementwise":
            values.append(round(sum(s[i] for s in series), 4))
        elif op == "sub_elementwise":
            values.append(round(series[0][i] - series[1][i], 4))
        elif op == "mul_elementwise":
            values.append(round(series[0][i] * series[1][i], 4))
        else:  # div_elementwise — 분모가 0인 달은 계산할 수 없어 0으로 둔다(근거에 그대로 드러난다)
            numerator, denominator = series[0][i], series[1][i]
            values.append(round(numerator / denominator, 4) if denominator else 0.0)

    operands_basis = [
        {"key": k, "label": category_label(k), "months": s, "sum": round(sum(s), 4)}
        for k, s in zip(operand_keys, series)
    ]
    # 연간 근거는 연산마다 다르다:
    #   합 · 차 — 각 재료의 연간합을 더하거나 뺀다(월별 결과를 더한 것과 같은 값이다)
    #   나누기 — "분자 연간합 ÷ 분모 연간합"이다(월별 비율 12개를 더하는 건 뜻이 없다 —
    #            연간 인당인건비는 연간 인건비 ÷ 연간 인력이다)
    #   곱하기 — 월별 결과의 합이다(연간합끼리 곱하면 12배 규모가 나온다 — 단가 × 수량이 그렇다)
    sums = [o["sum"] for o in operands_basis]
    if op == "sum_elementwise":
        annual = round(sum(sums), 4)
    elif op == "sub_elementwise":
        annual = round(sums[0] - sums[1], 4)
    elif op == "mul_elementwise":
        annual = round(sum(values), 4)
    else:
        annual = round(sums[0] / sums[1], 4) if sums[1] else 0.0
    basis = {
        "text": OP_SYMBOL[op].join(o["label"] for o in operands_basis),
        "op": op,
        "operands": operands_basis,
        "months": [
            {"month": i + 1, "values": [s[i] for s in series], "result": values[i]}
            for i in range(min(width, 12))
        ],
        "annual": {"values": sums, "result": annual},
    }
    return values, basis

_QIX = ((0, 1, 2), (3, 4, 5), (6, 7, 8), (9, 10, 11))
_YIX = tuple(range(12))


def derived_17(values: list[float], basis: dict | None, formula: dict | None) -> list[float | None]:
    """파생 행의 17칸(월 12 + 1Q~4Q + 연간). 비율형은 월 결과를 더하면 뜻이 없어 구간마다 다시 나눈다.
    - 비중(share) : 분기 = 그 분기 (행 합 ÷ 기준 합) × 100, 연간 = 근거의 연간 결과
    - 나누기(div) : 분기 = 그 분기 분자 합 ÷ 분모 합, 연간 = 근거의 연간 결과
    - [+ 행 추가]에서 고른 1Q~4Q · 연간 방식(formula.period = sum | avg)이 있으면 그 방식으로 접는다
    - 그 밖(합 · 차 · 곱)은 월 결과의 합"""
    from app.accounts.overseas.services.aggregate import to_17

    v = [float(x or 0) for x in (values or [])[:12]]
    v += [0.0] * (12 - len(v))
    b, per = basis or {}, (formula or {}).get("period")
    annual = (b.get("annual") or {}).get("result")

    def ratio(nu: list, de: list, scale: float):
        def seg(ix: tuple[int, ...]) -> float:
            m = sum(float(de[j] or 0) for j in ix if j < len(de))
            return sum(float(nu[j] or 0) for j in ix if j < len(nu)) / m * scale if m else 0.0
        return v + [seg(q) for q in _QIX] + [float(annual) if annual is not None else seg(_YIX)]

    if b.get("op") == "share_elementwise" and b.get("share"):
        return ratio(b["share"].get("num") or [], b["share"].get("base") or [], 100.0)
    if per in ("sum", "avg"):
        return to_17(v, per)
    ops = b.get("operands") or []
    if b.get("op") != "div_elementwise" or len(ops) < 2:
        return to_17(v, "sum")
    return ratio(ops[0].get("months") or [], ops[1].get("months") or [], 1.0)


def _eval_share(by_category, formula, operand_keys, series, width) -> tuple[list[float], dict]:
    """비중 행 — (operands 합) ÷ base × 100. 기준이 0인 달은 계산할 수 없어 0으로 둔다(근거에 드러난다).
    근거의 share.num · share.base는 화면이 분기 칸을 "그 분기 합끼리" 다시 나누는 데 쓴다."""
    base_key = formula.get("base") or SHARE_BASE_DEFAULT
    base = operand_months(base_key, by_category, width)
    num = [round(sum(s[i] for s in series), 4) for i in range(width)]
    values = [round(num[i] / base[i] * 100, 4) if base[i] else 0.0 for i in range(width)]
    operands_basis = [
        {"key": k, "label": category_label(k), "months": s, "sum": round(sum(s), 4)}
        for k, s in zip([*operand_keys, base_key], [*series, base])
    ]
    num_sum, base_sum = round(sum(num[:12]), 4), round(sum(base[:12]), 4)
    top = " + ".join(category_label(k) for k in operand_keys)
    basis = {
        "text": f"{'(' + top + ')' if len(operand_keys) > 1 else top} ÷ {category_label(base_key)} × 100",
        "op": "share_elementwise",
        "operands": operands_basis,
        "share": {"num": num[:12], "base": base[:12]},
        "months": [
            {"month": i + 1, "values": [*(s[i] for s in series), base[i]], "result": values[i]}
            for i in range(min(width, 12))
        ],
        "annual": {
            "values": [o["sum"] for o in operands_basis],
            "result": round(num_sum / base_sum * 100, 4) if base_sum else 0.0,
        },
    }
    return values, basis


def scale_materials(by_category: dict[str, list[float]], rate: list[float]) -> dict[str, list[float]]:
    """재료를 원화로 환산한다 — 파생 행은 **환산한 뒤 계산**해야 맞는다.

    계산 결과에 환율을 곱하는 방식(계산 → 환산)은 비율에서 틀린다: 인건비율 0.32에 1,300을
    곱하면 뜻이 없는 숫자가 된다. 재료를 먼저 환산하면 연산별로 알아서 맞는다 —
      합 · 차   A·r ± B·r  = (A ± B)·r   → 원화 금액
      나누기   (A·r)/(B·r) = A/B         → 환율이 약분돼 비율 그대로(원화 토글에서 값이 안 바뀐다)
      금액÷수량 (A·r)/H                   → 원/명 (인당 인건비)
    그래서 "이 결과가 비율인가 금액인가"를 따로 판정할 필요가 없다.

    인력(명)·비율(%) 재료는 환산하지 않는다(NON_MONEY_KEYS). 환율 배열이 월 수보다 짧으면
    남는 달은 마지막 환율을 쓴다 — 집계표는 12개월만 그리지만 재료가 더 길게 올 수 있다.
    """
    out: dict[str, list[float]] = {}
    for key, months in by_category.items():
        if key in NON_MONEY_KEYS or not rate:
            out[key] = list(months)
            continue
        out[key] = [round(n(v) * rate[min(i, len(rate) - 1)], 4) for i, v in enumerate(months)]
    return out


# 추가 열(CUSTOM) 칸 원문의 길이 상한(models.CostEntryDetail.value). 넘치면 자르지 않고 거절한다 —
# 잘라서 저장하면 "원문 그대로"라는 약속이 조용히 깨진 채 표에 그려진다(cost_headers.MAX_LABEL과
# 같은 규칙).
MAX_EXTRA_TEXT = 500


def classify_extra_value(value: float | str) -> tuple[str, str, float]:
    """추가 열 칸 입력 하나를 (data_type, 원문, amount 파싱값)으로 가른다.

    타입 판정은 여기 **한 곳**뿐이다 — 읽는 쪽은 저장된 data_type을 믿고 분기만 한다(숫자면 계산,
    글자면 그대로 표시). 판정 규칙: 숫자이거나 콤마 떼고 숫자로 읽히는 글자("1,200" · " 0.8 ")면
    number, 나머지("80%" · "3.5명" · "환율 반영" · 선행 0을 지키려고 글자로 적은 "01023")는 text.

    원문은 숫자여도 글자로 함께 돌려준다 — amount는 Numeric(14,2)라 소수 2자리에서 깎이므로
    (0.825 → 0.83), 참값은 value(원문)다. amount는 하위호환 조회와 정렬용 파싱값이다."""
    if isinstance(value, bool):  # bool은 int의 하위 타입이라 숫자 분기에 먼저 빨려 들어간다
        value = int(value)
    if isinstance(value, (int, float)):
        v = float(value)
        raw = str(int(v)) if v.is_integer() else repr(v)
        return ("number", raw, v)
    s = str(value).strip()
    if len(s) > MAX_EXTRA_TEXT:
        raise HTTPException(status_code=400, detail=f"추가 열 값이 너무 깁니다({MAX_EXTRA_TEXT}자 초과).")
    # 선행 0이 붙은 숫자 꼴("01023" — 사번·코드)은 글자다. 숫자로 읽으면 0이 떨어져 나가는데,
    # 엑셀에서 그 셀이 글자로 온 건 그 0을 지키려는 뜻이다 — 숫자였다면 엑셀이 이미 1023으로 줬다.
    ss = s.lstrip("+-")
    if len(ss) > 1 and ss[0] == "0" and ss[1] != ".":
        return ("text", s, 0.0)
    try:
        v = float(s.replace(",", ""))
        if v != v or v in (float("inf"), float("-inf")):  # "nan" · "inf"도 float()가 받아버린다
            return ("text", s, 0.0)
        return ("number", s, v)
    except ValueError:
        return ("text", s, 0.0)


def extra_cell_value(data_type: str, value: str | None, amount: float) -> float | str:
    """저장된 CUSTOM 칸 → API로 내려줄 값. JSON 타입이 곧 저장된 타입이다(숫자면 number, 문자열이면
    text) — 받는 쪽은 typeof 분기만 하면 된다. value가 NULL인 행(원문 컬럼이 생기기 전 저장분)은
    amount가 참값이다."""
    if value is None:
        return float(amount)
    if data_type == "text":
        return value
    try:
        return float(value.replace(",", ""))
    except ValueError:  # 깨진 행(판정과 원문이 어긋남) — 죽는 대신 파싱값으로 돌려준다
        return float(amount)


def read_extra_rows(
    db: Session,
    yyyymm: int,
    version_type: str | None = None,
    lab_pk: str | None = None,
    rate: list[float] | None = None,
    values: str = "final",
) -> list[ExtraRowOut]:
    """추가 행 목록. values는 entry_months_bulk와 같다 — 기본은 최종(원본 + 조정)이고, 취합 화면이
    원본 칸을 그릴 때만 orig를 준다. rate(원/$ 월별)를 주면 **파생 행만** 원화로 계산해서 돌려준다 —
    재료를 환산한 뒤 계산식을 평가하므로(scale_materials) 금액 행은 원화가 되고 비율 행은
    그대로 남는다. 원시 행의 v는 손대지 않는다($로 저장된 값이고, 환산은 호출부가 한다)."""
    stmt = select(CostEntry).where(
        CostEntry.account_key == ACCOUNT_KEY, CostEntry.label.is_not(None), CostEntry.yyyymm == yyyymm,
    )
    if version_type:
        stmt = stmt.where(CostEntry.version_type == check_version_type(version_type))
    if lab_pk:
        stmt = stmt.where(CostEntry.scope_code == check_lab_pk(db, lab_pk, allow_all=True))

    # 최종(기본)은 최종 시나리오의 행, 원본(orig)은 원본(ORG)의 행 — 취합 화면만 원본을 본다.
    if values == "final":
        stmt = stmt.execution_options(**{FINAL_VIEW: True})
    entries = list(db.scalars(stmt))
    # 연구소별 표(집계 ①②③)의 계산 행은 계정이 아니라 표 줄을 재료로 쓴다 — 그 표에서만 계산한다(lab-tables).
    if lab_pk not in LAB_TABLE_SCOPES:
        entries = [e for e in entries if e.scope_code not in LAB_TABLE_SCOPES]
    months_by_entry = entry_months_bulk(db, entries, values)
    # 파일에 적혀 온 1Q~4Q·연간(QUARTER·YEAR 디테일). 고정 계정과 같은 이유로 월 합 대신 이 값을
    # 그대로 보여줘야 해서 함께 내려준다 — 추가 행의 QUARTER·YEAR 디테일은 업로드가 per를 보냈을
    # 때만 생기므로(resync 없음), 있으면 곧 "연구소가 직접 적은 값"이다.
    per_by_entry: dict[int, list[float | None]] = {}
    if entries:
        year = ym_year(yyyymm)
        for d in db.scalars(
            select(CostEntryDetail).where(
                CostEntryDetail.cost_entry_id.in_([e.id for e in entries]),
                CostEntryDetail.year == year,
                CostEntryDetail.period_type.in_(("QUARTER", "YEAR")),
            )
        ):
            cells = per_by_entry.setdefault(d.cost_entry_id, [None] * 5)
            cells[4 if d.period_type == "YEAR" else d.period - 1] = float(d.amount)
    # 파생 행은 저장된 월값이 없고 계산식으로 매번 계산한다. 재료값(원시 행 전체)은 그 행이 속한
    # (연구소·버전) 조합당 한 번만 조회해서 돌려 쓴다 — 파생 행 수만큼 다시 조회하지 않도록.
    by_category_cache: dict[tuple[str, str], dict[str, list[float]]] = {}
    out: list[ExtraRowOut] = []
    for entry in entries:
        values, basis = months_by_entry[entry.id], None
        if entry.is_derived and entry.formula:
            cache_key = (entry.scope_code, entry.version_type)
            if cache_key not in by_category_cache:
                materials = months_by_category(db, entry.scope_code, entry.version_type, yyyymm)
                by_category_cache[cache_key] = scale_materials(materials, rate) if rate else materials
            values, basis = eval_row_formula(by_category_cache[cache_key], entry.formula)
        values17 = derived_17(values, basis, entry.formula) if entry.is_derived and entry.formula else None
        out.append(
            ExtraRowOut(
                lab_pk=entry.scope_code, version_type=entry.version_type, row_key=entry.category_code, label=entry.label,
                label_en=entry.label_en or "", yyyymm=yyyymm, anchor_key=entry.anchor_key, v=values,
                per=None if entry.is_derived else per_by_entry.get(entry.id),
                is_derived=entry.is_derived, formula=entry.formula, basis=basis, values=values17,
            )
        )
    return out


# ---------- 파생 행·열의 계산식 검증과 평가 ----------
# 행 수식은 계정을 "세로로" 묶는다 — operands가 계정 키 목록이고 월별로(같은 달끼리) 계산한다.
#   {"op": "div_elementwise", "operands": ["labor", "hc"]}  → 인건비 ÷ 인력 (= 인당인건비)
# 열 수식은 월을 "가로로" 묶는다 — months가 월 번호 목록이고 각 행마다 그 달들을 계산한다.
#   {"op": "sum_months", "months": [7, 8, 9]}               → 3분기 합계
#   {"op": "share_elementwise", "operands": ["labor"], "base": "tot"} → 인건비가 개발비(매출)에서 차지하는 비중(%)
ROW_FORMULA_OPS = ("sum_elementwise", "sub_elementwise", "mul_elementwise", "div_elementwise", "share_elementwise")
# 재료가 정확히 2개여야 하는 연산과, 오류 문장에 적어 줄 그 2개의 뜻.
TWO_OPERAND_ROW_OPS = {
    "sub_elementwise": "[피감수, 감수]", "mul_elementwise": "[피승수, 승수]",
    "div_elementwise": "[분자, 분모]",
}
# 열의 비중(share_months)은 "그 행의 고른 달 합 ÷ 기준 행의 같은 달 합 × 100"이다. 기준 행은 ④ 전체 계정 표에서는
# base(계정 키, 기본 개발비(매출)), 연구소별 표(①②③)에서는 그 표의 합계 줄이다.
COL_FORMULA_OPS = ("sum_months", "avg_months", "share_months")
SHARE_BASE_DEFAULT = "tot"
# 계산 열을 붙일 수 있는 연구소별 표(집계 ①②③). $ 표와 원화 표가 한 쌍이라 $ 쪽 키 하나로 적는다 —
# formula.table이 없으면 ④ 전체 계정 표의 열이다.
LAB_TABLE_PAIRS = {"t2u": "t2u", "t2k": "t2u", "t5u": "t5u", "t5": "t5u", "t6u": "t6u", "t6": "t6u",
                   "t7u": "t7u", "t7k": "t7u", "t3": "t3", "t4": "t3"}


def lab_table_scope(table: str) -> str:
    """연구소별 표의 계산 열이 사는 범위 키(extra_cols.scope_key). 같은 열 이름을 표마다 따로 쓸 수 있게 범위를 나눈다."""
    return f"{ALL_SCOPE}:{LAB_TABLE_PAIRS[table]}"


LAB_TABLE_SCOPES = frozenset(lab_table_scope(t) for t in LAB_TABLE_PAIRS)
# 연구소별 표의 계산 행 재료 중 "그 표의 합계 줄". 다른 재료는 표 줄의 key(연구소 코드 · 파트 pk)다.
LAB_ROW_TOTAL = "_total"

# 원시 행/열은 취합에서만, 파생 행/열은 집계에서만 지울 수 있다 — 추가한 화면에서만 치우게 해서
# 다른 단계 담당자가 남의 행을 모르고 지우는 걸 막는다. 단계 이름은 화면 상단 진행 표시의 짧은
# 이름(취합·집계·증감분석)과 같다. 단계는 브라우저 로컬 상태라 서버가 스스로 알 수 없고 호출부가
# 보내줘야 하므로, 이건 권한(authorization)이 아니라 실수 방지 장치다 — chat.py의 파생 행 차단과
# 같은 성격이다.
STEP_FOR_RAW, STEP_FOR_DERIVED = "취합", "집계"


def check_delete_step(step: str | None, is_derived: bool, what: str, confirmed: bool = False) -> None:
    """다른 단계에서 들어온 행·열을 지우려 하면 **한 번 묻는다**(막지 않는다).

    400으로 거부하면 지우려는 사람은 그 행이 어느 단계에서 들어왔는지 모른 채 "지워지지 않는다"만
    보게 된다 — 화면을 옮겨 다시 눌러야 한다는 걸 알아낼 방법이 없다. 그래서 409로 사유를
    돌려주고, 화면이 그대로 물어본 뒤 confirmed=true로 다시 부른다.
    """
    required = STEP_FOR_DERIVED if is_derived else STEP_FOR_RAW
    if step == required or confirmed:
        return
    kind = "계산으로 만든 파생" if is_derived else "업로드 또는 직접 입력으로 들어온"
    raise HTTPException(
        status_code=409,
        detail=(
            f"{kind} {what}입니다('{required}' 단계에서 들어왔습니다). "
            f"지우면 되돌릴 수 없습니다. 정말 지우시겠습니까?"
        ),
    )


def check_row_formula(formula: dict | None, lab_table: bool = False) -> dict:
    """파생 행의 계산식을 검증한다. 1차 범위는 '같은 연구소·버전·연월 안의 계정/행 참조'로 한정한다 —
    다른 연구소나 다른 연월을 섞는 수식은 참조 표현이 훨씬 복잡해져 아직 받지 않는다."""
    if not isinstance(formula, dict):
        raise HTTPException(status_code=400, detail="파생 행에는 formula(계산식)가 필요합니다.")
    op = formula.get("op")
    if op not in ROW_FORMULA_OPS:
        raise HTTPException(status_code=400, detail=f"알 수 없는 행 계산식 op: {op!r} ({' | '.join(ROW_FORMULA_OPS)})")
    operands = formula.get("operands")
    if not isinstance(operands, list) or not all(isinstance(k, str) and k for k in operands):
        raise HTTPException(status_code=400, detail="formula.operands는 계정 키 문자열 목록이어야 합니다.")
    if op == "share_elementwise":
        # 비중 = (operands 합) ÷ base × 100. 분기 · 연간은 기간 합끼리 다시 나눈다(period는 받지 않는다).
        base = formula.get("base") or (LAB_ROW_TOTAL if lab_table else SHARE_BASE_DEFAULT)
        if not isinstance(base, str) or not operands:
            raise HTTPException(status_code=400, detail="share_elementwise는 operands(1개 이상)와 base(기준 계정 키)가 필요합니다.")
        return {"op": op, "operands": operands, "base": base}
    if op in TWO_OPERAND_ROW_OPS and len(operands) != 2:
        raise HTTPException(
            status_code=400,
            detail=f"{op}는 operands가 정확히 2개({TWO_OPERAND_ROW_OPS[op]})여야 합니다.",
        )
    if op == "sum_elementwise" and len(operands) < 2:
        raise HTTPException(status_code=400, detail="sum_elementwise는 operands가 2개 이상이어야 합니다.")
    # 1Q~4Q · 연간을 월 결과의 합(sum)으로 낼지 평균(avg)으로 낼지 — 집계 [+ 행 추가]에서 고른다. 없으면 연산별 기본
    # (나누기는 구간 분자 합 ÷ 분모 합, 나머지는 합).
    period = formula.get("period")
    if period is not None and period not in ("sum", "avg"):
        raise HTTPException(status_code=400, detail="formula.period는 sum | avg만 쓸 수 있습니다.")
    return {"op": op, "operands": operands, **({"period": period} if period else {})}


def check_col_formula(formula: dict | None) -> dict:
    if not isinstance(formula, dict):
        raise HTTPException(status_code=400, detail="파생 열에는 formula(계산식)가 필요합니다.")
    op = formula.get("op")
    if op not in COL_FORMULA_OPS:
        raise HTTPException(status_code=400, detail=f"알 수 없는 열 계산식 op: {op!r} ({' | '.join(COL_FORMULA_OPS)})")
    months = formula.get("months")
    if not isinstance(months, list) or not months or not all(isinstance(m, int) and 1 <= m <= 12 for m in months):
        raise HTTPException(status_code=400, detail="formula.months는 1~12 사이 월 번호 목록이어야 합니다.")
    out = {"op": op, "months": months}
    table = formula.get("table")
    if table is not None:
        if table not in LAB_TABLE_PAIRS:
            raise HTTPException(
                status_code=400,
                detail=f"formula.table은 연구소별 표 키({' | '.join(sorted(set(LAB_TABLE_PAIRS)))})여야 합니다. ④ 전체 계정 표의 열이면 비워 두세요.",
            )
        out["table"] = LAB_TABLE_PAIRS[table]
    elif op == "share_months":
        base = formula.get("base") or SHARE_BASE_DEFAULT
        if not isinstance(base, str):
            raise HTTPException(status_code=400, detail="formula.base는 기준 행의 계정 키여야 합니다.")
        out["base"] = base
    return out


def eval_col_formula(formula: dict, row_months: list[float]) -> tuple[float, dict]:
    """파생 열의 계산식을 한 행의 월별 값에 적용해 (칸 값, 근거)를 돌려준다."""
    op, months = formula["op"], formula["months"]
    if op == "share_months":
        # 비중은 기준 행이 있어야 나온다 — 한 행의 월 값만 받는 이 자리에서는 낼 수 없다(집계표가 계산한다).
        return 0.0, {"text": "비중 — 집계표에서 계산", "op": op, "months": [], "result": None}
    picked = [(m, round(row_months[m - 1], 4) if m - 1 < len(row_months) else 0.0) for m in months]
    total = round(sum(v for _, v in picked), 4)
    value = total if op == "sum_months" else round(total / len(picked), 4)
    return value, {
        "text": f"{'+'.join(f'{m}월' for m in months)}{'' if op == 'sum_months' else ' 평균'}",
        "op": op,
        "months": [{"month": m, "value": v} for m, v in picked],
        "result": value,
    }


# 챗봇으로 추가 행을 만들 때, 그 이름이 이미 있는 행과 겹치면 막는다 (TC-016).
#
# 왜 필요한가: "인건비 행 추가해줘"는 보통 "인건비 **아래에** 하위 항목을 넣어 달라"는 뜻이지
# "인건비라는 행을 또 만들어 달라"가 아니다. 그런데 row_key만 다르면 서버는 그대로 만들어 주고,
# 집계표에는 '인건비'가 두 줄로 나온다. 한 줄만 보고 "이 연구소 인건비는 이만큼"으로 읽으면 틀린다
# (row_match.py가 애초에 해결하려던 문제와 같은 모양이다 — 같은 이름이 두 줄로 쪼개지는 것).
#
# 화면 경로(source="screen")에는 걸지 않는다 — ExtraRowIn.source 주석에 이유를 적어 뒀다.
def block_duplicate_label(db: Session, body: ExtraRowIn, existing: CostEntry | None) -> None:
    norm = row_match.normalize(body.label)
    if not norm:
        return
    # ① 고정 계정과 같은 이름인가(한글명·영문명 양쪽으로 본다 — 파일은 영문으로 온다).
    for key, label in CATEGORY_LABELS.items():
        if norm in (row_match.normalize(label), row_match.normalize(CATEGORY_LABELS_EN.get(key, ""))):
            raise HTTPException(
                status_code=400,
                detail=(
                    f"도구 실행 실패: '{body.label}'은 이미 계정 목록에 있는 행이다"
                    f"({label}). 같은 이름의 행을 또 만들면 집계표에 두 줄로 나와서, 한 줄만 보고 "
                    "읽으면 금액이 틀린다. 재시도하지 말고 사용자에게 무엇을 원하는지 먼저 물어라 — "
                    f"'{label}' 아래에 하위 항목을 넣으려는 것이면 그 하위 항목의 이름을 받아서 "
                    f"anchor_key='{key}'로 추가하고, 그 계정 금액을 고치려는 것이면 "
                    "upsert_cost_entry를 쓴다."
                ),
            )
    # ② 그 연구소·버전·연월에 이미 쓰이는 추가 행과 같은 이름인가(자기 자신은 뺀다).
    dup = next(
        (
            e
            for e in db.scalars(
                select(CostEntry).where(
                    CostEntry.account_key == ACCOUNT_KEY,
                    CostEntry.scope_code == body.lab_pk,
                    CostEntry.version_type == body.version_type,
                    CostEntry.yyyymm == body.yyyymm,
                    CostEntry.label.is_not(None),
                    CostEntry.category_code != body.row_key,
                )
            )
            if row_match.normalize(e.label or "") == norm
        ),
        None,
    )
    if dup is not None:
        raise HTTPException(
            status_code=400,
            detail=(
                f"도구 실행 실패: '{body.label}' 행은 이미 있다(row_key '{dup.category_code}'). "
                "같은 이름으로 또 만들면 집계표에 두 줄로 나온다. 재시도하지 말고, 그 행의 금액을 "
                "고치려는 것인지 아니면 다른 이름의 새 행을 원하는지 사용자에게 물어라 — 이미 있는 "
                f"행을 옮기려는 것이면 같은 row_key('{dup.category_code}')로 v 없이 호출하면 된다."
            ),
        )
