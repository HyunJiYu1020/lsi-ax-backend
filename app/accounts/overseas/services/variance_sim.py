"""증감분석 시뮬레이션 — 아무 버전 두 개(A · B)를 골라 A − B를 본다(분석 › 시뮬레이션).

계산은 증감분석과 같은 함수를 쓰고, 비교 기준 해석(resolve_bases)만 없다.
환율은 각 버전 자기 환율이다. 경영계획이 끼면 증감분석 규칙(versions.fx_specs)을 따른다.
"""


from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.shared.core.periods import PERIOD_IX, ym_month, ym_year
from app.accounts.overseas.schemas import (
    VarianceLabCell,
    VarianceLabRow,
    VarianceSimResult,
    VarianceSimSide,
)
from sqlalchemy import select

from app.shared.models.common import CostEntry
from app.accounts.overseas.services.labs import ACCOUNT_KEY
from app.accounts.overseas.services.aggregate import extra_row_months
from app.accounts.overseas.services.fxcalc import rate_arrays
from app.accounts.overseas.services.variance import (
    _extra_rows_at,
    _VarianceSetup,
    extra_variance_rows,
    variance_cells,
    variance_rows,
)
from app.accounts.overseas.services.versions import (
    VERSION_TYPE_LABELS,
    active_labs,
    check_version_type_with_plan,
    load_basis,
    scope_pks,
    ym_label,
)


def side_label(year: int, month: int, version_type: str, version_code: str) -> str:
    """"26.09 속보" · "'27 경영계획 P02" — 화면 verLabel과 같은 모양."""
    if version_type == "plan":
        return f"'{year % 100:02d} {VERSION_TYPE_LABELS['plan']} {version_code}".rstrip()
    return ym_label(year, month, version_type)


def _check_side(name: str, ym: int, version_type: str, version_code: str | None) -> tuple:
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


def _sim_setup(db: Session, a: tuple, b: tuple) -> tuple[_VarianceSetup, bool, bool]:
    """증감분석의 _variance_setup과 같은 준비물. 단 비교 기준 해석 없이 두 버전을 그대로 읽는다.

    데이터가 없는 쪽이 있어도 404로 멈추지 않고 "0으로 비교된다"고 알린다(has_a · has_b)."""
    a_year, a_month = _slot_month(db, a, b)
    b_year, b_month = _slot_month(db, b, a)
    # 기준정보(통화 등)는 A 버전 시점 값이다.
    labs = active_labs(db, a_year * 100 + a_month)
    lab_pks = set(labs)
    a_load = (a[0], a_month, a[2], a[3])
    b_load = (b[0], b_month, b[2], b[3])
    cur_d = load_basis(db, a_load, lab_pks)
    base_d = load_basis(db, b_load, lab_pks)
    # 추가 행은 그 버전 슬롯에서 읽는다. 경영계획은 슬롯이 없고 빌려 올 속보도 없어 추가 행을 붙이지 않는다.
    cur_extra_rows = [] if a[2] == "plan" else _extra_rows_at(db, a_load, a_year * 100 + a_month)
    base_extra_rows = [] if b[2] == "plan" else _extra_rows_at(db, b_load, b_year * 100 + b_month)
    cur_extras = extra_row_months(cur_extra_rows)
    base_extras = extra_row_months(base_extra_rows)

    # 각 버전은 자기 환율로 원화 환산한다(경영계획은 경영 환율).
    # 값이 없는 쪽은 환율이 쓰이지 않으므로 다른 쪽 환율을 넣어 둔다(환율이 없다고 멈추지 않게).
    split_fx = True
    cur_fx, base_fx = (a[0], a[1], a[2]), (b[0], b[1], b[2])
    if not (base_d or base_extras):
        base_fx = cur_fx
    elif not (cur_d or cur_extras):
        cur_fx = base_fx
    note = (
        "증감 = A − B. 환차 = 환율이 움직여서 변한 몫, 환차外 ($→원화 기준) = 증감 − $→원(현지→$ 효과 포함), "
        "환차外 = 증감 − 환차 계. 각 버전은 자기 버전의 적용 환율로 "
        "원화 환산했다(경영계획은 경영 환율). 금액 단위는 원이다."
    )
    st = _VarianceSetup(
        labs, sorted(labs), cur_d, base_d, cur_extras, base_extras, cur_extra_rows, base_extra_rows,
        cur_fx, base_fx, split_fx, None, "", note,
    )
    return st, bool(cur_d or cur_extras), bool(base_d or base_extras)


def compute_variance_sim(
    db: Session,
    a_yyyymm: int, a_version_type: str, a_version_code: str | None,
    b_yyyymm: int, b_version_type: str, b_version_code: str | None,
    lab_scope: str = "ALL",
) -> VarianceSimResult:
    """연구소별 요약(17기간 × 연구소) + lab_scope의 계정별 상세(17기간 × 계정)."""
    a = _check_side("A", a_yyyymm, a_version_type, a_version_code)
    b = _check_side("B", b_yyyymm, b_version_type, b_version_code)
    if a == b:
        raise HTTPException(400, "버전 A와 B가 같다 — 다른 버전을 골라야 비교할 수 있다.")
    st, has_a, has_b = _sim_setup(db, a, b)
    detail_pks = scope_pks(st.labs, lab_scope)

    local_curs = {
        lab.currency for lab in st.labs.values() if lab.currency and lab.currency != "USD"
    } if st.split_fx else set()
    rates_by_period: dict[str, tuple[dict, dict]] = {}
    for period, ix in PERIOD_IX.items():
        rc = rate_arrays(db, *st.cur_fx, local_curs, ix)
        rb = rate_arrays(db, *st.base_fx, local_curs, ix) if st.split_fx else rc
        rates_by_period[period] = (rc, rb)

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
    lab_rows: list[VarianceLabRow] = []
    for code, name, gpks, is_total in groups:
        cells: dict[str, VarianceLabCell] = {}
        for period, ix in PERIOD_IX.items():
            c = variance_cells(
                db, st.labs, gpks, st.cur_d, st.base_d, ix, st.cur_fx, st.base_fx, st.split_fx,
                st.cur_extras, st.base_extras, rates_by_period[period],
            )
            tot, lab_cell = c["tot"], c["labor"]
            ot2 = tot["fx_outside"] + tot["fx_local"]
            lab2 = lab_cell["fx_outside"] + lab_cell["fx_local"]
            cells[period] = VarianceLabCell(
                base=tot["base"], cur=tot["cur"], diff=tot["cur"] - tot["base"],
                fx=tot["fx_local"] + tot["fx_usd"], fx_local=tot["fx_local"], fx_usd=tot["fx_usd"],
                fx_outside=tot["fx_outside"],
                labor_outside=lab_cell["fx_outside"],
                non_labor_outside=tot["fx_outside"] - lab_cell["fx_outside"],
                fx_outside_usd_basis=ot2, labor_outside_usd_basis=lab2,
                non_labor_outside_usd_basis=ot2 - lab2,
            )
        lab_rows.append(VarianceLabRow(lab_code=code, lab_name=name, is_total=is_total, cells=cells))

    # 계정별 상세: 고른 연구소(또는 전체) — 45행 + 추가 행.
    periods = {
        period: variance_rows(
            variance_cells(
                db, st.labs, detail_pks, st.cur_d, st.base_d, ix, st.cur_fx, st.base_fx, st.split_fx,
                st.cur_extras, st.base_extras, rates_by_period[period],
            )
        )
        for period, ix in PERIOD_IX.items()
    }
    detail_st = _VarianceSetup(
        st.labs, detail_pks, st.cur_d, st.base_d, st.cur_extras, st.base_extras,
        st.cur_extra_rows, st.base_extra_rows, st.cur_fx, st.base_fx, st.split_fx, None, "", st.note,
    )

    def side(spec: tuple, has: bool) -> VarianceSimSide:
        year, month, version_type, version_code = spec
        plan = version_type == "plan"
        return VarianceSimSide(
            yyyymm=0 if plan else year * 100 + month, year=year if plan else 0, version_type=version_type, version_code=version_code,
            label=side_label(year, month, version_type, version_code), has_data=has,
        )

    return VarianceSimResult(
        a=side(a, has_a), b=side(b, has_b), split_fx=st.split_fx,
        lab_scope=(lab_scope or "ALL"), labs=lab_rows, periods=periods,
        extras=extra_variance_rows(detail_st, rates_by_period), note=st.note,
    )
