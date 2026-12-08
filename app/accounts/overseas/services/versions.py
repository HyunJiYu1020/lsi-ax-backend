"""버전·비교 기준 해석 — "지금 보고 있는 버전이 무엇이고, 무엇과 비교하는가".

왜 따로 두나: 증감분석 말고도 같은 해석이 필요한 쪽(집계표 · 인건비율 · 인건비 분해)이 있다.
이 해석이 services/variance.py 안에 있으면 그쪽이 variance를 import해야 하는데, variance는
labor_split을 import한다 — labor_split이 거꾸로 variance를 쓰면 순환이 된다. 버전 해석은
증감분석의 일이 아니라 **계정 전체의 공용 어휘**다.

여기 있는 규칙:
- 버전은 (연, 월, 종류[, 경영계획 차수])로 가리킨다. 종류는 forecast(속보) · actual(실적) ·
  plan(경영계획)이고, 월을 안 주고 "지금"으로 두면 DB에 들어온 가장 최근 속보 월이 된다.
- "전실행"은 이름만으로 뜻이 통하지 않는다 — 1월 속보에서는 전년 12월 실적이고, 실적 버전에서는
  같은 달 속보다. 그래서 라벨까지 서버가 만들어 내려준다(resolve_bases).
- 경영계획 차수는 ★ → 확정 → 최신 순으로 고른다(services/entries.pick_plan_version_code 한 곳).
- 금액은 plan이면 management_plan_entries, 나머지는 cost_entries에서 읽는다(load_basis).
"""

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from dataclasses import dataclass

from app.db.session import FINAL_VIEW
from app.shared.core.periods import ym_month, ym_year, yyyymm
from app.accounts.overseas.services.aggregate import extra_row_months
from app.accounts.overseas.services.extra_rows import read_extra_rows
from app.accounts.overseas.services.fxcalc import rate_arrays
from app.accounts.overseas.services.entries import (
    current_basis_yyyymm,
    entry_months_bulk,
    filled_cost_yyyymm,
    has_summable_rows,
    pick_plan_version_code,
    plan_entry_months_bulk,
)
from app.accounts.overseas.services.labs import ACCOUNT_KEY, LabView, is_summable, lab_views
from app.shared.models.common import CostEntry
from app.shared.models.plan import ManagementPlanEntry, ManagementPlanVersion
from app.shared.models.version import Version
from app.accounts.overseas.schemas import PlanRevisionOut, VarianceBasisOut, VarianceBasisResult

BASE_LABELS = {"prev": "전실행", "prior": "전년", "plan": "경영계획"}
# 경영계획 버전을 보고 있을 때의 이름. 경영계획은 다음 해를 편성하는 것이라 같은 자리라도 뜻이 한
# 칸씩 밀린다: 전전년(전전년 12월 실적) · 전년(가장 최근 속보·실적) · 전실행(같은 해 이전 차수).
PLAN_BASE_LABELS = {"prev": "전년", "prior": "전전년", "plan": "전실행"}
VERSION_TYPE_LABELS = {"forecast": "속보", "actual": "실적", "plan": "경영계획"}


def ym_label(year: int, month: int, version_type: str) -> str:
    """"26.09 속보" — 화면·엑셀·챗봇이 같은 문장을 쓰게 하려고 라벨을 한 군데서 만든다."""
    return f"{year % 100:02d}.{month:02d} {VERSION_TYPE_LABELS.get(version_type, version_type)}"


def basis_yyyymm(db: Session, ym: int | None) -> int:
    """요청이 준 편성 기준연월(YYYYMM). 안 주면 지금 편성 기준월(DB에 들어온 가장 최근 속보 연월)이고,
    속보가 하나도 없으면 올해 1월이다. 월 자리가 1~12가 아니면 400."""
    if not ym:
        from datetime import date

        ym = current_basis_yyyymm(db) or yyyymm(date.today().year, 1)
    if not 1 <= ym_month(ym) <= 12:
        raise HTTPException(400, f"yyyymm의 월 자리는 01~12여야 한다: {ym!r}")
    return ym


def basis_spec(b: VarianceBasisOut) -> tuple[int, int, str, str]:
    """비교 기준 한 칸 → load_basis가 받는 (연, 월, version_type, 차수). 경영계획은 월이 없어 0이다."""
    if b.version_type == "plan":
        return b.year, 0, "plan", b.version_code
    return ym_year(b.yyyymm), ym_month(b.yyyymm), b.version_type, b.version_code


def check_version_type_with_plan(version_type: str) -> str:
    if version_type not in ("forecast", "actual", "plan"):
        raise HTTPException(400, "version_type은 forecast(속보) | actual(실적) | plan(경영계획)만 쓸 수 있다.")
    return version_type


# ---------- 비교 기준 해석 ----------
# "그 버전에 데이터가 있나"는 **계산이 실제로 읽는 집합**으로 판정한다(entries.has_summable_rows ·
# filled_cost_yyyymm). 행이 하나라도 있으면 있다고 보면, 값이 없는 줄 하나만 들어간 달이
# "속보가 있는 달"로 집힌다 — 그 달로 화면이 열리고 증감분석은 "데이터가 없다"로 404를 낸다.
def has_cost_data(db: Session, version_type: str, yyyymm: int) -> bool:
    return has_summable_rows(db, version_type, yyyymm)


def latest_cost_yyyymm(db: Session, version_type: str, before: int | None = None) -> int | None:
    """그 버전 종류에서 데이터가 실제로 들어있는 가장 최근 편성 연월. before를 주면 그보다 앞선 것만."""
    return filled_cost_yyyymm(db, version_type, before=before) or None


def plan_revisions(db: Session, year: int) -> list[PlanRevisionOut]:
    rows = list(
        db.scalars(
            select(ManagementPlanVersion)
            .where(ManagementPlanVersion.year == year)
            .order_by(ManagementPlanVersion.version_code)
        )
    )
    return [
        PlanRevisionOut(
            version_code=r.version_code,
            label=f"{r.version_code} ★" if r.is_final else r.version_code,
            is_final=r.is_final,
            is_confirmed=r.is_confirmed,
            finalized_at=r.finalized_at.isoformat() if r.finalized_at else "",
        )
        for r in rows
    ]


def row_version_key(db: Session, version_type: str, version_code: str | None, ym: int) -> tuple[int, str]:
    """증감사유 · 외주용역 · 증감사유 회신 행의 (yyyymm, version_code) 자리를 정한다.

    속보 · 실적은 (그 달, '')이다. 경영계획은 달이 없는 버전이라 (계획 연도*100+1, 차수)다 — 2027년 계획을
    2026년 11월에 써도 2027년 자리에 모여야 같은 계획의 행이 편성한 달마다 흩어지지 않는다(models/common.py
    PLAN_YYYYMM_CHECK 설명). ym의 연도만 읽고 월 자리는 01로 맞춘다.
    차수를 안 주면 그 해 기본 차수(★ → 확정 → 최신)다. 그 해에 없는 차수면 400.

    확정된 차수라고 막지 않는다 — 화면은 업로드를 반영할 때 받아 둔 모든 자리(전실행 · 경영계획 자리 포함)의
    회신 · 외주용역을 같이 다시 보내므로, 확정 차수(보통 ★)를 막으면 속보 화면의 업로드 저장까지 통째로 실패한다."""
    if version_type not in VERSION_TYPE_LABELS:
        raise HTTPException(400, f"version_type은 forecast | actual | plan만 쓸 수 있다: {version_type!r}")
    if version_type != "plan":
        if version_code:
            raise HTTPException(400, "version_code(경영계획 차수)는 version_type=plan일 때만 쓴다 — 속보·실적은 비워라.")
        return ym, ""
    year = ym_year(ym)
    revisions = plan_revisions(db, year)
    code = version_code or default_plan_version_code(revisions)
    rev = next((r for r in revisions if r.version_code == code), None)
    if rev is None:
        raise HTTPException(400, f"{year}년에 그런 경영계획 차수가 없다: {code or '(차수 없음)'!r}")
    return yyyymm(year, 1), code


def default_plan_version_code(revisions: list[PlanRevisionOut]) -> str:
    """기본 차수 = ★(그 연도의 공식 비교 기준) → **확정된 차수 중 최신** → 가장 최근 차수.

    규칙 자체는 `services/entries.pick_plan_version_code` 한 곳에 있다 — 집계·증감·`/overseas/state`가
    서로 다른 차수를 보면 같은 화면에서 숫자가 갈린다. 마지막 단계(작성 중 차수)까지 내려가는
    이유는 경영계획 대비 칸을 빈 화면으로 두지 않으려는 것이고, 어느 차수를 보고 있는지는
    라벨(`label`의 ★·`resolved_label`)로 밝힌다."""
    return pick_plan_version_code(revisions)


def prev_spec(db: Session, year: int, month: int, version_type: str) -> tuple[int, int, str, str]:
    """전실행 = 직전 버전. (연, 월, version_type, 못 낼 때의 안내) 를 돌려준다.

    버전은 "그 달 속보 → 그 달 실적 → 다음 달 속보 → …" 순서로 흐른다. 그래서
    - 속보의 직전 버전은 지난달 실적이고, 1월 속보는 전년 12월 실적이다(연도를 넘어간다).
    - 실적의 직전 버전은 같은 달 속보다 — 실적은 그 달 속보를 실행한 결과라서 그것과 맞대보는 게
      "전실행"의 뜻이다.
    그 자리에 데이터가 없으면 **다른 버전으로 대신하지 않는다** — 전실행 대비 증감을 낼 수 없다고
    밝힌다(has_data=False). 11월 실적을 10월 실적과 비교한 값은 "전실행 대비"가 아니다."""
    if version_type == "actual":
        ty, tm, tkind = year, month, "forecast"
    elif month == 1:
        ty, tm, tkind = year - 1, 12, "actual"
    else:
        ty, tm, tkind = year, month - 1, "actual"
    if has_cost_data(db, tkind, yyyymm(ty, tm)):
        return ty, tm, tkind, ""
    return ty, tm, tkind, f"{ym_label(ty, tm, tkind)} 데이터가 없어 전실행 대비 증감을 낼 수 없습니다."


def prior_spec(db: Session, year: int, month: int) -> tuple[int, int, str, str]:
    """전년 = 전년 12월 실적. 없으면 다른 버전으로 대신하지 않고 전년 대비 증감을 낼 수 없다고
    밝힌다(prev_spec과 같은 이유)."""
    ty, tm, tkind = year - 1, 12, "actual"
    if has_cost_data(db, tkind, yyyymm(ty, tm)):
        return ty, tm, tkind, ""
    return ty, tm, tkind, "전년 12월 실적이 없어 전년 대비 증감을 낼 수 없습니다."


def plan_creation_prev(db: Session, year: int, version_code: str) -> tuple[int, int, str, str]:
    """경영계획 버전을 편성할 때의 전실행 = "생성 시점 최근 버전".

    경영계획은 특정 달에 매여 있지 않아서 "지난달 실적"이라는 말이 성립하지 않는다. 대신 그 차수를
    만든 시점에 가장 최근이던 버전과 비교한다 — 그게 그때 담당자가 실행 중이던 계획이다. 차수를
    만든 시각 이후에 열린 버전은 보지 않는다(나중에 열린 버전으로 비교 기준이 소급해서 바뀌면,
    이미 보고한 경영계획 대비 증감이 달라진다)."""
    plan = db.scalar(
        select(ManagementPlanVersion).where(
            ManagementPlanVersion.year == year, ManagementPlanVersion.version_code == version_code
        )
    )
    created = plan.created_at if plan else None
    stmt = select(Version).order_by(Version.yyyymm.desc(), Version.version_type.desc())
    if created is not None:
        stmt = stmt.where(Version.created_at <= created)
    row = db.scalars(stmt.limit(1)).first()
    if row is None:
        return 0, 0, "", "경영계획 생성 시점에 열린 버전이 없어 전실행 대비 증감을 낼 수 없습니다."
    note = ""
    if not has_cost_data(db, row.version_type, row.yyyymm):
        note = f"{ym_label(ym_year(row.yyyymm), ym_month(row.yyyymm), row.version_type)}에 저장된 데이터가 없어 전실행 대비 증감을 낼 수 없습니다."
    return ym_year(row.yyyymm), ym_month(row.yyyymm), row.version_type, note


def plan_compare_version_code(db: Session, year: int, cur_version_code: str, revisions: list[PlanRevisionOut]) -> str:
    """경영계획 버전의 "전실행" = 같은 해의 **이전 차수**. 담당자가 고른 차수(compare_version_code)가
    있고 그게 지금 차수보다 앞이면 그것, 아니면 바로 앞 차수. 앞 차수가 없으면(P00) 빈 문자열."""
    earlier = [r.version_code for r in revisions if r.version_code < cur_version_code]
    if not earlier:
        return ""
    row = db.get(ManagementPlanVersion, (year, cur_version_code))
    chosen = row.compare_version_code if row else None
    return chosen if chosen in earlier else earlier[-1]


def resolve_bases(
    db: Session, ym: int, version_type: str, plan_version_code: str | None = None
) -> VarianceBasisResult:
    """비교 기준 세 자리(prev · prior · plan)를 실제 버전으로 푼다.

    plan_version_code의 뜻은 version_type에 따라 다르다:
    - 속보 · 실적: "경영계획 대비"에 쓸 차수(없으면 ★).
    - 경영계획: **지금 보고 있는 차수**(없으면 ★). 이때 세 자리는
      prev(전년) = 그 차수를 만들 때 가장 최근이던 속보·실적,
      prior(전전년) = 전전년 12월 실적(경영계획 Y는 Y-1년에 편성하므로 그 전년의 마감 실적),
      plan(전실행) = 같은 해 이전 차수(plan_compare_version_code — 담당자가 고를 수 있다).

    ym은 편성 기준연월(YYYYMM)이다."""
    year, month = ym_year(ym), ym_month(ym)
    revisions = plan_revisions(db, year)
    default_plan = default_plan_version_code(revisions)
    chosen_plan = plan_version_code or default_plan
    if plan_version_code and all(r.version_code != plan_version_code for r in revisions):
        raise HTTPException(404, f"{year}년에 그런 경영계획 차수가 없다: {plan_version_code!r}")

    if version_type == "plan":
        return _resolve_plan_bases(db, ym, chosen_plan, revisions, default_plan)

    py, pm, pkind, pnote = prev_spec(db, year, month, version_type)
    ry, rm, rkind, rnote = prior_spec(db, year, month)

    plan_has_data = bool(
        chosen_plan
        and db.scalar(
            select(ManagementPlanEntry.id)
            .where(
                ManagementPlanEntry.account_key == ACCOUNT_KEY,
                ManagementPlanEntry.year == year,
                ManagementPlanEntry.version_code == chosen_plan,
            )
            .limit(1)
        )
    )
    plan_label = next((r.label for r in revisions if r.version_code == chosen_plan), chosen_plan)

    bases = [
        VarianceBasisOut(
            key="prev",
            label=BASE_LABELS["prev"],
            resolved_label=ym_label(py, pm, pkind) if pkind else "—",
            yyyymm=yyyymm(py, pm),
            version_type=pkind,
            has_data=not pnote.endswith("낼 수 없습니다."),
            fallback_note=pnote,
        ),
        VarianceBasisOut(
            key="prior",
            label=BASE_LABELS["prior"],
            resolved_label=ym_label(ry, rm, rkind),
            yyyymm=yyyymm(ry, rm),
            version_type=rkind,
            has_data=not rnote.endswith("낼 수 없습니다."),
            fallback_note=rnote,
        ),
        VarianceBasisOut(
            key="plan",
            label=BASE_LABELS["plan"],
            resolved_label=f"{year}년 {plan_label}" if chosen_plan else "—",
            year=year,
            version_type="plan",
            version_code=chosen_plan,
            has_data=plan_has_data,
            fallback_note=(
                ""
                if plan_has_data
                else f"{year}년 경영계획 데이터가 없어 경영계획 대비 증감을 낼 수 없습니다."
            ),
        ),
    ]
    return VarianceBasisResult(
        yyyymm=ym,
        version_type=version_type,
        basis_label=f"{year}년 {plan_label}" if version_type == "plan" else ym_label(year, month, version_type),
        bases=bases,
        plan_revisions=revisions,
        default_plan_version_code=default_plan,
    )


def _plan_has_data(db: Session, year: int, version_code: str) -> bool:
    return bool(
        version_code
        and db.scalar(
            select(ManagementPlanEntry.id)
            .where(
                ManagementPlanEntry.account_key == ACCOUNT_KEY,
                ManagementPlanEntry.year == year,
                ManagementPlanEntry.version_code == version_code,
            )
            .limit(1)
        )
    )


def _resolve_plan_bases(
    db: Session,
    ym: int,
    cur_plan: str,
    revisions: list[PlanRevisionOut],
    default_plan: str,
) -> VarianceBasisResult:
    """경영계획 버전을 볼 때의 세 자리(resolve_bases 설명 참고)."""
    year = ym_year(ym)
    L = PLAN_BASE_LABELS
    py, pm, pkind, pnote = plan_creation_prev(db, year, cur_plan)
    # prior_spec(Y-1)은 "Y-2년 12월 실적, 없으면 Y-1년 12월 이전의 최근 버전"이다.
    ry, rm, rkind, rnote = prior_spec(db, year - 1, 12)
    cmp_no = plan_compare_version_code(db, year, cur_plan, revisions)
    cmp_has = _plan_has_data(db, year, cmp_no)
    cmp_label = next((r.label for r in revisions if r.version_code == cmp_no), cmp_no)
    cur_label = next((r.label for r in revisions if r.version_code == cur_plan), cur_plan)
    bases = [
        VarianceBasisOut(
            key="prev",
            label=L["prev"],
            resolved_label=ym_label(py, pm, pkind) if pkind else "—",
            yyyymm=yyyymm(py, pm),
            version_type=pkind,
            has_data=not pnote.endswith("낼 수 없습니다."),
            fallback_note=pnote.replace("전실행", L["prev"]),
        ),
        VarianceBasisOut(
            key="prior",
            label=L["prior"],
            resolved_label=ym_label(ry, rm, rkind),
            yyyymm=yyyymm(ry, rm),
            version_type=rkind,
            has_data=not rnote.endswith("낼 수 없습니다."),
            fallback_note=rnote.replace("전년 대비", f"{L['prior']} 대비"),
        ),
        VarianceBasisOut(
            key="plan",
            label=L["plan"],
            resolved_label=f"{year}년 {cmp_label}" if cmp_no else "—",
            year=year,
            version_type="plan",
            version_code=cmp_no,
            has_data=cmp_has,
            fallback_note=(
                ""
                if cmp_has
                else f"{year}년 {cur_plan}의 이전 차수가 없어 전실행 대비 증감을 낼 수 없습니다."
                if not cmp_no
                else f"{year}년 {cmp_label} 데이터가 없어 전실행 대비 증감을 낼 수 없습니다."
            ),
        ),
    ]
    return VarianceBasisResult(
        yyyymm=ym,
        version_type="plan",
        basis_label=f"{year}년 {cur_label}",
        bases=bases,
        plan_revisions=revisions,
        default_plan_version_code=default_plan,
        version_code=cur_plan,
    )


# ---------- 버전 데이터 읽기 ----------
def load_cost_version(db: Session, version_type: str, yyyymm: int, lab_pks: set[str]) -> dict[str, dict[str, list]]:
    """cost_entries 한 버전(편성 연월 1건)을 pk → 계정 → 12개월 배열로 읽는다.

    연구소가 직접 추가한 행(label이 채워진 행)은 뺀다 — 고정 계정 합계에 섞이면 같은 금액이 두 번
    세어진다(extra-rows 엔드포인트가 따로 내려주는 값이다).

    **최종 시나리오**(cost_scenarios.is_final)의 최종값(원본 + 조정)이다 — 집계 · 증감분석 · 결산이 이 함수로 읽는다."""
    entries = [
        e
        for e in db.scalars(
            select(CostEntry).where(
                CostEntry.account_key == ACCOUNT_KEY,
                CostEntry.version_type == version_type,
                CostEntry.yyyymm == yyyymm,
                CostEntry.label.is_(None),
            ).execution_options(**{FINAL_VIEW: True})
        )
        if e.scope_code in lab_pks
    ]
    months = entry_months_bulk(db, entries)
    out: dict[str, dict[str, list]] = {}
    for e in entries:
        out.setdefault(e.scope_code, {})[e.category_code] = months[e.id]
    return out


def load_plan_version(db: Session, year: int, version_code: str, lab_pks: set[str]) -> dict[str, dict[str, list]]:
    entries = [
        e
        for e in db.scalars(
            select(ManagementPlanEntry).where(
                ManagementPlanEntry.account_key == ACCOUNT_KEY,
                ManagementPlanEntry.year == year,
                ManagementPlanEntry.version_code == version_code,
            )
        )
        if e.scope_code in lab_pks
    ]
    months = plan_entry_months_bulk(db, [e.id for e in entries])
    out: dict[str, dict[str, list]] = {}
    for e in entries:
        out.setdefault(e.scope_code, {})[e.category_code] = months[e.id]
    return out


def load_basis(db: Session, spec, lab_pks: set[str]) -> dict[str, dict[str, list]]:
    """비교 기준(또는 현재 버전) 한 쪽의 데이터. plan은 management_plan_entries, 나머지는 cost_entries."""
    year, month, version_type, version_code = spec
    if version_type == "plan":
        return load_plan_version(db, year, version_code, lab_pks)
    if not version_type:
        return {}
    return load_cost_version(db, version_type, yyyymm(year, month), lab_pks)


def active_labs(db: Session, ym: int) -> dict[str, LabView]:
    """계산에 넣을 연구소 pk → 기준정보. 기준정보는 "그 버전 시점" 값으로 읽는다 — 통화를 지금
    값으로 보면 지난달에 보고한 환차 분해가 소급해서 달라진다(공통 RULE).

    합계 행(part_code="TOTAL")은 다른 행을 더해 만든 값이라 뺀다 — 넣으면
    SARC가 CPU+GPU+TOTAL로 두 번 세어져 금액이 정확히 두 배가 된다."""
    return {
        lab.pk: lab
        for lab in lab_views(db, ym)
        if is_summable(lab)
    }


def scope_pks(labs: dict[str, LabView], lab_scope: str) -> list[str]:
    scope = (lab_scope or "ALL").strip()
    if scope.upper() == "ALL":
        return sorted(labs)
    pks = sorted(pk for pk, lab in labs.items() if pk == scope or lab.lab_code == scope)
    if not pks:
        raise HTTPException(404, f"그런 연구소가 없다: {scope!r}")
    return pks



def fx_specs(cur_spec, base_spec) -> tuple[tuple[int, int, str], tuple[int, int, str]]:
    """환율 기준(연 · 월 · forecast|actual|plan) 두 쌍 — 각 버전은 자기 환율로 원화 환산한다. 경영계획은 경영 환율
    (rate_arrays의 plan)이다: 경영계획 금액은 짤 때 경영 환율을 가정한 숫자라, 지금 환율과의 차이가 곧 환차다."""
    cy, cm, ckind, _ = cur_spec
    by, bm, bkind, _ = base_spec
    return (cy, cm, ckind), (by, bm, bkind)



@dataclass(frozen=True)
class TableInputs:
    """집계표·인건비율·히어로 카드가 쓰는 "어느 버전의 무엇을 그릴 것인가" 묶음.

    표마다 따로 읽으면 같은 화면의 표들이 서로 다른 버전·환율을 보게 된다 — 한 번 풀어서 돌려 쓴다.
    """

    yyyymm: int               # 보고 있는 버전의 편성 기준연월(호출부가 안 줬으면 최신 속보 연월)
    version_type: str                 # 읽은 버전의 종류: forecast | actual | plan
    version_code: str         # 경영계획이면 차수, 아니면 빈 문자열
    label: str                # "26.09 속보" 같은 사람이 읽는 이름
    api_version: str          # 추가 행·환율을 읽을 슬롯(forecast | actual)
    extras_yyyymm: int        # 그 슬롯의 연월(YYYYMM 6자리 정수)
    labs: dict                # 계산에 넣을 연구소 pk → 기준정보(합계 시트 제외)
    pks: list                 # labs의 키를 정렬한 목록
    d: dict                   # 연구소 pk → 비용항목 → 12개월($)
    extras: dict              # 추가 행 — 연구소 pk → 얹힐 계정 키 → 12개월($)
    extra_rows: list          # 추가 행 원본(파생 행 포함) — 파생 열 계산이 행 단위로 다시 본다
    rate: list | None         # 원/$ 12개월. with_rate=False면 None(달러 표만 그릴 때)
    fx: tuple                 # 환율 기준 (연, 월, forecast|actual|plan) — 경영계획은 경영 환율


def table_inputs(
    db: Session,
    ym: int | None,
    version: str,
    with_rate: bool,
    version_type: str = "forecast",
    plan_version_code: str | None = None,
) -> TableInputs:
    """어느 버전의 표인가를 (편성 기준연월 ym, version_type[, plan_version_code])로 **받아서** 읽는다.
    plan_version_code는 resolve_bases와 같은 뜻이다 — version_type=plan이면 보고 있는 차수, 아니면
    경영계획 대비(version=plan)에 쓸 차수.

    버전 해석(전실행이 무엇인가 · 경영계획 몇 차수인가)은 증감분석이 쓰는 층을 그대로 쓴다
    (resolve_bases · load_basis). 두 화면이 "전실행"을 다르게 풀면 같은 자리에서 다른 숫자가 나온다.

    ym을 안 주면 DB의 최신 속보 연월로 떨어진다(basis_yyyymm).
    """
    if version not in ("cur", "prev", "prior", "plan"):
        raise HTTPException(400, "version은 cur | prev | prior | plan만 쓸 수 있다.")
    check_version_type_with_plan(version_type)
    ym = basis_yyyymm(db, ym)
    year, month = ym_year(ym), ym_month(ym)

    resolved = resolve_bases(db, ym, version_type, plan_version_code)
    if version == "cur":
        # 보고 있는 버전 그대로. version_type=plan이면 요청한 차수를 쓴다 — 기본 차수로 풀면 P01을 달라고
        # 해도 최종 차수 표가 나간다.
        # (경영계획을 볼 때 bases의 plan 자리는 "이전 차수"라서 resolved.version_code를 쓴다.)
        chosen_plan = resolved.version_code or next(b.version_code for b in resolved.bases if b.key == "plan")
        spec = (
            (year, month, "plan", chosen_plan)
            if version_type == "plan"
            else (year, month, version_type, "")
        )
        label = resolved.basis_label
    else:
        basis = next(b for b in resolved.bases if b.key == version)
        if not basis.has_data:
            raise HTTPException(404, basis.fallback_note or f"{basis.label} 데이터가 없다.")
        spec = basis_spec(basis)
        label = basis.resolved_label

    # 기준정보(통화·파트 구성)는 **보고 있는 버전 시점** 값으로 읽는다 — 지금 값으로 보면 지난달
    # 보고서를 다시 띄웠을 때 숫자가 소급해서 달라진다.
    labs = active_labs(db, ym)
    pks = scope_pks(labs, "ALL")

    # 추가 행 · 환율은 그 버전이 저장된 슬롯에서 읽는다. 경영계획은 추가 행이 없다 — 보고 있는 속보의 계산 행(파생 행)
    # 정의만 빌린다(값은 경영계획 숫자로 계산된다). 연구소가 올린 추가 행 금액을 빌리면 속보 금액이 경영계획에 섞인다.
    # 환율은 경영 환율이다(services/fxcalc.plan_rate_arrays).
    spec_year, spec_month, spec_kind, _ = spec
    api_version = spec_kind if spec_kind in ("forecast", "actual") else "forecast"
    fx_year, fx_month = (
        (spec_year, spec_month) if spec_kind in ("forecast", "actual") else (year, month)
    )
    extras_yyyymm = yyyymm(fx_year, fx_month)
    # 원본 목록과 "계정에 얹은 묶음"을 같이 들고 간다 — 집계 합계는 묶음(extras)을 쓰고, 파생 열은
    # 행 하나하나(라벨·파생 여부·근거)를 봐야 해서 원본이 필요하다. 두 번 읽으면 그 사이 저장이
    # 끼었을 때 같은 표의 합계와 열이 서로 다른 재료를 보게 된다.
    extra_rows = read_extra_rows(db, yyyymm=extras_yyyymm, version_type=api_version)
    if spec_kind == "plan":
        extra_rows = [r for r in extra_rows if r.is_derived]
    extras = extra_row_months(extra_rows)

    d = load_basis(db, spec, set(pks))

    fx = (spec_year, 1, "plan") if spec_kind == "plan" else (fx_year, fx_month, api_version)
    rate = rate_arrays(db, *fx, set(), tuple(range(12)))["USD"] if with_rate else None

    return TableInputs(
        yyyymm=ym, version_type=spec_kind, version_code=spec[3], label=label,
        api_version=api_version, extras_yyyymm=extras_yyyymm,
        labs=labs, pks=pks, d=d, extras=extras, extra_rows=extra_rows, rate=rate, fx=fx,
    )
