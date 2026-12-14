"""비용 기간 조회 — 취합 비용표를 여러 해 · 여러 연구소 · 고른 계정으로 한 번에 읽는다(QUERY.md).

숫자는 여기서 만들지 않는다. 취합 비용표의 계산 칸은 전부 cost_adjust.adjust_table이 만들고, 이 모듈은
그 표를 **버전 × 범위마다 불러 이어 붙인다** — 더하거나 나누지 않으므로 같은 칸은 화면과 늘 같은 값이다.

이 모듈이 정하는 것은 둘이다.
- 어느 해를 어느 버전에서 읽나(sources): 기준 버전이 담은 해는 기준 버전, 그보다 앞선 해는 그 해 12월 실적의
  최종 시나리오. 그 버전에 데이터가 없으면 그 해는 빈칸이다 — 다른 달 버전으로 대신 채우면 "그 해 실적"이 아닌
  값이 같은 표에 섞인다.
  버전마다 펼치기(version_types)를 주면 해마다 하나가 아니라 범위 안 달마다 고른 종류의 버전을 하나씩(화면 버전의
  달까지) 읽어, 버전마다 제 해의 1~12월 · 1~4Q · 연간 17칸을 버전 순서대로 잇는다.
- 어느 범위를 읽나(scopes): 연구소 목록은 기준 버전의 달 것이다.

계정 계층은 요청이 보는 달(기준 버전의 달 — endpoints/_month.py) 것을 모든 해에 쓴다. 해마다 그 달 계층으로
소계를 내면 같은 이름의 소계가 해마다 다른 계정을 담아 나란히 놓을 수 없다.
"""

from dataclasses import dataclass

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.accounts.overseas.cost_groups import AGGREGATE_ROWS, CATEGORY_LABELS
from app.accounts.overseas.schemas import (
    CostAdjustRow,
    CostAdjustTable,
    CostQueryIn,
    CostQueryOut,
    CostQueryPeriod,
    CostQuerySeries,
    CostQuerySource,
)
from app.accounts.overseas.services import cost_adjust
from app.accounts.overseas.services.extra_rows import check_version_type
from app.accounts.overseas.services.labs import ACCOUNT_KEY, ALL_SCOPE, is_summable, lab_views
from app.accounts.overseas.services.versions import has_cost_data, ym_label
from app.shared.core.periods import ym_month, ym_year, yyyymm
from app.shared.models.common import SCENARIO_ORIGIN, CostScenario

# 상한 — 넘으면 400. 조합은 얼마든지 커질 수 있어서(연구소 × 계정 × 여러 해 월) 서버가 막는다.
MAX_YEARS = 10
MAX_TABLES = 200  # 읽는 표 수(버전 × 범위)
MAX_CELLS = 60_000  # 줄 × 기간

ALL_LABEL = "전체 연구소"
# 한 해 17칸(1~12월 · 1~4Q · 연간) 안에서 단위별 자리
_SLOTS = {"month": range(0, 12), "quarter": range(12, 16), "year": range(16, 17)}


@dataclass(frozen=True)
class _Source:
    """한 해를 읽을 버전. block = 그 버전 표의 몇 년차 17칸인가(0 = 1년차)."""

    year: int
    yyyymm: int
    version_type: str
    scenario_code: str
    block: int
    is_anchor: bool


def check_span(lo: int, hi: int) -> None:
    """연도 범위가 조회할 수 있는 모양인가 — 조회와 조회 저장이 같은 판정을 쓴다."""
    if lo > hi:
        raise HTTPException(400, f"from_year({lo})가 to_year({hi})보다 뒤입니다.")
    if not 2000 <= lo <= hi <= 2999:
        raise HTTPException(400, f"연도는 2000~2999 사이여야 합니다: {lo} ~ {hi}")
    if hi - lo + 1 > MAX_YEARS:
        raise HTTPException(400, f"한 번에 {MAX_YEARS}년까지 조회할 수 있습니다({lo} ~ {hi}).")


def _years(body: CostQueryIn) -> list[int]:
    """조회할 해들. 한쪽만 주면 그 해 하나, 둘 다 비우면 기준 버전의 해."""
    base = ym_year(body.yyyymm)
    lo = body.from_year if body.from_year is not None else (body.to_year if body.to_year is not None else base)
    hi = body.to_year if body.to_year is not None else (body.from_year if body.from_year is not None else base)
    check_span(lo, hi)
    return list(range(lo, hi + 1))


def _anchor_scenario(db: Session, body: CostQueryIn) -> str:
    """기준 버전의 시나리오 — 안 주면 그 달의 최종. 준 코드가 그 달에 없으면 400(빈 표를 '데이터 없음'으로 읽지 않게)."""
    if not body.scenario_code:
        return cost_adjust.final_month(db, body.yyyymm, body.version_type)
    code = body.scenario_code.strip().upper()
    if code == SCENARIO_ORIGIN:
        return code
    found = db.scalar(
        select(CostScenario.scenario_code).where(
            CostScenario.account_key == ACCOUNT_KEY, CostScenario.yyyymm == body.yyyymm,
            CostScenario.version_type == body.version_type, CostScenario.scenario_code == code,
        )
    )
    if found is None:
        raise HTTPException(400, f"{_label(body.yyyymm, body.version_type)}에 시나리오 {code}가 없습니다.")
    return code


def _label(ym: int, version_type: str) -> str:
    return ym_label(ym_year(ym), ym_month(ym), version_type)


def sources(db: Session, body: CostQueryIn, years: list[int], anchor_code: str) -> list[_Source]:
    """해마다 읽을 버전. 기준 연도부터는 기준 버전(몇 년차인지가 block), 그보다 앞선 해는 그 해 12월 실적의 최종."""
    base = ym_year(body.yyyymm)
    out: list[_Source] = []
    for y in years:
        if y >= base:
            out.append(_Source(y, body.yyyymm, body.version_type, anchor_code, y - base, True))
        else:
            ym = yyyymm(y, 12)
            out.append(_Source(y, ym, "actual", cost_adjust.final_month(db, ym, "actual"), 0, False))
    return out


# 한 달 안에서 버전을 놓는 순서 — 그 달 속보가 먼저, 실적이 나중에 나온다.
_VERSION_ORDER = ("forecast", "actual")


def version_sources(db: Session, body: CostQueryIn, years: list[int], anchor_code: str) -> list[_Source]:
    """버전마다 펼치기 — 범위 안 달마다 고른 종류의 버전 하나씩, 화면 버전의 달까지. 버전마다 제 해(1년차) 17칸을 읽는다.
    화면 버전은 화면 시나리오로, 나머지는 그 달 최종 시나리오로 읽는다."""
    out: list[_Source] = []
    for y in years:
        for m in range(1, 13):
            ym = yyyymm(y, m)
            if ym > body.yyyymm:
                return out
            for vt in _VERSION_ORDER:
                if vt not in body.version_types:
                    continue
                anchor = ym == body.yyyymm and vt == body.version_type
                out.append(_Source(y, ym, vt, anchor_code if anchor else cost_adjust.final_month(db, ym, vt), 0, anchor))
    return out


def scopes(db: Session, body: CostQueryIn) -> list[tuple[str, str]]:
    """읽을 범위와 그 이름 — (범위, 이름). 범위는 ALL | 연구소 코드 | 파트 pk이고, 목록은 기준 버전의 달 것이다."""
    views = lab_views(db, body.yyyymm)
    by_pk = {v.pk: v for v in views}
    lab_names: dict[str, str] = {}
    for v in views:
        lab_names.setdefault(v.lab_code, v.lab_name)
    if not body.labs:
        if body.split == "sum":
            return [(ALL_SCOPE, ALL_LABEL)]
        summable = [v for v in views if is_summable(v)]
        if body.split == "part":
            return [(v.pk, v.name) for v in summable]
        return list({v.lab_code: (v.lab_code, v.lab_name) for v in summable}.values())
    out: dict[str, tuple[str, str]] = {}
    for raw in body.labs:
        s = str(raw).strip()
        if s.upper() == ALL_SCOPE:
            out[ALL_SCOPE] = (ALL_SCOPE, ALL_LABEL)
        elif s in by_pk:
            out[s] = (s, by_pk[s].name)
        elif s in lab_names:
            out[s] = (s, lab_names[s])
        else:
            known = " · ".join(sorted(set(lab_names) | set(by_pk)))
            raise HTTPException(400, f"알 수 없는 연구소: {s} (쓸 수 있는 값: ALL · {known})")
    return list(out.values())


def _formats() -> dict[str, str]:
    """고정 계정 줄의 단위 — 인력은 명, 비율은 %, 나머지는 달러 금액."""
    return {"k:" + key: (unit if unit in ("hc", "pct") else "usd") for key, _lv, unit, _memo in AGGREGATE_ROWS}


def _wanted(categories: list[str] | None):
    """줄을 고르는 판정 — (고른 이름 → 찾을 키, 판정 함수). 계정 키("sal") · 줄 키("k:sal") · 이름("급여" · 추가 행 이름)
    어느 것으로 적어도 된다. 고른 것이 없으면 모든 줄이다."""
    if not categories:
        return {}, lambda row: True
    by_label = {label: key for key, label in CATEGORY_LABELS.items()}
    asked = {c: by_label.get(c, c) for c in (str(x).strip() for x in categories) if c}
    keys = set(asked.values())

    def match(row: CostAdjustRow) -> bool:
        return row.key in keys or row.key[2:] in keys or row.label in keys

    return asked, match


def run(db: Session, body: CostQueryIn) -> CostQueryOut:
    check_version_type(body.version_type)
    years = _years(body)
    anchor_code = _anchor_scenario(db, body)
    by_version = bool(body.version_types)
    srcs = (version_sources if by_version else sources)(db, body, years, anchor_code)
    scps = scopes(db, body)

    # 버전에 데이터가 있나 — 앞선 해는 그 12월 실적에 합산 대상 행이 있어야 한다(증감분석의 '전년'과 같은 판정).
    # 기준 버전은 표를 읽어 본 뒤에 정한다(몇 년차까지 올라왔는지가 표에 있다).
    readable = {
        (s.yyyymm, s.version_type, s.scenario_code)
        for s in srcs
        if s.is_anchor or has_cost_data(db, s.version_type, s.yyyymm)
    }
    if len(readable) * len(scps) > MAX_TABLES:
        raise HTTPException(
            400, f"조회가 너무 큽니다(표 {len(readable) * len(scps)}장 > {MAX_TABLES}장). 연구소나 연도 범위를 줄여 주세요."
        )
    tables: dict[tuple[tuple[int, str, str], str], CostAdjustTable] = {}
    for ver in sorted(readable):
        for scope, _name in scps:
            tables[(ver, scope)] = cost_adjust.adjust_table(db, ver[0], ver[1], ver[2], scope)

    def table_of(s: _Source, scope: str) -> CostAdjustTable | None:
        """그 해 칸에 값이 하나라도 있는 표만 — 표는 행이 없어도 고정 계정 줄을 빈칸으로 다 내주므로 줄 수로는 가릴 수 없다."""
        t = tables.get(((s.yyyymm, s.version_type, s.scenario_code), scope))
        if t is None or s.block >= t.years:
            return None
        at = range(17 * s.block, 17 * s.block + 17)
        return t if any(r.final[j] is not None or r.orig[j] is not None for r in t.rows for j in at) else None

    asked, match = _wanted(body.categories)
    fmt = _formats()
    slots = range(0, 17) if by_version else _SLOTS[body.grain]
    has = [any(table_of(s, scope) is not None for scope, _ in scps) for s in srcs]
    # 열에 놓을 버전 — 해마다 읽을 때는 값이 없는 해도 빈칸 열로 두고(그 해가 비었다는 것이 답이다), 버전마다 펼칠 때는
    # 값이 있는 버전만 놓는다(아직 안 나온 실적 등은 sources에 '데이터 없음'으로만 남는다).
    cols = [i for i in range(len(srcs)) if has[i] or not by_version]
    series: list[CostQuerySeries] = []
    found: set[str] = set()  # 표에서 찾은 줄의 키 · 이름 — 고른 계정 중 못 찾은 것을 가리는 데 쓴다
    for scope, name in scps:
        rows_by_src = {i: {r.key: r for r in t.rows} for i, s in enumerate(srcs) if (t := table_of(s, scope)) is not None}
        # 줄 순서는 기준 버전 표의 순서 — 가장 뒤의 버전부터 훑어 처음 본 순서대로 놓는다(앞 버전에만 있는 줄은 뒤에 붙는다).
        order: dict[str, CostAdjustRow] = {}
        for i in reversed(range(len(srcs))):
            for key, row in rows_by_src.get(i, {}).items():
                if key not in order and match(row):
                    order[key] = row
        for key, head in order.items():
            found.update((key, key[2:], head.label))
            values: list[float | None] = []
            for i in cols:
                s = srcs[i]
                row = rows_by_src.get(i, {}).get(key)
                cells = getattr(row, body.value) if row is not None else None
                for i in slots:
                    j = 17 * s.block + i
                    values.append(cells[j] if cells is not None and j < len(cells) else None)
            series.append(
                CostQuerySeries(
                    scope=scope, scope_label=name, key=key, label=head.label, label_en=head.label_en, level=head.level,
                    format=fmt.get(key, "usd"), values=values,
                )
            )
    # 고른 계정이 표에 없으면 조용히 빼지 않는다 — 빠진 줄을 '값이 없다'로 읽게 된다. 읽을 표가 하나도 없을 때는
    # 가리지 않는다(그때는 sources가 데이터가 없다고 알린다).
    missing = [name for name, key in asked.items() if key not in found]
    if missing and any(table_of(s, scope) is not None for s in srcs for scope, _ in scps):
        raise HTTPException(
            400,
            f"고른 계정을 표에서 찾지 못했습니다: {' · '.join(missing)}. 계정 키(sal · labor · tot …)나 표에 보이는 줄 이름으로 적어 주세요.",
        )

    periods = [
        CostQueryPeriod(key=k, label=lb, year=srcs[i].year, source=i)
        for i in cols
        for k, lb in (_version_period_names(srcs[i]) if by_version else _period_names(srcs[i].year, body.grain))
    ]
    n_cells = len(series) * len(periods)
    if n_cells > MAX_CELLS:
        raise HTTPException(
            400,
            f"조회가 너무 큽니다({n_cells:,}칸 > {MAX_CELLS:,}칸). 계정을 고르거나, 연구소를 줄이거나, 기간 단위를 분기 · 연으로 바꿔 주세요.",
        )
    return CostQueryOut(
        yyyymm=body.yyyymm, version_type=body.version_type, scenario_code=anchor_code, grain=body.grain, value=body.value,
        sources=[_source_out(s, has[i], body) for i, s in enumerate(srcs)],
        periods=periods, series=series, n_cells=n_cells,
    )


def _version_period_names(s: _Source) -> list[tuple[str, str]]:
    """버전 하나의 17칸 — 1~12월 · 1~4Q · 연간. 키에 버전을 넣어 버전끼리 겹치지 않게 한다."""
    head = f"{s.yyyymm}-{s.version_type}-"
    return (
        [(f"{head}{m:02d}", f"{m}월") for m in range(1, 13)]
        + [(f"{head}Q{q}", f"{q}Q") for q in range(1, 5)]
        + [(f"{head}Y", "연간")]
    )


def _period_names(year: int, grain: str) -> list[tuple[str, str]]:
    yy = f"{year % 100:02d}"
    if grain == "month":
        return [(f"{year}-{m:02d}", f"{yy}.{m:02d}") for m in range(1, 13)]
    if grain == "quarter":
        return [(f"{year}-Q{q}", f"{yy}.{q}Q") for q in range(1, 5)]
    return [(str(year), f"{year}년")]


def _source_out(s: _Source, has_data: bool, body: CostQueryIn) -> CostQuerySource:
    label = _label(s.yyyymm, s.version_type)
    note = ""
    if not has_data:
        # 기준 버전이 담지 않은 해 — 기준 버전보다 뒤의 버전을 끌어오지 않는다.
        note = f"{label}에 {s.year}년 값이 없습니다." if s.is_anchor else f"{label} 데이터가 없습니다."
    return CostQuerySource(
        year=s.year, yyyymm=s.yyyymm, version_type=s.version_type, scenario_code=s.scenario_code,
        label=label, has_data=has_data, note=note,
    )
