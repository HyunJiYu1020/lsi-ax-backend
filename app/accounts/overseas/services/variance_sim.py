"""증감분석 시뮬레이션 — 버전 두 개(A · B)와 각자의 기간을 골라 A − B를 본다(분석 › 시뮬레이션).

계산은 증감분석과 같은 함수(variance_cells)를 쓰고, 비교 기준 해석(resolve_bases)은 빠른 선택에서만 쓴다.
환율은 각 버전 자기 환율이다. 경영계획이 끼면 증감분석 규칙(versions.fx_specs)을 따른다.

- 기간: A · B가 따로다. '전 기간'(all)이면 같은 기간끼리 연간 · 반기 · 분기 · 월을 모두 보고, 하나를 고르면 그 기간만
  본다(sel). 두 기간은 개월 수가 같아야 하고, 같은 순서 달끼리 짝을 짓는다(3Q vs 2Q → 7월↔4월 …).
- 표시 통화(cm): krw(원화) · usd(달러) · loc(연구소 현지통화). 식은 variance.fx_amounts.
- 시나리오: A · B를 각각 최종 대신 고른 시나리오로 읽는다(같은 버전의 두 시나리오도 비교할 수 있게 쪽마다 따로 읽는다).
- 빠른 선택: "A 기준으로 B와 기간을 어떻게 고르는가"(패턴). 기본 다섯 개는 BUILTIN_PATTERNS, 추가한 것은 DB.
"""

import re
from dataclasses import dataclass
from datetime import date

from fastapi import HTTPException
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.accounts.overseas.cost_groups import AGGREGATE_ROWS, CATEGORY_LABELS
from app.accounts.overseas.schemas import (
    VarianceSimApplied,
    VarianceSimBasisRow,
    VarianceSimCell,
    VarianceSimCheck,
    VarianceSimHasData,
    VarianceSimInferred,
    VarianceSimLabRow,
    VarianceSimPatternIn,
    VarianceSimPatternOut,
    VarianceSimPeriod,
    VarianceSimResult,
    VarianceSimRow,
    VarianceSimSide,
)
from app.accounts.overseas.services.aggregate import CP_PK, extra_row_months
from app.accounts.overseas.services.cp_basis import CpBasis, cp_basis
from app.accounts.overseas.services.fxcalc import rate_arrays
from app.accounts.overseas.services.labs import ACCOUNT_KEY
from app.accounts.overseas.services.variance import (
    DETAIL_PERIOD_IX,
    _extra_rows_at,
    _non_labor_keys,
    side_usd,
    variance_cells,
)
from app.accounts.overseas.services.versions import (
    VERSION_TYPE_LABELS,
    active_labs,
    check_version_type_with_plan,
    load_basis,
    resolve_bases,
    scope_pks,
    ym_label,
)
from app.db.session import SCENARIO_PICK
from app.shared.core.periods import ym_month, ym_year
from app.shared.core.values import n
from app.shared.models.common import CostEntry, is_scenario_code
from app.shared.models.generic import VarianceSimPattern
from app.shared.models.plan import ManagementPlanEntry

CURRENCY_MODES = ("krw", "usd", "loc")

# '전 기간'일 때 표에 펼치는 기간(화면 순서).
ALL_PERIODS: tuple[tuple[str, str], ...] = (
    ("y", "연간 (1~12월)"), ("h1", "상반기"), ("h2", "하반기"),
    ("q1", "1Q"), ("q2", "2Q"), ("q3", "3Q"), ("q4", "4Q"),
    *((f"m{m}", f"{m}월") for m in range(1, 13)),
)

_RANGE = re.compile(r"^r:(\d{1,2})-(\d{1,2})$")

# 증감사유 초안: 한 줄을 쓸지 가르는 금액(원). 달러 · 현지통화 표는 이 금액을 그 통화로 바꿔 쓴다.
MIN_AMOUNT_KRW = 5_000_000.0
# 인건비外 줄에 적는 계정 수
TOP_CATEGORIES = 3

B_REL_LABELS = {"same": "같은 버전", "prev": "전실행", "prior": "전년 실적", "plan": "경영계획"}
PERIOD_REL_LABELS = {
    "cur": "당월", "pm": "전월", "cq": "당분기", "pq": "전분기", "ytd": "1~당월 누적", "y": "연간", "all": "전 기간",
}
# 기본 빠른 선택(지우거나 고칠 수 없다).
BUILTIN_PATTERNS: tuple[tuple[str, str, str, str, str], ...] = (
    ("mom", "전월비", "same", "cur", "pm"),
    ("qoq", "전분기비", "same", "cq", "pq"),
    ("yoy", "전년 동기비", "prior", "ytd", "ytd"),
    ("exe", "전실행比", "prev", "all", "all"),
    ("plan", "경영계획比", "plan", "all", "all"),
)


# ---------- 기간 ----------

def period_ix(key: str) -> tuple[int, ...]:
    """기간 키 → 월 인덱스(0=1월). y · h1~h2 · q1~q4 · m1~m12 · r:<시작월>-<끝월>(구간)."""
    if key in DETAIL_PERIOD_IX:
        return DETAIL_PERIOD_IX[key]
    m = _RANGE.match(key or "")
    if m:
        a, b = int(m.group(1)), int(m.group(2))
        if 1 <= a <= 12 and 1 <= b <= 12:
            return tuple(range(min(a, b) - 1, max(a, b)))
    raise HTTPException(400, f"기간은 all | y | h1~h2 | q1~q4 | m1~m12 | r:<월>-<월>만 쓸 수 있다: {key!r}")


def period_name(key: str) -> str:
    """"전 기간" · "연간" · "상반기" · "3Q" · "9월" · "1~9월"."""
    if key == "all":
        return "전 기간"
    if key == "y":
        return "연간"
    if key in ("h1", "h2"):
        return "상반기" if key == "h1" else "하반기"
    if re.fullmatch(r"q[1-4]", key):
        return f"{key[1]}Q"
    if re.fullmatch(r"m\d{1,2}", key):
        return f"{key[1:]}월"
    m = _RANGE.match(key)
    if m:
        a, b = sorted((int(m.group(1)), int(m.group(2))))
        return f"{a}~{b}월"
    return key


def _norm_period(key: str) -> str:
    """구간은 작은 달이 앞에 오게 적는다(r:9-1 → r:1-9). 한 달짜리 구간은 그 달(m9)이다."""
    m = _RANGE.match(key or "")
    if not m:
        return key
    a, b = sorted((int(m.group(1)), int(m.group(2))))
    return f"m{a}" if a == b else f"r:{a}-{b}"


def resolve_periods(a_period: str, b_period: str | None) -> tuple[str, str, list[VarianceSimPeriod]]:
    """(A 기간, B 기간, 표의 기간 목록). A가 '전 기간'이면 B도 '전 기간'이고, B가 비거나 '전 기간'이면 A와 같다."""
    a_period = _norm_period(a_period or "all")
    if a_period == "all":
        return "all", "all", [
            VarianceSimPeriod(key=k, label=label, a_months=[j + 1 for j in period_ix(k)], b_months=[j + 1 for j in period_ix(k)])
            for k, label in ALL_PERIODS
        ]
    b_period = _norm_period(b_period or "all")
    if b_period == "all":
        b_period = a_period
    ia, ib = period_ix(a_period), period_ix(b_period)
    if len(ia) != len(ib):
        raise HTTPException(
            400,
            f"A 기간({period_name(a_period)}, {len(ia)}개월)과 B 기간({period_name(b_period)}, {len(ib)}개월)의 "
            "개월 수가 다릅니다. 개월 수를 맞춰 주세요 (예 : 3Q vs 2Q, 1~9월 vs 1~9월).",
        )
    label = period_name(a_period) if a_period == b_period else f"A {period_name(a_period)} vs B {period_name(b_period)}"
    return a_period, b_period, [
        VarianceSimPeriod(key="sel", label=label, a_months=[j + 1 for j in ia], b_months=[j + 1 for j in ib])
    ]


# ---------- 버전 한 쪽 ----------

def side_label(year: int, month: int, version_type: str, version_code: str) -> str:
    """"26.09 속보" · "'27 경영계획 P02" — 화면 verLabel과 같은 모양."""
    if version_type == "plan":
        return f"'{year % 100:02d} {VERSION_TYPE_LABELS['plan']} {version_code}".rstrip()
    return ym_label(year, month, version_type)


def check_side(name: str, ym: int, version_type: str, version_code: str | None) -> tuple:
    """한 쪽 버전을 (연, 월, 종류, 차수)로. ym은 편성 기준연월(YYYYMM)이고, 경영계획은 달이 없어
    연도 자리만 쓴다(화면은 YYYY01로 보낸다)."""
    check_version_type_with_plan(version_type)
    year, month = ym_year(ym), ym_month(ym)
    if version_type == "plan":
        if not version_code:
            raise HTTPException(400, f"버전 {name}가 경영계획이면 차수({name.lower()}_version_code)를 같이 줘야 한다.")
        return (year, 0, "plan", version_code)
    if not 1 <= month <= 12:
        raise HTTPException(400, f"버전 {name}의 연월(yyyymm)은 월 자리가 01~12여야 한다.")
    return (year, month, version_type, "")


def _check_sc(sc: str | None) -> str | None:
    if sc and not is_scenario_code(sc):
        raise HTTPException(400, f"시나리오 코드가 올바르지 않습니다: {sc}")
    return sc or None


def _slot_month(db: Session, spec: tuple, other: tuple) -> tuple[int, int]:
    """기준정보 · 추가 행 · 환율을 읽을 (연, 월). 속보 · 실적은 그 버전의 달이다.

    경영계획은 달이 없다 — 상대가 속보 · 실적이면 그 (연, 월)을 빌리고, 둘 다 경영계획이면
    **적용 환율이 실제로 있는** 가장 최근 속보 달을 쓴다.
    """
    year, month, version_type, _ = spec
    if version_type != "plan":
        return year, month
    if other[2] != "plan":
        return other[0], other[1]
    return _latest_forecast_with_rates(db)


def _latest_forecast_with_rates(db: Session) -> tuple[int, int]:
    yms = db.scalars(
        select(CostEntry.yyyymm).where(
            CostEntry.account_key == ACCOUNT_KEY, CostEntry.version_type == "forecast"
        ).distinct().order_by(CostEntry.yyyymm.desc()).limit(24)
    ).all()
    for ym in yms:
        try:
            rate_arrays(db, ym_year(ym), ym_month(ym), "forecast", set(), tuple(range(12)))
        except HTTPException:
            continue
        return ym_year(ym), ym_month(ym)
    raise HTTPException(
        404, "환율이 등록된 속보 달이 없어 경영계획끼리 비교할 환율 기준을 정할 수 없다 — 기준정보 › 환율을 먼저 넣어야 한다."
    )


def _read_side(db: Session, load: tuple, sc: str | None, lab_pks: set[str], slot_ym: int):
    """한 쪽 버전의 값과 추가 행. sc를 주면 그 버전만 최종 대신 그 시나리오로 읽는다 — 쪽마다 따로 걸어야
    같은 버전의 두 시나리오(A = 원본, B = SV01)를 맞댈 수 있다."""
    pick = (ACCOUNT_KEY, load[0] * 100 + load[1], load[2], sc) if sc and load[2] in ("forecast", "actual") else None
    if pick:
        db.info[SCENARIO_PICK] = [pick]
    try:
        data = load_basis(db, load, lab_pks)
        rows = [] if load[2] == "plan" else _extra_rows_at(db, load, slot_ym)
    finally:
        if pick:
            db.info.pop(SCENARIO_PICK, None)
    return data, rows


@dataclass
class _Sim:
    labs: dict
    pks: list[str]
    cur_d: dict
    base_d: dict
    cur_extras: dict
    base_extras: dict
    cur_fx: tuple
    base_fx: tuple
    has_a: bool
    has_b: bool
    cp: CpBasis


def _setup(db: Session, a: tuple, b: tuple, a_sc: str | None, b_sc: str | None) -> _Sim:
    """증감분석의 _variance_setup과 같은 준비물. 데이터가 없는 쪽이 있어도 404로 멈추지 않고 "0으로 비교된다"고 알린다."""
    a_year, a_month = _slot_month(db, a, b)
    b_year, b_month = _slot_month(db, b, a)
    # 기준정보(통화 등)는 A 버전 시점 값이다.
    labs = active_labs(db, a_year * 100 + a_month)
    lab_pks = set(labs)
    a_load = (a[0], a_month, a[2], a[3])
    b_load = (b[0], b_month, b[2], b[3])
    cur_d, cur_rows = _read_side(db, a_load, a_sc, lab_pks, a_year * 100 + a_month)
    base_d, base_rows = _read_side(db, b_load, b_sc, lab_pks, b_year * 100 + b_month)
    cur_extras, base_extras = extra_row_months(cur_rows), extra_row_months(base_rows)
    # 각 버전은 자기 환율로 환산한다(경영계획은 경영 환율). 값이 없는 쪽은 다른 쪽 환율을 넣어 둔다(환율이 없다고 멈추지 않게).
    cur_fx, base_fx = (a[0], a[1], a[2]), (b[0], b[1], b[2])
    has_a, has_b = bool(cur_d or cur_extras), bool(base_d or base_extras)
    if not has_b:
        base_fx = cur_fx
    elif not has_a:
        cur_fx = base_fx
    cp = cp_basis(
        db, a, b, bool(cur_d.get(CP_PK)), bool(base_d.get(CP_PK)),
        a_year * 100 + a_month, b_year * 100 + b_month, side_label(*a), side_label(*b),
    )
    return _Sim(labs, sorted(labs), cur_d, base_d, cur_extras, base_extras, cur_fx, base_fx, has_a, has_b, cp)


def _lab_currency(st: _Sim, pks: list[str]) -> str:
    """계산에 쓰는 통화. 계약 금액으로 보는 CP는 계약 통화인 USD다."""
    if any(st.cp.applies(pk, "tot") for pk in pks):
        return "USD"
    return next((st.labs[pk].currency for pk in pks if st.labs[pk].currency), "") or "USD"


def _local_code(st: _Sim, pks: list[str]) -> str | None:
    cur = _lab_currency(st, pks)
    return None if cur == "USD" else cur


# ---------- 칸 ----------

_CELL_FIELDS = tuple(VarianceSimCell.model_fields)


def _lab_cell(tot: dict, lab: dict, cm: str, mixed: bool) -> VarianceSimCell:
    if mixed:
        return VarianceSimCell(**{f: None for f in _CELL_FIELDS})
    ot, lab_ot = tot["fx_outside"], lab["fx_outside"]
    cell = dict(
        base=tot["base"], cur=tot["cur"], diff=tot["cur"] - tot["base"],
        fx_outside=ot, labor_outside=lab_ot, non_labor_outside=ot - lab_ot,
    )
    if cm == "loc":
        cell.update(fx=None, fx_local=None, fx_usd=None, fx_outside_usd_basis=None,
                    labor_outside_usd_basis=None, non_labor_outside_usd_basis=None)
    else:
        ot2, lab2 = ot + tot["fx_local"], lab_ot + lab["fx_local"]
        cell.update(fx=tot["fx_local"] + tot["fx_usd"], fx_local=tot["fx_local"], fx_usd=tot["fx_usd"],
                    fx_outside_usd_basis=ot2, labor_outside_usd_basis=lab2, non_labor_outside_usd_basis=ot2 - lab2)
    return VarianceSimCell(**cell)


def _detail_rows(cells: dict, cm: str, mixed: bool) -> list[VarianceSimRow]:
    rows: list[VarianceSimRow] = []
    for key, _level, unit, _memo in AGGREGATE_ROWS:
        if unit == "pct" or key not in cells:
            continue
        c = cells[key]
        if unit == "hc":
            rows.append(VarianceSimRow(category_key=key, unit="hc", cur=c["cur"], base=c["base"], diff=c["cur"] - c["base"],
                                       fx_local=None, fx_usd=None, fx_outside=None, fx_outside_usd_basis=None))
        elif mixed:
            rows.append(VarianceSimRow(category_key=key, cur=None, base=None, diff=None, fx_local=None, fx_usd=None,
                                       fx_outside=None, fx_outside_usd_basis=None))
        elif cm == "loc":
            rows.append(VarianceSimRow(category_key=key, cur=c["cur"], base=c["base"], diff=c["cur"] - c["base"],
                                       fx_local=None, fx_usd=None, fx_outside=c["fx_outside"], fx_outside_usd_basis=None))
        else:
            rows.append(VarianceSimRow(category_key=key, cur=c["cur"], base=c["base"], diff=c["cur"] - c["base"],
                                       fx_local=c["fx_local"], fx_usd=c["fx_usd"], fx_outside=c["fx_outside"],
                                       fx_outside_usd_basis=c["fx_outside"] + c["fx_local"]))
    return rows


# ---------- 증감사유 초안 (규칙 문장, 저장하지 않는다) ----------

def _avg_pos(values) -> float:
    xs = [v for v in values if v and v > 0]
    return sum(xs) / len(xs) if xs else 0.0


def _rng(months: list[int]) -> str:
    if not months:
        return ""
    if len(months) == 12 and months[0] == 1:
        return "1~12월"
    if len(months) == 1:
        return f"{months[0]}월"
    return f"{months[0]}~{months[-1]}월"


def _num_txt(x: float, decimals: int) -> str:
    """en-US 천 단위 표기, 소수 자리 최대 decimals(끝의 0은 뗀다)."""
    s = f"{x:,.{decimals}f}"
    return s.rstrip("0").rstrip(".") if decimals and "." in s else s


class _Fmt:
    """표시 통화에 맞춘 금액 문구. 원화는 억, 달러 · 현지통화는 K(저장값 ÷ 1000)."""

    def __init__(self, cm: str, cu: str):
        self.cm, self.cu = cm, cu

    def __call__(self, v: float | None) -> str:
        v = v or 0.0
        if self.cm == "krw":
            if abs(v) < MIN_AMOUNT_KRW:
                return "0억"
            return ("" if v > 0 else "△") + f"{abs(v) / 1e8:.1f}억" + (" ↑" if v > 0 else "")
        unit = "K$" if self.cm == "usd" else f"K {self.cu}"
        k = v / 1000
        if abs(k) < 0.05:
            return "0" + unit
        return ("" if v > 0 else "△") + _num_txt(abs(k), 1) + unit + (" ↑" if v > 0 else "")


def _reason_draft(
    st: _Sim, pks: list[str], cells: dict, cm: str, ia: tuple, ib: tuple, rc: dict, rb: dict,
) -> str:
    cu = _lab_currency(st, pks)
    lc = _local_code(st, pks)
    f = _Fmt(cm, cu)
    usd_a = [rc["USD"][j] for j in ia]
    loc_a = [(rc.get(lc) or [0.0] * 12)[j] for j in ia] if lc else []
    if cm == "krw":
        threshold = MIN_AMOUNT_KRW
    else:
        threshold = MIN_AMOUNT_KRW / (_avg_pos(usd_a) or 1300.0)
        if cm == "loc":
            threshold *= (_avg_pos(loc_a) or 1.0) if lc else 1.0

    def block(lines: list[str]) -> str:
        return "[증감사유 초안]\n" + "\n".join("· " + x for x in lines)

    # 계약 금액은 분기 말에만 있다 — 0인 달을 "데이터 없음"으로 읽지 않게 CP는 올라온 값이 있나로 본다.
    contract = any(st.cp.applies(pk, "tot") for pk in pks)

    def empty(side: str, ix: tuple) -> bool:
        if contract:
            return not (st.cur_d if side == "cur" else st.base_d).get(CP_PK)
        return not any(side_usd(st, side, pks, "tot", j) for j in ix)

    if empty("cur", ia):
        return block(["A에 이 연구소 데이터가 없습니다"])
    if empty("base", ib):
        return block(["B에 이 연구소 데이터가 없습니다"])

    t, lb = cells["tot"], cells["labor"]
    d = t["cur"] - t["base"]
    fx = t["fx_local"] + t["fx_usd"]
    if abs(d) < threshold and abs(fx) < threshold:
        return block(["변동 없음"])
    out = [
        f"전체 {f(d)} (현지통화 기준, 환차 없음)" if cm == "loc"
        else f"전체 {f(d)} = 환차{'(현지→$)' if cm == 'usd' else ''} {f(fx)} + 환차外 {f(t['fx_outside'])}"
    ]

    # 인건비: 인원 효과 · 인당 단가 효과
    cu2 = cu if lc else "$"

    def labor_local(side, rates, ix):
        total = 0.0
        for j in ix:
            usd = side_usd(st, side, pks, "labor", j)
            lr = (rates.get(lc) or [0.0] * 12)[j] if lc else 0.0
            total += usd * (lr if lr > 0 else 1.0)
        return total

    l1, l0 = labor_local("cur", rc, ia), labor_local("base", rb, ib)
    h1, h0 = cells["hc"]["cur"], cells["hc"]["base"]
    if abs(lb["fx_outside"]) >= threshold and h0 > 0 and h1 > 0:
        n_a, n_b = len(ia), len(ib)
        p0, p1 = l0 / h0, l1 / h1
        e_h, e_u = (h1 - h0) * p0, h1 * (p1 - p0)
        k = lb["fx_outside"] / (l1 - l0) if (l1 - l0) else 0.0
        dh = h1 - h0
        pr = ((p1 / n_a) / (p0 / n_b) - 1) * 100 if p0 else 0.0

        def mo(x: float) -> str:
            return ("$" if cu2 == "$" else cu2 + " ") + _num_txt(x / 1000, 0) + "K"

        hc_txt = "변동 없음" if abs(dh) < 0.05 else ("" if dh > 0 else "△") + f"{abs(dh):.1f}명" + (" ↑" if dh > 0 else "")
        line = (
            f"인건비 {f(lb['fx_outside'])}: 인원 {h0:.1f}→{h1:.1f}명({hc_txt}) 영향 {f(e_h * k)}, "
            f"인당 월 인건비 {mo(p0 / n_b)}→{mo(p1 / n_a)}({'' if pr >= 0 else '△'}{abs(pr):.1f}%{' ↑' if pr >= 0 else ''}) "
            f"영향 {f(e_u * k)}"
        )
        if max(abs(e_h * k), abs(e_u * k)) >= threshold:
            cause = (
                "주로 인원 " + ("증가" if dh > 0 else "감소") + " 영향" if abs(e_h) > abs(e_u)
                else "주로 인당 단가 " + ("상승" if pr >= 0 else "하락") + " 영향"
            )
            line += " → " + cause + (f" (현지통화 {cu} 기준)" if lc and cm != "loc" else "")
        out.append(line)

    # 인건비外: 변동이 큰 계정 상위 몇 개
    non = t["fx_outside"] - lb["fx_outside"]
    if abs(non) >= threshold:
        big = sorted(
            ((key, cells[key]["fx_outside"]) for key in _non_labor_keys()
             if key in cells and key != "labor" and abs(cells[key]["fx_outside"]) >= threshold),
            key=lambda x: -abs(x[1]),
        )[:TOP_CATEGORIES]
        named = ", ".join(f"{CATEGORY_LABELS.get(key, key).replace('(', '').replace(')', '')} {f(v)}" for key, v in big)
        out.append(f"인건비外 {f(non)}" + (f": {named}" if named else ""))

    # 환차: 적용 환율이 얼마에서 얼마로
    if cm != "loc" and abs(fx) >= threshold:
        pairs = [
            (ja + 1, jb + 1, rc["USD"][ja], rb["USD"][jb],
             (rc.get(lc) or [0.0] * 12)[ja] if lc else 0.0, (rb.get(lc) or [0.0] * 12)[jb] if lc else 0.0)
            for ja, jb in zip(ia, ib)
        ]
        same = all(p[0] == p[1] for p in pairs)

        def lbl(ps):
            if same:
                return _rng([p[0] for p in ps])
            return f"A {_rng([p[0] for p in ps])} vs B {_rng([p[1] for p in ps])}"

        def avg(ps, i):
            return sum(p[i] for p in ps) / len(ps)

        s = ""
        if cm == "krw":
            ps = [p for p in pairs if abs(p[2] - p[3]) >= 0.5]
            s = (f" ({lbl(ps)} 평균 적용 환율 {_num_txt(avg(ps, 3), 0)}→{_num_txt(avg(ps, 2), 0)}원/$)"
                 if ps else " (적용 환율 변동 없음)")
        sl = ""
        if lc and abs(t["fx_local"]) >= threshold:
            ps = [p for p in pairs if abs(p[4] - p[5]) >= 0.0005]
            if ps:
                sl = f" ({lbl(ps)} 평균 {cu}/$ {avg(ps, 5):.2f}→{avg(ps, 4):.2f})"
        if cm == "usd":
            out.append(f"환차(현지→$) {f(t['fx_local'])}" + (sl or " (현지/$ 변동 없음)"))
        else:
            out.append(
                f"환차 {f(fx)}{s}"
                + (f", 현지통화({cu})→$ {f(t['fx_local'])}{sl}" if abs(t["fx_local"]) >= threshold else "")
            )
    return block(out)


# ---------- 계산 ----------

def compute_variance_sim(
    db: Session,
    a_yyyymm: int, a_version_type: str, a_version_code: str | None,
    b_yyyymm: int, b_version_type: str, b_version_code: str | None,
    lab_scope: str = "ALL",
    a_period: str = "all", b_period: str | None = None,
    cm: str = "krw",
    a_sc: str | None = None, b_sc: str | None = None,
    with_basis: bool = False,
) -> VarianceSimResult:
    """연구소별 요약(기간 × 연구소) + lab_scope의 계정별 상세(기간 × 계정)."""
    if cm not in CURRENCY_MODES:
        raise HTTPException(400, "표시 통화(cm)는 krw | usd | loc만 쓸 수 있다.")
    a = check_side("A", a_yyyymm, a_version_type, a_version_code)
    b = check_side("B", b_yyyymm, b_version_type, b_version_code)
    a_sc, b_sc = _check_sc(a_sc), _check_sc(b_sc)
    pa, pb, plist = resolve_periods(a_period, b_period)
    if a == b and pa == pb and (a_sc or "") == (b_sc or ""):
        raise HTTPException(400, "A와 B가 같습니다. 버전이나 기간을 다르게 고르세요.")
    st = _setup(db, a, b, a_sc, b_sc)
    detail_pks = scope_pks(st.labs, lab_scope)
    local_curs = {lab.currency for lab in st.labs.values() if lab.currency and lab.currency != "USD"}

    fx_cache: dict = {}
    rates: dict[str, tuple[dict, dict, tuple, tuple]] = {}
    for p in plist:
        ia, ib = tuple(m - 1 for m in p.a_months), tuple(m - 1 for m in p.b_months)
        rc = rate_arrays(db, *st.cur_fx, local_curs, ia, cache=fx_cache)
        rb = rate_arrays(db, *st.base_fx, local_curs, ib, cache=fx_cache)
        rates[p.key] = (rc, rb, ia, ib)

    def cells_for(pks: list[str], key: str) -> dict:
        rc, rb, ia, ib = rates[key]
        return variance_cells(
            db, st.labs, pks, st.cur_d, st.base_d, ia, st.cur_fx, st.base_fx, True,
            st.cur_extras, st.base_extras, (rc, rb), base_ix=ib, cm=cm, cp=st.cp,
        )

    def mixed(pks: list[str]) -> bool:
        return cm == "loc" and len({_lab_currency(st, [pk]) for pk in pks}) > 1

    def shown_currency(pks: list[str]) -> str:
        """통화 칸. 현지통화 표에서 CP는 계약 금액($)이라 그렇게 적고, 나머지 표는 연구소 통화 그대로다."""
        if any(st.cp.applies(pk, "tot") for pk in pks):
            return "USD (계약)" if cm == "loc" else next((st.labs[pk].currency for pk in pks if st.labs[pk].currency), "USD")
        return _lab_currency(st, pks)

    # 연구소별 요약: 맨 위 "전체 연구소" + 연구소(파트를 합친 연구소 단위).
    by_code: dict[str, list[str]] = {}
    names: dict[str, str] = {}
    for pk in st.pks:
        lab = st.labs[pk]
        by_code.setdefault(lab.lab_code, []).append(pk)
        names.setdefault(lab.lab_code, lab.lab_name)
    groups = [("ALL", "전체 연구소", list(st.pks), True)] + [
        (code, names[code], gpks, False)
        for code, gpks in sorted(by_code.items(), key=lambda kv: (st.labs[kv[1][0]].sort_order, kv[0]))
    ]
    # 사유 초안 · 계산 근거는 기간 하나를 골랐으면 그 기간, 전 기간이면 연간 기준이다.
    rkey = plist[0].key if pa != "all" else "y"
    lab_rows: list[VarianceSimLabRow] = []
    checks: list[VarianceSimCheck] = []
    for code, name, gpks, is_total in groups:
        mix = mixed(gpks)
        cells: dict[str, VarianceSimCell] = {}
        draft = ""
        for p in plist:
            c = cells_for(gpks, p.key)
            cells[p.key] = _lab_cell(c["tot"], c["labor"], cm, mix)
            if p.key == rkey:
                rc, rb, ia, ib = rates[p.key]
                if not is_total:
                    draft = _reason_draft(st, gpks, c, cm, ia, ib, rc, rb)
                if with_basis and not mix:
                    for part, pick in (("계", lambda f: c["tot"][f]), ("인건비", lambda f: c["labor"][f]),
                                       ("인건비外", lambda f: c["tot"][f] - c["labor"][f])):
                        diff = pick("cur") - pick("base")
                        checks.append(VarianceSimCheck(
                            lab_code=code, part=part, diff=diff,
                            fx_local=None if cm == "loc" else pick("fx_local"),
                            fx_usd=None if cm == "loc" else pick("fx_usd"),
                            fx_outside=pick("fx_outside"),
                        ))
        lab_rows.append(VarianceSimLabRow(
            lab_code=code, lab_name=name, is_total=is_total,
            currency="" if is_total else shown_currency(gpks), cells=cells, reason_draft=draft,
        ))

    # 계정별 상세: 고른 연구소(또는 전체).
    dmix = mixed(detail_pks)
    periods = {p.key: _detail_rows(cells_for(detail_pks, p.key), cm, dmix) for p in plist}

    basis: list[VarianceSimBasisRow] = []
    if with_basis:
        rc, rb, ia, ib = rates[rkey]
        for code, name, gpks, is_total in groups:
            if is_total:
                continue
            lc, cur = _local_code(st, gpks), _lab_currency(st, gpks)
            for part in ("인건비", "인건비外"):
                for ja, jb in zip(ia, ib):
                    def usd(side, j):
                        labor = side_usd(st, side, gpks, "labor", j)
                        return labor if part == "인건비" else side_usd(st, side, gpks, "tot", j) - labor
                    la = (rc.get(lc) or [0.0] * 12)[ja] if lc else 0.0
                    lb = (rb.get(lc) or [0.0] * 12)[jb] if lc else 0.0
                    if not (la > 0 and lb > 0):
                        la = lb = 1.0
                    basis.append(VarianceSimBasisRow(
                        lab_code=code, lab_name=name, currency=cur, part=part, a_month=ja + 1, b_month=jb + 1,
                        a_usd=usd("cur", ja), b_usd=usd("base", jb),
                        a_krw_rate=rc["USD"][ja], b_krw_rate=rb["USD"][jb], a_loc_rate=la, b_loc_rate=lb,
                    ))

    def side(spec: tuple, has: bool) -> VarianceSimSide:
        year, month, version_type, version_code = spec
        plan = version_type == "plan"
        return VarianceSimSide(
            yyyymm=0 if plan else year * 100 + month, year=year if plan else 0, version_type=version_type,
            version_code=version_code, label=side_label(year, month, version_type, version_code), has_data=has,
        )

    note = {
        "krw": "증감 = A − B. 각 버전은 자기 버전의 적용 환율로 원화 환산했다(경영계획은 경영 환율). 금액 단위는 원이다.",
        "usd": "증감 = A − B = 환차(현지→$) + 환차外. 금액 단위는 $다.",
        "loc": "증감 = A − B (연구소 현지통화, 환차 없음). 통화가 섞이는 합계는 비운다. 금액 단위는 현지통화다.",
    }[cm]
    if st.cp.note:
        note += " " + st.cp.note + ("." if st.cp.contract else "")
    return VarianceSimResult(
        a=side(a, st.has_a), b=side(b, st.has_b), cm=cm, a_period=pa, b_period=pb, period_list=plist,
        lab_scope=(lab_scope or "ALL"), labs=lab_rows, periods=periods, basis=basis, checks=checks, note=note,
        cp_contract=st.cp.contract, cp_note=st.cp.note,
    )


# ---------- 데이터 있는 버전 ----------

def versions_with_data(db: Session) -> VarianceSimHasData:
    """해외연구소 값이 있는 버전. 시나리오는 가리지 않는다(원본이 있으면 있는 것이다)."""
    from app.db.session import INCLUDE_SCENARIOS

    cost = db.execute(
        select(CostEntry.yyyymm, CostEntry.version_type).where(CostEntry.account_key == ACCOUNT_KEY).distinct()
        .execution_options(**{INCLUDE_SCENARIOS: True})
    ).all()
    plan = db.execute(
        select(ManagementPlanEntry.year, ManagementPlanEntry.version_code)
        .where(ManagementPlanEntry.account_key == ACCOUNT_KEY).distinct()
    ).all()
    return VarianceSimHasData(
        versions=[f"{ym}|{vt}" for ym, vt in cost] + [f"{y}|plan|{code}" for y, code in plan]
    )


# ---------- 빠른 선택 (비교 패턴) ----------

def _period_rel_text(rel: str) -> str:
    return PERIOD_REL_LABELS.get(rel) or (period_name(rel[4:]) if rel.startswith("fix:") else rel)


def pattern_tip(b_rel: str, a_rel: str, b_rel_p: str) -> str:
    return f"A 기준 → B : {B_REL_LABELS[b_rel]}, 기간 : A {_period_rel_text(a_rel)} vs B {_period_rel_text(b_rel_p)}"


def list_patterns(db: Session) -> list[VarianceSimPatternOut]:
    out = [
        VarianceSimPatternOut(id=pid, name=nm, b_rel=b, a_period_rel=pa, b_period_rel=pb, builtin=True,
                              tip=pattern_tip(b, pa, pb))
        for pid, nm, b, pa, pb in BUILTIN_PATTERNS
    ]
    for row in db.scalars(
        select(VarianceSimPattern).where(VarianceSimPattern.account_key == ACCOUNT_KEY).order_by(VarianceSimPattern.id)
    ):
        out.append(VarianceSimPatternOut(
            id=str(row.id), name=row.name, b_rel=row.b_rel, a_period_rel=row.a_period_rel,
            b_period_rel=row.b_period_rel, tip=pattern_tip(row.b_rel, row.a_period_rel, row.b_period_rel),
        ))
    return out


def _check_period_rel(rel: str) -> str:
    if rel in PERIOD_REL_LABELS:
        return rel
    if rel.startswith("fix:"):
        period_ix(rel[4:])
        return rel
    raise HTTPException(400, f"기간 관계가 올바르지 않습니다: {rel!r}")


def create_pattern(db: Session, body: VarianceSimPatternIn) -> VarianceSimPatternOut:
    name = (body.name or "").strip()
    if not name:
        raise HTTPException(400, "버튼 이름을 적어 주세요.")
    if body.b_rel not in B_REL_LABELS:
        raise HTTPException(400, f"B 관계가 올바르지 않습니다: {body.b_rel!r}")
    pa, pb = _check_period_rel(body.a_period_rel), _check_period_rel(body.b_period_rel)
    rule = (body.b_rel, pa, pb)
    if any((b, a, p) == rule for _, _, b, a, p in BUILTIN_PATTERNS):
        raise HTTPException(409, "같은 조건의 버튼이 이미 있습니다")
    row = VarianceSimPattern(account_key=ACCOUNT_KEY, name=name[:60], b_rel=body.b_rel, a_period_rel=pa, b_period_rel=pb)
    db.add(row)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "같은 조건의 버튼이 이미 있습니다")
    db.commit()
    return VarianceSimPatternOut(id=str(row.id), name=row.name, b_rel=row.b_rel, a_period_rel=pa, b_period_rel=pb,
                                 tip=pattern_tip(row.b_rel, pa, pb))


def delete_patterns(db: Session, ids: list[str]) -> int:
    nums = [int(x) for x in ids if str(x).isdigit()]
    if not nums:
        return 0
    res = db.execute(delete(VarianceSimPattern).where(
        VarianceSimPattern.account_key == ACCOUNT_KEY, VarianceSimPattern.id.in_(nums)))
    db.commit()
    return res.rowcount or 0


def _pattern(db: Session, pattern_id: str) -> tuple[str, str, str]:
    for pid, _nm, b, pa, pb in BUILTIN_PATTERNS:
        if pid == pattern_id:
            return b, pa, pb
    row = db.get(VarianceSimPattern, int(pattern_id)) if str(pattern_id).isdigit() else None
    if row is None or row.account_key != ACCOUNT_KEY:
        raise HTTPException(404, f"그런 빠른 선택이 없습니다: {pattern_id!r}")
    return row.b_rel, row.a_period_rel, row.b_period_rel


def _a_month(a: tuple) -> int:
    """기간 관계의 '당월'. 경영계획은 달이 없어 오늘 달을 쓴다."""
    return a[1] if a[2] != "plan" else date.today().month


def _role(db: Session, a: tuple, rel: str) -> tuple | None:
    """A 기준 prev · prior · plan 자리의 버전 (연, 월, 종류, 차수). 없으면 None."""
    year, month, version_type, code = a
    ym = year * 100 + (1 if version_type == "plan" else month)
    res = resolve_bases(db, ym, version_type, code or None)
    base = next((x for x in res.bases if x.key == rel), None)
    if base is None or not base.version_type:
        return None
    if base.version_type == "plan":
        y = base.year or ym_year(base.yyyymm) or year
        return (y, 0, "plan", base.version_code) if base.version_code else None
    if not base.yyyymm:
        return None
    return (ym_year(base.yyyymm), ym_month(base.yyyymm), base.version_type, "")


def _period_of(rel: str, month: int) -> tuple[str, bool]:
    """관계 → (기간 키, 전년으로 넘어가는가)."""
    q = (month - 1) // 3 + 1
    if rel == "cur":
        return f"m{month}", False
    if rel == "pm":
        return (f"m{month - 1}", False) if month > 1 else ("m12", True)
    if rel == "cq":
        return f"q{q}", False
    if rel == "pq":
        return (f"q{q - 1}", False) if q > 1 else ("q4", True)
    if rel == "ytd":
        return (f"r:1-{month}" if month > 1 else "m1"), False
    if rel in ("y", "all"):
        return rel, False
    return rel[4:] if rel.startswith("fix:") else rel, False


def apply_pattern(
    db: Session, pattern_id: str, a_yyyymm: int, a_version_type: str, a_version_code: str | None,
) -> VarianceSimApplied:
    """빠른 선택을 지금 A에 적용 — B 버전과 두 기간을 돌려준다."""
    a = check_side("A", a_yyyymm, a_version_type, a_version_code)
    b_rel, pa_rel, pb_rel = _pattern(db, pattern_id)
    month = _a_month(a)
    pa, _ = _period_of(pa_rel, month)
    pb, wrap = _period_of(pb_rel, month)
    if b_rel == "same":
        b = _role(db, a, "prior") if wrap else a
    else:
        b = _role(db, a, b_rel)
    if b is None:
        raise HTTPException(404, "A 버전 기준으로 찾을 비교 버전이 없습니다")
    return VarianceSimApplied(
        b_yyyymm=b[0] * 100 + (1 if b[2] == "plan" else b[1]), b_version_type=b[2], b_version_code=b[3],
        a_period="all" if pa_rel == "all" else pa, b_period="all" if pb_rel == "all" else pb,
    )


def infer_pattern(
    db: Session,
    a_yyyymm: int, a_version_type: str, a_version_code: str | None,
    b_yyyymm: int, b_version_type: str, b_version_code: str | None,
    a_period: str = "all", b_period: str | None = None,
) -> VarianceSimInferred:
    """지금 조건을 A 기준 관계로 읽는다 — [빠른 선택에 추가]가 저장할 값."""
    a = check_side("A", a_yyyymm, a_version_type, a_version_code)
    b = check_side("B", b_yyyymm, b_version_type, b_version_code)
    try:
        pa, pb, _ = resolve_periods(a_period, b_period)
    except HTTPException:
        return VarianceSimInferred(ok=False, why="A, B 기간의 개월 수가 달라 추가할 수 없습니다")
    month = _a_month(a)
    q = (month - 1) // 3 + 1

    def rel(k: str) -> str:
        if k in ("all", "y"):
            return k
        if k == f"m{month}":
            return "cur"
        if k == f"q{q}":
            return "cq"
        if k == (f"r:1-{month}" if month > 1 else "m1"):
            return "ytd"
        if month > 1 and k == f"m{month - 1}":
            return "pm"
        if q > 1 and k == f"q{q - 1}":
            return "pq"
        return "fix:" + k

    b_rel = "same" if b == a else next((r for r in ("prev", "prior", "plan") if _role(db, a, r) == b), None)
    if b_rel is None:
        return VarianceSimInferred(
            ok=False,
            why="B가 A의 같은 버전 / 전실행 / 전년 실적 / 경영계획이 아니라 빠른 선택에 추가할 수 없습니다 (지금 화면 비교는 그대로 가능)",
        )
    pa_rel, pb_rel = rel(pa), rel(pb)
    name = ("" if pa_rel == "all" else _period_rel_text(pa_rel) + " ") + B_REL_LABELS[b_rel] + "比"
    return VarianceSimInferred(
        ok=True, b_rel=b_rel, a_period_rel=pa_rel, b_period_rel=pb_rel,
        text=pattern_tip(b_rel, pa_rel, pb_rel), default_name=name,
    )
