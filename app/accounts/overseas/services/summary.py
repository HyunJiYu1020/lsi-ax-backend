"""히어로 카드(화면 맨 위 편성 현황) 금액 계산.

화면과 챗봇이 이 응답을 그대로 쓴다.
  ① CP는 업로드된 PL이 아니라 기준정보 › CP 계약 금액을 쓴다(연 금액 ÷ 4를 3·6·9·12월에).
  ② 연구소가 추가한 행도 anchor_key가 가리키는 계정에 얹어 합계에 넣는다.
"""


from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.shared.core.periods import QUARTER_END_IX, ym_month, ym_year
from app.shared.core.values import n
from app.accounts.overseas.schemas import OverseasSummary, OverseasSummaryLab
from app.accounts.overseas.services.aggregate import (
    INPUT_KEYS,
    LABOR_TREE,
    TOT_TREE,
    cp_quarter_amounts,
    krw_months,
)
from app.accounts.overseas.services.fxcalc import rate_arrays
from app.accounts.overseas.services.labs import LabView
from app.accounts.overseas.services.versions import table_inputs


def build_summary(
    db: Session, yyyymm: int | None, version: str, period: str, ix: tuple[int, ...],
    version_type: str, plan_version_code: str | None,
) -> OverseasSummary:
    """화면 맨 위 히어로 카드와 ③집계 단계 KPI 카드에 들어가는 금액.

    yyyymm · version_type · plan_version_code는 집계표와 같은 "어느 버전인가"다.
    재료는 집계표와 같은 함수(table_inputs)로 읽는다 — 카드와 집계표의 숫자가 같아야 한다.
    """
    inp = table_inputs(db, yyyymm, version, False, version_type, plan_version_code)
    if not inp.d:
        raise HTTPException(404, f"{inp.label} 데이터가 없다.")
    year, month = ym_year(inp.yyyymm), ym_month(inp.yyyymm)
    # 환율은 조회 기간에 드는 달만 본다 — 12개월을 요구하면 환율이 없는 달 때문에 카드를 못 낸다.
    rate_year, rate_month, rate_kind = (
        (year - 1, 12, "actual") if version == "prior" else inp.fx
    )
    # 합계 행(part_code="TOTAL")은 table_inputs.labs가 이미 뺐다(두 번 세지 않게).
    labs = sorted(inp.labs.values(), key=lambda lab: (lab.sort_order, lab.pk))
    rate = rate_arrays(db, rate_year, rate_month, rate_kind, set(), ix)["USD"]
    cp_total_q, cp_labor_q = cp_quarter_amounts(db, year, year * 100 + month)

    # 달러 합계는 같은 식에 환율 대신 1을 곱한 것이다 — KPI 카드가 원화 옆에 ($K)로 같이 적는다.
    one = [1.0] * len(rate)
    total = labor = total_usd = labor_usd = 0.0
    for lab in labs:
        if lab.lab_code == "CP":
            # CP만 PL 대신 계약 금액을 분기말에 넣는다(①).
            total += sum(cp_total_q * rate[j] for j in ix if j in QUARTER_END_IX)
            labor += sum(cp_labor_q * rate[j] for j in ix if j in QUARTER_END_IX)
            total_usd += sum(cp_total_q for j in ix if j in QUARTER_END_IX)
            labor_usd += sum(cp_labor_q for j in ix if j in QUARTER_END_IX)
            continue
        cats, extra = inp.d.get(lab.pk) or {}, inp.extras.get(lab.pk) or {}
        if not cats and not extra:
            continue
        tot_m = krw_months(cats, extra, TOT_TREE, rate)
        lab_m = krw_months(cats, extra, LABOR_TREE, rate)
        total += sum(tot_m[j] for j in ix)
        labor += sum(lab_m[j] for j in ix)
        tot_u = krw_months(cats, extra, TOT_TREE, one)
        lab_u = krw_months(cats, extra, LABOR_TREE, one)
        total_usd += sum(tot_u[j] for j in ix)
        labor_usd += sum(lab_u[j] for j in ix)
    non_labor = total - labor


    # 업로드 진척: 파트가 여러 개인 연구소는 파트가 모두 올라와야 1건으로 센다.
    by_code: dict[str, list[LabView]] = {}
    for lab in labs:
        by_code.setdefault(lab.lab_code, []).append(lab)
    lab_rows = [
        OverseasSummaryLab(
            lab_code=code,
            name=parts[0].lab_name,
            uploaded=all(
                any(
                    v is not None
                    for key, months in (inp.d.get(p.pk) or {}).items()
                    if key in INPUT_KEYS
                    for v in months
                )
                for p in parts
            ),
        )
        for code, parts in sorted(by_code.items(), key=lambda kv: kv[1][0].sort_order)
    ]

    # 미업로드 연구소는 빼고 "n개 중 m개 기준"이라고 밝힌다.
    missing_names = [r.name for r in lab_rows if not r.uploaded]
    coverage_note = (
        f"{len(lab_rows)}개 연구소가 모두 올라온 기준이다."
        if not missing_names
        else (
            f"{len(lab_rows)}개 중 {len(lab_rows) - len(missing_names)}개 기준이다 — 아직 안 올라온 "
            f"연구소({', '.join(missing_names)})는 빼고 더했으니, 이 금액을 연구소 전체 합계라고 "
            f"말하면 안 된다."
        )
    )

    mix = total or 1.0
    return OverseasSummary(
        yyyymm=inp.yyyymm,
        basis_label=f"{year % 100:02d}.{month:02d}",
        period=period,
        version=version,
        version_type=inp.version_type,
        version_code=inp.version_code,
        version_label=inp.label,
        total=total,
        labor=labor,
        non_labor=non_labor,
        total_usd=total_usd,
        labor_usd=labor_usd,
        non_labor_usd=total_usd - labor_usd,
        labor_pct=labor / mix * 100,
        non_labor_pct=non_labor / mix * 100,
        uploaded=sum(1 for r in lab_rows if r.uploaded),
        lab_count=len(lab_rows),
        labs=lab_rows,
        coverage_note=coverage_note,
        note=(
            "화면 히어로 카드(해외연구소 편성 현황)와 같은 식이다. CP는 업로드 PL이 아니라 CP 계약 "
            "금액을 분기말에 넣고(분기 정산 계약), 연구소가 추가한 행도 anchor_key가 가리키는 계정에 "
            "얹어서 센다."
        ),
    )
