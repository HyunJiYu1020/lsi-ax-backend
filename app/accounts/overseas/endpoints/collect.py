"""취합(해외연구소 편성) 엔드포인트 — 검증 후 services/를 부르는 얇은 층.
일괄 저장(PUT /overseas/state)과 전용 저장 API는 같은 서비스 함수를 불러 쓰기 규칙을 하나로 둔다.
"""

import re
from datetime import datetime, timezone

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.shared.core.version_lock import check_version_writable
from app.shared.core import row_match
from app.shared.core.reason_translate import (
    MAX_LEN,
    MAX_TEXTS,
    normalize,
    summarize_reasons,
)
from app.accounts.overseas.endpoints.scenario_pick import prev_scenario_pick, scenario_pick
from app.db.session import get_db
from app.accounts.overseas.models import (
    OverseasLab, OverseasLabRevision, OverseasLabSheet, OverseasVendorRow, OverseasVendorRowDetail,
)
from app.db.session import FINAL_VIEW
from app.shared.models.common import CostEntry, CostEntryDetail, ExtraCol, SheetRow
from app.shared.models.generic import AnomalyRuleLog, CarryDef, RowAlias, TextTranslation
from app.shared.models.system import CommonCode
from app.accounts.overseas.cost_groups import CATEGORY_LABELS
from app.shared.core.config import settings
from app.shared.core.enums import CodeGroup
from app.shared.core.periods import PERIOD_IX, ym_year
from app.shared.core.values import n
from app.accounts.overseas.services import scenario_follow
from app.accounts.overseas.services.aggregate import ANCHORABLE, NO_ANCHOR, TOP_ANCHORS
from app.accounts.overseas.services import anomaly_rules as anomaly_rules_service
from app.accounts.overseas.services import translate as translate_service
from app.accounts.overseas.services.carry import carry_forward
from app.accounts.overseas.services.cost_headers import check_labels, read_cost_headers, replace_cost_headers
from app.accounts.overseas.services.cp_sheet import CalcMode, calc_sheet, read_sheet, save_sheet, sheet_to_rows
from app.accounts.overseas.services.cp import (
    contract_at,
    cp_rows_at,
    guard_cp_shrink,
    replace_cp_rows,
    rescale_rows,
    shrink_note,
)
from app.accounts.overseas.services.entries import (
    MONTH_VALUES,
    entry_months_bulk,
    get_or_create_entry,
    upsert_cost_memos,
    upsert_entry_months,
)
from app.accounts.overseas.services.extra_rows import (
    block_duplicate_label,
    LAB_TABLE_SCOPES,
    check_col_formula,
    lab_table_scope,
    check_delete_step,
    check_lab_pk,
    check_row_formula,
    check_version_type,
    classify_extra_value,
    eval_col_formula,
    eval_row_formula,
    extra_cell_value,
    months_by_category,
    read_extra_rows,
)
from app.accounts.overseas.services.fxcalc import lab_currency_warning
from app.accounts.overseas.services.labor_split import (
    prepare as labor_split_prepare,
    split_for as labor_split_for,
)
from app.accounts.overseas.services.labs import (
    ACCOUNT_KEY,
    ALL_SCOPE,
    LabView,
    all_labs,
    check_category,
    current_basis_yyyymm,
    current_labs,
    edit_month,
    lab_attrs,
    lab_views,
    overseas_account,
    save_lab_revision,
    to_yyyymm,
    ym_label,
)
from app.accounts.overseas.services.reason_rows import prewarm_in_background, upsert_reason_rows
from app.accounts.overseas.services.row_alias import alias_rows, match_candidates
from app.accounts.overseas.services.row_merge import merge_rows as merge_rows_service
from app.accounts.overseas.services.state import build_state, save_state, state_token
from app.accounts.overseas.services.summary import build_summary
from app.shared.core.anomaly import _k as money_k
from app.accounts.overseas.services.total_sheet import check_not_total, check_upload as check_total_upload, sync_for_pk
from app.accounts.overseas.services.vendor import replace_vendor_rows, vendor_by_project, vendor_variance
from app.accounts.overseas.services.versions import basis_yyyymm, check_version_type_with_plan
from app.accounts.overseas.schemas import (
    NewPartIn,
    AnomalyRuleIn,
    AnomalyRuleLogOut,
    AnomalyRuleOut,
    AnomalyFinding,
    AnomalyScanIn,
    AnomalyScanResult,
    CarryDefIn,
    CarryDefOut,
    CostHeaderIn,
    CostHeaderOut,
    CostMemoIn,
    CostMemoOut,
    CarryForwardIn,
    CarryForwardResult,
    CostEntryIn,
    CostEntryOut,
    CpContractAmountIn,
    CpContractChangeOut,
    CpRowsIn,
    CpSheet,
    CpSheetIn,
    CpSheetOut,
    RefMonthOut,
    ExtraColIn,
    ExtraColOut,
    ExtraRowIn,
    ExtraRowOut,
    ExtraValueIn,
    ExtraValueOut,
    LabIn,
    LabOneOut,
    LabOut,
    LabSheetIn,
    LabSheetOut,
    LaborSplitResult,
    OverseasState,
    OverseasSummary,
    ReasonRowsIn,
    ReasonSummaryIn,
    ReasonSummaryResult,
    ReasonTranslateIn,
    ReasonTranslateItem,
    ReasonTranslateResult,
    RowAliasIn,
    RowAliasOut,
    RowMatchIn,
    RowMatchItem,
    RowMatchResult,
    RowMatchSuggestion,
    RowMergeIn,
    RowMergeResult,
    SheetRowIn,
    SheetRowOut,
    VendorRow,
    VendorRowsIn,
    VendorByProjectResult,
    VendorVarianceResult,
)

router = APIRouter()


def check_state_token(db: Session, token: str | None) -> None:
    """전용 저장의 동시 편집 검사 — 낡은 지문이면 409. 성공 응답에는 새 지문을 실어야
    다음 전체 저장이 자기 저장과 충돌하지 않는다. 토큰이 없으면 검사하지 않는다."""
    if token and token != state_token(db):
        raise HTTPException(
            status_code=409,
            detail=(
                "저장 충돌 — 저장하지 않았습니다(DB는 그대로입니다). 이 화면을 불러온 뒤 저장된 값이 바뀌었습니다. "
                "[다시 불러오기]로 저장된 값을 받은 뒤 다시 입력해 주세요."
            ),
        )


# 경영계획은 차수별로 보관해야 해서 cost_entries가 아닌 management_plan_entries에 저장한다.
# 쓸 차수는 services/entries.py가 정한다 — 여기에 차수 상수를 두면 보는 차수와 다른 곳에 저장된다.


@router.get("/overseas/state", response_model=OverseasState)
def get_overseas_state(
    yyyymm: int | None = None,
    version_type: str = "forecast",
    plan_version_code: str | None = None,
    db: Session = Depends(get_db),
) -> OverseasState:
    """취합 화면 전체 상태. yyyymm은 화면이 연 버전의 달(그 달 행이 없으면 V["cur"]가 빈다, 안 주면 최신 속보),
    version_type은 전실행을 정하는 데 필요하다(안 주면 속보). plan_version_code는 경영계획 차수(안 주면 ★).
    """
    check_version_type_with_plan(version_type)
    return build_state(db, yyyymm, version_type, plan_version_code)


@router.put("/overseas/state")
def save_overseas_state(
    state: OverseasState,
    background: BackgroundTasks,
    db: Session = Depends(get_db),
) -> dict[str, str]:
    """화면 상태 전체 저장 — 본체는 services/state.save_state에 있다."""
    out = save_state(db, state)
    # 증감사유 번역은 응답 뒤에 돌린다 — 모든 저장이 지나가는 경로를 LLM이 붙잡지 않게.
    prewarm_in_background(background, list(state.reason or []))
    return out


@router.put("/overseas/vendor-rows")
def save_vendor_rows(body: VendorRowsIn, db: Session = Depends(get_db)) -> dict[str, object]:
    """외주용역 상세만 저장한다 — 연구소×버전 단위 전체 교체. `PUT /overseas/state`와 같은 서비스 함수를 부른다.
    """
    if body.state_token:
        if body.state_token != state_token(db):
            raise HTTPException(
                status_code=409,
                detail=(
                    "저장 충돌 — 저장하지 않았습니다(DB는 그대로입니다). 이 화면을 불러온 뒤 저장된 값이 바뀌었습니다. "
                    "[다시 불러오기]로 저장된 값을 받은 뒤 이 파일을 다시 올려 주세요."
                ),
            )
    lab_codes = {lab.lab_code for lab in current_labs(db)}
    default_ym = body.yyyymm if body.yyyymm % 100 else 0
    for ym_, ver_ in {(r.yyyymm or default_ym, r.version_type) for r in body.rows}:
        check_version_writable(db, ym_, ver_, ACCOUNT_KEY)  # 전실행 잠금(app/shared/core/version_lock.py)
    follow_snap = scenario_follow.snapshot(db)
    replaced = replace_vendor_rows(db, ym_year(body.yyyymm), body.rows, lab_codes, default_ym)
    scenario_follow.follow(db, follow_snap)
    try:
        db.commit()
    except IntegrityError as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=f"저장 실패 (제약조건 위반): {e.orig}") from e
    # 저장 뒤 새 지문을 같이 준다 — 안 주면 화면이 들고 있는 토큰이 낡아서 다음 저장이 409가 된다.
    return {"status": "ok", "replaced": replaced, "state_token": state_token(db)}


@router.put("/overseas/cp-rows")
def save_cp_rows(body: CpRowsIn, db: Session = Depends(get_db)) -> dict[str, object]:
    """CP 계약만 저장한다 — 연도 단위 전체 교체. `PUT /overseas/state`와 같은 서비스 함수를 부른다.
    """
    if body.state_token and body.state_token != state_token(db):
        raise HTTPException(
            status_code=409,
            detail=(
                "저장 충돌 — 저장하지 않았습니다(DB는 그대로입니다). 이 화면을 불러온 뒤 저장된 값이 바뀌었습니다. "
                "[다시 불러오기]로 저장된 값을 받은 뒤 이 파일을 다시 올려 주세요."
            ),
        )
    effective_from = edit_month(db)
    # 줄이는 교체 확인은 업로드 경로에만 — 금액만 바꾸는 경로는 POC를 보존하고 전후 비교를 이미 보여준다.
    guard_cp_shrink(db, body.rows, effective_from, body.confirm_shrink)
    replaced = replace_cp_rows(db, body.rows, effective_from)
    try:
        db.commit()
    except IntegrityError as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=f"저장 실패 (제약조건 위반): {e.orig}") from e
    return {
        "status": "ok", "replaced": replaced, "yyyymm": effective_from, "state_token": state_token(db),
    }


@router.get("/overseas/cp-sheet", response_model=CpSheetOut)
def get_cp_sheet(year: int, as_of: int | None = None, db: Session = Depends(get_db)) -> CpSheetOut:
    """CP 계약 표 3개 + 합계 · 맞춰 보기. as_of 달 이하 가장 최근 세트를 저장된 그대로 준다
    (안 주면 지금 편성 기준월, 다른 달이면 read_only)."""
    return read_sheet(db, year, as_of)


@router.post("/overseas/cp-sheet/calc", response_model=CpSheetOut)
def calc_cp_sheet(body: CpSheet, mode: CalcMode = "edit", changed: str | None = None) -> CpSheetOut:
    """CP 계약 표의 계산 칸을 채운다 — 저장하지 않는다.

    mode=upload: 올린 파일 값으로 계산 칸을 채우고(Cost Year는 파일 값 그대로), 파일 값과 달랐던 칸을 diffs로 준다.
    mode=edit: 칸을 고친 뒤. changed(고친 칸 주소, 예: row|0|1|a)가 ③ 줄의 a · b · Job Title이면 그 줄 Cost Year도
    다시 계산한다. Labor Cost · P/M을 고친 건 ③에 나눌 수 없어 warns(고칠 칸)로만 알린다.
    mode=check: 값은 그대로 두고 계산식과 다른 칸을 diffs로.
    인건비 = Labor Cost × P/M, Man Month = (a)+(b), Cost Year = Man Month × 그 직급 Labor Cost,
    Cost Sum · MM Sum = 합, Overhead = (Cost Sum + Direct) × Overhead %, Total = 셋의 합."""
    return calc_sheet(body, mode=mode, changed=changed)


@router.put("/overseas/cp-sheet")
def save_cp_sheet(body: CpSheetIn, db: Session = Depends(get_db)) -> dict[str, object]:
    """CP 계약 표 3개를 한 번에 저장한다 — 연도 × 적용 시점 전체 교체. 줄이는 교체는
    confirm_shrink 없이는 저장하지 않고 status="confirm"을 돌려준다."""
    if body.state_token and body.state_token != state_token(db):
        raise HTTPException(
            status_code=409,
            detail=(
                "저장 충돌 — 저장하지 않았습니다(DB는 그대로입니다). 이 화면을 불러온 뒤 저장된 값이 바뀌었습니다. "
                "[다시 불러오기]로 저장된 값을 받은 뒤 다시 저장해 주세요."
            ),
        )
    effective_from = edit_month(db)
    # 개발 모드에서는 보고 있는 달 시점으로 저장한다(지난 해 계약 등록용). 운영 모드는 편성 기준월만.
    if settings.app_mode == "dev" and body.as_of:
        effective_from = to_yyyymm(body.as_of) or effective_from
    sheet = CpSheet(**body.model_dump(include=set(CpSheet.model_fields)))
    # 직급마다 ①과 ③ 합이 맞아야 저장한다 — 틀리면 분기 정산에 쓰는 ③ 금액을 믿을 수 없다.
    checked = calc_sheet(sheet)
    if checked.check and not checked.check.grade_ok:
        why = list(dict.fromkeys(w.msg for w in checked.warns if w.kind == "fix" and w.cell.startswith("row|")))
        raise HTTPException(
            status_code=400,
            detail="①과 직급별로 맞지 않는 칸이 있어 저장하지 않았습니다 — " + " / ".join(why),
        )
    if not body.confirm_shrink:
        note = shrink_note(db, sheet_to_rows(sheet), effective_from)
        if note:
            return {
                "status": "confirm",
                "note": f"올라와 있는 CP 계약이 줄어듭니다 — {note}. {sheet.year}년 CP 계약 전체가 이 내용으로 바뀝니다. 계속할까요?",
            }
    save_sheet(db, sheet, effective_from)
    try:
        db.commit()
    except IntegrityError as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=f"저장 실패 (제약조건 위반): {e.orig}") from e
    return {
        "status": "ok", "yyyymm": effective_from,
        "state_token": state_token(db), "sheet": read_sheet(db, int(sheet.year), effective_from),
    }


@router.put("/overseas/cp-contract-amount", response_model=CpContractChangeOut)
def change_cp_contract_amount(body: CpContractAmountIn, db: Session = Depends(get_db)) -> CpContractChangeOut:
    """CP 계약의 금액만 같은 비율로 바꾼다(인원·맨먼스는 그대로). 편성 중인 달부터 적용되고
    지난 버전은 그대로다. 응답은 전·후를 같이 준다.
    """
    if body.state_token and body.state_token != state_token(db):
        raise HTTPException(
            status_code=409,
            detail=(
                "저장 충돌 — 저장하지 않았습니다(DB는 그대로입니다). 이 화면을 불러온 뒤 저장된 값이 바뀌었습니다. "
                "[다시 불러오기]로 저장된 값을 받은 뒤 다시 시도해 주세요."
            ),
        )

    by_year_total = body.year_total is not None
    by_poc = body.poc_total is not None
    if by_year_total == by_poc:
        raise HTTPException(
            400,
            "연 계약 총액(year_total)이나 POC 하나의 계약액(poc_proj + poc_total) 중 **하나만** "
            "줘야 한다. 어느 쪽인지에 따라 금액이 몇 배씩 달라지므로 서버가 짐작하지 않는다.",
        )
    new_amount = body.year_total if by_year_total else body.poc_total
    if new_amount is None or new_amount <= 0:
        raise HTTPException(400, f"계약액은 0보다 커야 한다(받은 값: {new_amount}).")

    effective_from = edit_month(db)
    before = contract_at(db, body.year, effective_from)
    if not before.registered:
        raise HTTPException(
            400,
            f"{body.year}년 CP 계약이 {ym_label(effective_from)} 버전 시점에 등록되어 있지 않아 금액만 바꿀 수 "
            "없다. 기준정보 › CP 계약에서 계약 파일을 먼저 올려야 한다.",
        )

    rows = cp_rows_at(db, body.year, effective_from)
    if by_year_total:
        # POC가 여럿이면 지금 비중대로 나눈다. 합이 0이면 비중을 몰라 짐작하지 않고 멈춘다.
        if before.year_total <= 0:
            raise HTTPException(
                400,
                "지금 계약액이 0이라 연 합계를 POC들에 나눌 비중이 없다. POC 하나씩 "
                "(poc_proj + poc_total) 지정해서 바꿔야 한다.",
            )
        factor = new_amount / before.year_total
        factors = {(p.poc_type, p.poc_proj): factor for p in before.pocs}
        target = f"{body.year}년 연 계약액"
    else:
        matched = [
            p for p in before.pocs
            if p.poc_proj == body.poc_proj and (body.poc_type is None or p.poc_type == body.poc_type)
        ]
        if len(matched) != 1:
            names = ", ".join(f"{p.poc_type}/{p.poc_proj}" for p in before.pocs)
            raise HTTPException(
                400,
                f"그 POC를 하나로 특정할 수 없다(찾은 개수: {len(matched)}). 등록된 POC: {names or '없음'}.",
            )
        poc = matched[0]
        if poc.total <= 0:
            raise HTTPException(400, f"POC '{poc.poc_proj}'의 지금 계약액이 0이라 비율로 바꿀 수 없다.")
        factors = {(poc.poc_type, poc.poc_proj): new_amount / poc.total}
        target = f"POC '{poc.poc_proj}' 계약액"

    replace_cp_rows(db, rescale_rows(rows, factors), effective_from)
    try:
        db.commit()
    except IntegrityError as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=f"저장 실패 (제약조건 위반): {e.orig}") from e

    after = contract_at(db, body.year, effective_from)
    # $와 집계 표의 K$를 같이 적는다 — 하나만 적으면 보고 있는 표와 맞춰 볼 수 없다.
    note = (
        f"{target}을 {before.year_total:,.0f}$ → {after.year_total:,.0f}$로 바꿨다"
        f"({ym_label(effective_from)} 버전부터). 분기 정산액은 {before.quarter_total:,.0f}$ → "
        f"{after.quarter_total:,.0f}$가 되고(집계 표는 K$로 보여주니 {before.quarter_total / 1000:,.1f}K$ → "
        f"{after.quarter_total / 1000:,.1f}K$로 읽힌다), 3 · 6 · 9 · 12월에 들어간다. "
        f"인건비(분기)는 {before.quarter_labor:,.0f}$ → {after.quarter_labor:,.0f}$다. "
        f"{ym_label(effective_from)}보다 이전 버전은 바뀌기 전 금액 그대로다."
        + (f" POC {len(before.pocs)}개에 지금 비중대로 나눴다." if by_year_total and len(before.pocs) > 1 else "")
    )
    return CpContractChangeOut(before=before, after=after, yyyymm=effective_from, note=note)


@router.put("/overseas/reason-rows")
def save_reason_rows(
    body: ReasonRowsIn,
    background: BackgroundTasks,
    db: Session = Depends(get_db),
) -> dict[str, object]:
    """증감사유 업로드 시트만 저장한다 — 보낸 것만 누적 반영. `PUT /overseas/state`와 같은 서비스 함수.
    """
    if body.state_token and body.state_token != state_token(db):
        raise HTTPException(
            status_code=409,
            detail=(
                "저장 충돌 — 저장하지 않았습니다(DB는 그대로입니다). 이 화면을 불러온 뒤 저장된 값이 바뀌었습니다. "
                "[다시 불러오기]로 저장된 값을 받은 뒤 이 파일을 다시 올려 주세요."
            ),
        )
    lab_codes = {lab.lab_code for lab in current_labs(db)}
    default_ym = body.yyyymm if body.yyyymm % 100 else 0
    for ym_, ver_ in {(r.yyyymm or default_ym, r.version_type) for r in body.rows}:
        check_version_writable(db, ym_, ver_, ACCOUNT_KEY)  # 전실행 잠금(app/shared/core/version_lock.py)
    follow_snap = scenario_follow.snapshot(db)
    saved = upsert_reason_rows(db, body.rows, lab_codes, default_ym)
    scenario_follow.follow(db, follow_snap)
    try:
        db.commit()
    except IntegrityError as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=f"저장 실패 (제약조건 위반): {e.orig}") from e
    # 응답 뒤 번역해 캐시에 넣는다 — 조회마다 같은 번역이 나오게.
    prewarm_in_background(background, body.rows)
    return {"status": "ok", "saved": saved, "state_token": state_token(db)}


# ---------- 인건비 증감의 원인: 인원 효과 vs 단가 효과 ----------
@router.get("/overseas/labor-split", response_model=LaborSplitResult)
def get_labor_split(
    yyyymm: int | None = None,
    base_version: str = "prev",
    period: str = "y",
    lab_scope: str = "ALL",
    version_type: str = "forecast",
    db: Session = Depends(get_db),
) -> LaborSplitResult:
    """인건비 증감을 인원 효과 · 단가 효과로 나눈다(한 기간). 증감분석 표와 같은 함수를 쓴다.
    yyyymm · version_type을 안 주면 지금 편성 중인 속보다.
    """
    ix = PERIOD_IX.get(period)
    if ix is None:
        raise HTTPException(400, "period는 y(연간) | q1~q4 | m1~m12만 쓸 수 있다.")
    inp = labor_split_prepare(db, yyyymm, base_version, lab_scope, version_type)
    return labor_split_for(db, inp, period, ix)


# ---------- 히어로 카드(화면 맨 위 편성 현황) ----------
@router.get("/overseas/summary", response_model=OverseasSummary, dependencies=[Depends(scenario_pick)])
def get_overseas_summary(
    yyyymm: int | None = None,
    version: str = "cur",
    period: str = "y",
    version_type: str = "forecast",
    plan_version_code: str | None = None,
    db: Session = Depends(get_db),
) -> OverseasSummary:
    """화면 맨 위 히어로 카드와 ③집계 단계 KPI 카드에 들어가는 금액 — 계산은 services/summary.py.

    plan_version_code: 속보·실적 화면에서는 '경영계획 대비'에 쓸 차수, 경영계획 화면(version_type=plan)에서는
    지금 보는 차수다. 안 주면 ★ 기본 차수."""
    ix = PERIOD_IX.get(period)
    if ix is None:
        raise HTTPException(400, "period는 y(연간) | q1~q4 | m1~m12만 쓸 수 있다.")
    return build_summary(db, yyyymm, version, period, ix, version_type, plan_version_code)


# ---------- 외주용역비 과제별 집계 ----------
@router.get("/overseas/vendor-by-project", response_model=VendorByProjectResult)
def get_vendor_by_project(
    yyyymm: int | None = None,
    version: str = "cur",
    base_version: str | None = None,
    lab_code: str | None = None,
    period: str = "y",
    version_type: str = "forecast",
    plan_version_code: str | None = None,
    db: Session = Depends(get_db),
) -> VendorByProjectResult:
    """과제별 외주용역 금액. version(cur · prev …)은 역할 이름이라 비용 쪽과 같은 해석기로 실제 버전을 찾고,
    편성 연월로 반드시 거른다(안 거르면 여러 달 업로드가 더해진다).

    plan_version_code: 속보·실적 화면에서는 '경영계획 대비'에 쓸 차수, 경영계획 화면(version_type=plan)에서는
    지금 보는 차수다. 안 주면 ★ 기본 차수."""
    ix = PERIOD_IX.get(period)
    if ix is None:
        raise HTTPException(400, "period는 y(연간) | q1~q4 | m1~m12만 쓸 수 있다.")
    for v in (version, base_version):
        if v is not None and v not in ("cur", "prev", "prior", "plan"):
            raise HTTPException(400, "version/base_version은 cur | prev | prior | plan만 쓸 수 있다.")
    return vendor_by_project(db, version, base_version, lab_code, period, ix, basis_yyyymm(db, yyyymm), version_type, plan_version_code)


@router.get("/overseas/vendor-variance", response_model=VendorVarianceResult, dependencies=[Depends(prev_scenario_pick)])
def get_vendor_variance(
    yyyymm: int | None = None,
    version: str = "cur",
    base_version: str = "prev",
    lab_code: str | None = None,
    version_type: str = "forecast",
    plan_version_code: str | None = None,
    db: Session = Depends(get_db),
) -> VendorVarianceResult:
    """외주용역 증감을 환차(현지→$ · $→원) · 환차外로 나눈 표. 분해 식은 비용 증감분석과 같은 함수다.

    prev_sc: 증감분석의 '전실행 시나리오' — 비교 기준이 전실행이면 그 시나리오의 외주용역 행과 비교한다
    (개발비 표 /overseas/variance-table과 같은 규칙). 안 주면 최종 시나리오.

    plan_version_code: 속보·실적 화면에서는 '경영계획 대비'에 쓸 차수, 경영계획 화면(version_type=plan)에서는
    지금 보는 차수다. 안 주면 ★ 기본 차수."""
    for v in (version, base_version):
        if v not in ("cur", "prev", "prior", "plan"):
            raise HTTPException(400, "version/base_version은 cur | prev | prior | plan만 쓸 수 있다.")
    return vendor_variance(db, basis_yyyymm(db, yyyymm), version_type, version, base_version, lab_code, plan_version_code)


# ---------- 세분화 CRUD (MCP 등 외부 클라이언트용) ----------
# scope_code는 연구소 pk를 그대로 쓴다(공용 테이블이라 overseas_labs로 FK는 못 걸고, check_lab_pk로 검증).
# version_type은 forecast(속보) | actual(실적) 두 값만 받는다 — plan(경영계획)은 /management-plan 쪽을 쓸 것.


@router.get("/overseas/labs", response_model=list[LabOut])
def list_labs(as_of: int, db: Session = Depends(get_db)) -> list[LabOut]:
    """as_of(YYYYMM) 달의 연구소·파트 기준정보. 기준정보는 달마다 값이 있어 달은 필수다.
    그 달에 없던 연구소와 삭제된 연구소는 빠진다."""
    views = lab_views(db, as_of)
    added = _added_parts(db, views)
    return [_lab_out(lab).model_copy(update={"added": lab.pk in added}) for lab in views]


def _added_parts(db: Session, views: list[LabView]) -> set[str]:
    """나중에 붙인 파트(pk) — 첫 이력 달이 그 연구소 파트들의 가장 이른 첫 이력 달보다 늦은 파트. 총계(TOTAL)는 빼고 본다."""
    parts = [v for v in views if v.part_code and v.part_code.upper() != "TOTAL"]
    if not parts:
        return set()
    first = dict(db.execute(
        select(OverseasLabRevision.lab_pk, func.min(OverseasLabRevision.yyyymm))
        .where(OverseasLabRevision.lab_pk.in_([v.pk for v in parts])).group_by(OverseasLabRevision.lab_pk)
    ).all())
    base: dict[str, int] = {}
    for v in parts:
        if v.pk in first:
            base[v.lab_code] = min(base.get(v.lab_code, first[v.pk]), first[v.pk])
    return {v.pk for v in parts if v.pk in first and first[v.pk] > base[v.lab_code]}


def _lab_out(lab: LabView) -> LabOut:
    return LabOut(
        pk=lab.pk, lab_code=lab.lab_code, part_code=lab.part_code, name=lab.name,
        lab_name=lab.lab_name, part_name=lab.part_name,
        sort_order=lab.sort_order, currency=lab.currency, is_active=lab.is_active, memo=lab.memo or "",
    )


def _soft_delete_lab(db: Session, parts: list[LabView], yyyymm: int) -> None:
    """연구소를 그 달부터 삭제됨으로 둔다. 지난 달을 조회하면 삭제 전 값이 나온다.
    cost_entries 등에 남은 데이터는 그대로고, 집계에서만 빠진다."""
    for part in parts:
        save_lab_revision(db, part.pk, {**lab_attrs(part), "is_deleted": True}, yyyymm)


def _apply_lab(
    db: Session, parts: list[OverseasLab], at: dict[str, LabView], row: LabIn, sort_order: int, yyyymm: int
) -> None:
    """연구소 하나를 그 달 값으로 저장한다(새로 만들거나 · 고치거나 · 지운 것을 되살리거나).

    parts는 그 lab_code의 식별 행, at은 그 달 값(삭제된 연구소 포함)이다. 새 연구소는 그 달에 첫 이력이
    생기므로 지난 달 조회 · 집계에는 나오지 않는다. 화면이 준 이름은 연구소명이다 — SARC처럼 파트가 여러 개면
    파트 전부의 연구소명을 바꾼다(통화 · 순서 · 메모도 파트 전부에 같이 넣는다). 파트명 · 사용 여부는 파트마다
    다르다(_part_names · _part_flags). 파트가 없는 연구소는 이력의 name 칸이 연구소명이다."""
    if not parts:
        lab = OverseasLab(pk=row.lab_code, lab_code=row.lab_code, part_code=None)
        db.add(lab)
        db.flush()
        parts = [lab]
    added = _new_part_labs(db, parts, row)
    # 살아 있는 파트가 있는 연구소를 고칠 때는 지운 파트를 건드리지 않는다 — 이름 · 통화만 바꿨는데 지운 파트가
    # 되살아나 목록 · 업로드 양식에 다시 선다. 연구소 전체를 지웠다가 되살릴 때는 파트도 전부 되살린다.
    if any(lab.pk in at and not at[lab.pk].is_deleted for lab in parts):
        parts = [lab for lab in parts if not (lab.pk in at and at[lab.pk].is_deleted)]
    parts = parts + [lab for lab, _ in added]
    names = _part_names(db, parts, at, row, {lab.pk: q.name.strip() for lab, q in added})
    active = _part_flags(parts, at, row, {lab.pk: q.is_active for lab, q in added})
    for lab in parts:
        now = at.get(lab.pk)
        memo = row.memo if row.memo is not None else (now.memo if now else "")
        save_lab_revision(
            db,
            lab.pk,
            {
                "lab_name": row.name,
                "name": names.get(lab.pk, row.name),
                "currency": row.currency,
                "is_active": active[lab.pk],
                "sort_order": sort_order,
                "memo": memo or "",
                "is_deleted": False,
            },
            yyyymm,
        )


def _is_part(lab: OverseasLab) -> bool:
    return bool(lab.part_code) and lab.part_code.upper() != "TOTAL"


_SHEET_BAD = re.compile(r"[:\\/?*\[\]]")


def _part_names(
    db: Session, parts: list[OverseasLab], at: dict[str, LabView], row: LabIn, new: dict[str, str]
) -> dict[str, str]:
    """pk별 이력 name 칸. 파트명이 곧 업로드 양식의 시트명이라 엑셀 시트명 규칙을 지키고
    다른 시트명과 겹치지 않아야 한다 — 겹치면 업로드할 때 시트를 가릴 수 없다."""
    edit = row.part_names or {}
    out: dict[str, str] = {}
    for lab in parts:
        now = at.get(lab.pk)
        if not lab.part_code:
            continue
        if not _is_part(lab):
            out[lab.pk] = now.part_name if now and now.part_name else "총계"
            continue
        if lab.pk in new:
            out[lab.pk] = new[lab.pk]
        elif lab.part_code in edit:
            out[lab.pk] = edit[lab.part_code].strip()
        else:
            out[lab.pk] = now.part_name if now and now.part_name else lab.part_code
    reserved = {
        (c or "").strip().upper()
        for c in db.scalars(select(CommonCode.description).where(CommonCode.group_code == CodeGroup.OVERSEAS_SHEET_TYPE.value))
    } | {"TOTAL", "총계"}
    seen: set[str] = set()
    for lab in parts:
        if not _is_part(lab):
            continue
        nm = out[lab.pk]
        if not nm:
            raise HTTPException(400, f"'{row.name}'에 파트명이 비어 있는 파트가 있습니다.")
        if len(nm) > 31 or _SHEET_BAD.search(nm):
            raise HTTPException(400, f"파트명 '{nm}'은 엑셀 시트명으로 쓸 수 없습니다(31자 이내, : \\ / ? * [ ] 제외).")
        if nm.upper() in reserved:
            raise HTTPException(400, f"파트명 '{nm}'은 다른 시트 이름과 겹칩니다.")
        # 다른 파트의 코드와 같은 이름도 막는다 — 업로드는 시트명을 파트명 · 파트코드 둘 다로 찾는다.
        if any(_is_part(o) and o.pk != lab.pk and o.part_code.upper() == nm.upper() for o in parts):
            raise HTTPException(400, f"파트명 '{nm}'은 다른 파트의 코드와 같아 쓸 수 없습니다.")
        if nm.upper() in seen:
            raise HTTPException(400, f"'{row.name}'에 파트명 '{nm}'이 두 번 있습니다.")
        seen.add(nm.upper())
    return out


def _part_flags(
    parts: list[OverseasLab], at: dict[str, LabView], row: LabIn, new: dict[str, bool]
) -> dict[str, bool]:
    """pk별 사용 여부. 연구소가 꺼져 있으면 전부 끔, TOTAL은 연구소를 따른다.
    켜진 연구소에 켜진 파트가 없으면 막는다(집계할 값이 없는데 "사용"으로 보인다)."""
    real = [lab for lab in parts if _is_part(lab)]
    out = {lab.pk: row.is_active for lab in parts}
    if not real or not row.is_active:
        return out
    if row.part_active is not None:
        for lab in real:
            out[lab.pk] = bool(row.part_active.get(lab.part_code, True))
    else:
        now = {lab.pk: (at[lab.pk].is_active if lab.pk in at else True) for lab in real}
        if any(now.values()):
            out.update(now)
    out.update(new)
    if not any(out[lab.pk] for lab in real):
        raise HTTPException(400, f"'{row.name}'에 사용하는 파트가 하나 이상 있어야 합니다 — 연구소를 빼려면 연구소 사용 여부를 끄세요.")
    return out


def _new_lab_code(db: Session) -> str:
    """새 연구소 코드 — 이름과 상관없는 번호(LAB21). 이름에서 만들면 이름을 고친 뒤 코드만 옛 이름으로 남는다."""
    taken = set(db.scalars(select(OverseasLab.lab_code)))
    n = (db.scalar(select(func.max(OverseasLab.id))) or 0) + 1
    while f"LAB{n}" in taken:
        n += 1
    return f"LAB{n}"


def _new_part_labs(db: Session, parts: list[OverseasLab], row: LabIn) -> list[tuple[OverseasLab, "NewPartIn"]]:
    """row.new_parts의 파트 식별 행(SARC:P1)을 만든다. 파트코드는 다음 번호(P1 · P2 …).
    파트가 이미 나뉜 연구소에만 — 파트 없는 연구소의 비용은 연구소 pk에 있어 어느 파트 것인지 정할 수 없다."""
    if not row.new_parts:
        return []
    have = {(lab.part_code or "").upper() for lab in parts}
    if not any(code and code != "TOTAL" for code in have):
        raise HTTPException(400, f"'{row.name}'는 파트가 나뉜 연구소가 아니라 파트를 추가할 수 없습니다.")
    out: list[tuple[OverseasLab, NewPartIn]] = []
    n = 1
    for q in row.new_parts:
        while f"P{n}" in have:
            n += 1
        code = f"P{n}"
        lab = OverseasLab(pk=f"{row.lab_code}:{code}", lab_code=row.lab_code, part_code=code)
        db.add(lab)
        have.add(code)
        out.append((lab, q))
    db.flush()
    return out


def _labs_by_code(db: Session) -> dict[str, list[OverseasLab]]:
    out: dict[str, list[OverseasLab]] = {}
    for lab in all_labs(db):
        out.setdefault(lab.lab_code, []).append(lab)
    return out


@router.put("/overseas/labs", response_model=list[LabOut])
def save_labs(body: list[LabIn], db: Session = Depends(get_db)) -> list[LabOut]:
    """연구소 기준정보 전체 목록 저장 — 빠진 lab_code는 그 달부터 삭제. 지금 편성 기준월에만 저장된다."""
    yyyymm = edit_month(db)
    at = {lab.pk: lab for lab in lab_views(db, yyyymm, include_deleted=True)}
    by_code = _labs_by_code(db)

    for row in body:
        if not row.lab_code:
            row.lab_code = _new_lab_code(db)
            by_code[row.lab_code] = []
    submitted_codes = {row.lab_code for row in body}
    for lab_code, parts in by_code.items():
        live = [at[p.pk] for p in parts if p.pk in at and not at[p.pk].is_deleted]
        if lab_code not in submitted_codes and live:
            _soft_delete_lab(db, live, yyyymm)

    for order, row in enumerate(body):
        _apply_lab(db, by_code.get(row.lab_code, []), at, row, order * 10, yyyymm)

    try:
        db.commit()
    except IntegrityError as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=f"저장 실패 (제약조건 위반): {e.orig}") from e
    return [_lab_out(lab) for lab in lab_views(db, yyyymm)]


@router.put("/overseas/labs/one", response_model=LabOneOut)
def upsert_lab(body: LabIn, db: Session = Depends(get_db)) -> LabOneOut:
    """연구소 하나만 추가·수정한다(다른 연구소는 그대로). 하나만 바꿀 때는 빠뜨린 연구소를 지우는
    `PUT /overseas/labs` 대신 이걸 써라. 지금 편성 기준월에만 저장된다."""
    yyyymm = edit_month(db)
    at = {lab.pk: lab for lab in lab_views(db, yyyymm, include_deleted=True)}
    if not body.lab_code:
        body.lab_code = _new_lab_code(db)
    parts = _labs_by_code(db).get(body.lab_code, [])
    live = [at[p.pk] for p in parts if p.pk in at and not at[p.pk].is_deleted]
    if live:
        sort_order = live[0].sort_order  # 순서는 이 API로 바꾸지 않는다
    else:
        sort_order = max((lab.sort_order for lab in at.values()), default=0) + 10
    _apply_lab(db, parts, at, body, sort_order, yyyymm)

    try:
        db.commit()
    except IntegrityError as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=f"저장 실패 (제약조건 위반): {e.orig}") from e

    lab = next(lab for lab in lab_views(db, yyyymm) if lab.lab_code == body.lab_code)
    return LabOneOut(
        **_lab_out(lab).model_dump(),
        # 환율 없는 통화도 저장은 한다(연구소를 먼저 등록할 수 있다) — 환산이 안 된다는 경고만 같이 준다.
        fx_warning=lab_currency_warning(db, lab.currency, yyyymm),
    )


@router.delete("/overseas/labs/one")
def delete_lab(lab_code: str, db: Session = Depends(get_db)) -> dict[str, str]:
    """연구소 하나(lab_code, 파트가 있으면 그 파트들 전부)를 지금 편성 기준월부터 삭제한다. 지난 달
    기준정보를 조회하면 삭제 전 값이 나온다. cost_entries 등에 남은 데이터는 그대로고 집계에서만 빠진다."""
    yyyymm = edit_month(db)
    live = [lab for lab in lab_views(db, yyyymm) if lab.lab_code == lab_code]
    if live:
        _soft_delete_lab(db, live, yyyymm)
        db.commit()
    return {"status": "ok"}


@router.delete("/overseas/labs/part")
def delete_lab_part(pk: str, db: Session = Depends(get_db)) -> dict[str, str]:
    """파트 하나(SARC:TEST 같은 pk)를 지금 편성 기준월부터 뺀다 — [업로드 양식 관리]에서 파트 시트를 지울 때 쓴다.
    지난 달 기준정보 · 올린 값은 그대로다. 총계(TOTAL)는 지울 수 없고, 파트가 하나만 남으면 더 지울 수 없다."""
    yyyymm = edit_month(db)
    live = lab_views(db, yyyymm)
    me = next((v for v in live if v.pk == pk), None)
    if me is None or not me.part_code:
        raise HTTPException(404, f"{pk}: 이 달에 있는 파트가 아닙니다.")
    if me.part_code.upper() == "TOTAL":
        raise HTTPException(400, "총계 시트는 지울 수 없습니다 — 파트 합으로 만들어집니다.")
    rest = [v for v in live if v.lab_code == me.lab_code and v.part_code and v.part_code.upper() != "TOTAL" and v.pk != pk]
    if not rest:
        raise HTTPException(400, f"{me.lab_name}에 파트가 하나만 남아 지울 수 없습니다.")
    _soft_delete_lab(db, [me], yyyymm)
    db.commit()
    return {"status": "ok"}


@router.get("/overseas/ref-month", response_model=RefMonthOut)
def get_ref_month(as_of: int | None = None, db: Session = Depends(get_db)) -> RefMonthOut:
    """기준정보 화면 년/월 필터의 달이 고칠 수 있는 달인가. 지금 편성 기준월만 업로드 · 수정할 수 있고
    지난 달은 조회 전용이다(같은 달 여러 번 저장 = 마지막 값)."""
    cur = current_basis_yyyymm(db)
    ym = to_yyyymm(as_of) or cur
    editable = ym == cur
    return RefMonthOut(
        as_of=ym, current_yyyymm=cur, editable=editable,
        note=(
            f"{ym_label(ym)} 기준정보 — 지금 편성 기준월이라 업로드 · 수정할 수 있다."
            if editable
            else f"{ym_label(ym)}에 저장돼 있던 기준정보(조회 전용). 업로드 · 수정은 지금 편성 기준월({ym_label(cur)})에서만 된다."
        ),
    )


@router.get("/overseas/lab-sheets", response_model=list[LabSheetOut])
def list_lab_sheets(lab_code: str | None = None, db: Session = Depends(get_db)) -> list[LabSheetOut]:
    """연구소(lab_code)별 워크북 시트 구성(비용|증감분석|외주용역비 내역). 연구소마다 시트 수가
    다를 수 있어(SARC+ACL은 비용만) overseas_lab_sheets에 행으로 저장돼 있고, 시트명은
    common_codes(group_code='OVERSEAS_SHEET_TYPE')에서 가져온다."""
    names = {
        c.code: c.name
        for c in db.scalars(select(CommonCode).where(CommonCode.group_code == CodeGroup.OVERSEAS_SHEET_TYPE.value))
    }
    stmt = select(OverseasLabSheet).order_by(OverseasLabSheet.lab_code, OverseasLabSheet.sheet_order)
    if lab_code:
        stmt = stmt.where(OverseasLabSheet.lab_code == lab_code)
    return [
        LabSheetOut(
            lab_code=s.lab_code, sheet_key=s.sheet_key, name=names.get(s.sheet_key, s.sheet_key), sheet_order=s.sheet_order
        )
        for s in db.scalars(stmt)
    ]


@router.put("/overseas/lab-sheets", response_model=LabSheetOut)
def upsert_lab_sheet(body: LabSheetIn, db: Session = Depends(get_db)) -> LabSheetOut:
    """연구소(lab_code)에 시트 하나를 배정하거나(새 sheet_key) 표시 순서를 바꾼다(기존 sheet_key).
    sheet_key 자체(이름·존재 여부)는 common_codes(group_code='OVERSEAS_SHEET_TYPE')가 정하므로,
    아직 없는 종류의 시트면 먼저 upsert_common_code로 그 코드를 등록해야 한다."""
    names = {
        c.code: c.name
        for c in db.scalars(select(CommonCode).where(CommonCode.group_code == CodeGroup.OVERSEAS_SHEET_TYPE.value))
    }
    if body.sheet_key not in names:
        raise HTTPException(
            status_code=400,
            detail=f"알 수 없는 sheet_key: {body.sheet_key!r}. 먼저 common_codes(group_code='OVERSEAS_SHEET_TYPE')에 등록하세요.",
        )
    stmt = pg_insert(OverseasLabSheet).values(
        lab_code=body.lab_code, sheet_key=body.sheet_key, sheet_order=body.sheet_order,
    )
    stmt = stmt.on_conflict_do_update(
        index_elements=["lab_code", "sheet_key"], set_={"sheet_order": stmt.excluded.sheet_order},
    )
    db.execute(stmt)
    db.commit()
    return LabSheetOut(lab_code=body.lab_code, sheet_key=body.sheet_key, name=names[body.sheet_key], sheet_order=body.sheet_order)


@router.delete("/overseas/lab-sheets")
def delete_lab_sheet(lab_code: str, sheet_key: str, db: Session = Depends(get_db)) -> dict[str, str]:
    db.execute(delete(OverseasLabSheet).where(OverseasLabSheet.lab_code == lab_code, OverseasLabSheet.sheet_key == sheet_key))
    db.commit()
    return {"status": "ok"}


@router.get("/overseas/cost-entries", response_model=list[CostEntryOut])
def list_cost_entries(
    yyyymm: int,
    version_type: str | None = None,
    lab_pk: str | None = None,
    category_key: str | None = None,
    db: Session = Depends(get_db),
) -> list[CostEntryOut]:
    """cost_entries의 월별 금액을 펼쳐서 내려준다. 다음 연도치가 있으면 month가 13 이상(13=2년차 1월…)으로 이어진다."""
    stmt = select(CostEntry).where(CostEntry.account_key == ACCOUNT_KEY, CostEntry.yyyymm == yyyymm)
    if version_type:
        stmt = stmt.where(CostEntry.version_type == check_version_type(version_type))
    if lab_pk:
        stmt = stmt.where(CostEntry.scope_code == check_lab_pk(db, lab_pk))
    if category_key:
        stmt = stmt.where(CostEntry.category_code == category_key)
    # 챗봇 조회 — 확정 버전의 최종값(원본 + 조정).
    entries = list(db.scalars(stmt.execution_options(**{FINAL_VIEW: True})))
    months_by_entry = entry_months_bulk(db, entries)

    out: list[CostEntryOut] = []
    for entry in entries:
        months = months_by_entry[entry.id]
        base_year = ym_year(entry.yyyymm)
        for i, amount in enumerate(months):
            out.append(
                CostEntryOut(
                    lab_pk=entry.scope_code, version_type=entry.version_type, category_key=entry.category_code,
                    yyyymm=entry.yyyymm, year=base_year + i // 12, month=i + 1, amount=amount,
                )
            )
    return out


@router.put("/overseas/cost-entries", response_model=CostEntryOut)
def upsert_cost_entry(body: CostEntryIn, db: Session = Depends(get_db)) -> CostEntryOut:
    check_lab_pk(db, body.lab_pk)
    check_not_total(db, body.lab_pk)
    check_version_type(body.version_type)
    check_version_writable(db, body.yyyymm, body.version_type, ACCOUNT_KEY)  # 전실행 잠금(app/shared/core/version_lock.py)
    check_category(db, body.category_key)
    follow_snap = scenario_follow.snapshot(db, [(body.yyyymm, body.version_type)])
    entry_id = get_or_create_entry(db, body.lab_pk, body.version_type, body.category_key, body.yyyymm)
    base_year = ym_year(body.yyyymm)
    year, period = base_year + (body.month - 1) // 12, (body.month - 1) % 12 + 1
    stmt = pg_insert(CostEntryDetail).values(
        cost_entry_id=entry_id, year=year, period_type="MONTH", period=period, col_name="", amount=body.amount,
    )
    stmt = stmt.on_conflict_do_update(
        index_elements=["cost_entry_id", "year", "period_type", "period", "col_name"],
        set_={"amount": stmt.excluded.amount, "updated_at": datetime.now(timezone.utc)},
    )
    db.execute(stmt)
    sync_for_pk(db, body.lab_pk, body.yyyymm, body.version_type)
    scenario_follow.follow(db, follow_snap)
    db.commit()
    return CostEntryOut(lab_pk=body.lab_pk, version_type=body.version_type, category_key=body.category_key, yyyymm=body.yyyymm, year=year, month=body.month, amount=body.amount)


# ---------- 증감사유 번역 (영문 회신 → 보고용 한국어) ----------
@router.post("/overseas/reason-translate", response_model=ReasonTranslateResult)
async def translate_reasons(body: ReasonTranslateIn, db: Session = Depends(get_db)) -> ReasonTranslateResult:
    """연구소가 영문으로 보낸 증감사유를 한국어로 번역한다(원문은 그대로 보관).
    캐시 규칙은 services/translate.py에 있다."""
    return await translate_service.translate_reasons(db, body)


@router.post("/overseas/reason-summary", response_model=ReasonSummaryResult)
async def summarize_reason_rows(body: ReasonSummaryIn) -> ReasonSummaryResult:
    """지금 보고 있는 회신 묶음 → 요약 3~5줄. 저장·캐시하지 않는다(거른 범위마다 달라진다).
    실패해도 200으로 돌려주고 error에 이유를 담는다 — 요약 실패로 사유 표가 사라지면 안 된다."""
    items: list[tuple[str, str]] = []
    too_long = 0
    for it in body.items:
        text = normalize(it.text)
        if not text:
            continue
        if len(text) > MAX_LEN:
            too_long += 1
            continue
        items.append((normalize(it.label), text))
    if not items:
        raise HTTPException(400, "요약할 회신 원문이 없다.")
    if len(items) > MAX_TEXTS:
        raise HTTPException(
            400,
            f"한 번에 요약할 수 있는 회신은 {MAX_TEXTS}건까지입니다 (요청 {len(items)}건). 기간이나 연구소를 좁혀주세요.",
        )

    provider = body.provider
    lines: list[str] = []
    error = ""
    try:
        lines = await summarize_reasons(items, body.scope_label, provider)
    except HTTPException as e:
        error = str(e.detail)
    if too_long:
        error = (error + " " if error else "") + f"{too_long}건은 원문이 {MAX_LEN}자를 넘어 요약에서 뺐습니다."
    return ReasonSummaryResult(lines=lines, count=len(items), engine="", error=error)


@router.get("/overseas/reason-translations", response_model=list[ReasonTranslateItem])
def list_reason_translations(q: str | None = None, limit: int = 200, db: Session = Depends(get_db)) -> list[ReasonTranslateItem]:
    """저장된 원문 · 번역 쌍 목록(최근 순). q를 주면 원문 · 번역 양쪽을 부분 일치로 찾는다."""
    stmt = select(TextTranslation).order_by(TextTranslation.updated_at.desc()).limit(max(1, min(limit, 1000)))
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(TextTranslation.source_text.ilike(like) | TextTranslation.ko_text.ilike(like))
    return [
        ReasonTranslateItem(source=r.source_text, ko=r.ko_text, engine=r.engine, cached=True) for r in db.scalars(stmt)
    ]


# ---------- 이상 감지 (반영 전 "이거 맞나요?") ----------
@router.get("/overseas/anomaly-rules", response_model=list[AnomalyRuleOut])
def list_anomaly_rules(db: Session = Depends(get_db)) -> list[AnomalyRuleOut]:
    """지금 적용 중인 검증 항목 목록. 항목마다 기본 행(시트 전체) 하나, 그 뒤에 특정 계정 행 · 기간 열에만
    거는 조건 행이 이어진다. 해외연구소 전체에 같이 적용된다."""
    return anomaly_rules_service.rules_out(db)


@router.put("/overseas/anomaly-rules", response_model=list[AnomalyRuleOut])
def upsert_anomaly_rule(body: AnomalyRuleIn, db: Session = Depends(get_db)) -> list[AnomalyRuleOut]:
    """기준 하나를 바꾼다(보낸 항목만). reset=true면 그 기준을 기본값으로 되돌린다.
    category_key · col_key를 채워 보내면 그 대상의 조건 행을 바꾸고, 없으면 새로 만든다."""
    return anomaly_rules_service.upsert_rule(db, body)


@router.delete("/overseas/anomaly-rules/{rule_id}", response_model=list[AnomalyRuleOut])
def delete_anomaly_rule(
    rule_id: int, source: str = "screen", note: str = "", db: Session = Depends(get_db)
) -> list[AnomalyRuleOut]:
    """조건 행(특정 계정 행 · 기간 열에 건 기준) 하나를 지운다. 기본 검증 항목은 지울 수 없다(사용을 끈다)."""
    return anomaly_rules_service.delete_rule(db, rule_id, source, note)


@router.get("/overseas/anomaly-rules/history", response_model=list[AnomalyRuleLogOut])
def list_anomaly_rule_history(limit: int = 50, db: Session = Depends(get_db)) -> list[AnomalyRuleLogOut]:
    """기준 변경 이력(최근 순). "언제 누가 급변 기준을 올렸나"를 되짚을 때 본다."""
    rows = db.scalars(
        # id까지 정렬한다 — 한 트랜잭션 안의 변경은 now()가 같아 changed_at만으로는 순서가 안 가려진다.
        select(AnomalyRuleLog)
        .where(AnomalyRuleLog.account_key == ACCOUNT_KEY)
        .order_by(AnomalyRuleLog.changed_at.desc(), AnomalyRuleLog.id.desc())
        .limit(max(1, min(limit, 500)))
    )
    return [
        AnomalyRuleLogOut(
            rule_key=r.rule_key, category_key=r.category_key, col_key=r.col_key,
            target=anomaly_rules_service.target_label(r.category_key, r.col_key),
            before=r.before, after=r.after, source=r.source, note=r.note, changed_at=r.changed_at,
        )
        for r in rows
    ]


@router.post("/overseas/anomaly-scan", response_model=AnomalyScanResult)
def scan_anomalies(body: AnomalyScanIn, db: Session = Depends(get_db)) -> AnomalyScanResult:
    """업로드 값(또는 이미 저장된 값)을 기준에 걸어 본다. 반영을 막지 않고 목록만 돌려준다.
    vals(반영 전 파일 값)를 보냈으면 미리보기 표 17칸도 같이 계산해 준다(services/preview.py)."""
    from app.accounts.overseas.services.preview import computed_table, preview_extra, preview_table

    res = anomaly_rules_service.scan(db, body)
    if body.vals is not None:
        res.preview, res.preview_calc = preview_table(body.vals, body.sums, body.periods)
        res.preview_computed = computed_table(body.vals)
        res.preview_extra = preview_extra(body.extra_rows)
        # 총계 시트 대조(파트 합)는 버전의 해 1~12월만 본다 — 다음 해 시트는 저장 뒤 파트 합으로 다시 만든다.
        if not body.year_offset:
            _check_total_sheet(db, body, res)
    return res


def _check_total_sheet(db: Session, body: AnomalyScanIn, res: AnomalyScanResult) -> None:
    """총계 시트 카드의 1차 검증 — 업로드한 총계를 파트 합과 맞대 본다. 미리보기 표는 엑셀에 적힌 그대로 두고,
    다른 칸은 계정마다 한 건(total_mismatch, 칸 = months)으로 알린다. 저장을 막지는 않는다 — 저장은 늘 파트 합이다."""
    got = check_total_upload(db, body.lab_pk, body.yyyymm, body.version_type, body.vals or {}, body.part_vals)
    if got is None:
        return
    calc, diffs, from_db = got
    res.total_calc, res.total_from_db = calc, from_db
    by_key: dict[str, list[tuple[int, float | None, float | None]]] = {}
    for k, m, f, c in diffs:
        by_key.setdefault(k, []).append((m, f, c))
    for k, cells in by_key.items():
        # 표 칸과 같은 단위로 적는다(금액 K$, 인력 명).
        fmt = lambda v: "빈칸" if v is None else (f"{v:,.1f}명" if k == "hc" else money_k(v))  # noqa: E731
        res.findings.append(
            AnomalyFinding(
                rule="total_mismatch", rule_label="총계 ≠ 파트 합", category_key=k,
                category_label=CATEGORY_LABELS.get(k, k), months=[m for m, _, _ in cells],
                message=" · ".join(f"{m}월 업로드 {fmt(f)} ≠ 계산 {fmt(c)}" for m, f, c in cells)
                + " — 업로드 값이 파트 합과 달라 계산값으로 저장합니다.",
            )
        )
    if by_key:
        res.counts["total_mismatch"] = len(by_key)


# ---------- 집계 파생 행·열의 "다음 버전에도 유지" ----------
@router.get("/overseas/carry-defs", response_model=list[CarryDefOut])
def list_carry_defs(db: Session = Depends(get_db)) -> list[CarryDefOut]:
    """다음 버전에도 유지하기로 승인한 파생 행·열 목록."""
    rows = db.scalars(
        select(CarryDef).where(CarryDef.account_key == ACCOUNT_KEY).order_by(CarryDef.kind, CarryDef.label)
    )
    return [CarryDefOut(kind=r.kind, def_key=r.def_key, label=r.label) for r in rows]


@router.put("/overseas/carry-defs", response_model=list[CarryDefOut])
def upsert_carry_def(body: CarryDefIn, db: Session = Depends(get_db)) -> list[CarryDefOut]:
    """유지 승인을 넣거나(carry=true) 뺀다(carry=false). 바뀐 뒤 전체 목록을 돌려준다."""
    if body.kind not in ("row", "col"):
        raise HTTPException(status_code=400, detail="kind는 row 또는 col이어야 합니다.")
    key = body.def_key.strip()
    if not key:
        raise HTTPException(status_code=400, detail="def_key가 비어 있습니다.")
    if body.carry:
        db.execute(
            pg_insert(CarryDef)
            .values(account_key=ACCOUNT_KEY, kind=body.kind, def_key=key, label=body.label.strip() or key)
            .on_conflict_do_update(
                # 충돌 판정 컬럼은 uq(account_key, kind, def_key)와 같아야 Postgres가 받는다.
                index_elements=[CarryDef.account_key, CarryDef.kind, CarryDef.def_key],
                set_={"label": body.label.strip() or key},
            )
        )
    else:
        db.execute(
            delete(CarryDef).where(
                CarryDef.account_key == ACCOUNT_KEY, CarryDef.kind == body.kind, CarryDef.def_key == key
            )
        )
    db.commit()
    return list_carry_defs(db)


@router.post("/overseas/carry-forward", response_model=CarryForwardResult)
def carry_forward_defs(body: CarryForwardIn, db: Session = Depends(get_db)) -> CarryForwardResult:
    """유지 승인한 파생 행·열의 정의를 from 버전 → to 버전으로 복제한다(새 버전을 열 때 호출)."""
    check_version_writable(db, body.to_yyyymm, body.to_version_type, ACCOUNT_KEY)  # 전실행 잠금(app/shared/core/version_lock.py)
    return carry_forward(db, body)


# ---------- 업로드 행 이름 맞추기 (Travel Exp ↔ Travel Expense) ----------
@router.post("/overseas/row-match", response_model=RowMatchResult)
def match_row_labels(body: RowMatchIn, db: Session = Depends(get_db)) -> RowMatchResult:
    """업로드 파일에서 계정 목록에 없던 행 이름들을 "이미 있는 행"과 맞춰본다.

    - 전에 사람이 답해 둔 이름이면 `resolved`로 내려간다(그 답이 "별개 행"이었으면 kind="distinct").
    - 처음 보는 이름이면 비슷한 후보를 `suggestions`로 내려주고, 묻는 건 화면이 한다.
    - 비슷한 게 없으면 둘 다 비어서 내려간다 — 그냥 새 행으로 들어갈 이름이다."""
    labels, seen = [], set()
    for raw in body.labels:
        label = str(raw or "").strip()
        norm = row_match.normalize(label)
        if not norm or norm in seen:
            continue
        seen.add(norm)
        labels.append(label)
    if not labels:
        return RowMatchResult(items=[])

    aliases = alias_rows(db, [row_match.normalize(x) for x in labels])
    candidates = match_candidates(db, body.yyyymm, body.version_type)
    items: list[RowMatchItem] = []
    for label in labels:
        alias = aliases.get(row_match.normalize(label))
        if alias:
            items.append(
                RowMatchItem(
                    label=label,
                    resolved=RowMatchSuggestion(
                        kind=alias.target_kind,
                        key=alias.target_key,
                        label=alias.target_label,
                        score=1.0,
                    ),
                )
            )
            continue
        # 이름이 같은 후보는 뺀다 — 이미 그 행으로 들어갈 이름이다.
        sugg = [s for s in row_match.rank(label, candidates) if s["score"] < 1.0]
        items.append(RowMatchItem(label=label, suggestions=[RowMatchSuggestion(**s) for s in sugg]))
    return RowMatchResult(items=items)


@router.get("/overseas/row-aliases", response_model=list[RowAliasOut])
def list_row_aliases(db: Session = Depends(get_db)) -> list[RowAliasOut]:
    """사람이 답해 둔 행 이름 매핑 전체(최근 답한 것 먼저)."""
    rows = db.scalars(
        select(RowAlias).where(RowAlias.account_key == ACCOUNT_KEY).order_by(RowAlias.updated_at.desc())
    )
    return [
        RowAliasOut(
            alias_norm=a.alias_norm,
            alias_label=a.alias_label,
            target_kind=a.target_kind,
            target_key=a.target_key,
            target_label=a.target_label,
        )
        for a in rows
    ]


@router.put("/overseas/row-aliases", response_model=RowAliasOut)
def upsert_row_alias(body: RowAliasIn, db: Session = Depends(get_db)) -> RowAliasOut:
    """"같은 행"(category | extra_row) 또는 "별개 행"(distinct)이라고 답한 결과를 저장한다.
    같은 이름에 다시 답하면 덮어쓴다(이미 들어간 데이터는 바뀌지 않는다)."""
    if body.target_kind not in ("category", "extra_row", "distinct"):
        raise HTTPException(status_code=400, detail="target_kind는 category | extra_row | distinct만 가능합니다.")
    norm = row_match.normalize(body.alias_label)
    if not norm:
        raise HTTPException(status_code=400, detail="alias_label이 비어 있습니다.")
    if body.target_kind == "category" and body.target_key not in CATEGORY_LABELS:
        raise HTTPException(status_code=400, detail=f"없는 비용항목입니다: {body.target_key!r}")
    if body.target_kind == "distinct":
        key, label = "", ""
    else:
        key = body.target_key or row_match.normalize(body.target_label)
        label = body.target_label or CATEGORY_LABELS.get(body.target_key, "")
        if not label:
            raise HTTPException(status_code=400, detail="target_label(합쳐 넣을 정식 이름)이 필요합니다.")
    # 이름을 그 자신에게 거는 건 막는다 — 매칭할 때 자기 자신을 가리켜 무한히 되돌게 된다.
    if body.target_kind == "extra_row" and key == norm:
        raise HTTPException(status_code=400, detail="같은 이름을 자기 자신에게 연결할 수 없습니다.")
    db.execute(
        pg_insert(RowAlias)
        .values(
            account_key=ACCOUNT_KEY,
            alias_norm=norm,
            alias_label=body.alias_label.strip(),
            target_kind=body.target_kind,
            target_key=key,
            target_label=label,
        )
        .on_conflict_do_update(
            index_elements=[RowAlias.account_key, RowAlias.alias_norm],
            set_={
                "alias_label": body.alias_label.strip(),
                "target_kind": body.target_kind,
                "target_key": key,
                "target_label": label,
                "updated_at": func.now(),
            },
        )
    )
    db.commit()
    return RowAliasOut(
        alias_norm=norm, alias_label=body.alias_label.strip(), target_kind=body.target_kind, target_key=key, target_label=label
    )


@router.delete("/overseas/row-aliases")
def delete_row_alias(alias_label: str, db: Session = Depends(get_db)) -> dict:
    """답을 지운다 — 다음 업로드에서 그 이름을 다시 물어본다(잘못 답한 걸 되돌릴 때)."""
    norm = row_match.normalize(alias_label)
    deleted = db.execute(
        delete(RowAlias).where(RowAlias.account_key == ACCOUNT_KEY, RowAlias.alias_norm == norm)
    ).rowcount
    db.commit()
    if not deleted:
        raise HTTPException(status_code=404, detail=f"저장된 답이 없습니다: {alias_label!r}")
    return {"deleted": deleted, "alias_label": alias_label}


# ---------- 이미 적재된 행 합치기 ----------
@router.post("/overseas/row-merge", response_model=RowMergeResult)
def merge_rows(body: RowMergeIn, db: Session = Depends(get_db)) -> RowMergeResult:
    """이미 적재된 추가 행의 금액을 다른 행으로 합쳐 옮긴다. 원본 행은 지운다.
    규칙(지나간 칸 금지 · dry_run 기본 · 분기 재계산)은 services/row_merge.py에 있다."""
    check_version_writable(db, body.yyyymm, body.version_type, ACCOUNT_KEY)  # 전실행 잠금(app/shared/core/version_lock.py)
    return merge_rows_service(db, body)


# ---------- 파생 행·열 · 추가 열 ----------
# 이름이 곧 식별자라 빈 이름은 다른 빈 줄 · 빈 열과 겹친다.
NO_ROW_NAME = "행 이름을 입력해 주세요 — 이름이 빈 추가 행은 저장할 수 없습니다."
NO_COL_NAME = "열 이름을 입력해 주세요 — 이름이 빈 추가 열은 저장할 수 없습니다."

@router.put("/overseas/extra-rows", response_model=ExtraRowOut)
def upsert_extra_row(body: ExtraRowIn, db: Session = Depends(get_db)) -> ExtraRowOut:
    check_state_token(db, body.state_token)
    if not body.label.strip():
        raise HTTPException(status_code=400, detail=NO_ROW_NAME)
    # 파생 행은 계산식만 저장하고 조회 때마다 평가한다 — 원본이 바뀌면 따라 바뀌어야 한다.
    formula = None
    # 연구소별 표(집계 ①②③)의 계산 행은 표마다 범위("ALL:<표>")가 따로고, 재료는 그 표의 줄(연구소 · 합계)이다.
    # 자리(anchor_key)는 없다 — 표 맨 아래에 붙는다.
    lab_table = body.lab_pk in LAB_TABLE_SCOPES
    if lab_table:
        if not body.is_derived:
            raise HTTPException(400, "연구소별 표 범위에는 계산 행만 둘 수 있다.")
        body.anchor_key = None
    if body.is_derived:
        formula = check_row_formula(body.formula, lab_table=lab_table)
        if lab_table:
            formula["table"] = body.lab_pk.split(":", 1)[1]
    # ALL 범위는 파생 행 전용 — 원시 행은 실재하는 연구소에 붙어야 한다.
    check_lab_pk(db, body.lab_pk, allow_all=body.is_derived)
    if not body.is_derived:
        check_not_total(db, body.lab_pk)  # 총계 시트의 값은 파트 합으로만 만든다(services/total_sheet.py)
    check_version_type(body.version_type)
    check_version_writable(db, body.yyyymm, body.version_type, ACCOUNT_KEY)  # 전실행 잠금(app/shared/core/version_lock.py)
    # row_key가 고정 계정 code와 같으면 업로드된 행을 덮어쓰게 되므로 막는다(label이 NULL = 업로드 행).
    existing = db.scalar(
        select(CostEntry).where(
            CostEntry.account_key == ACCOUNT_KEY, CostEntry.scope_code == body.lab_pk,
            CostEntry.version_type == body.version_type, CostEntry.category_code == body.row_key,
            CostEntry.yyyymm == body.yyyymm,
        )
    )
    if existing is not None and existing.label is None:
        raise HTTPException(
            status_code=400,
            detail=f"row_key '{body.row_key}'는 업로드된 고정 계정과 같습니다. 다른 row_key를 쓰세요.",
        )
    if body.source == "chat":
        block_duplicate_label(db, body, existing)
    follow_snap = None if body.is_derived else scenario_follow.snapshot(db, [(body.yyyymm, body.version_type)])
    # anchor_key는 고정 계정 코드(또는 합산 제외)만 받는다 — 다른 값은 조용히 기타경비로 떨어져
    # 숫자만 봐서는 자리가 틀린 걸 못 알아챈다. 인력(hc)은 명 단위라 빠진다.
    # 계산 행은 합계에 안 더해져 표 맨 위(TOP_ANCHORS)에도 둘 수 있다.
    top_ok = body.is_derived and body.anchor_key in TOP_ANCHORS
    if body.anchor_key is not None and body.anchor_key not in ANCHORABLE and body.anchor_key != NO_ANCHOR and not top_ok:
        raise HTTPException(
            status_code=400,
            detail=(
                f"anchor_key '{body.anchor_key}'는 자리로 쓸 수 없습니다 — 추가 행의 자리는 고정 계정 "
                f"코드이거나 '{NO_ANCHOR}'(합산 제외)여야 합니다. 다른 추가 행의 row_key는 자리가 될 수 "
                "없습니다. 자리를 안 정하려면 anchor_key를 비워 보내세요(기타경비로 합산됩니다)."
            ),
        )
    # v가 None이면 저장된 금액은 그대로 두고 행만 옮긴다(금액은 행에 매달려 같이 옮겨 간다).
    # 금액을 되보내게 하면 K$ 환산 왕복에서 1000배 틀어질 수 있다. 없는 행이면 금액을 요구한다.
    keep_months = not body.is_derived and body.v is None and existing is not None
    if not body.is_derived and not keep_months and (not body.v or len(body.v) % 12 != 0):
        detail = (
            "v는 12개월치 값이거나(기본), 12의 배수(24·36…)여야 합니다."
            if body.v is not None
            else f"'{body.row_key}' 행이 아직 없습니다. 새로 만들 때는 v(월별 금액, 보통 전부 0)를 "
            "같이 보내세요 — v를 빼는 건 이미 있는 행의 자리·이름만 고칠 때만 쓸 수 있습니다."
        )
        raise HTTPException(status_code=400, detail=detail)
    entry_id = get_or_create_entry(db, body.lab_pk, body.version_type, body.row_key, body.yyyymm)
    db.execute(
        update(CostEntry).where(CostEntry.id == entry_id)
        .values(
            label=body.label, label_en=body.label_en, anchor_key=body.anchor_key,
            is_derived=body.is_derived, formula=formula,
        )
    )
    if body.is_derived:
        # 원시 행 → 파생 행이면 옛 월값을 지운다 — 계산식 결과와 섞이면 어느 쪽이 참인지 모른다.
        db.execute(
            delete(CostEntryDetail).where(
                CostEntryDetail.cost_entry_id == entry_id, CostEntryDetail.period_type == "MONTH"
            )
        )
    elif not keep_months:
        upsert_entry_months(db, entry_id, ym_year(body.yyyymm), body.v)
    # 파일에 적혀 온 1Q~4Q·연간은 월 합으로 고치지 않고 그대로 저장한다. None이면 그대로, 리스트면 전체 교체.
    # 추가 행은 분기·연간을 재계산하지 않으므로 QUARTER·YEAR 디테일이 있다 = 연구소가 직접 적었다.
    if not body.is_derived and body.per is not None:
        if len(body.per) > 5:
            raise HTTPException(status_code=400, detail="per는 [1Q,2Q,3Q,4Q,연간] 최대 5칸입니다.")
        year = ym_year(body.yyyymm)
        db.execute(
            delete(CostEntryDetail).where(
                CostEntryDetail.cost_entry_id == entry_id, CostEntryDetail.year == year,
                CostEntryDetail.period_type.in_(("QUARTER", "YEAR")),
            )
        )
        period_values = [
            {
                "cost_entry_id": entry_id, "year": year,
                "period_type": "YEAR" if i == 4 else "QUARTER", "period": 0 if i == 4 else i + 1,
                "col_name": "", "amount": amount,
            }
            for i, amount in enumerate(body.per)
            if amount is not None
        ]
        if period_values:
            db.execute(pg_insert(CostEntryDetail).values(period_values))
    if not body.is_derived:
        sync_for_pk(db, body.lab_pk, body.yyyymm, body.version_type)
        scenario_follow.follow(db, follow_snap)
    db.commit()

    result = ExtraRowOut(**body.model_dump())
    # 저장 뒤 새 지문 — 받은 낡은 토큰을 돌려주면 다음 저장이 충돌한다.
    result.state_token = state_token(db)
    if keep_months:
        # 저장된 금액을 실어 보낸다 — 빈 배열이면 "금액이 지워졌다"로 읽힌다.
        entry = db.get(CostEntry, entry_id)
        result.v = entry_months_bulk(db, [entry], "orig").get(entry_id, [])
    if body.is_derived and not lab_table:
        # 저장한 계산식을 바로 평가해 값과 근거를 같이 돌려준다(다시 조회하지 않아도 되게).
        result.formula = formula
        result.v, result.basis = eval_row_formula(
            months_by_category(db, body.lab_pk, body.version_type, body.yyyymm), formula
        )
    return result


@router.delete("/overseas/extra-rows")
def delete_extra_row(
    lab_pk: str, version_type: str, row_key: str, yyyymm: int, step: str | None = None,
    confirmed: bool = False,
    client_token: str | None = Query(None, alias="state_token"),
    db: Session = Depends(get_db),
) -> dict[str, str | None]:
    """추가 행(label 있는 행)만 지운다 — 고정 계정 code와 같은 row_key로 업로드 데이터를 지우지 않게.
    step(취합|집계)은 추가한 단계에서만 지울 수 있게 검사한다.
    state_token은 검사하지 않는다(삭제의 409는 단계 확인용) — 받은 지문이 삭제 직전과 같을 때만 새 지문을 돌려준다."""
    check_lab_pk(db, lab_pk, allow_all=True)
    check_version_type(version_type)
    check_version_writable(db, yyyymm, version_type, ACCOUNT_KEY)  # 전실행 잠금(app/shared/core/version_lock.py)
    target = db.scalar(
        select(CostEntry).where(
            CostEntry.account_key == ACCOUNT_KEY,
            CostEntry.scope_code == lab_pk,
            CostEntry.version_type == version_type,
            CostEntry.category_code == row_key,
            CostEntry.yyyymm == yyyymm,
            CostEntry.label.is_not(None),
        )
    )
    if target is None:
        return {"status": "ok"}  # 이미 없음 — 멱등하게 성공으로 둔다
    check_delete_step(step, target.is_derived, "행", confirmed)
    if not target.is_derived:
        check_not_total(db, lab_pk)
    token_was_fresh = bool(client_token) and client_token == state_token(db)
    follow_snap = None if target.is_derived else scenario_follow.snapshot(db, [(yyyymm, version_type)])
    db.execute(delete(CostEntry).where(CostEntry.id == target.id))
    if not target.is_derived:
        sync_for_pk(db, lab_pk, yyyymm, version_type)
        scenario_follow.follow(db, follow_snap)
    db.commit()
    return {"status": "ok", "state_token": state_token(db) if token_was_fresh else None}


class _AnchorMove(BaseModel):
    label: str | None = None    # 취합 추가 행 — 그 이름의 행 전부(모든 연구소)
    row_key: str | None = None  # 집계 계산 행(ALL 범위)
    anchor_key: str | None = None


class _AnchorMoves(BaseModel):
    yyyymm: int
    version_type: str
    moves: list[_AnchorMove]


@router.put("/overseas/extra-rows/anchors")
def move_extra_row_anchors(body: _AnchorMoves, db: Session = Depends(get_db)) -> dict[str, str | int | None]:
    """집계 ④ 전체 계정 표에서 [수정] 중 끌어 옮긴 행의 자리(anchor_key)를 [저장] 때 한 번에 바꾼다.

    - 취합 추가 행: 집계표는 같은 이름의 행을 연구소마다 합친 한 줄로 보여 준다 — 그 이름의 행을 모든
      연구소에서 같이 옮기고, 바뀐 연구소마다 소계 줄을 다시 쓴다(sync_for_pk). 시나리오도 따라간다.
    - 계산 행: 자리만 바꾼다. 계산 결과(비율일 수 있다)라 소계에는 더하지 않는다."""
    check_version_type(body.version_type)
    check_version_writable(db, body.yyyymm, body.version_type, ACCOUNT_KEY)
    for m in body.moves:
        top_ok = m.row_key is not None and m.anchor_key in TOP_ANCHORS  # 계산 행만 표 맨 위에 둘 수 있다
        if m.anchor_key is not None and m.anchor_key not in ANCHORABLE and m.anchor_key != NO_ANCHOR and not top_ok:
            raise HTTPException(400, f"'{m.anchor_key}'는 자리로 쓸 수 없습니다 — 계정 코드여야 합니다.")
        if (m.label is None) == (m.row_key is None):
            raise HTTPException(400, "label(추가 행)과 row_key(계산 행) 중 하나만 보내세요.")
    rows = list(db.scalars(select(CostEntry).where(
        CostEntry.account_key == ACCOUNT_KEY, CostEntry.yyyymm == body.yyyymm,
        CostEntry.version_type == body.version_type, CostEntry.label.is_not(None),
    )))
    follow_snap = scenario_follow.snapshot(db, [(body.yyyymm, body.version_type)])
    pks: set[str] = set()
    n_rows = 0
    for m in body.moves:
        for e in rows:
            if m.label is not None:
                hit = not e.is_derived and e.scope_code != ALL_SCOPE and (e.label or "").strip() == m.label.strip()
            else:
                hit = e.is_derived and e.scope_code == ALL_SCOPE and e.category_code == m.row_key
            if hit and e.anchor_key != m.anchor_key:
                e.anchor_key = m.anchor_key
                n_rows += 1
                if not e.is_derived:
                    pks.add(e.scope_code)
    db.flush()
    for pk in sorted(pks):
        sync_for_pk(db, pk, body.yyyymm, body.version_type)
    if pks:
        scenario_follow.follow(db, follow_snap)
    db.commit()
    return {"status": "ok", "rows": n_rows, "state_token": state_token(db)}


# 추가 열은 extra_cols가 관리하고, 원시 열의 칸 값은 cost_entry_details(CUSTOM, col_name=열 라벨)에 있다.
# 파생 열은 조회 때마다 계산한다. label이 식별자라 열 이름 바꾸기는 없다.
# 표시 형식(fmt)은 열마다 사람이 고른다 — 비율이 "0.825" · "82.5" 어느 모양인지 값만으로는 알 수 없다.
COL_FMTS = ("raw", "pct_ratio", "pct_plain")


@router.get("/overseas/extra-cols", response_model=list[ExtraColOut])
def list_extra_cols(
    yyyymm: int, version_type: str | None = None, lab_pk: str | None = None, db: Session = Depends(get_db)
) -> list[ExtraColOut]:
    stmt = select(ExtraCol).where(ExtraCol.account_key == ACCOUNT_KEY, ExtraCol.yyyymm == yyyymm)
    if version_type:
        stmt = stmt.where(ExtraCol.version_type == check_version_type(version_type))
    if lab_pk:
        # ALL로도 조회한다 — 그 범위에 열이 없으면 빈 목록이 맞다.
        stmt = stmt.where(ExtraCol.scope_key == check_lab_pk(db, lab_pk, allow_all=True))
    return [
        ExtraColOut(
            lab_pk=c.scope_key, version_type=c.version_type, yyyymm=c.yyyymm, label=c.label,
            is_derived=c.is_derived, formula=c.formula, fmt=c.fmt,
        )
        for c in db.scalars(stmt)
    ]


@router.put("/overseas/extra-cols", response_model=ExtraColOut)
def upsert_extra_col(body: ExtraColIn, db: Session = Depends(get_db)) -> ExtraColOut:
    """열 자체를 등록한다. 원시 열의 칸 값은 /overseas/cost-extras로 따로 넣는다."""
    # ALL 범위는 파생 열 전용 — 원시 열은 실재하는 연구소에 붙어야 한다.
    if not body.label.strip():
        raise HTTPException(status_code=400, detail=NO_COL_NAME)
    check_lab_pk(db, body.lab_pk, allow_all=body.is_derived)
    check_version_type(body.version_type)
    check_version_writable(db, body.yyyymm, body.version_type, ACCOUNT_KEY)  # 전실행 잠금(app/shared/core/version_lock.py)
    formula = check_col_formula(body.formula) if body.is_derived else None
    # 연구소별 표(집계 ①②③)의 계산 열은 표마다 범위가 따로다 — formula.table과 lab_pk("ALL:<표>") 어느 쪽으로
    # 와도 같은 자리에 저장한다.
    if formula is not None:
        if body.lab_pk in LAB_TABLE_SCOPES:
            formula["table"] = body.lab_pk.split(":", 1)[1]
            formula.pop("base", None)
        elif formula.get("table"):
            if body.lab_pk != ALL_SCOPE:
                raise HTTPException(400, "formula.table은 전체 범위(lab_pk=ALL)의 계산 열에만 쓸 수 있다.")
            body.lab_pk = lab_table_scope(formula["table"])
    elif body.lab_pk in LAB_TABLE_SCOPES:
        raise HTTPException(400, "연구소별 표 범위에는 계산 열만 둘 수 있다.")
    if body.fmt not in COL_FMTS:
        raise HTTPException(400, f"표시 형식은 {' | '.join(COL_FMTS)}만 쓸 수 있다.")
    stmt = pg_insert(ExtraCol).values(
        account_key=ACCOUNT_KEY, scope_key=body.lab_pk, version_type=body.version_type, yyyymm=body.yyyymm,
        label=body.label, is_derived=body.is_derived, formula=formula, fmt=body.fmt,
    )
    stmt = stmt.on_conflict_do_update(
        index_elements=["account_key", "scope_key", "version_type", "yyyymm", "label"],
        set_={
            "is_derived": stmt.excluded.is_derived,
            "formula": stmt.excluded.formula,
            "fmt": stmt.excluded.fmt,
            "updated_at": datetime.now(timezone.utc),
        },
    )
    db.execute(stmt)
    db.commit()
    return ExtraColOut(**body.model_dump() | {"formula": formula})


@router.get("/overseas/cost-extras", response_model=list[ExtraValueOut])
def list_cost_extras(
    yyyymm: int, version_type: str | None = None, lab_pk: str | None = None, db: Session = Depends(get_db)
) -> list[ExtraValueOut]:
    stmt = select(CostEntry).where(CostEntry.account_key == ACCOUNT_KEY, CostEntry.yyyymm == yyyymm)
    if version_type:
        stmt = stmt.where(CostEntry.version_type == check_version_type(version_type))
    if lab_pk:
        stmt = stmt.where(CostEntry.scope_code == check_lab_pk(db, lab_pk, allow_all=True))
    entries = list(db.scalars(stmt))
    entries_by_id = {e.id: e for e in entries}
    if not entries_by_id:
        return []
    out: list[ExtraValueOut] = []
    for row in db.scalars(
        select(CostEntryDetail).where(
            CostEntryDetail.cost_entry_id.in_(list(entries_by_id)), CostEntryDetail.period_type == "CUSTOM"
        )
    ):
        entry = entries_by_id[row.cost_entry_id]
        out.append(
            ExtraValueOut(
                lab_pk=entry.scope_code, version_type=entry.version_type, row_key=entry.category_code, yyyymm=yyyymm,
                # JSON 타입이 저장된 타입이다 — 화면은 숫자는 계산에 쓰고 글자는 그대로 그린다.
                label=row.col_name, value=extra_cell_value(row.data_type, row.value, float(row.amount)),
            )
        )

    # 파생 열은 각 행의 월별 값에 계산식을 적용해 칸을 만든다(근거 포함).
    col_stmt = select(ExtraCol).where(
        ExtraCol.account_key == ACCOUNT_KEY, ExtraCol.yyyymm == yyyymm, ExtraCol.is_derived.is_(True)
    )
    if version_type:
        col_stmt = col_stmt.where(ExtraCol.version_type == version_type)
    if lab_pk:
        col_stmt = col_stmt.where(ExtraCol.scope_key == lab_pk)
    derived_cols = list(db.scalars(col_stmt))
    if derived_cols:
        months_by_entry = entry_months_bulk(db, entries)
        entries_by_scope: dict[tuple[str, str], list[CostEntry]] = {}
        for entry in entries:
            entries_by_scope.setdefault((entry.scope_code, entry.version_type), []).append(entry)
        for col in derived_cols:
            # 비중 열 · 연구소별 표의 열은 행 하나로는 계산할 수 없다 — 집계표 응답(derived_cols)이 값을 준다.
            if not col.formula or col.formula.get("op") == "share_months" or col.formula.get("table"):
                continue
            for entry in entries_by_scope.get((col.scope_key, col.version_type), []):
                value, basis = eval_col_formula(col.formula, [n(v) for v in months_by_entry[entry.id]])
                out.append(
                    ExtraValueOut(
                        lab_pk=entry.scope_code, version_type=entry.version_type, row_key=entry.category_code,
                        yyyymm=yyyymm, label=col.label, value=value, basis=basis,
                    )
                )
    return out


@router.put("/overseas/cost-extras", response_model=ExtraValueOut)
def upsert_cost_extra(body: ExtraValueIn, db: Session = Depends(get_db)) -> ExtraValueOut:
    check_state_token(db, body.state_token)
    if not body.label.strip():
        raise HTTPException(status_code=400, detail=NO_COL_NAME)
    check_lab_pk(db, body.lab_pk)
    check_version_type(body.version_type)
    check_version_writable(db, body.yyyymm, body.version_type, ACCOUNT_KEY)  # 전실행 잠금(app/shared/core/version_lock.py)
    # 칸 값은 원시 열에만(없으면 지금 등록) — 파생 열에 넣으면 계산식 결과와 섞인다.
    existing_col = db.scalar(
        select(ExtraCol).where(
            ExtraCol.account_key == ACCOUNT_KEY, ExtraCol.scope_key == body.lab_pk,
            ExtraCol.version_type == body.version_type, ExtraCol.yyyymm == body.yyyymm, ExtraCol.label == body.label,
        )
    )
    if existing_col is not None and existing_col.is_derived:
        raise HTTPException(
            status_code=400,
            detail=f"'{body.label}'은 계산식으로 값이 나오는 파생 열이라 칸에 값을 직접 넣을 수 없습니다.",
        )
    if existing_col is None:
        db.execute(
            pg_insert(ExtraCol)
            .values(
                account_key=ACCOUNT_KEY, scope_key=body.lab_pk, version_type=body.version_type, yyyymm=body.yyyymm,
                label=body.label, is_derived=False, formula=None,
            )
            .on_conflict_do_nothing(index_elements=["account_key", "scope_key", "version_type", "yyyymm", "label"])
        )
    entry_id = get_or_create_entry(db, body.lab_pk, body.version_type, body.row_key, body.yyyymm)
    # 숫자·글자 판정은 classify_extra_value 한 곳에서만 한다(원문은 value, 읽는 쪽 분기는 data_type).
    data_type, raw, amount = classify_extra_value(body.value)
    stmt = pg_insert(CostEntryDetail).values(
        cost_entry_id=entry_id, year=ym_year(body.yyyymm), period_type="CUSTOM", period=0, col_name=body.label,
        amount=amount, data_type=data_type, value=raw,
    )
    stmt = stmt.on_conflict_do_update(
        index_elements=["cost_entry_id", "year", "period_type", "period", "col_name"],
        set_={
            "amount": stmt.excluded.amount, "data_type": stmt.excluded.data_type,
            "value": stmt.excluded.value, "updated_at": datetime.now(timezone.utc),
        },
    )
    db.execute(stmt)
    db.commit()
    # 응답 값은 저장된 타입으로(GET과 같게), state_token은 저장 뒤의 새 지문으로 싣는다.
    return ExtraValueOut(
        **body.model_dump()
        | {"value": extra_cell_value(data_type, raw, amount), "state_token": state_token(db)}
    )


@router.delete("/overseas/extra-cols")
def delete_extra_col(
    lab_pk: str, version_type: str, label: str, yyyymm: int, step: str | None = None,
    confirmed: bool = False,
    client_token: str | None = Query(None, alias="state_token"),
    db: Session = Depends(get_db),
) -> dict[str, str | None]:
    """열 등록을 지우고, 그 열(label)이 달린 같은 yyyymm의 모든 행에서 칸 값도 같이 지운다.
    step: 지금 보고 있는 화면 단계(취합|집계) — 추가한 단계에서만 지울 수 있게 검사한다.
    state_token은 검사하지 않고 응답에만 쓴다(delete_extra_row와 같다)."""
    check_lab_pk(db, lab_pk, allow_all=True)
    check_version_type(version_type)
    check_version_writable(db, yyyymm, version_type, ACCOUNT_KEY)  # 전실행 잠금(app/shared/core/version_lock.py)
    target = db.scalar(
        select(ExtraCol).where(
            ExtraCol.account_key == ACCOUNT_KEY, ExtraCol.scope_key == lab_pk,
            ExtraCol.version_type == version_type, ExtraCol.yyyymm == yyyymm, ExtraCol.label == label,
        )
    )
    # 등록이 없는 열도 지울 수 있게 원시 열로 보고 칸 값 삭제로 넘어간다.
    check_delete_step(step, bool(target and target.is_derived), "열", confirmed)
    token_was_fresh = bool(client_token) and client_token == state_token(db)
    if target is not None:
        db.execute(delete(ExtraCol).where(ExtraCol.id == target.id))
    entry_ids = [
        e.id
        for e in db.scalars(
            select(CostEntry).where(
                CostEntry.account_key == ACCOUNT_KEY, CostEntry.scope_code == lab_pk,
                CostEntry.version_type == version_type, CostEntry.yyyymm == yyyymm,
            )
        )
    ]
    if entry_ids:
        db.execute(
            delete(CostEntryDetail).where(
                CostEntryDetail.cost_entry_id.in_(entry_ids), CostEntryDetail.period_type == "CUSTOM",
                CostEntryDetail.col_name == label,
            )
        )
    db.commit()
    return {"status": "ok", "state_token": state_token(db) if token_was_fresh else None}


# 비용 시트의 기간 열 머리글 원문 — 취합 › 비용 표가 코드 머리글 대신 보여 준다.
# 파일에서 읽은 사실이라 업로드를 반영할 때 그 시트 한 벌을 통째로 교체한다.


@router.get("/overseas/cost-headers", response_model=list[CostHeaderOut])
def list_cost_headers(
    yyyymm: int, version_type: str | None = None, lab_pk: str | None = None, db: Session = Depends(get_db)
) -> list[CostHeaderOut]:
    if version_type:
        check_version_type(version_type)
    if lab_pk:
        check_lab_pk(db, lab_pk)
    return read_cost_headers(db, yyyymm, version_type, lab_pk)


@router.put("/overseas/cost-memo", response_model=CostMemoOut)
def put_cost_memo(body: CostMemoIn, db: Session = Depends(get_db)) -> CostMemoOut:
    """비용 표 '비고' 칸을 쓴다(cost_entries.memo). 빈 글자는 지운다. 계산에는 쓰이지 않는다."""
    check_state_token(db, body.state_token)
    for it in body.items:
        check_lab_pk(db, it.lab_pk)
        check_version_type(it.version_type)
        check_version_writable(db, it.yyyymm, it.version_type, ACCOUNT_KEY)  # 전실행 잠금(app/shared/core/version_lock.py)
    saved = upsert_cost_memos(db, body.items)
    db.commit()
    return CostMemoOut(saved=saved, state_token=state_token(db))


@router.put("/overseas/cost-headers", response_model=CostHeaderOut)
def upsert_cost_headers(body: CostHeaderIn, db: Session = Depends(get_db)) -> CostHeaderOut:
    """그 시트(연구소 · 버전 · 기준월)의 머리글 한 벌을 통째로 바꿔 넣는다. 빈 labels는 지운다."""
    check_lab_pk(db, body.lab_pk)
    check_version_type(body.version_type)
    check_version_writable(db, body.yyyymm, body.version_type, ACCOUNT_KEY)  # 전실행 잠금(app/shared/core/version_lock.py)
    # 빈 글자를 떨어낸 뒤의 한 벌을 저장하고 그대로 돌려준다.
    labels = check_labels(body.labels)
    replace_cost_headers(db, body.lab_pk, body.version_type, body.yyyymm, labels, body.source_file)
    db.commit()
    return CostHeaderOut(**body.model_dump() | {"labels": labels})


# ---------- 외주용역 상세 조회 ----------
# 저장은 /overseas/state의 vendor가 한다(시트 단위 업로드라 행 단위 쓰기 API가 없다).


@router.get("/overseas/vendor-reconcile")
def get_vendor_reconcile(yyyymm: int, version_type: str = "forecast", labs: str = "", db: Session = Depends(get_db)) -> list[dict]:
    """외주용역 대사 — 연구소(labs: 쉼표로 나눈 연구소 코드)마다 상세 합계 · 비용 시트 외주용역비 · 차이(17칸, $)."""
    from app.accounts.overseas.services.vendor import vendor_reconcile

    codes = [c.strip() for c in labs.split(",") if c.strip()]
    return vendor_reconcile(db, check_version_type(version_type), yyyymm, codes)


@router.get("/overseas/vendor-rows", response_model=list[VendorRow])
def list_vendor_rows(
    lab_code: str | None = None, version_type: str = "forecast", year: int | None = None, db: Session = Depends(get_db),
    version_code: str | None = None,
) -> list[VendorRow]:
    """챗봇 조회 — 그 달 최종 시나리오(cost_scenarios.is_final)의 행.

    경영계획(version_type=plan) 행은 yyyymm = 계획 연도*100+1, version_code = 차수(P00 · P02)에 있다.
    version_code를 주면 그 차수만, year를 주면 그 해 월 금액만 읽는다."""
    stmt = (
        select(OverseasVendorRow).where(OverseasVendorRow.version_type == version_type)
        .order_by(OverseasVendorRow.yyyymm, OverseasVendorRow.version_code, OverseasVendorRow.row_no)
        .execution_options(**{FINAL_VIEW: True})
    )
    if version_code is not None:
        stmt = stmt.where(OverseasVendorRow.version_code == version_code)
    if lab_code:
        stmt = stmt.where(OverseasVendorRow.lab_code == lab_code)
    rows = list(db.scalars(stmt))
    if not rows:
        return []
    detail_stmt = select(OverseasVendorRowDetail).where(
        OverseasVendorRowDetail.vendor_row_id.in_([r.id for r in rows])
    )
    if year:
        detail_stmt = detail_stmt.where(OverseasVendorRowDetail.year == year)
    months: dict[int, list[float]] = {}
    for d in db.scalars(detail_stmt):
        months.setdefault(d.vendor_row_id, [0.0] * 12)[d.month - 1] = float(d.amount)
    return [
        VendorRow(
            lab_code=r.lab_code, version_type=r.version_type, version_code=r.version_code, yyyymm=r.yyyymm,
            row_no=r.row_no, category=r.category, project=r.project,
            company=r.company, description=r.description, m=months.get(r.id, [0.0] * 12), source_file=r.source_file,
            extra=r.extra or {},
        )
        for r in rows
    ]


# ---------- 구조 미정 시트(열 구성이 확정 전인 새 시트)의 원본 행 ----------
# 열 구성이 확정되기 전이라 JSON 한 덩어리(sheet_rows.data)로 보관한다.


@router.get("/overseas/sheet-rows", response_model=list[SheetRowOut])
def list_sheet_rows(
    version: str | None = None, lab_pk: str | None = None, sheet_key: str | None = None, db: Session = Depends(get_db)
) -> list[SheetRowOut]:
    stmt = select(SheetRow).where(SheetRow.account_key == ACCOUNT_KEY).order_by(SheetRow.sort_order)
    if version:
        stmt = stmt.where(SheetRow.version == version)
    if lab_pk:
        stmt = stmt.where(SheetRow.scope_key == check_lab_pk(db, lab_pk))
    if sheet_key:
        stmt = stmt.where(SheetRow.sheet_key == sheet_key)
    return [
        SheetRowOut(
            lab_pk=r.scope_key, version=r.version, sheet_key=r.sheet_key, row_key=r.row_key, sort_order=r.sort_order, data=r.data
        )
        for r in db.scalars(stmt)
    ]


@router.put("/overseas/sheet-rows", response_model=SheetRowOut)
def upsert_sheet_row(body: SheetRowIn, db: Session = Depends(get_db)) -> SheetRowOut:
    check_lab_pk(db, body.lab_pk)
    stmt = pg_insert(SheetRow).values(
        account_key=ACCOUNT_KEY,
        scope_key=body.lab_pk,
        version=body.version,
        sheet_key=body.sheet_key,
        row_key=body.row_key,
        sort_order=body.sort_order,
        data=body.data,
    )
    stmt = stmt.on_conflict_do_update(
        index_elements=["account_key", "scope_key", "version", "sheet_key", "row_key"],
        set_={"sort_order": stmt.excluded.sort_order, "data": stmt.excluded.data, "updated_at": datetime.now(timezone.utc)},
    )
    db.execute(stmt)
    db.commit()
    return SheetRowOut(**body.model_dump())


@router.delete("/overseas/sheet-rows")
def delete_sheet_row(lab_pk: str, version: str, sheet_key: str, row_key: str, db: Session = Depends(get_db)) -> dict[str, str]:
    check_lab_pk(db, lab_pk)
    db.execute(
        delete(SheetRow).where(
            SheetRow.account_key == ACCOUNT_KEY,
            SheetRow.scope_key == lab_pk,
            SheetRow.version == version,
            SheetRow.sheet_key == sheet_key,
            SheetRow.row_key == row_key,
        )
    )
    db.commit()
    return {"status": "ok"}


@router.delete("/overseas/sheet-rows/all")
def delete_sheet_rows_all(lab_pk: str, version: str, sheet_key: str, db: Session = Depends(get_db)) -> dict[str, str]:
    """시트를 다시 업로드할 때 이전 행을 한 번에 지우기 위한 용도(행 개수가 매번 다를 수 있어서)."""
    check_lab_pk(db, lab_pk)
    db.execute(
        delete(SheetRow).where(
            SheetRow.account_key == ACCOUNT_KEY,
            SheetRow.scope_key == lab_pk,
            SheetRow.version == version,
            SheetRow.sheet_key == sheet_key,
        )
    )
    db.commit()
    return {"status": "ok"}


@router.get("/overseas/extra-rows", response_model=list[ExtraRowOut])
def list_extra_rows(
    yyyymm: int,
    version_type: str | None = None,
    lab_pk: str | None = None,
    values: str = "final",
    db: Session = Depends(get_db),
) -> list[ExtraRowOut]:
    """연구소가 추가한 행. 읽기는 services가 한다 — 집계도 같은 함수를 부른다.
    values: final(기본, 원본 + 조정) | orig(원본 — 취합 화면의 원본 칸) | adjust."""
    if values not in MONTH_VALUES:
        raise HTTPException(status_code=400, detail=f"values는 {', '.join(MONTH_VALUES)} 중 하나입니다.")
    return read_extra_rows(db, yyyymm=yyyymm, version_type=version_type, lab_pk=lab_pk, values=values)
