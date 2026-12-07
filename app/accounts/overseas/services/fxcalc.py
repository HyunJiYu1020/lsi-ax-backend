"""해외연구소 환율 배열 — 월별 적용 환율을 계산해서 돌려준다.

환율은 증감분석·집계·결산 네 화면이 같은 숫자를 봐야 하는 공용 계산이다.
"""

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.shared.core.periods import ym_month, ym_year, yyyymm
from app.shared.models.fx import FxRate, OverseasFxRuleOverride
from app.shared.services.fx_rates import applied_rows, currency_coverage, overseas_fx_default, rate_unit


def rate_arrays(
    db: Session, year: int, month: int, version_type: str, currencies: set[str], ix: tuple[int, ...],
    cache: dict | None = None,
) -> dict[str, list[float]]:
    """월별 적용 환율. 'USD'는 원/$이고(달마다 말일/월평균 기준을 따른다 — core.js ovRateOV와 같다),
    현지통화는 '현지통화/$'로 돌려준다(원/$ ÷ 원/현지, 항상 월평균 기준 — core.js ovLRate와 같다).

    환율은 fx_applied_rates(적용 환율 표)에서만 읽는다 — 그래서 화면 금액에 실제로 반영된 환율이
    항상 그 표에 남는다. 매번 계산하면 어떤 환율로 환산한 금액인지가 아무 데도 남지 않는다.
    표는 환율 저장(PUT /fx/state)이 전 조합을 미리 만들어 둔다. 읽으려는
    조합이 표에 없으면 applied_rows가 404로 멈추고 "기준정보 › 환율에서 업로드/저장" 안내를 낸다 —
    0으로 조용히 넘어가 금액이 전부 0이 되는 것보다 멈추는 쪽이 낫다.

    avg·last 두 룰을 다 받아 두는 이유: 달마다 환산 기준 예외(overseas_fx_rule_overrides)가 달라서,
    어느 룰을 쓸지는 12개월을 돌면서 달 단위로 고른다.

    경영계획(version_type="plan")은 경영 환율(기준정보 › 환율 › 경영)로 환산한다 — plan_rate_arrays.

    cache: 한 번의 계산(요청) 안에서 기간만 바꿔 여러 번 부를 때 넘기는 dict. 기간(ix)과 통화가 달라도 DB에서
    읽는 환율표는 (연 · 월 · 속보/실적)마다 같아서, 그 읽은 결과를 여기 담아 두고 다시 쓴다. 요청마다 새 dict를
    넘겨야 한다 — 요청을 넘겨 들고 있으면 환율을 저장한 뒤에도 옛 값을 쓴다."""
    if version_type == "plan":
        return plan_rate_arrays(db, year, currencies, ix)
    key = (year, month, version_type)
    if cache is not None and key in cache:
        rows, default, overrides = cache[key]
    else:
        rows = {
            # rate가 None인 행(그 달 원본 환율 없음)은 아예 담지 않는다 — 아래 조회부가 전부
            # .get(..., 0.0)/truthy 검사라, 담지 않는 것과 0을 담는 것이 결과가 같고 뜻은 더 분명하다.
            rule: {(r.target_month, r.currency_code): float(r.rate)
                   for r in applied_rows(db, yyyymm(year, month), version_type, rule) if r.rate is not None}
            for rule in ("avg", "last")
        }
        # 월 단위 예외는 한 번에 읽는다(달마다 조회하면 12번 왕복한다).
        default = overseas_fx_default(db)
        overrides = {o.yyyymm: o.rule for o in db.scalars(select(OverseasFxRuleOverride))}
        if cache is not None:
            cache[key] = (rows, default, overrides)
    usd: list[float] = []
    for m in range(1, 13):
        rule = overrides.get(yyyymm(year, m), default)
        usd.append(rows[rule].get((m, "USD"), 0.0))
    # 조회 기간에 쓰이는 달의 원/$가 비어 있으면 금액을 0으로 답하지 말고 실패시킨다 — 0은 "환율이
    # 0원"이 아니라 "환율을 못 찾았다"는 뜻이고, 그대로 답하면 챗봇이 틀린 금액을 말한다.
    missing = [j + 1 for j in ix if not usd[j]]
    if missing:
        raise HTTPException(
            404,
            f"{year}년 {month}월 {version_type} 기준의 원/$ 환율이 없는 달이 있다(해당 월: "
            f"{', '.join(str(m) for m in missing)}). 기준정보 › 환율에 그 달 데이터를 먼저 넣어야 한다.",
        )
    out = {"USD": usd}
    for cur in currencies:
        # 현지/$ = (원/$) ÷ (원/현지). 분모가 없으면 0으로 두고, 호출부는 화면과 똑같이 "현지통화
        # 분리 없음"(= $ 연구소와 같은 계산)으로 처리한다.
        out[cur] = [
            (rows["avg"].get((m, "USD"), 0.0) / rows["avg"][(m, cur)]) if rows["avg"].get((m, cur)) else 0.0
            for m in range(1, 13)
        ]
    return out


def plan_rate_arrays(db: Session, year: int, currencies: set[str], ix: tuple[int, ...]) -> dict[str, list[float]]:
    """경영계획의 월별 환율 — 그 해 경영 환율(mst_fx_rates kind='plan')을 그대로 쓴다. 돌려주는 모양은 rate_arrays와
    같다('USD' = 원/$, 현지통화 = 현지통화/$).

    경영계획 금액은 짤 때부터 경영 환율을 가정하고 만든 숫자라, 원화도 그 환율로 만든다. 그래야 속보 · 실적과 맞대 볼 때
    "경영 환율 → 지금 환율로 바뀐 몫"이 환차로 갈린다. 경영 환율은 원/통화로 저장돼 있다(속보 · 실적 원본은 통화/$).
    없는 달은 다른 환율로 대신 채우지 않는다 — 원/$가 없는 달이 조회 기간에 있으면 멈춘다(rate_arrays와 같은 약속)."""
    krw: dict[tuple[int, str], float] = {
        (r.yyyymm % 100, r.currency_code): float(r.rate)
        for r in db.scalars(
            select(FxRate).where(FxRate.kind == "plan", FxRate.yyyymm >= yyyymm(year, 1), FxRate.yyyymm <= yyyymm(year, 12))
        )
        if r.rate
    }
    usd = [krw.get((m, "USD"), 0.0) for m in range(1, 13)]
    missing = [j + 1 for j in ix if not usd[j]]
    if missing:
        raise HTTPException(
            404,
            f"{year}년 경영 환율(원/$)이 없는 달이 있다(해당 월: {', '.join(str(m) for m in missing)}). "
            "기준정보 › 환율 › 경영 탭에 그 해 경영 환율을 먼저 올려야 한다.",
        )
    out = {"USD": usd}
    for cur in currencies:
        # 현지/$ = (원/$) ÷ (원/현지). 그 통화 경영 환율이 없으면 0 — 쓰는 쪽은 현지통화 분리 없이 계산한다(rate_arrays와 같다).
        out[cur] = [(usd[m - 1] / krw[(m, cur)]) if krw.get((m, cur)) else 0.0 for m in range(1, 13)]
    return out


def lab_currency_warning(db: Session, currency: str, effective_from: int) -> str | None:
    """그 통화로 연구소를 잡아도 환산이 되는지 확인하고, 안 되면 사람에게 보여줄 한 문장을 만든다.
    문제가 없으면 None.

    왜 저장할 때 확인해야 하나: 환율이 없는 통화로 연구소를 잡아도 아무것도 막지 않는다. 집계는
    멈추지 않고 **조용히** 현지통화 분리를 건너뛴다 — 위 rate_arrays가 분모 없는 통화를 0으로 두고,
    쓰는 쪽(services/variance.py)이 `lrc > 0`일 때만 환차를 분해하기 때문이다. 404로 멈추는 건
    원/$가 없을 때뿐이라, 현지통화가 없는 경우는 화면에 아무 신호도 안 남는다. 숫자는 서는데
    환산이 빠진 숫자다. 그래서 통화를 잡는 **그 순간** 확인해서 환율 입력을 요청해야 한다.

    두 경우를 가른다:
    1) 그 해에 그 통화 환율이 아예 없다 → 그 통화 환산 자체가 안 된다.
    2) 있긴 한데 적용 시점(effective_from, YYYYMM) 달의 속보가 없다 → 그 달 기준 버전의 그 달~연말이 안
       된다. 적용 환율은 속보 구간에 기준월 속보만 쓰고, 없으면 이전 속보로 대신 채우지 않고
       비워 두기 때문이다(services/fx_rates.FxRateCache.forecast_of).
    """
    # 원화는 환율표에 있을 수 없다 — 원/원은 1이고, mst_fx_rates에 KRW 행을 넣는 건 뜻이 없다.
    # 빼지 않으면 "KRW 환율을 입력해 주세요(단위 KRW/$)"라는, 따를 수도 없고 따르면 안 되는 안내가
    # 나간다. (원화 연구소를 집계가 어떻게 다뤄야 하는지는 별개 문제다 — 지금은 현지통화 분리
    # 없이 $ 연구소와 같은 계산으로 간다.)
    if currency == "KRW":
        return None
    year, month = ym_year(effective_from), ym_month(effective_from)
    label = f"{year}.{month:02d}"
    coverage = currency_coverage(db, currency, year)
    unit = rate_unit(currency)
    if not coverage.registered:
        return (
            f"{currency} 환율이 {year}년 환율표에 없습니다. 이대로 두면 이 연구소 금액은 환산 없이 "
            f"(현지통화 분리가 빠진 채) 계산되는데, 화면에는 아무 경고도 안 나옵니다. "
            f"{label} 속보 {currency} 환율을 입력해 주세요 — 단위는 {unit}입니다."
        )

    # 속보 구간은 기준월 속보 한 장만 쓴다 — 이전 달 속보로 대신 채우지 않으므로 그 달 것을 본다.
    has_forecast = db.scalar(
        select(FxRate.id)
        .where(
            FxRate.currency_code == currency,
            FxRate.kind == "forecast",
            FxRate.yyyymm == effective_from,
        )
        .limit(1)
    )
    if has_forecast is None:
        return (
            f"{currency} 환율은 {year}년 환율표에 있지만, {label} 속보 환율이 없습니다. "
            f"속보 구간은 그 달 속보만 쓰고 이전 달 속보로 대신 채우지 않으므로, {month}월 기준의 "
            f"{month}~12월이 환산되지 않습니다. {label} 속보 {currency} 환율을 입력해 "
            f"주세요 — 단위는 {unit}입니다."
        )
    return None
