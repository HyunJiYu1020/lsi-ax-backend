"""해외연구소 증감분석 화면의 HTTP 엔드포인트 — 파라미터 검증 → services 호출 → 응답.
계산·판정은 services/variance.py에 있다.
"""

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.shared.core.plan_lock import check_plan_year_open
from app.accounts.overseas.endpoints.scenario_pick import prev_scenario_pick
from app.accounts.overseas.cost_groups import CATEGORY_LABELS, CATEGORY_LABELS_EN, VARIANCE_ROWS, resolve_leaves
from app.shared.core.version_lock import check_version_writable
from app.shared.core.guidelines import guide_fingerprint, guidelines_text
from app.shared.core.periods import PERIOD_IX, month_value, ym_month, ym_year
from app.accounts.overseas.services.close_mapping import check_yyyymm
from app.shared.core.values import n, source_hash
from app.accounts.overseas.services.entries import entry_months_bulk, plan_entry_months_bulk
from app.accounts.overseas.services.fxcalc import rate_arrays
from app.accounts.overseas.services.labs import ACCOUNT_KEY, LabView, all_labs, lab_views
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
from app.accounts.overseas.services import variance_sim as sim
from app.accounts.overseas.schemas import (
    VarianceSimApplied,
    VarianceSimHasData,
    VarianceSimInferred,
    VarianceSimPatternIn,
    VarianceSimPatternOut,
    VarianceSimResult,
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
    VarianceLabsResult,
    VarianceReasonCheck,
    VarianceReasonDraftIn,
    VarianceReasonDraftResult,
    VarianceReasonGap,
    VarianceReasonIn,
    VarianceReasonOut,
    VarianceResult,
    VarianceTable,
    VarianceRow,
)
from app.accounts.overseas.services.variance import (
    compute_variance_labs,
    compute_variance_table,
    compute_reason_check,
    BASE_LABELS,
    DEFAULT_REASON_THRESHOLD_AMOUNT,
    DEFAULT_REASON_THRESHOLD_PCT,
    DRIVER_OPS,
    VERSION_TYPE_LABELS,
    RECHECK_TOLERANCE_KRW,
    active_labs,
    apply_recheck,
    basis_spec,
    cache_translation,
    check_factors,
    check_version_type_with_plan,
    check_period,
    check_stage,
    compute_variance,
    default_plan_version_code,
    diff_by_category,
    driver_out,
    driver_rows,
    driver_value,
    first_rows,
    fx_specs,
    has_cost_data,
    lab_by_code,
    latest_cost_yyyymm,
    load_basis,
    load_cost_version,
    load_plan_version,
    pct_of,
    row_version_key,
    plan_creation_prev,
    plan_revisions,
    prev_spec,
    prior_spec,
    reason_filters,
    reason_out,
    require_first_unlocked,
    resolve_bases,
    basis_yyyymm,
    scope_pks,
    stage_out,
    stage_row,
    to_dollar,
    variance_cells,
    variance_rows,
    visible_drivers,
    ym_label,
)

router = APIRouter()


@router.get("/overseas/variance-basis", response_model=VarianceBasisResult)
def get_variance_basis(
    yyyymm: int | None = None,
    version_type: str = "forecast",
    plan_version_code: str | None = None,
    db: Session = Depends(get_db),
) -> VarianceBasisResult:
    """증감분석 화면의 비교 기준 세 칸이 실제로 무엇과 비교하는지 — 직전 버전은 DB 상태에 달려 있어 서버가 정한다.

    plan_version_code: 속보·실적 화면에서는 '경영계획 대비'에 쓸 차수, 경영계획 화면(version_type=plan)에서는
    지금 보는 차수다(그때 경영계획 자리는 그 이전 차수). 안 주면 ★ 기본 차수."""
    check_version_type_with_plan(version_type)
    return resolve_bases(db, basis_yyyymm(db, yyyymm), version_type, plan_version_code)


@router.get("/overseas/variance", response_model=VarianceResult)
def get_variance(
    yyyymm: int | None = None,
    base_version: str = "prev",
    version_type: str = "forecast",
    period: str = "y",
    lab_scope: str = "ALL",
    plan_version_code: str | None = None,
    stage: str = "",
    cm: str = "krw",
    db: Session = Depends(get_db),
) -> VarianceResult:
    """계정별 증감분석 표(한 기간) — 화면과 같은 값. 환차와 환차外를 갈라 준다
    (금액을 직접 빼면 환율로 변한 몫이 섞인다). cm: 표시 통화 krw(원) | usd($) | loc(연구소 현지통화).

    plan_version_code: 속보·실적 화면에서는 '경영계획 대비'에 쓸 차수, 경영계획 화면(version_type=plan)에서는
    지금 보는 차수다. 안 주면 ★ 기본 차수."""
    check_version_type_with_plan(version_type)
    check_stage(stage, version_type)
    return compute_variance(
        db, basis_yyyymm(db, yyyymm), version_type, base_version, period, lab_scope, plan_version_code, stage, cm
    )


@router.get("/overseas/variance-table", response_model=VarianceTable, dependencies=[Depends(prev_scenario_pick)])
def get_variance_table(
    yyyymm: int | None = None,
    base_version: str = "prev",
    version_type: str = "forecast",
    lab_scope: str = "ALL",
    plan_version_code: str | None = None,
    stage: str = "",
    cm: str = "krw",
    db: Session = Depends(get_db),
) -> VarianceTable:
    """증감분석 화면 표 전체 — 17기간 × 계정 전부. 한 기간용 `/overseas/variance`와 같은 함수(`variance_cells`)를 쓴다.
    cm: 표시 통화 krw(원) | usd($) | loc(연구소 현지통화) — 연구소별 요약 표(/overseas/variance-labs)와 같다.

    plan_version_code: 속보·실적 화면에서는 '경영계획 대비'에 쓸 차수, 경영계획 화면(version_type=plan)에서는
    지금 보는 차수다. 안 주면 ★ 기본 차수."""
    check_version_type_with_plan(version_type)
    check_stage(stage, version_type)
    return compute_variance_table(
        db, basis_yyyymm(db, yyyymm), version_type, base_version, lab_scope, plan_version_code, stage, cm
    )


@router.get("/overseas/variance-labs", response_model=VarianceLabsResult, dependencies=[Depends(prev_scenario_pick)])
def get_variance_labs(
    yyyymm: int | None = None,
    base_version: str = "prev",
    version_type: str = "forecast",
    plan_version_code: str | None = None,
    stage: str = "",
    with_basis: bool = False,
    cm: str = "krw",
    db: Session = Depends(get_db),
) -> VarianceLabsResult:
    """증감분석 연구소별 요약 표 — 19기간(연간 · 반기 · 분기 · 월) × 연구소(계정별 표와 축이 반대인 짝). 연구소가 행이라
    lab_scope를 받지 않고, 전체 합계는 맨 윗줄(is_total)로 같이 내려간다.

    with_basis: 엑셀 '계산 근거'용 줄(`basis` — 연구소 × 월 × 전체/인건비의 $ 금액과 환율)을 같이 준다.
    cm: 표시 통화 krw(원) | usd($) | loc(연구소 현지통화).

    plan_version_code: 속보·실적 화면에서는 '경영계획 대비'에 쓸 차수, 경영계획 화면(version_type=plan)에서는
    지금 보는 차수다. 안 주면 ★ 기본 차수."""
    check_version_type_with_plan(version_type)
    check_stage(stage, version_type)
    if cm not in ("krw", "usd", "loc"):
        raise HTTPException(400, f"cm은 krw · usd · loc 중 하나다: {cm}")
    return compute_variance_labs(
        db, basis_yyyymm(db, yyyymm), version_type, base_version, plan_version_code, stage, with_basis, cm
    )


@router.get("/overseas/variance-sim", response_model=VarianceSimResult)
def get_variance_sim(
    a_yyyymm: int,
    a_version_type: str,
    b_yyyymm: int,
    b_version_type: str,
    a_version_code: str | None = None,
    b_version_code: str | None = None,
    lab_scope: str = "ALL",
    a_period: str = "all",
    b_period: str | None = None,
    cm: str = "krw",
    a_sc: str | None = None,
    b_sc: str | None = None,
    with_basis: bool = False,
    db: Session = Depends(get_db),
) -> VarianceSimResult:
    """분석 › 증감분석 › **시뮬레이션** — 버전 두 개(A · B)와 각자의 기간을 골라 A − B를 본다.

    version_type: forecast | actual | plan. a_yyyymm · b_yyyymm은 그 버전의 편성 기준연월(YYYYMM)이고,
    경영계획은 달이 없어 연도 자리만 쓴다(YYYY01) — 대신 차수(a_version_code · b_version_code)가 필요하다.
    a_period · b_period: all(전 기간 — 같은 기간끼리 연간 · 반기 · 분기 · 월) | y | h1~h2 | q1~q4 | m1~m12 | r:<월>-<월>.
    A가 all이면 B도 all, B를 비우면 A와 같다. 두 기간은 개월 수가 같아야 한다.
    cm: 표시 통화 krw | usd | loc. a_sc · b_sc: 속보 · 실적 버전을 최종 대신 읽을 시나리오.
    with_basis: 엑셀 '계산 근거' 줄(basis)과 합계 확인(checks)도 채운다.
    labs = 연구소별 요약(전체 + 연구소, 연구소마다 증감사유 초안), periods = lab_scope의 계정별 상세."""
    return sim.compute_variance_sim(
        db, a_yyyymm, a_version_type, a_version_code, b_yyyymm, b_version_type, b_version_code, lab_scope,
        a_period, b_period, cm, a_sc, b_sc, with_basis,
    )


@router.get("/overseas/variance-sim/has-data", response_model=VarianceSimHasData)
def get_variance_sim_has_data(db: Session = Depends(get_db)) -> VarianceSimHasData:
    """해외연구소 값이 있는 버전 — 시뮬레이션 버전 칸의 '(데이터 없음)' 표시용."""
    return sim.versions_with_data(db)


@router.get("/overseas/variance-sim/patterns", response_model=list[VarianceSimPatternOut])
def list_variance_sim_patterns(db: Session = Depends(get_db)) -> list[VarianceSimPatternOut]:
    """[빠른 선택] 버튼 — 기본 다섯 개(builtin) + 담당자가 추가한 것."""
    return sim.list_patterns(db)


@router.post("/overseas/variance-sim/patterns", response_model=VarianceSimPatternOut)
def create_variance_sim_pattern(body: VarianceSimPatternIn, db: Session = Depends(get_db)) -> VarianceSimPatternOut:
    """[빠른 선택에 추가] — 같은 조건의 버튼이 이미 있으면 409."""
    return sim.create_pattern(db, body)


@router.delete("/overseas/variance-sim/patterns")
def delete_variance_sim_patterns(ids: str, db: Session = Depends(get_db)) -> dict:
    """추가한 버튼 지우기(ids = 쉼표로 이은 id). 기본 버튼은 지울 수 없다."""
    return {"deleted": sim.delete_patterns(db, [x.strip() for x in ids.split(",") if x.strip()])}


@router.get("/overseas/variance-sim/pattern-apply", response_model=VarianceSimApplied)
def apply_variance_sim_pattern(
    pattern_id: str, a_yyyymm: int, a_version_type: str, a_version_code: str | None = None,
    db: Session = Depends(get_db),
) -> VarianceSimApplied:
    """빠른 선택을 지금 A에 적용한 B 버전 · 두 기간. 찾을 비교 버전이 없으면 404."""
    return sim.apply_pattern(db, pattern_id, a_yyyymm, a_version_type, a_version_code)


@router.get("/overseas/variance-sim/pattern-infer", response_model=VarianceSimInferred)
def infer_variance_sim_pattern(
    a_yyyymm: int, a_version_type: str, b_yyyymm: int, b_version_type: str,
    a_version_code: str | None = None, b_version_code: str | None = None,
    a_period: str = "all", b_period: str | None = None,
    db: Session = Depends(get_db),
) -> VarianceSimInferred:
    """지금 조건을 A 기준 관계(B 버전 · 기간)로 읽는다 — '이 조건' 줄과 [빠른 선택에 추가]가 쓴다."""
    return sim.infer_pattern(
        db, a_yyyymm, a_version_type, a_version_code, b_yyyymm, b_version_type, b_version_code, a_period, b_period,
    )


@router.get("/overseas/variance-reasons", response_model=list[VarianceReasonOut])
def list_variance_reasons(
    base_version: str,
    yyyymm: int | None = None,
    period: str = "y",
    version_type: str = "forecast",
    stage: str = "",
    lab_scope: str = "ALL",
    plan_version_code: str | None = None,
    db: Session = Depends(get_db),
    all_labs: bool = False,
    version_code: str = "",
) -> list[VarianceReasonOut]:
    """그 화면 조합(비교 기준 · 기간 · 연구소)의 사유 전부 + 지금 증감액.

    current_diff는 저장 시점 증감액과 나란히 보여 얼마나 바뀌었는지 알리려고 준다.
    all_labs=true면 모든 연구소 사유를 한 번에 주고 current_diff는 비운다(연구소마다 계산하면 느리다).

    plan_version_code: 속보·실적 화면에서는 '경영계획 대비'에 쓸 차수, 경영계획 화면(version_type=plan)에서는
    지금 보는 차수다. 안 주면 ★ 기본 차수.

    경영계획 버전의 사유는 yyyymm = 계획 연도*100+1, version_code = 그 차수 자리에 있다(version_code를 안 주면
    plan_version_code를 차수로 읽는다). 속보·실적은 version_code를 비운다."""
    check_version_type_with_plan(version_type)
    ym, code = row_version_key(
        db, version_type, (version_code or plan_version_code) if version_type == "plan" else version_code,
        basis_yyyymm(db, yyyymm),
    )
    key = VarianceReasonIn(
        yyyymm=ym, version_type=version_type, version_code=code, stage=check_stage(stage, version_type),
        base_version=base_version, period=period, lab_scope=lab_scope, category_key="",
    )
    check_period(period)
    if all_labs:
        return [reason_out(row) for row in db.scalars(select(VarianceReason).where(*reason_filters(key, all_labs=True)))]
    rows = list(db.scalars(select(VarianceReason).where(*reason_filters(key))))
    diffs = diff_by_category(db, key, plan_version_code)
    out: list[VarianceReasonOut] = []
    for row in rows:
        diff = diffs.get(row.category_key)
        out.append(reason_out(row, diff[0] if diff else None))
    return out


@router.put("/overseas/variance-reasons", response_model=VarianceReasonOut)
def upsert_variance_reason(body: VarianceReasonIn, db: Session = Depends(get_db)) -> VarianceReasonOut:
    """사유 한 칸 저장. commit=True면 [저장]을 누른 것으로 보고 저장 시점 증감액까지 박아 둔다.

    1차가 고정([1차 고정])돼 있으면 1차 사유 쓰기를 거부한다 — 보고까지 끝난 값이라서다.

    경영계획 버전(version_type=plan)의 사유는 (계획 연도*100+1, version_code=차수) 자리에 저장한다 — 보낸 yyyymm의
    연도만 읽는다. 차수를 비우면 그 해 기본 차수(★)다."""
    check_version_type_with_plan(body.version_type)
    ym, code = row_version_key(db, body.version_type, body.version_code, body.yyyymm)
    if body.version_type == "plan":
        check_plan_year_open(ym // 100)
    body = body.model_copy(update={"yyyymm": ym, "version_code": code})
    stage = check_stage(body.stage, body.version_type)
    check_period(body.period)
    if body.base_version not in BASE_LABELS:
        raise HTTPException(400, "base_version은 prev | prior | plan만 쓸 수 있다.")
    if not body.category_key:
        raise HTTPException(400, "category_key는 비울 수 없다.")
    if not 1 <= ym_month(body.yyyymm) <= 12:
        raise HTTPException(400, f"yyyymm의 월 자리는 01~12여야 한다: {body.yyyymm!r}")
    # 전실행 잠금(app/shared/core/version_lock.py) — 잠긴 버전의 증감사유도 고칠 수 없다
    check_version_writable(db, body.yyyymm, body.version_type, ACCOUNT_KEY)
    if stage == "first":
        require_first_unlocked(db, body.yyyymm, "1차 사유")

    row = db.scalar(
        select(VarianceReason).where(
            *reason_filters(body), VarianceReason.category_key == body.category_key
        )
    )
    if row is None:
        row = VarianceReason(
            account_key=ACCOUNT_KEY,
            yyyymm=body.yyyymm, version_type=body.version_type, version_code=body.version_code, stage=stage,
            base_version=body.base_version, period=body.period, lab_scope=body.lab_scope,
            category_key=body.category_key,
        )
        db.add(row)

    for field in ("source_text", "source_ko", "ai_draft", "reason_text"):
        value = getattr(body, field)
        if value is not None:
            setattr(row, field, value)

    current_diff = body.current_diff
    if current_diff is None:
        diffs = diff_by_category(db, body, None)
        pair = diffs.get(body.category_key)
        current_diff = pair[0] if pair else None

    if body.commit and body.reason_text is not None:
        # [저장] 시점을 기준점으로 다시 잡는다 — 재확인 표시는 지워지고 금액이 또 바뀌면 다시 켜진다.
        row.saved_diff = current_diff
        row.saved_at = datetime.now(timezone.utc)
        row.needs_recheck = False
    else:
        apply_recheck(row, current_diff)

    db.commit()
    db.refresh(row)
    return reason_out(row, current_diff)


# 담당자가 AI 초안을 고쳐 쓴 사례 몇 건을 다음 초안의 예시로 넘긴다 — 지침(guidelines)으로 적지 않는
# 말투·생략 습관을 전한다. 초안 그대로 쓴 건은 배울 게 없어 뺀다.
PAST_EDIT_LIMIT = 5


def past_draft_edits(db: Session, account_key: str, limit: int = PAST_EDIT_LIMIT) -> list[tuple[str, str]]:
    """(AI 초안, 담당자 확정 문장) 쌍을 최근 저장 순으로 돌려준다."""
    rows = db.execute(
        select(VarianceReason.ai_draft, VarianceReason.reason_text)
        .where(
        VarianceReason.account_key == account_key,
        VarianceReason.ai_draft != "",
        VarianceReason.reason_text != "",
        VarianceReason.reason_text != VarianceReason.ai_draft,
        VarianceReason.saved_at.is_not(None),
        )
        .order_by(VarianceReason.saved_at.desc())
        .limit(limit)
        ).all()
    return [(draft, final) for draft, final in rows]


@router.post("/overseas/variance-reason-draft", response_model=VarianceReasonDraftResult)
async def make_variance_reason_draft(
    body: VarianceReasonDraftIn, db: Session = Depends(get_db)
) -> VarianceReasonDraftResult:
    """회신 원문 → 번역 + 보고용 사유 초안. 확정 사유(reason_text)는 건드리지 않는다.
    번역은 캐시하고 초안은 캐시하지 않는다(증감액이 바뀌면 초안도 달라져야 한다).
    실패해도 200으로 돌려주고 error에 이유를 담는다 — 사유 칸 하나로 화면이 에러가 되면 안 된다.

    경영계획 칸은 version_type=plan + version_code(차수)로 가리킨다(PUT /overseas/variance-reasons와 같은 자리)."""
    check_version_type_with_plan(body.version_type)
    ym, code = row_version_key(db, body.version_type, body.version_code, body.yyyymm)
    body = body.model_copy(update={"yyyymm": ym, "version_code": code})
    source = normalize(body.source_text)
    if not source:
        raise HTTPException(400, "source_text(회신 원문)가 비어 있다.")
    if len(source) > MAX_LEN:
        raise HTTPException(400, f"회신 원문이 너무 길다({len(source)}자) — {MAX_LEN}자 이하로 줄여라.")
    provider = body.provider
    engine = ""

    guide = guidelines_text(db, ACCOUNT_KEY, "translate")
    gh = guide_fingerprint(db, ACCOUNT_KEY, "translate")
    cached = db.scalar(
        select(TextTranslation).where(TextTranslation.source_hash == source_hash(source))
    )
    # 다른 지침으로 만들어진 캐시는 쓰지 않는다(/overseas/reason-translate와 같은 규칙).
    fresh_enough = bool(cached and cached.ko_text and cached.guide_hash == gh)
    source_ko = cached.ko_text if fresh_enough else ""
    error = ""
    if not source_ko:
        try:
            translated = await translate_batch([source], provider, guidelines=guide)
            source_ko = translated[0] or ""
        except HTTPException as e:
            error = str(e.detail)
            if source_ko and not fresh_enough:
                cache_translation(db, source, source_ko, engine, gh)

    # 초안의 증감액·증감률은 증감분석 표와 같은 함수(diff_by_category)로 계산한다. 비교 기준이 없으면 숫자 없이 쓴다.
    diff, diff_pct = diff_by_category(db, body, None).get(body.category_key, (None, None))

    ai_draft = ""
    if not error:
        try:
            ai_draft = (
                await draft_reason(
                source_ko, source, diff, diff_pct, provider,
                guidelines=guidelines_text(db, ACCOUNT_KEY, "variance_reason"),
                examples=past_draft_edits(db, ACCOUNT_KEY),
                )
                or ""
                )
        except HTTPException as e:
            error = str(e.detail)

    if body.save and (source_ko or ai_draft):
        upsert_variance_reason(
            VarianceReasonIn(
                yyyymm=body.yyyymm, version_type=body.version_type, version_code=body.version_code, stage=body.stage,
                base_version=body.base_version, period=body.period, lab_scope=body.lab_scope,
                category_key=body.category_key, source_text=source, source_ko=source_ko, ai_draft=ai_draft,
                current_diff=diff, commit=False,
            ),
            db,
        )
    return VarianceReasonDraftResult(
        source_text=source, source_ko=source_ko, ai_draft=ai_draft, engine=engine, error=error
    )


@router.get("/overseas/variance-reason-check", response_model=VarianceReasonCheck)
def check_variance_reasons(
    yyyymm: int | None = None,
    base_version: str = "prev",
    period: str = "y",
    version_type: str = "forecast",
    stage: str = "",
    lab_scope: str = "ALL",
    plan_version_code: str | None = None,
    threshold_pct: float = DEFAULT_REASON_THRESHOLD_PCT,
    threshold_amount: float = DEFAULT_REASON_THRESHOLD_AMOUNT,
    db: Session = Depends(get_db),
    version_code: str = "",
) -> VarianceReasonCheck:
    """확정 직전 경고 — 연구소 합계 증감률이 기준치를 넘었는데 사유가 비었거나 재확인이 필요한 연구소.

    증감분석 화면이 연구소마다 적는 사유 칸을 본다. 집계 화면의 확정 사전점검과 같은 함수로 판정한다.
    lab_scope: ALL이면 모든 연구소, 연구소 코드면 그 연구소만.

    plan_version_code: 속보·실적 화면에서는 '경영계획 대비'에 쓸 차수, 경영계획 화면(version_type=plan)에서는
    지금 보는 차수다. 안 주면 ★ 기본 차수. 경영계획 화면은 version_code(차수)로 줘도 같다."""
    if version_type == "plan" and version_code:
        plan_version_code = version_code
    return compute_reason_check(
        db, yyyymm=yyyymm, base_version=base_version, period=period,
        version_type=version_type, stage=stage, lab_scope=lab_scope, plan_version_code=plan_version_code, threshold_pct=threshold_pct,
        threshold_amount=threshold_amount,
    )


@router.get("/overseas/variance-drivers", response_model=list[VarianceDriverOut])
def list_variance_drivers(
    yyyymm: int | None = None,
    version_type: str = "forecast",
    lab_scope: str = "ALL",
    base_version: str = "prev",
    period: str = "y",
    plan_version_code: str | None = None,
    with_values: bool = True,
    db: Session = Depends(get_db),
) -> list[VarianceDriverOut]:
    """이 버전에 붙은 증감 동인 표들. with_values=True면 계산 결과(기준·당월·증감)까지 채워 준다.

    값은 저장하지 않고 매번 계산한다 — 재업로드에 따라 바뀌어야 한다.

    plan_version_code: 속보·실적 화면에서는 '경영계획 대비'에 쓸 차수, 경영계획 화면(version_type=plan)에서는
    지금 보는 차수다. 안 주면 ★ 기본 차수."""
    check_version_type_with_plan(version_type)
    ym = basis_yyyymm(db, yyyymm)
    rows = visible_drivers(db, ym, version_type, lab_scope)
    out = [driver_out(r, ym, version_type) for r in rows]
    if not out or not with_values:
        return out
    try:
        result = compute_variance(db, ym, version_type, base_version, period, lab_scope, plan_version_code)
    except HTTPException:
        return out  # 비교 기준 데이터가 없으면 표 구성만 돌려준다(값은 빈칸)
    cells = {
        r.category_key: {"base": r.base, "cur": r.cur} for r in result.rows
    }
    for item, row in zip(out, rows):
        item.rows = driver_rows(cells, row.factors or [])
    return out


@router.put("/overseas/variance-drivers", response_model=VarianceDriverOut)
def upsert_variance_driver(body: VarianceDriverIn, db: Session = Depends(get_db)) -> VarianceDriverOut:
    """동인 표를 붙이거나 "다음 버전에도?" 답을 반영한다(carry_over).
    이 버전의 설정만 바꾸고 이전 버전 행은 고치지 않는다 — 이미 보고한 자료가 달라지면 안 된다."""
    check_version_type_with_plan(body.version_type)
    factors = check_factors(body.factors)
    if not body.driver_key or not body.title:
        raise HTTPException(400, "driver_key와 title은 비울 수 없다.")

    row = db.scalar(
        select(VarianceDriver).where(
            VarianceDriver.account_key == ACCOUNT_KEY,
            VarianceDriver.yyyymm == body.yyyymm,
            VarianceDriver.version_type == body.version_type,
            VarianceDriver.lab_scope == body.lab_scope,
            VarianceDriver.driver_key == body.driver_key,
        )
    )
    if row is None:
        row = VarianceDriver(
            account_key=ACCOUNT_KEY,
            yyyymm=body.yyyymm, version_type=body.version_type,
            lab_scope=body.lab_scope, driver_key=body.driver_key,
        )
        db.add(row)
    row.title = body.title
    row.target_key = body.target_key
    row.factors = factors
    row.requested_text = body.requested_text
    row.carry_over = body.carry_over
    db.commit()
    db.refresh(row)
    return driver_out(row, body.yyyymm, body.version_type)


@router.delete("/overseas/variance-drivers")
def delete_variance_driver(
    driver_key: str,
    yyyymm: int | None = None,
    version_type: str = "forecast",
    lab_scope: str = "ALL",
    db: Session = Depends(get_db),
) -> dict[str, str]:
    """이 버전에 붙인 동인 표를 뗀다. 이전 버전에서 carry_over로 따라온 표는 여기서 지울 수 없다 —
    그건 그 버전의 자료라서, 끊고 싶으면 그 버전에서 carry_over를 끄는 게 맞다."""
    check_version_type_with_plan(version_type)
    row = db.scalar(
        select(VarianceDriver).where(
            VarianceDriver.account_key == ACCOUNT_KEY,
            VarianceDriver.yyyymm == basis_yyyymm(db, yyyymm),
            VarianceDriver.version_type == version_type,
            VarianceDriver.lab_scope == lab_scope,
            VarianceDriver.driver_key == driver_key,
        )
    )
    if row is None:
        return {"status": "ok"}  # 이미 없음 — 멱등하게 성공
    db.delete(row)
    db.commit()
    return {"status": "ok"}


@router.get("/overseas/actual-stage", response_model=ActualStageOut)
def get_actual_stage(yyyymm: int, db: Session = Depends(get_db)) -> ActualStageOut:
    """실적 한 달의 1차 상태. 화면은 close_first_done으로 [1차 분석] 탭을 열지 말지를, first_locked로
    입력칸을 잠글지를 정한다."""
    check_yyyymm(yyyymm)
    return stage_out(db, yyyymm)


@router.put("/overseas/actual-stage", response_model=ActualStageOut)
def update_actual_stage(body: ActualStageIn, db: Session = Depends(get_db)) -> ActualStageOut:
    """[1차 고정] 토글과 실적결산 1차 완료 표시.

    versions.status는 건드리지 않는다 — 2차 작업이 남아 버전은 작성중 그대로여야 한다."""
    check_yyyymm(body.yyyymm)
    row = stage_row(db, body.yyyymm)
    if row is None:
        row = CloseAccountStage(account_key=ACCOUNT_KEY, yyyymm=body.yyyymm)
        db.add(row)
    if body.close_first_done is not None:
        # API 이름은 close_first_done, 저장 컬럼은 mapping_done이다.
        row.mapping_done = body.close_first_done
        row.first_done_at = datetime.now(timezone.utc) if body.close_first_done else None
    if body.first_locked is not None:
        if body.first_locked and not (row.mapping_done or body.close_first_done):
            raise HTTPException(400, "실적결산 1차가 끝나지 않아 고정할 1차 값이 없다.")
        row.first_locked = body.first_locked
        row.first_locked_at = datetime.now(timezone.utc) if body.first_locked else None
    db.commit()
    return stage_out(db, body.yyyymm)


@router.get("/overseas/actual-first", response_model=ActualFirstResult)
def get_actual_first(
    yyyymm: int,
    base_version: str = "prev",
    plan_version_code: str | None = None,
    db: Session = Depends(get_db),
) -> ActualFirstResult:
    """1차(ERP 약식) 분석 표 — 연구소 총액만. 현지통화 → $ → 원화로 환산하며 환차를 현지→$ / $→원으로
    가른다(USD 연구소는 fx_local 0). 비교 기준은 직전 버전의 PL(cost_entries)이다.

    plan_version_code: '경영계획 대비'에 쓸 차수(이 엔드포인트는 실적만 본다 — 경영계획 화면에서는 같은 이름이
    지금 보는 차수를 뜻한다). 안 주면 ★ 기본 차수."""
    check_yyyymm(yyyymm)
    year, month = ym_year(yyyymm), ym_month(yyyymm)
    resolved = resolve_bases(db, yyyymm, "actual", plan_version_code)
    basis = next((b for b in resolved.bases if b.key == base_version), None)
    if basis is None:
        raise HTTPException(400, "base_version은 prev | prior | plan만 쓸 수 있다.")

    labs = active_labs(db, yyyymm)
    by_code = lab_by_code(labs)
    stored = first_rows(db, yyyymm)
    ix = (month - 1,)
    local_curs = {lab.currency for lab in by_code.values() if lab.currency and lab.currency != "USD"}

    # 비교 기준도 자기 환율로 원화 환산한다 — 경영계획은 경영 환율(services/fxcalc.plan_rate_arrays).
    cur_fx = (year, month, "actual")
    base_fx = basis_spec(basis)[:3]
    rate_cur = rate_arrays(db, *cur_fx, local_curs, ix)
    rate_base = rate_arrays(db, *base_fx, local_curs, ix)

    base_d = load_basis(db, basis_spec(basis), set(labs))
    tot_leaves = resolve_leaves("tot")
    j = month - 1

    rows: list[ActualFirstRow] = []
    agg = {"usd": 0.0, "krw": 0.0, "base": 0.0, "base_usd": 0.0, "fx_local": 0.0, "fx_usd": 0.0, "fx_outside": 0.0}
    for code, lab in by_code.items():
        row = stored.get(code)
        currency = lab.currency or "USD"
        lc = currency if currency != "USD" else None
        lrc = rate_cur.get(lc, [0.0] * 12)[j] if lc else 0.0
        lrb = rate_base.get(lc, [0.0] * 12)[j] if lc else 0.0
        rc, rb = rate_cur["USD"][j], rate_base["USD"][j]

        local = float(row.local_amount) if row else 0.0
        usd_from_source = bool(row and row.usd_amount is not None)
        # 저장 금액은 현지통화 1단위, 비용 데이터는 $ 1단위라 환산만 하면 맞는다.
        k_cur = to_dollar(local, lrc) if lc else local
        k_base = to_dollar(local, lrb) if lc else k_cur
        if usd_from_source:
            # ERP가 준 $ 환산액이 이긴다 — 그때는 현지→$ 환차를 가를 근거가 없다.
            k_cur = k_base = float(row.usd_amount)
        krw = k_cur * rc

        # 비교 기준은 그 연구소의 모든 파트를 합친 개발비(매출) 총액이다(1차는 파트 구분이 없다).
        base_k = 0.0
        for pk, view in labs.items():
            if view.lab_code != code:
                continue
            cats = base_d.get(pk, {})
            base_k += sum(n(month_value(cats, leaf, j)) for leaf in tot_leaves)
        base_krw = base_k * rb

        # 세 칸의 합이 반드시 증감(krw - base_krw)과 같아야 한다 — 환차를 가른 뒤 남는 몫이 환차外다.
        # $→원을 먼저 뗀다(2차 분석 fx_amounts와 같은 순서):
        #   $→원   = 당월 현지환율로 본 $ × (당월 원/$ − 비교 원/$)
        #   현지→$ = (당월 현지환율로 본 $ − 비교 현지환율로 본 $) × 비교 원/$
        #   환차外  = 비교 환율로 환산한 금액 − 비교 기준 금액
        # 화면 환차外 ($→원화 기준)(fx_outside_usd_basis) = 증감 − $→원 = 현지→$ + 환차外
        fx_usd = k_cur * (rc - rb)
        fx_local = (k_cur - k_base) * rb
        fx_outside = k_base * rb - base_krw

        rows.append(
            ActualFirstRow(
                lab_code=code, lab_name=lab.name, currency=currency, local_amount=local, usd_amount=k_cur,
                krw_amount=krw, base_krw=base_krw, base_usd=base_k, base_local=base_k * lrb if lc else base_k,
                diff=krw - base_krw, diff_pct=pct_of(krw, base_krw),
                fx=fx_local + fx_usd, fx_local=fx_local, fx_usd=fx_usd, fx_outside=fx_outside,
                fx_outside_usd_basis=fx_outside + fx_local,
                reason_text=row.reason_text if row else "", usd_from_source=usd_from_source,
            )
        )
        agg["usd"] += k_cur
        agg["krw"] += krw
        agg["base"] += base_krw
        agg["base_usd"] += base_k
        agg["fx_local"] += fx_local
        agg["fx_usd"] += fx_usd
        agg["fx_outside"] += fx_outside

    # 합계의 현지통화 칸은 비워 둔다(0으로 둔다) — 통화가 서로 다른 금액을 더한 수는 뜻이 없다.
    total = ActualFirstRow(
        lab_code="TOTAL", lab_name="합계", currency="", local_amount=0.0, usd_amount=agg["usd"],
        krw_amount=agg["krw"], base_krw=agg["base"], base_usd=agg["base_usd"], diff=agg["krw"] - agg["base"],
        diff_pct=pct_of(agg["krw"], agg["base"]), fx=agg["fx_local"] + agg["fx_usd"],
        fx_local=agg["fx_local"], fx_usd=agg["fx_usd"], fx_outside=agg["fx_outside"],
        fx_outside_usd_basis=agg["fx_outside"] + agg["fx_local"],
    )
    return ActualFirstResult(
        yyyymm=yyyymm,
        base_version=base_version,
        base_label=basis.resolved_label,
        stage=stage_out(db, yyyymm),
        rows=rows,
        total=total,
        usd_rate_cur=rate_cur["USD"][j],
        usd_rate_base=rate_base["USD"][j],
        unmapped_count=_unmapped_vouchers(db, yyyymm),
        fallback_note=(
            basis.fallback_note
            or (
                ""
                if basis.has_data
                else f"{basis.resolved_label}에 저장된 데이터가 없어 비교 기준 금액이 0이다 — 증감을 0으로 읽지 마라."
            )
        ),
        note=(
            "1차(ERP 약식)는 연구소 총액만 있다 — 계정 상세·외주용역은 2차(PL)에서 본다. 현지통화 "
            "총액을 현지/$ → 원/$ 순서로 환산했고, 그 두 단계가 환차의 현지→$ · $→원 칸이다. "
            "합계의 현지통화 칸은 통화가 섞여 뜻이 없어 비워 두었다."
        ),
    )


@router.put("/overseas/actual-first", response_model=ActualFirstRow)
def upsert_actual_first(body: ActualFirstIn, db: Session = Depends(get_db)) -> ActualFirstRow:
    """1차 값·사유 저장. [1차 고정] 상태면 409로 거부한다 — 보고까지 끝난 값이라 해제 전에는 못 고친다."""
    check_yyyymm(body.yyyymm)
    require_first_unlocked(db, body.yyyymm, "1차 값")
    labs = active_labs(db, body.yyyymm)
    if body.lab_code not in {lab.lab_code for lab in labs.values()}:
        raise HTTPException(400, f"알 수 없는 연구소 코드: {body.lab_code}")

    row = db.scalar(
        select(OverseasActualFirstRow).where(
            OverseasActualFirstRow.yyyymm == body.yyyymm,
            OverseasActualFirstRow.lab_code == body.lab_code,
        )
    )
    if row is None:
        row = OverseasActualFirstRow(yyyymm=body.yyyymm, lab_code=body.lab_code)
        db.add(row)
    if body.local_amount is not None:
        row.local_amount = body.local_amount
    if body.usd_amount is not None:
        row.usd_amount = body.usd_amount
    if body.reason_text is not None:
        row.reason_text = body.reason_text
    if body.source_file:
        row.source_file = body.source_file
    db.commit()

    result = get_actual_first(body.yyyymm, "prev", None, db)
    return next((r for r in result.rows if r.lab_code == body.lab_code), result.total)


def _unmapped_vouchers(db: Session, yyyymm: int) -> int:
    """실적결산 가공 화면과 같은 기준의 미매핑 전표 수(그 화면 응답의 unmapped_count)."""
    from app.accounts.overseas.endpoints.close import get_overseas_mapping

    try:
        return get_overseas_mapping(yyyymm, db).unmapped_count
    except HTTPException:
        return 0


@router.get("/overseas/actual-stage-shift", response_model=ActualStageShiftResult)
def get_actual_stage_shift(yyyymm: int, db: Session = Depends(get_db)) -> ActualStageShiftResult:
    """2차 화면 맨 위의 "1차 → 2차 변동".

    1차로 이미 보고한 숫자와 2차 숫자의 차이를 설명하려고 먼저 보여 준다. 1차 사유도 같이 붙인다."""
    check_yyyymm(yyyymm)
    year, month = ym_year(yyyymm), ym_month(yyyymm)
    labs = active_labs(db, yyyymm)
    by_code = lab_by_code(labs)
    stored = first_rows(db, yyyymm)
    j = month - 1
    ix = (j,)
    local_curs = {lab.currency for lab in by_code.values() if lab.currency and lab.currency != "USD"}
    rate = rate_arrays(db, year, month, "actual", local_curs, ix)
    second_d = load_cost_version(db, "actual", yyyymm, set(labs))
    tot_leaves = resolve_leaves("tot")

    rows: list[ActualStageShift] = []
    tot_first = tot_second = tot_first_usd = tot_second_usd = 0.0
    for code, lab in by_code.items():
        first = stored.get(code)
        currency = lab.currency or "USD"
        lc = currency if currency != "USD" else None
        lr = rate.get(lc, [0.0] * 12)[j] if lc else 0.0
        local = float(first.local_amount) if first else 0.0
        if first and first.usd_amount is not None:
            usd = float(first.usd_amount)
        else:
            usd = to_dollar(local, lr) if lc else local
        first_krw = usd * rate["USD"][j]

        second_k = 0.0
        for pk, view in labs.items():
            if view.lab_code != code:
                continue
            cats = second_d.get(pk, {})
            second_k += sum(n(month_value(cats, leaf, j)) for leaf in tot_leaves)
        second_krw = second_k * rate["USD"][j]

        rows.append(
            ActualStageShift(
                lab_code=code, lab_name=lab.name, first_krw=first_krw, second_krw=second_krw,
                first_usd=usd, second_usd=second_k,
                diff=second_krw - first_krw, diff_pct=pct_of(second_krw, first_krw),
                first_reason=first.reason_text if first else "",
            )
        )
        tot_first += first_krw
        tot_second += second_krw
        tot_first_usd += usd
        tot_second_usd += second_k

    total = ActualStageShift(
        lab_code="TOTAL", lab_name="합계", first_krw=tot_first, second_krw=tot_second,
        first_usd=tot_first_usd, second_usd=tot_second_usd,
        diff=tot_second - tot_first, diff_pct=pct_of(tot_second, tot_first),
    )
    return ActualStageShiftResult(
        yyyymm=yyyymm,
        rows=rows,
        total=total,
        has_first=bool(stored),
        note=(
            "1차(ERP 약식) → 2차(PL) 변동이다. 두 값은 출처가 달라 차이가 나는 게 정상이고, 이 줄은 "
            "'이미 보고한 1차와 지금 2차가 얼마나 다른지'를 보여준다. 환산은 양쪽 모두 그 달 실적 환율을 "
            "썼다 — 환율 차이가 아니라 금액 차이만 남기려는 것이다."
        )
        if stored
        else "1차 데이터가 없어 1차 → 2차 변동을 낼 수 없다(실적결산 1차 미완료).",
    )
