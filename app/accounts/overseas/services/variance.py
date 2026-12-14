"""해외연구소 증감분석 도메인 로직 — 비교 기준 해석 · 증감 표 · 증감사유 · 증감 동인 · 실적 1차/2차.

화면·집계 사전점검·결산이 같은 숫자를 봐야 해서 판정은 여기 한 곳에서 한다.
- 비교 기준 라벨은 서버가 만든다("전실행"의 뜻이 버전마다 다르다).
- 재업로드로 금액이 바뀌면 사유는 지우지 않고 "재확인 필요"만 켠다.
"""

from datetime import datetime, timezone

from fastapi import HTTPException
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.accounts.overseas import cost_groups
from app.accounts.overseas.cost_groups import (
    AGGREGATE_ROWS,
    CATEGORY_LABELS,
    CATEGORY_LABELS_EN,
    GROUP_CALC,
    resolve_leaves,
)
from app.shared.core.periods import PERIOD_IX, month_value, ym_month, ym_year, yyyymm

# 계정별 상세는 17칸에 반기 2칸을 더한 19칸. 공용 PERIOD_IX는 17칸 고정이라 거기엔 넣지 않는다.
DETAIL_PERIOD_IX: dict[str, tuple[int, ...]] = {**PERIOD_IX, "h1": tuple(range(6)), "h2": tuple(range(6, 12))}
from app.shared.core.values import n, source_hash
from app.accounts.overseas.services.entries import (
    entry_months_bulk,
    pick_plan_version_code,
    plan_entry_months_bulk,
)
from app.accounts.overseas.services.aggregate import (
    ANCHORABLE,
    CP_PK,
    NO_ANCHOR,
    extra_row_months,
    extra_total,
    group_tree,
)
from app.accounts.overseas.services.cp_basis import CONTRACT_KEYS, NO_CP, CpBasis, cp_basis
from app.accounts.overseas.services.extra_rows import read_extra_rows
from app.accounts.overseas.services.fxcalc import rate_arrays
from app.accounts.overseas.services.labor_split import (
    prepare as labor_split_prepare,
    split_for as labor_split_for,
)
from app.accounts.overseas.services import reason_draft
from app.accounts.overseas.services.labs import ACCOUNT_KEY, LabView, all_labs, lab_views
# 버전·비교 기준 해석은 services/versions.py에 둔다 — 여기 두면 labor_split과 순환 import가 된다.
from app.accounts.overseas.services.versions import (
    BASE_LABELS,
    VERSION_TYPE_LABELS,
    active_labs,
    basis_spec,
    basis_yyyymm,
    check_version_type_with_plan,
    default_plan_version_code,
    fx_specs,
    has_cost_data,
    latest_cost_yyyymm,
    load_basis,
    row_version_key,
    load_cost_version,
    load_plan_version,
    plan_revisions,
    plan_creation_prev,
    prev_spec,
    prior_spec,
    resolve_bases,
    scope_pks,
    ym_label,
)
from app.shared.core.reason_translate import (
    MAX_LEN,
    draft_reason,
    normalize,
    translate_batch,
)
from app.db.session import get_db
from app.accounts.overseas.models import OverseasActualFirstRow
from app.shared.models.close import CloseAccountStage
from app.shared.models.common import CostEntry
from app.shared.models.generic import TextTranslation, VarianceDriver, VarianceReason
from app.shared.models.plan import ManagementPlanEntry, ManagementPlanVersion
from app.shared.models.version import Version
from app.accounts.overseas.schemas import (
    ActualFirstIn,
    ActualFirstResult,
    ActualFirstRow,
    ActualStageIn,
    ActualStageOut,
    ActualStageShift,
    ActualStageShiftResult,
    PlanRevisionOut,
    VarianceBasisOut,
    VarianceBasisResult,
    VarianceDriverFactor,
    VarianceDriverIn,
    VarianceDriverOut,
    VarianceDriverRow,
    VarianceExtraCell,
    VarianceExtraRow,
    VarianceReasonCheck,
    VarianceReasonDraftIn,
    VarianceReasonDraftResult,
    VarianceReasonGap,
    VarianceReasonIn,
    VarianceReasonOut,
    VarianceResult,
    LaborSplitLab,
    LaborSplitTotals,
    VarianceLabBasisRow,
    VarianceLabCell,
    VarianceLabRow,
    VarianceLabsResult,
    VarianceTable,
    VarianceRow,
)

# 쿼리 파라미터 기본값(화면도 이 값을 경고 표시 기준으로 쓴다).
DEFAULT_REASON_THRESHOLD_PCT = 10.0
# 0 = 금액으로는 거르지 않는다.
DEFAULT_REASON_THRESHOLD_AMOUNT = 0.0
def check_period(period: str, half: bool = False) -> tuple[int, ...]:
    """half=True면 반기(h1 · h2)도 받는다 — 반기는 계정별 상세 표에만 있고 사유 저장은 막는다."""
    ix = (DETAIL_PERIOD_IX if half else PERIOD_IX).get(period)
    if ix is None:
        raise HTTPException(
            400, "period는 y(연간) | h1~h2 | q1~q4 | m1~m12만 쓸 수 있다." if half
            else "period는 y(연간) | q1~q4 | m1~m12만 쓸 수 있다.",
        )
    return ix


def check_stage(stage: str, version_type: str) -> str:
    """실적만 1차/2차로 갈린다 — 속보에 stage를 넣으면 같은 값이 두 군데 저장되므로 막는다."""
    stage = stage or ""
    if stage not in ("", "first", "second"):
        raise HTTPException(400, "stage는 first(1차) | second(2차) 또는 빈 값(속보)만 쓸 수 있다.")
    if stage and version_type != "actual":
        raise HTTPException(400, "1차/2차 구분은 실적 버전에만 있다 — 속보는 stage를 비워라.")
    return stage


# ---------- 증감 표 ----------

def variance_cells(
    db: Session,
    labs: dict[str, LabView],
    pks: list[str],
    cur_d: dict,
    base_d: dict,
    ix: tuple[int, ...],
    cur_fx: tuple[int, int, str],
    base_fx: tuple[int, int, str],
    split_fx: bool,
    cur_extras: dict | None = None,
    base_extras: dict | None = None,
    rates: tuple[dict[str, list[float]], dict[str, list[float]]] | None = None,
    base_ix: tuple[int, ...] | None = None,
    cm: str = "krw",
    cp: CpBasis = NO_CP,
) -> dict[str, dict[str, float]]:
    """계정 키 → {cur, base, fx_local, fx_usd, fx_outside} (원).

    base_ix: 비교 쪽 달(시뮬레이션에서 A · B 기간이 다를 때). ix와 같은 순서 달끼리 짝을 짓는다(7월↔4월 …).
    안 주면 ix와 같다. cm: 표시 통화(fx_amounts) — krw면 원, usd면 $, loc면 연구소 현지통화.

    환차 분해(현지통화 연구소) — **$→원을 먼저 뗀다**(보고 기준과 같은 순서):
      ① $→원 환차  = $당월 × (원/$당월 − 원/$비교)
      ② 현지→$ 환차 = (L당월 ÷ 현지환율당월 − L당월 ÷ 현지환율비교) × 원/$비교
      환차外       = (L당월 − L비교) ÷ 현지환율비교 × 원/$비교
    증감 − ① = 환차外 ($→원화 기준) = ② + 환차外. 순서를 바꾸면 이 값이 $ 증감과 맞지 않는다.
    USD 연구소는 ②가 없어 fx_local = 0이다.

    cp: CP의 개발비(매출) · 인건비를 계약 금액으로 볼지(services/cp_basis). 계약 금액은 $라 ②가 없고, CP의 추가 행도
    계약에 들어 있지 않아 더하지 않는다.
    """
    local_curs = {
        labs[pk].currency for pk in pks if labs[pk].currency and labs[pk].currency != "USD"
    } if split_fx else set()
    if rates is not None:
        rate_cur, rate_base = rates
    else:
        rate_cur = rate_arrays(db, *cur_fx, local_curs, ix)
        rate_base = rate_arrays(db, *base_fx, local_curs, base_ix or ix) if split_fx else rate_cur
    pairs = list(zip(ix, base_ix or ix))
    cur_extras = cur_extras or {}
    base_extras = base_extras or {}

    # 집계표와 같은 45행(참고 행 포함)을 계산한다 — VARIANCE_ROWS만 돌면 참고 행이 빈칸이 된다.
    leaves = {key: resolve_leaves(key) for key, _, _, _ in AGGREGATE_ROWS if key != "pct"}
    # 추가 행도 얹힌 집계에 더한다 — 집계표와 같은 숫자를 보여야 한다.
    trees = {key: group_tree(key) for key in leaves}
    out = {key: {"cur": 0.0, "base": 0.0, "fx_local": 0.0, "fx_usd": 0.0, "fx_outside": 0.0} for key in leaves}

    for pk in pks:
        lab = labs[pk]
        lc = lab.currency if (split_fx and lab.currency and lab.currency != "USD") else None
        cats_cur, cats_base = cur_d.get(pk, {}), base_d.get(pk, {})
        # 현지통화 표에서 CP는 계약 통화($)로 통일한다 — 개발비(매출)만 $이고 하위 계정이 현지통화면 한 열에 통화가 섞인다.
        if cm == "loc" and cp.applies(pk, "tot"):
            lc = None
        for key, keys in leaves.items():
            cell = out[key]
            tree = trees[key]
            contract = cp.applies(pk, key)
            ex_cur, ex_base = cur_extras.get(pk, {}), base_extras.get(pk, {})
            for j, jb in pairs:
                if contract:
                    a = fx_amounts(cp.usd("cur", key, j), cp.usd("base", key, jb), None, j, rate_cur, rate_base, jb, cm)
                    for f in ("cur", "base", "fx_local", "fx_usd", "fx_outside"):
                        cell[f] += a[f]
                    continue
                uc = sum(n(month_value(cats_cur, leaf, j)) for leaf in keys)
                ub = sum(n(month_value(cats_base, leaf, jb)) for leaf in keys)
                if key == "hc":
                    # 인력은 명(月 평균)이다 — 환율을 곱하지 않고 기간 평균을 낸다.
                    cell["cur"] += uc / len(pairs)
                    cell["base"] += ub / len(pairs)
                    continue
                # 추가 행은 금액 행에만 더한다.
                uc += extra_total(ex_cur, tree, j)
                ub += extra_total(ex_base, tree, jb)
                a = fx_amounts(uc, ub, lc, j, rate_cur, rate_base, jb, cm)
                for f in ("cur", "base", "fx_local", "fx_usd", "fx_outside"):
                    cell[f] += a[f]
    return out


def fx_amounts(
    uc: float, ub: float, lc: str | None, j: int, rate_cur: dict, rate_base: dict,
    jb: int | None = None, cm: str = "krw",
) -> dict[str, float]:
    """$ 금액(당월 uc · 비교 ub)을 원화 금액과 환차 분해로 바꾼다(식은 variance_cells 참고).

    고정 계정과 추가 행이 같은 함수를 써야 합계의 환차와 행별 환차 합이 맞는다.
    jb: 비교 쪽 달(안 주면 j). cm(표시 통화):
      krw — 원화(위 식).
      usd — $ 그대로. $→원 환차는 0, 현지→$ = L당월 ÷ 현지환율당월 − L당월 ÷ 현지환율비교, 환차外 = (L당월 − L비교) ÷ 현지환율비교.
      loc — 연구소 현지통화(현지환율이 없으면 $). 환차는 없고 증감 전부가 환차外다.
    """
    jb = j if jb is None else jb
    rc, rb = rate_cur["USD"][j], rate_base["USD"][jb]
    lrc = rate_cur.get(lc, [0.0] * 12)[j] if lc else 0.0
    lrb = rate_base.get(lc, [0.0] * 12)[jb] if lc else 0.0
    split = bool(lc and lrc > 0 and lrb > 0)
    if cm == "usd":
        out = {"cur": uc, "base": ub, "fx_local": 0.0, "fx_usd": 0.0, "fx_outside": uc - ub}
        if split:
            local_cur, local_base = uc * lrc, ub * lrb
            out["fx_local"] = local_cur / lrc - local_cur / lrb
            out["fx_outside"] = (local_cur - local_base) / lrb
        return out
    if cm == "loc":
        a, b = (uc * lrc, ub * lrb) if split else (uc, ub)
        return {"cur": a, "base": b, "fx_local": 0.0, "fx_usd": 0.0, "fx_outside": a - b}
    # 저장값이 $라 환율만 곱하면 원화다.
    out = {"cur": uc * rc, "base": ub * rb, "fx_local": 0.0, "fx_usd": 0.0, "fx_outside": 0.0}
    if lc and lrc > 0 and lrb > 0:
        local_cur = uc * lrc
        local_base = ub * lrb
        out["fx_usd"] = (local_cur / lrc) * (rc - rb)
        out["fx_local"] = (local_cur / lrc - local_cur / lrb) * rb
        out["fx_outside"] = ((local_cur - local_base) / lrb) * rb
    else:
        out["fx_usd"] = uc * (rc - rb)
        out["fx_outside"] = (uc - ub) * rb
    return out


def to_dollar(local_amount: float, local_rate: float) -> float:
    """현지통화 금액 → $. 환율이 없으면 0 — 1:1로 넘기면 현지 금액이 $ 금액으로 들어간다."""
    return (local_amount / local_rate) if local_rate > 0 else 0.0


def pct_of(cur: float, base: float) -> float | None:
    """증감률. 기준이 0이면 null — 0%로 적으면 '변동 없음'으로 읽힌다."""
    return ((cur - base) / base) * 100 if base else None


def variance_rows(cells: dict[str, dict[str, float]]) -> list[VarianceRow]:
    """계정 행 목록. 집계표와 같은 45행(AGGREGATE_ROWS)이다. memo = 개발비 합계에 안 들어가는 참고 행."""
    rows: list[VarianceRow] = []
    for key, level, unit, memo in AGGREGATE_ROWS:
        if unit == "pct":
            # (%) 행은 MARK UP 비율이라 차이를 %p로 보이고 환차는 가르지 않는다.
            # 분모는 개발비(매출)=tot이다(A 아님) — 집계표와 같아야 화면과 같은 %가 나온다.
            d, b = cells["tot"], cells["B"]
            cur = (b["cur"] / d["cur"] * 100) if d["cur"] else 0.0
            base = (b["base"] / d["base"] * 100) if d["base"] else 0.0
            rows.append(
                VarianceRow(
                    category_key=key, label=CATEGORY_LABELS[key], label_en=CATEGORY_LABELS_EN[key], level=level, unit="pct",
                    memo=memo, base=base, cur=cur, diff=cur - base,
                )
            )
            continue
        c = cells[key]
        fx_local, fx_usd = c["fx_local"], c["fx_usd"]
        rows.append(
            VarianceRow(
                category_key=key,
                label=CATEGORY_LABELS.get(key, key),
                label_en=CATEGORY_LABELS_EN.get(key, ""),
                memo=memo,
                level=level,
                unit=unit,
                base=c["base"],
                cur=c["cur"],
                diff=c["cur"] - c["base"],
                diff_pct=pct_of(c["cur"], c["base"]),
                fx=fx_local + fx_usd,
                fx_local=fx_local,
                fx_usd=fx_usd,
                fx_outside=c["fx_outside"],
                fx_outside_usd_basis=c["fx_outside"] + fx_local,
            )
        )
    return rows


def extra_variance_rows(st: "_VarianceSetup", rates_by_period: dict, cm: str = "krw") -> list[VarianceExtraRow]:
    """연구소가 직접 추가한 행들의 증감(17기간). cm: 표시 통화(fx_amounts) — 얹힌 계정과 같은 통화여야 합이 맞는다.

    - 줄은 (얹힌 계정, 이름)으로 묶는다 — row_key는 연구소마다 달라 키로 묶으면 같은 항목이 여러 줄로 선다.
    - 줄 목록은 전체 연구소에서 모으고 금액만 조회 범위(st.pks)로 더한다(없는 연구소는 0원 줄).
    - 파생 행(is_derived)은 뺀다 — 같은 돈을 두 번 세게 된다.
    - 분기·연간은 월 합으로 만든다 — 얹힌 계정 합계와 맞아야 한다.
    """
    def anchor_eff(key: str) -> str:
        """표가 그 행을 실제로 접어 넣는 자리 — 쓸 수 없는 키는 기타경비(misc)로 떨어진다."""
        if key == NO_ANCHOR:
            return NO_ANCHOR
        return key if key in ANCHORABLE else "misc"

    def group_key(r) -> tuple[str, str]:
        return (anchor_eff(r.anchor_key or ""), (r.label or "").strip() or "(이름 없음)")

    # gkey -> {"label_en", "row_keys", "cur": {lab: [행]}, "base": {lab: [행]}}
    groups: dict[tuple[str, str], dict] = {}
    for which, src in (("cur", st.cur_extra_rows), ("base", st.base_extra_rows)):
        for r in src:
            # st.labs = 합산 대상 연구소 전부(조회 범위가 아니다).
            if r.is_derived or r.lab_pk not in st.labs:
                continue
            g = groups.setdefault(group_key(r), {"label_en": "", "row_keys": [], "cur": {}, "base": {}})
            if not g["label_en"] and r.label_en:
                g["label_en"] = r.label_en
            if r.row_key not in g["row_keys"]:
                g["row_keys"].append(r.row_key)
            g[which].setdefault(r.lab_pk, []).append(r)

    out: list[VarianceExtraRow] = []
    for (anchor, label), g in groups.items():
        in_total = anchor != NO_ANCHOR
        labs_here = [pk for pk in st.pks if pk in g["cur"] or pk in g["base"]]
        cells: dict[str, VarianceExtraCell] = {}
        for period, ix in DETAIL_PERIOD_IX.items():
            if period not in rates_by_period:  # 반기는 계정별 상세(variance_table)만 낸다
                continue
            rate_cur, rate_base = rates_by_period[period]
            acc = {"cur": 0.0, "base": 0.0, "fx_local": 0.0, "fx_usd": 0.0, "fx_outside": 0.0}
            for pk in labs_here:
                lab = st.labs[pk]
                lc = lab.currency if (st.split_fx and lab.currency and lab.currency != "USD") else None
                # variance_cells와 같은 규칙 — 현지통화 표에서 CP는 계약 통화($)로 본다.
                if cm == "loc" and st.cp.applies(pk, "tot"):
                    lc = None
                for j in ix:
                    uc = sum(n(r.v[j]) for r in g["cur"].get(pk, []) if r.v and j < len(r.v))
                    ub = sum(n(r.v[j]) for r in g["base"].get(pk, []) if r.v and j < len(r.v))
                    a = fx_amounts(uc, ub, lc, j, rate_cur, rate_base, cm=cm)
                    for f in acc:
                        acc[f] += a[f]
            cells[period] = VarianceExtraCell(
                base=acc["base"], cur=acc["cur"], diff=acc["cur"] - acc["base"],
                fx=acc["fx_local"] + acc["fx_usd"], fx_local=acc["fx_local"],
                fx_usd=acc["fx_usd"], fx_outside=acc["fx_outside"],
                fx_outside_usd_basis=acc["fx_outside"] + acc["fx_local"],
            )
        out.append(VarianceExtraRow(
            label=label, label_en=g["label_en"],
            anchor_key=anchor, anchor_label=CATEGORY_LABELS.get(anchor, ""),
            in_total=in_total, labs=labs_here, row_keys=g["row_keys"], cells=cells,
        ))
    return out


@dataclass(frozen=True)
class _VarianceSetup:
    """기간과 무관한 준비물 — 한 번 만들고 기간만 바꿔 계산한다(DB 읽기 17번 방지)."""

    labs: dict
    pks: list[str]
    cur_d: dict
    base_d: dict
    # 추가 행의 월 값 — {연구소 pk: {얹힐 계정 키: 12개월}}.
    cur_extras: dict
    base_extras: dict
    # 같은 추가 행의 접지 않은 원본 — 줄을 이름째로 보여줄 때 쓴다.
    cur_extra_rows: list
    base_extra_rows: list
    cur_fx: tuple
    base_fx: tuple
    split_fx: bool
    basis: object
    plan_version_code: str
    note: str
    # 비교 달과 보는 달 사이에 상위가 바뀐 계정 — (코드, 그때 상위, 지금 상위). 초안에 적어 준다.
    moves: tuple = ()
    cp: CpBasis = NO_CP


def _extra_rows_at(db: Session, spec, ym: int) -> list:
    """그 버전 슬롯의 추가 행 목록(접지 않은 원본). 경영계획은 슬롯이 없어 속보(ym) 행을 쓴다."""
    spec_year, spec_month, spec_kind, _ = spec
    if not spec_kind:
        return []
    version_type = spec_kind if spec_kind in ("forecast", "actual") else "forecast"
    year, month = (
        (spec_year, spec_month) if spec_kind in ("forecast", "actual") else (ym_year(ym), ym_month(ym))
    )
    return read_extra_rows(db, yyyymm=yyyymm(year, month), version_type=version_type)


def _extras_at(db: Session, spec, ym: int) -> dict:
    """그 버전 슬롯의 추가 행 월 값 — {연구소 pk: {얹힐 계정 키: 12개월}}."""
    return extra_row_months(_extra_rows_at(db, spec, ym))


def _variance_setup(
    db: Session, ym: int, version_type: str, base_version: str,
    lab_scope: str, plan_version_code: str | None,
) -> _VarianceSetup:
    if base_version not in BASE_LABELS:
        raise HTTPException(400, "base_version은 prev(전실행) | prior(전년) | plan(경영계획)만 쓸 수 있다.")
    resolved = resolve_bases(db, ym, version_type, plan_version_code)
    basis = next(b for b in resolved.bases if b.key == base_version)
    if not basis.has_data:
        raise HTTPException(404, basis.fallback_note or f"{basis.label} 데이터가 없어 증감을 낼 수 없다.")

    labs = active_labs(db, ym)
    pks = scope_pks(labs, lab_scope)
    lab_pks = set(labs)

    cur_spec = (
        (ym_year(ym), ym_month(ym), "plan", resolved.version_code or resolved.default_plan_version_code)
        if version_type == "plan"
        else (ym_year(ym), ym_month(ym), version_type, "")
    )
    base_spec = basis_spec(basis)
    cur_d = load_basis(db, cur_spec, lab_pks)
    base_d = load_basis(db, base_spec, lab_pks)
    cur_extra_rows = _extra_rows_at(db, cur_spec, ym)
    base_extra_rows = _extra_rows_at(db, base_spec, ym)
    cur_extras = extra_row_months(cur_extra_rows)
    base_extras = extra_row_months(base_extra_rows)
    # 추가 행만 있어도 "데이터 있는 달"이다 — 기준월 판정(entries.has_summable_rows)과 맞춰야 404가 안 난다.
    if not cur_d and not cur_extras:
        raise HTTPException(404, f"{resolved.basis_label} 데이터가 없다.")
    # 비교 기준이 비면 증감이 전액 신규로 조용히 찍힌다 — 404로 막는다.
    if not base_d and not base_extras:
        raise HTTPException(
            404, f"{basis.label}({basis.resolved_label}) 데이터가 없어 증감을 낼 수 없다."
        )

    # 각 버전은 자기 환율로 원화 환산한다(경영계획은 경영 환율).
    split_fx = True
    cur_fx, base_fx = fx_specs(cur_spec, base_spec)
    note = (
        "환차 = 환율이 움직여서 변한 몫, 환차外 = 금액 자체의 증감이다. USD가 아닌 통화를 쓰는 "
        "연구소는 환차를 현지→$(fx_local)와 $→원(fx_usd)으로 가른다 — USD 연구소는 fx_local이 0이다."
    )
    if "plan" in (cur_spec[2], base_spec[2]):
        note += " 경영계획은 경영 환율로 원화 환산했다 — 환차는 경영 환율과 비교 버전 환율의 차이다."
    # 경영계획은 달별 계층이 없어 이동 문구는 속보 · 실적 비교에만 낸다.
    moves: tuple = ()
    if base_spec[2] in ("forecast", "actual"):
        base_ym = yyyymm(base_spec[0], base_spec[1])
        if base_ym != ym:
            moves = tuple(cost_groups.moves_between(db, base_ym, ym))
    cp = cp_basis(
        db, cur_spec, base_spec,
        bool(cur_d.get(CP_PK)), bool(base_d.get(CP_PK)),
        ym, ym, resolved.basis_label, basis.resolved_label,
    )
    if cp.note:
        note += " " + cp.note + ("." if cp.contract else "")
    return _VarianceSetup(
        labs, pks, cur_d, base_d, cur_extras, base_extras, cur_extra_rows, base_extra_rows,
        cur_fx, base_fx, split_fx, basis, basis.version_code, note, moves, cp
    )


CM_KEYS = ("krw", "usd", "loc")
_CM_UNIT = {
    "krw": "금액 단위는 원이다.",
    "usd": "금액 단위는 $다 — $→원 환차(fx_usd)는 없어 0이다.",
    "loc": "금액 단위는 연구소 현지통화다(CP는 계약 통화 $) — 환차는 없고 증감 전부가 환차外(fx_outside)다.",
}


def check_cm(cm: str) -> str:
    if cm not in CM_KEYS:
        raise HTTPException(400, f"cm은 krw · usd · loc 중 하나다: {cm}")
    return cm


def _cm_fields(st: "_VarianceSetup", cm: str) -> dict:
    """응답에 싣는 표시 통화 정보 — cm · 실제 통화 · 섞였는지. note 끝에 금액 단위 문장을 붙인다."""
    curs = _row_currencies(st, st.pks, cm)
    return {
        "cm": cm,
        "currency": {"krw": "KRW", "usd": "USD"}.get(cm) or " · ".join(sorted(curs)),
        "mixed_currency": cm == "loc" and len(curs) > 1,
        "note": st.note + " " + _CM_UNIT[cm],
    }


def compute_variance(
    db: Session,
    ym: int,
    version_type: str,
    base_version: str,
    period: str,
    lab_scope: str,
    plan_version_code: str | None,
    stage: str = "",
    cm: str = "krw",
) -> VarianceResult:
    """cm: 표시 통화 krw(원) | usd($) | loc(연구소 현지통화) — 증감분석 화면의 [표시 통화]와 같다."""
    check_cm(cm)
    ix = check_period(period, half=True)
    st = _variance_setup(db, ym, version_type, base_version, lab_scope, plan_version_code)
    cells = variance_cells(
        db, st.labs, st.pks, st.cur_d, st.base_d, ix, st.cur_fx, st.base_fx, st.split_fx,
        st.cur_extras, st.base_extras, cm=cm, cp=st.cp,
    )
    return VarianceResult(
        yyyymm=ym,
        version_type=version_type,
        stage=stage,
        base_version=base_version,
        base_label=st.basis.resolved_label,
        period=period,
        lab_scope=(lab_scope or "ALL"),
        plan_version_code=st.plan_version_code,
        rows=variance_rows(cells),
        fallback_note=st.basis.fallback_note,
        **_cm_fields(st, cm),
    )



# ---------- 증감사유 ----------
def reason_filters(key, model=VarianceReason, all_labs: bool = False):
    # 전 계정 공용 테이블이라 계정을 걸어야 한다 — 모든 조회의 단일 관문.
    # all_labs=True면 연구소 조건만 뺀다(연구소별 요약 표).
    # 경영계획 차수(version_code)까지 걸어 같은 연도 차수끼리 섞이지 않게 한다.
    return (
        model.account_key == ACCOUNT_KEY,
        model.yyyymm == key.yyyymm,
        model.version_type == key.version_type,
        model.stage == key.stage,
        model.base_version == key.base_version,
        model.period == key.period,
    ) + ((model.version_code == key.version_code,) if hasattr(model, "version_code") else ()) + (
        () if all_labs else (model.lab_scope == key.lab_scope,)
    )


def reason_out(row: VarianceReason, current_diff: float | None = None) -> VarianceReasonOut:
    return VarianceReasonOut(
        yyyymm=row.yyyymm,
        version_type=row.version_type,
        version_code=row.version_code,
        stage=row.stage,
        base_version=row.base_version,
        period=row.period,
        lab_scope=row.lab_scope,
        category_key=row.category_key,
        source_text=row.source_text,
        source_ko=row.source_ko,
        ai_draft=row.ai_draft,
        reason_text=row.reason_text,
        saved_diff=float(row.saved_diff) if row.saved_diff is not None else None,
        needs_recheck=row.needs_recheck,
        saved_at=row.saved_at.isoformat() if row.saved_at else "",
        current_diff=current_diff,
    )


# 저장 시점과 지금 증감액이 이만큼 벌어지면 "재확인 필요" — 환율 소수점 흔들림은 무시한다.
RECHECK_TOLERANCE_KRW = 1_000_000.0


def diff_by_category(
    db: Session, key, plan_version_code: str | None
) -> dict[str, tuple[float, float | None]]:
    """그 화면 조합의 계정별 (증감액, 증감률). 증감을 낼 수 없으면 빈 dict — 사유 조회는 막지 않는다."""
    if key.version_type == "plan" and getattr(key, "version_code", ""):
        plan_version_code = key.version_code
    try:
        result = compute_variance(
            db, key.yyyymm, key.version_type, key.base_version, key.period,
            key.lab_scope, plan_version_code, key.stage,
        )
    except HTTPException:
        return {}
    return {r.category_key: (r.diff, r.diff_pct) for r in result.rows}


def apply_recheck(row: VarianceReason, current_diff: float | None) -> None:
    """저장된 사유는 그대로 두고 재확인 플래그만 갱신한다 — 고칠지는 담당자가 정한다."""
    if not row.reason_text or row.saved_diff is None or current_diff is None:
        return
    row.needs_recheck = abs(float(row.saved_diff) - current_diff) >= RECHECK_TOLERANCE_KRW


def cache_translation(db: Session, source: str, ko: str, engine: str, guide_hash: str = "") -> None:
    """번역 1건을 /overseas/reason-translate와 같은 자리에 캐시한다("원문 1건 = 번역 1개").
    ko_text가 String(600)이라 길면 자른다. guide_hash가 없으면 지침을 바꿔도 옛 번역이 나온다."""
    text = ko[:600]
    stmt = pg_insert(TextTranslation).values(
        source_hash=source_hash(source), source_text=source, ko_text=text, engine=engine,
        guide_hash=guide_hash,
    )
    db.execute(
        stmt.on_conflict_do_update(
            index_elements=[TextTranslation.source_hash],
            set_={"ko_text": text, "engine": engine, "guide_hash": guide_hash, "updated_at": func.now()},
        )
    )
    db.commit()


# ---------- 증감 동인 표 ----------
DRIVER_OPS = {"ref", "div_elementwise", "sub", "sum"}


def check_factors(factors: list[VarianceDriverFactor]) -> list[dict]:
    if not factors:
        raise HTTPException(400, "factors(동인 행)가 비어 있다.")
    out: list[dict] = []
    for f in factors:
        if f.op not in DRIVER_OPS:
            raise HTTPException(400, f"알 수 없는 op: {f.op!r} ({' | '.join(sorted(DRIVER_OPS))}만 가능)")
        if not f.operands:
            raise HTTPException(400, f"{f.label!r}의 operands(계산 재료)가 비어 있다.")
        if f.op == "div_elementwise" and len(f.operands) != 2:
            raise HTTPException(400, f"{f.label!r}: div_elementwise는 operands가 정확히 2개여야 한다(분자, 분모).")
        out.append(f.model_dump())
    return out


def driver_value(cells: dict[str, dict[str, float]], factor: dict, side: str) -> float | None:
    """동인 한 줄의 값. 재료가 없으면 None(빈칸)이다 — 0으로 적으면 "0원"으로 읽힌다."""
    op, operands = factor.get("op", "ref"), factor.get("operands", [])
    vals = [cells[k][side] if k in cells else None for k in operands]
    if any(v is None for v in vals):
        return None
    if op == "ref":
        return vals[0]
    if op == "sum":
        return sum(vals)
    if op == "sub":
        return vals[0] - sum(vals[1:])
    return (vals[0] / vals[1]) if vals[1] else None


def driver_rows(cells: dict[str, dict[str, float]], factors: list[dict]) -> list[VarianceDriverRow]:
    rows: list[VarianceDriverRow] = []
    for f in factors:
        base = driver_value(cells, f, "base")
        cur = driver_value(cells, f, "cur")
        names = " ÷ ".join(CATEGORY_LABELS.get(k, k) for k in f.get("operands", []))
        rows.append(
            VarianceDriverRow(
                label=f.get("label", ""),
                unit=f.get("unit", "krw"),
                base=base,
                cur=cur,
                diff=(cur - base) if (base is not None and cur is not None) else None,
                diff_pct=pct_of(cur, base) if (base is not None and cur is not None) else None,
                basis_text=(
                    f"{f.get('label', '')} = {names}"
                    + (f" = {cur:,.0f}" if cur is not None else " = (재료 없음)")
                ),
            )
        )
    return rows


def driver_out(row: VarianceDriver, ym: int, version_type: str) -> VarianceDriverOut:
    created_here = (row.yyyymm, row.version_type) == (ym, version_type)
    return VarianceDriverOut(
        yyyymm=row.yyyymm,
        version_type=row.version_type,
        lab_scope=row.lab_scope,
        driver_key=row.driver_key,
        title=row.title,
        target_key=row.target_key,
        factors=[VarianceDriverFactor(**f) for f in (row.factors or [])],
        requested_text=row.requested_text,
        carry_over=row.carry_over,
        created_here=created_here,
        created_basis=ym_label(ym_year(row.yyyymm), ym_month(row.yyyymm), row.version_type),
        created_at=row.created_at.isoformat() if row.created_at else "",
    )


def visible_drivers(
    db: Session, ym: int, version_type: str, lab_scope: str
) -> list[VarianceDriver]:
    """이 버전에 붙인 동인 표 + 이전 버전에서 carry_over로 켜 둔 것. 같은 key면 이 버전 것이 이긴다."""
    rows = list(
        db.scalars(
            select(VarianceDriver)
            .where(VarianceDriver.account_key == ACCOUNT_KEY, VarianceDriver.lab_scope == lab_scope)
            .order_by(VarianceDriver.yyyymm)
        )
    )
    by_key: dict[str, VarianceDriver] = {}
    for r in rows:
        here = (r.yyyymm, r.version_type) == (ym, version_type)
        if here:
            by_key[r.driver_key] = r
        elif r.carry_over and r.yyyymm < ym and r.driver_key not in by_key:
            by_key[r.driver_key] = r
    return list(by_key.values())


# ---------- 실적 1차/2차 ----------
def stage_row(db: Session, yyyymm: int) -> CloseAccountStage | None:
    """그 연월 해외연구소의 결산 단계 행. "1차 완료"는 mapping_done 하나가 진실이다."""
    return db.scalar(
        select(CloseAccountStage).where(
            CloseAccountStage.account_key == ACCOUNT_KEY,
            CloseAccountStage.yyyymm == yyyymm,
        )
    )


def require_first_unlocked(db: Session, yyyymm: int, what: str) -> None:
    row = stage_row(db, yyyymm)
    if row is not None and row.first_locked:
        raise HTTPException(
            409,
            f"{ym_year(yyyymm)}년 {ym_month(yyyymm)}월 1차가 고정돼 있어 {what}를 고칠 수 없다. "
            "[1차 고정]을 해제한 뒤 다시 시도하라.",
        )


def stage_out(db: Session, yyyymm: int) -> ActualStageOut:
    row = stage_row(db, yyyymm)
    labs = active_labs(db, yyyymm)
    lab_codes = {lab.lab_code for lab in labs.values()}
    filled = db.scalar(
        select(func.count())
        .select_from(OverseasActualFirstRow)
        .where(
            OverseasActualFirstRow.yyyymm == yyyymm,
            OverseasActualFirstRow.lab_code.in_(lab_codes or {""}),
        )
    ) or 0
    close_done = bool(row and row.mapping_done)
    locked = bool(row and row.first_locked)
    note = (
        "실적결산 1차가 아직 끝나지 않아 1차 분석을 열 수 없다(가져올 ERP 약식 값이 없다)."
        if not close_done
        else "1차 값·사유가 고정돼 있다 — 고치려면 [1차 고정]을 해제해야 한다."
        if locked
        else f"1차 분석 입력: 연구소 {len(lab_codes)}개 중 {filled}개."
    )
    return ActualStageOut(
        yyyymm=yyyymm,
        close_first_done=close_done,
        first_locked=locked,
        first_locked_at=row.first_locked_at.isoformat() if row and row.first_locked_at else "",
        first_filled=filled,
        lab_count=len(lab_codes),
        note=note,
    )


def first_rows(db: Session, yyyymm: int) -> dict[str, OverseasActualFirstRow]:
    return {
        r.lab_code: r
        for r in db.scalars(
            select(OverseasActualFirstRow).where(OverseasActualFirstRow.yyyymm == yyyymm)
        )
    }


def lab_by_code(labs: dict[str, LabView]) -> dict[str, LabView]:
    """연구소 코드 → 대표 기준정보(파트 중 첫 번째). 1차는 파트 구분 없이 연구소 총액만 올라온다."""
    out: dict[str, LabView] = {}
    for lab in sorted(labs.values(), key=lambda x: (x.sort_order, x.pk)):
        out.setdefault(lab.lab_code, lab)
    return out


def compute_reason_check(
    db: Session,
    yyyymm: int | None = None,
    base_version: str = "prev",
    period: str = "y",
    version_type: str = "forecast",
    stage: str = "",
    lab_scope: str = "ALL",
    plan_version_code: str | None = None,
    threshold_pct: float = DEFAULT_REASON_THRESHOLD_PCT,
    threshold_amount: float = DEFAULT_REASON_THRESHOLD_AMOUNT,
) -> VarianceReasonCheck:
    """확정 직전 경고 — 연구소 합계 증감이 기준치를 넘었는데 사유가 비었거나 재확인이 필요한 연구소.

    사유는 증감분석 화면이 적는 자리를 본다 — 연구소마다 한 칸(lab_scope=연구소 코드, category_key="tot").
    실적은 화면이 2차(PL) 자리에 적으므로 stage를 비워 부르면 2차로 본다.
    증감률(threshold_pct)과 증감액(threshold_amount)을 **둘 다 넘을 때만** 건다 — 비율만 보면
    작은 연구소가 대거 걸린다. 금액만 보려면 threshold_pct=0. 비교 기준 금액이 0인 연구소는 증감률을 낼 수
    없어 뺀다. lab_scope가 ALL이면 모든 연구소, 연구소 코드면 그 연구소만 본다.
    확정을 막지는 않는다. yyyymm을 안 주면 지금 편성 기준월이다."""
    check_version_type_with_plan(version_type)
    ix = check_period(period)
    ym = basis_yyyymm(db, yyyymm)
    stage = check_stage(stage, version_type) or ("second" if version_type == "actual" else "")
    # 경영계획이면 사유 칸의 자리는 (계획 연도*100+1, 보고 있는 차수)다.
    ym, version_code = row_version_key(db, version_type, plan_version_code if version_type == "plan" else "", ym)
    if version_type == "plan":
        plan_version_code = version_code
    key = VarianceReasonIn(
        yyyymm=ym, version_type=version_type, version_code=version_code, stage=stage, base_version=base_version,
        period=period, lab_scope="ALL", category_key="",
    )
    saved = {
        r.lab_scope: r
        for r in db.scalars(
            select(VarianceReason).where(*reason_filters(key, all_labs=True), VarianceReason.category_key == "tot")
        )
    }

    st = _variance_setup(db, ym, version_type, base_version, "ALL", plan_version_code)
    rates = _period_rates(db, st, ix, {})
    missing: list[VarianceReasonGap] = []
    stale: list[VarianceReasonGap] = []
    for code, name, gpks in _lab_groups(st):
        if lab_scope != "ALL" and code != lab_scope:
            continue
        tot = variance_cells(
            db, st.labs, gpks, st.cur_d, st.base_d, ix, st.cur_fx, st.base_fx, st.split_fx,
            st.cur_extras, st.base_extras, rates, cp=st.cp,
        )["tot"]
        if not tot["base"]:
            continue
        diff, diff_pct = tot["cur"] - tot["base"], pct_of(tot["cur"], tot["base"])
        if abs(diff_pct) < threshold_pct or (threshold_amount and abs(diff) < threshold_amount):
            continue
        existing = saved.get(code)
        gap = VarianceReasonGap(
            lab_code=code, category_key="tot", label=name, diff=diff, diff_pct=diff_pct,
            reason_text=existing.reason_text if existing else "",
            needs_recheck=bool(existing and existing.needs_recheck),
        )
        if not gap.reason_text:
            missing.append(gap)
        elif gap.needs_recheck:
            stale.append(gap)

    # 어떤 기준으로 걸렀는지 문장에 밝힌다 — 안 밝히면 "사유 다 썼다"를 전체 기준으로 읽는다.
    crit = []
    if threshold_pct:
        crit.append(f"증감률 {threshold_pct:g}% 이상")
    if threshold_amount:
        crit.append(f"증감액 {threshold_amount / 1e8:,.1f}억원 이상")
    scope = " 그리고 ".join(crit) + "인" if crit else "증감이 있는"

    parts = []
    if missing:
        parts.append(f"{scope} 연구소 중 사유가 없는 연구소 {len(missing)}곳")
    if stale:
        parts.append(f"사유 저장 뒤 금액이 바뀌어 재확인이 필요한 연구소 {len(stale)}곳")
    note = (
        " · ".join(parts) + " — 확정을 막지는 않지만, 이대로 확정하면 사유 없이 보고된다."
        if parts
        else f"{scope} 연구소는 모두 사유가 적혀 있다."
    )
    return VarianceReasonCheck(
        threshold_pct=threshold_pct, threshold_amount=threshold_amount,
        missing=missing, stale=stale, note=note,
    )


def _non_labor_keys() -> tuple[str, ...]:
    """인건비外 줄에 적을 수 있는 계정 키(금액 행 · 그룹 합계/참고 행/인건비 잎 제외).

    계정 목록은 공통코드로 다시 읽힐 수 있어 상수로 굳히지 않고 부를 때마다 만든다.
    """
    return tuple(
        key for key, _level, unit, memo in AGGREGATE_ROWS
        if unit == "krw" and not memo and key not in GROUP_CALC
        and key not in reason_draft.NON_LABOR_EXCLUDE
    )


def _labor_local(
    labs: dict[str, LabView], pks: list[str], data: dict, extras: dict,
    rate: dict[str, list[float]], ix: tuple[int, ...], cp: CpBasis, side: str,
) -> float:
    """인건비를 **현지통화**로 합친 금액(기간 합) — 분석 초안의 인당 인건비에만 쓴다.

    labor_split의 per_head는 원화 기준이라 연구소 담당자가 읽는 초안에는 맞지 않는다.
    환율을 못 찾으면 $ 그대로 둔다.
    """
    leaves, tree = resolve_leaves("labor"), group_tree("labor")
    total = 0.0
    for pk in pks:
        lab = labs[pk]
        lc = lab.currency if lab.currency and lab.currency != "USD" else None
        cats, extra = data.get(pk, {}), extras.get(pk, {})
        if cp.applies(pk, "labor"):
            total += sum(cp.usd(side, "labor", j) for j in ix)
            continue
        for j in ix:
            value = sum(n(month_value(cats, leaf, j)) for leaf in leaves) + extra_total(extra, tree, j)
            local_rate = rate.get(lc, [0.0] * 12)[j] if lc else 0.0
            total += value * (local_rate if local_rate > 0 else 1.0)
    return total


def _lab_currency(
    labs: dict[str, LabView], pks: list[str], rate: dict[str, list[float]], cp: CpBasis
) -> tuple[str, str]:
    """(표시용 통화, 현지통화 코드). 환율을 못 찾으면 금액이 $로 남으므로 표시도 $다. 계약 금액으로 보는 CP도 $다."""
    if any(cp.applies(pk, "tot") for pk in pks):
        return "$", ""
    code = next((labs[pk].currency for pk in pks if labs[pk].currency), "") or "USD"
    if code == "USD":
        return "$", ""
    rates = rate.get(code) or []
    return (code, code) if any(r > 0 for r in rates) else ("$", "")


def _lab_draft(
    st: _VarianceSetup,
    gpks: list[str],
    cells: dict[str, dict[str, float]],
    sp: LaborSplitLab | None,
    rates: tuple[dict[str, list[float]], dict[str, list[float]]],
    ix: tuple[int, ...],
) -> str:
    """연구소 한 곳의 [분석 초안](연간). 연간 칸의 값을 다시 계산하지 않고 그대로 문장으로 넘긴다."""
    rate_cur, rate_base = rates
    tot, labor, hc = cells["tot"], cells["labor"], cells["hc"]
    currency, local = _lab_currency(st.labs, gpks, rate_cur, st.cp)
    loc_cur = _labor_local(st.labs, gpks, st.cur_d, st.cur_extras, rate_cur, ix, st.cp, "cur")
    loc_base = _labor_local(st.labs, gpks, st.base_d, st.base_extras, rate_base, ix, st.cp, "base")
    return reason_draft.build(reason_draft.DraftInputs(
        cur_total=tot["cur"], base_total=tot["base"], diff=tot["cur"] - tot["base"],
        fx=tot["fx_local"] + tot["fx_usd"], fx_local=tot["fx_local"], fx_outside=tot["fx_outside"],
        labor_outside=labor["fx_outside"],
        non_labor_outside=tot["fx_outside"] - labor["fx_outside"],
        hc_base=hc["base"], hc_cur=hc["cur"],
        splittable=sp is not None,
        hc_effect=sp.hc_effect if sp else 0.0,
        rate_effect=sp.rate_effect if sp else 0.0,
        per_head_base=(loc_base / hc["base"]) if hc["base"] > 0 else 0.0,
        per_head_cur=(loc_cur / hc["cur"]) if hc["cur"] > 0 else 0.0,
        currency=currency, local_currency=local,
        categories=tuple(
            (CATEGORY_LABELS.get(key, key), cells[key]["fx_outside"])
            for key in _non_labor_keys() if key in cells
        ),
        rate_base=tuple(rate_base.get("USD") or ()),
        rate_cur=tuple(rate_cur.get("USD") or ()),
        moves=tuple(
            (CATEGORY_LABELS.get(c, c), _parent_label(old), _parent_label(new))
            for c, old, new in st.moves
            if c in cells and (cells[c]["cur"] or cells[c]["base"])
        ),
    ))


def side_usd(st, side: str, pks: list[str], group: str, j: int) -> float:
    """그 달(j) 그 묶음(tot · labor)의 $ 금액 — 추가 행 포함, CP는 계약 금액. side: cur | base

    variance_cells가 환율을 곱하기 전에 쓰는 금액과 같아야 한다 — 엑셀 '계산 근거'가 이 값에서 다시 계산한다.
    st: cur_d · base_d · cur_extras · base_extras · cp를 가진 준비물(증감분석 · 시뮬레이션 공용).
    """
    data, extras = (st.cur_d, st.cur_extras) if side == "cur" else (st.base_d, st.base_extras)
    leaves, tree = resolve_leaves(group), group_tree(group)
    total = 0.0
    for pk in pks:
        if st.cp.applies(pk, group):
            total += st.cp.usd(side, group, j)
            continue
        cats, extra = data.get(pk, {}), extras.get(pk, {})
        total += sum(n(month_value(cats, leaf, j)) for leaf in leaves) + extra_total(extra, tree, j)
    return total


def _basis_rows(
    st: _VarianceSetup, groups: list[tuple[str, str, list[str], bool]],
    rate_cur: dict[str, list[float]], rate_base: dict[str, list[float]],
) -> list[VarianceLabBasisRow]:
    """엑셀 '계산 근거' 줄 — 연구소 × 1~12월 × (전체 · 인건비)의 $ 금액과 그 달 환율."""
    rows: list[VarianceLabBasisRow] = []
    for code, name, gpks, is_total in groups:
        if is_total:
            continue
        contract = any(st.cp.applies(pk, "tot") for pk in gpks)
        code_cur = next((st.labs[pk].currency for pk in gpks if st.labs[pk].currency), "") or "USD"
        local = None if contract or code_cur == "USD" else code_cur
        for j in range(12):
            la = (rate_cur.get(local) or [0.0] * 12)[j] if local else 0.0
            lb = (rate_base.get(local) or [0.0] * 12)[j] if local else 0.0
            # 두 쪽 현지 환율이 다 있어야 현지→$를 가른다(fx_amounts와 같은 조건). 아니면 $로 계산한 줄이다.
            split = la > 0 and lb > 0
            for part, group in (("전체", "tot"), ("인건비", "labor")):
                rows.append(VarianceLabBasisRow(
                    lab_code=code, lab_name=name, currency=local if split else "USD", month=j + 1, part=part,
                    cur_usd=side_usd(st, "cur", gpks, group, j), base_usd=side_usd(st, "base", gpks, group, j),
                    cur_krw_rate=rate_cur["USD"][j], base_krw_rate=rate_base["USD"][j],
                    cur_loc_rate=la if split else 1.0, base_loc_rate=lb if split else 1.0,
                ))
    return rows


def _parent_label(code: str | None) -> str:
    return CATEGORY_LABELS.get(code, code) if code else "최상위"


def _lab_groups(st: _VarianceSetup) -> list[tuple[str, str, list[str]]]:
    """연구소 단위 묶음 (연구소 코드, 연구소명, pk 목록) — 파트가 있으면 파트를 합친다. 기준정보 순서."""
    by_code: dict[str, list[str]] = {}
    names: dict[str, str] = {}
    for pk in st.pks:
        lab = st.labs[pk]
        by_code.setdefault(lab.lab_code, []).append(pk)
        names.setdefault(lab.lab_code, lab.lab_name)
    return [
        (code, names[code], gpks)
        for code, gpks in sorted(by_code.items(), key=lambda kv: (st.labs[kv[1][0]].sort_order, kv[0]))
    ]


def _period_rates(db: Session, st: _VarianceSetup, ix: tuple[int, ...], cache: dict) -> tuple[dict, dict]:
    """그 기간의 (지금 버전, 비교 기준) 환율 배열."""
    all_local = {
        st.labs[pk].currency for pk in st.pks
        if st.labs[pk].currency and st.labs[pk].currency != "USD"
    } if st.split_fx else set()
    rc = rate_arrays(db, *st.cur_fx, all_local, ix, cache=cache)
    rb = rate_arrays(db, *st.base_fx, all_local, ix, cache=cache) if st.split_fx else rc
    return rc, rb


def compute_variance_labs(
    db: Session,
    ym: int,
    version_type: str,
    base_version: str,
    plan_version_code: str | None,
    stage: str = "",
    with_basis: bool = False,
    cm: str = "krw",
) -> VarianceLabsResult:
    """증감분석 **연구소별** 요약 표 — 19기간(연간 · 반기 · 분기 · 월) × 연구소. 계정별 표(compute_variance_table)의 짝이다.

    같은 준비물(_variance_setup)로 계산해야 위아래 표 숫자가 맞는다. 인건비 분해는 labor_split 값을
    붙이고, 분해할 수 없는 비교 기준이면 splittable=false다.

    cm: 표시 통화(fx_amounts) — krw 원 | usd $ | loc 연구소 현지통화. 인건비 분해는 원화 금액이라 krw에서만 붙이고,
    [분석 초안]은 통화와 상관없이 원화 값으로 쓴다. loc에서 통화가 둘 이상 섞인 줄(전체 연구소 등)은 mixed_currency=true다.
    """
    st = _variance_setup(db, ym, version_type, base_version, "ALL", plan_version_code)

    # 표의 행: 맨 위 "전체 연구소" + 연구소(파트가 있으면 파트를 합친 연구소 단위)
    groups: list[tuple[str, str, list[str], bool]] = [("ALL", "전체 연구소", list(st.pks), True)]
    groups += [(code, name, gpks, False) for code, name, gpks in _lab_groups(st)]

    # 인건비 분해: 한 번 준비하고 기간마다 돌린다.
    split_by_period: dict[str, dict[str, LaborSplitLab]] = {}
    try:
        if cm != "krw":
            raise HTTPException(status_code=400, detail="인건비 분해는 원화 금액만")
        inp = labor_split_prepare(db, ym, base_version, "ALL", version_type, plan_version_code)
        for period, ix in DETAIL_PERIOD_IX.items():
            res = labor_split_for(db, inp, period, ix)
            # labor_split은 pk 단위다 — 표는 연구소 단위라 파트를 합친다.
            merged: dict[str, LaborSplitLab] = {}
            for row in res.labs:
                code = st.labs[row.lab_pk].lab_code if row.lab_pk in st.labs else row.lab_pk
                cur = merged.get(code)
                if cur is None:
                    merged[code] = row.model_copy()
                else:
                    for f in ("hc_base", "hc_cur", "hc_effect", "rate_effect", "unsplit", "fx_outside"):
                        setattr(cur, f, getattr(cur, f) + getattr(row, f))
            # 단가(금액 ÷ 인원)는 합칠 수 없다 — 합친 줄은 비우고 전체 줄만 서버 값을 쓴다.
            for row in merged.values():
                row.per_head_base = 0.0
                row.per_head_cur = 0.0
            merged["ALL"] = LaborSplitLab(
                lab_pk="ALL", lab_name="전체 연구소", currency="",
                hc_base=res.hc_base, hc_cur=res.hc_cur,
                per_head_base=res.per_head_base, per_head_cur=res.per_head_cur,
                hc_effect=res.hc_effect, rate_effect=res.rate_effect,
                unsplit=res.unsplit, fx_outside=res.fx_outside,
            )
            split_by_period[period] = merged
    except HTTPException:
        # 분해할 수 없는 비교 기준이면 칸만 비운다 — 표 자체는 그려야 한다.
        split_by_period = {}

    # 기간별 환율을 미리 한 번씩 읽는다.
    fx_cache: dict = {}
    rates_by_period = {period: _period_rates(db, st, ix, fx_cache) for period, ix in DETAIL_PERIOD_IX.items()}

    rows: list[VarianceLabRow] = []
    for code, name, gpks, is_total in groups:
        cells: dict[str, VarianceLabCell] = {}
        # 증감사유 초안은 연간 기준 한 개다(사유 칸이 기간별로 나뉘지 않는다).
        draft = ""
        for period, ix in DETAIL_PERIOD_IX.items():
            c = variance_cells(
                db, st.labs, gpks, st.cur_d, st.base_d, ix, st.cur_fx, st.base_fx, st.split_fx,
                st.cur_extras, st.base_extras, rates_by_period[period], cm=cm, cp=st.cp,
            )
            tot, lab_cell = c["tot"], c["labor"]
            sp = (split_by_period.get(period) or {}).get(code)
            if period == "y" and not is_total:
                ck = c if cm == "krw" else variance_cells(
                    db, st.labs, gpks, st.cur_d, st.base_d, ix, st.cur_fx, st.base_fx, st.split_fx,
                    st.cur_extras, st.base_extras, rates_by_period[period], cp=st.cp,
                )
                draft = _lab_draft(st, gpks, ck, sp, rates_by_period[period], ix)
            cells[period] = VarianceLabCell(
                base=tot["base"], cur=tot["cur"], diff=tot["cur"] - tot["base"],
                fx=tot["fx_local"] + tot["fx_usd"], fx_local=tot["fx_local"], fx_usd=tot["fx_usd"],
                fx_outside=tot["fx_outside"],
                labor_outside=lab_cell["fx_outside"],
                non_labor_outside=tot["fx_outside"] - lab_cell["fx_outside"],
                # 환차外 ($→원화 기준) = 증감 − $→원 = 환차外 + 현지→$
                fx_outside_usd_basis=tot["fx_outside"] + tot["fx_local"],
                labor_outside_usd_basis=lab_cell["fx_outside"] + lab_cell["fx_local"],
                non_labor_outside_usd_basis=(tot["fx_outside"] + tot["fx_local"])
                - (lab_cell["fx_outside"] + lab_cell["fx_local"]),
                splittable=sp is not None,
                hc_base=sp.hc_base if sp else 0.0, hc_cur=sp.hc_cur if sp else 0.0,
                per_head_base=sp.per_head_base if sp else 0.0,
                per_head_cur=sp.per_head_cur if sp else 0.0,
                hc_effect=sp.hc_effect if sp else 0.0, rate_effect=sp.rate_effect if sp else 0.0,
                unsplit=sp.unsplit if sp else 0.0,
            )
        curs = _row_currencies(st, gpks, cm)
        rows.append(VarianceLabRow(
            lab_code=code, lab_name=name, is_total=is_total, cells=cells, reason_draft=draft,
            currency="" if is_total else " · ".join(sorted(curs)),
            mixed_currency=cm == "loc" and len(curs) > 1,
        ))

    return VarianceLabsResult(
        yyyymm=ym, version_type=version_type, stage=stage,
        base_version=base_version, base_label=st.basis.resolved_label, plan_version_code=st.plan_version_code,
        labs=rows, basis=_basis_rows(st, groups, *rates_by_period["y"]) if with_basis else [],
        cp_contract=st.cp.contract, cp_note=st.cp.note, fallback_note=st.basis.fallback_note,
        note=st.note + " " + _CM_UNIT[cm],
    )


def _row_currencies(st, pks: list[str], cm: str) -> set[str]:
    """한 줄(연구소 · 전체)이 표시하는 통화. loc에서 CP는 계약 통화($)로 계산하므로 'USD (계약)'이다."""
    out: set[str] = set()
    for pk in pks:
        lab = st.labs[pk]
        if cm == "loc" and st.cp.applies(pk, "tot"):
            out.add("USD (계약)")
        else:
            out.add(lab.currency or "USD")
    return out


def compute_variance_table(
    db: Session,
    ym: int,
    version_type: str,
    base_version: str,
    lab_scope: str,
    plan_version_code: str | None,
    stage: str = "",
    cm: str = "krw",
) -> VarianceTable:
    """증감분석 화면이 그리는 표 전체 — 기간 전부 × 계정 전부.

    준비물은 한 번만 만들고 기간만 바꿔 돈다. 기간마다 서버가 따로 계산한다 — 인력(평균)·비율은
    월 값을 더해 분기를 만들 수 없다.

    cm: 표시 통화 krw(원) | usd($) | loc(연구소 현지통화) — 연구소별 요약 표(compute_variance_labs)와 같은 식이다.
    인건비 분해(인원 · 단가 효과)는 원화 금액이라 krw에서만 붙인다.
    """
    check_cm(cm)
    st = _variance_setup(db, ym, version_type, base_version, lab_scope, plan_version_code)
    # 기간별 환율을 미리 읽는다 — 추가 행도 같은 환율을 써야 얹힌 계정 합계와 맞는다.
    local_curs = {
        st.labs[pk].currency for pk in st.pks
        if st.labs[pk].currency and st.labs[pk].currency != "USD"
    } if st.split_fx else set()
    rates_by_period: dict[str, tuple[dict, dict]] = {}
    fx_cache: dict = {}
    for period, ix in DETAIL_PERIOD_IX.items():
        rc = rate_arrays(db, *st.cur_fx, local_curs, ix, cache=fx_cache)
        rb = rate_arrays(db, *st.base_fx, local_curs, ix, cache=fx_cache) if st.split_fx else rc
        rates_by_period[period] = (rc, rb)
    periods = {
        period: variance_rows(
            variance_cells(
                db, st.labs, st.pks, st.cur_d, st.base_d, ix, st.cur_fx, st.base_fx, st.split_fx,
                st.cur_extras, st.base_extras, rates_by_period[period], cm=cm, cp=st.cp,
            )
        )
        for period, ix in DETAIL_PERIOD_IX.items()
    }

    # CP 개발비(매출) · 인건비는 계약 금액이고 하위 계정은 PL이라 위아래 합이 어긋난다 — 그 차이(계약 − PL)를 줄로 준다.
    cp_adjust: dict[str, list[VarianceRow]] = {}
    if st.cp.contract and CP_PK in st.pks:
        for period, ix in DETAIL_PERIOD_IX.items():
            contract, pl = (
                variance_cells(
                    db, st.labs, [CP_PK], st.cur_d, st.base_d, ix, st.cur_fx, st.base_fx, st.split_fx,
                    st.cur_extras, st.base_extras, rates_by_period[period], cm=cm, cp=cp,
                )
                for cp in (st.cp, NO_CP)
            )
            gap = {key: {f: contract[key][f] - pl[key][f] for f in contract[key]} for key in contract}
            cp_adjust[period] = [r for r in variance_rows(gap) if r.category_key in CONTRACT_KEYS]

    # 인건비 분해도 같이 담는다(인건비 행 펼침). 분해할 수 없으면 빈 dict — 0으로 주면 "분해했는데 0"으로 읽힌다.
    split: dict[str, LaborSplitTotals] = {}
    try:
        if cm != "krw":
            raise HTTPException(status_code=400, detail="인건비 분해는 원화 금액만")
        inp = labor_split_prepare(db, ym, base_version, lab_scope, version_type, plan_version_code)
        split = {}
        for period, ix in DETAIL_PERIOD_IX.items():
            res = labor_split_for(db, inp, period, ix)
            split[period] = LaborSplitTotals(**{f: getattr(res, f) for f in LaborSplitTotals.model_fields})
    except HTTPException:
        split = {}
    return VarianceTable(
        yyyymm=ym,
        version_type=version_type,
        stage=stage,
        base_version=base_version,
        base_label=st.basis.resolved_label,
        lab_scope=(lab_scope or "ALL"),
        plan_version_code=st.plan_version_code,
        periods=periods,
        labor_split=split,
        extras=extra_variance_rows(st, rates_by_period, cm),
        cp_contract=st.cp.contract and CP_PK in st.pks,
        cp_note=st.cp.note if CP_PK in st.pks else "",
        cp_adjust=cp_adjust,
        fallback_note=st.basis.fallback_note,
        **_cm_fields(st, cm),
    )
