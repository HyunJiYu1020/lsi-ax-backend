"""취합 화면 상태 조립 · 일괄 저장 — GET/PUT /overseas/state의 본체.
상태 모양은 도메인이 아니라 화면 구조(V/actualV/reason/vendor/cp)를 따른다.
"""

import hashlib
from datetime import date

from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.shared.core.plan_lock import closed_note, plan_version_locked, plan_year_closed
from app.shared.core.version_lock import check_version_writable, lock_info, version_label
from app.shared.core.periods import ym_month, ym_year, yyyymm
from app.accounts.overseas.models import OverseasReasonRow, OverseasVendorRow, OverseasVendorRowDetail
from app.shared.models.common import SCENARIO_ORIGIN, CostEntry, CostEntryDetail
from app.shared.models.plan import ManagementPlanEntry
from app.accounts.overseas.schemas import (
    ActualSnapshot,
    CpRow,
    OverseasState,
    ReasonRow,
    VendorRow,
    VersionData,
)
from app.accounts.overseas.services.cp import cp_rows_at, guard_cp_shrink, replace_cp_rows
from app.accounts.overseas.services.entries import (
    FIRST_PLAN_VERSION_CODE,
    applied_plan_version_code,
    bulk_upsert_cost_entries,
    bulk_upsert_plan_entries,
    clear_periods,
    current_basis_yyyymm,
    entry_months_bulk,
    plan_entry_months_bulk,
    plan_version_rows,
    writable_plan_version_code,
)
from app.accounts.overseas.services.labs import ACCOUNT_KEY, current_labs, edit_month
from app.accounts.overseas.services.reason_rows import upsert_reason_rows
from app.accounts.overseas.services import scenario_follow
from app.accounts.overseas.services.total_sheet import sync_totals, total_pks
from app.accounts.overseas.services.vendor import replace_vendor_rows
# 비교 기준은 집계·증감분석과 같은 해석기를 쓴다 — 따로 고르면 같은 화면 안에서 다른 달을 비교한다.
from app.accounts.overseas.services.versions import basis_spec, resolve_bases


def _entry_periods_bulk(db: Session, entries) -> dict[int, list[float | None]]:
    """엔트리별 [1Q,2Q,3Q,4Q,연간](없는 칸 None). 헤더 연도 것만 읽는다 — 섞으면 2년치가 1년 칸에 겹친다."""
    ids = [e.id for e in entries]
    if not ids:
        return {}
    year_by_id = {e.id: ym_year(e.yyyymm) for e in entries}
    out: dict[int, list[float | None]] = {}
    for r in db.scalars(
        select(CostEntryDetail).where(
            CostEntryDetail.cost_entry_id.in_(ids),
            CostEntryDetail.period_type.in_(("QUARTER", "YEAR")),
            CostEntryDetail.col_name == "",
        )
    ):
        if r.year != year_by_id.get(r.cost_entry_id):
            continue
        cells = out.setdefault(r.cost_entry_id, [None] * 5)
        cells[r.period - 1 if r.period_type == "QUARTER" else 4] = float(r.amount)
    return out


def _slot_entries(db: Session, spec, lab_pks, custom_keys, slot) -> None:
    """버전 슬롯 하나의 월 값을 slot에 채운다. 추가 행은 extra-rows가 따로 주므로 뺀다(두 번 세지 않게).
    """
    year, month, version_type, version_code = spec
    if not version_type:
        return
    if version_type == "plan":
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
        months_by_id = plan_entry_months_bulk(db, [e.id for e in entries])
    else:
        entries = [
            e
            for e in db.scalars(
                select(CostEntry).where(
                    CostEntry.account_key == ACCOUNT_KEY,
                    CostEntry.version_type == version_type,
                    CostEntry.yyyymm == yyyymm(year, month),
                )
            )
            if e.scope_code in lab_pks and (e.scope_code, e.category_code) not in custom_keys
        ]
        # 취합 화면의 원본 칸 — 연구소가 올린 값 그대로(조정 전). 조정 · 최종은 /overseas/cost-adjust가 준다.
        months_by_id = entry_months_bulk(db, entries, "orig")
    # 저장된 분기·연간도 그대로 돌려준다 — 월 합으로 다시 만들면 보고서와 다른 숫자가 된다.
    periods_by_id = _entry_periods_bulk(db, entries) if version_type != "plan" else {}
    for e in entries:
        months = months_by_id[e.id]
        slot.d.setdefault(e.scope_code, {})[e.category_code] = months
        cells = periods_by_id.get(e.id)
        if cells:
            slot.per.setdefault(e.scope_code, {})[e.category_code] = cells
    # 비고는 추가 행 것도 담는다 — extra-rows에는 비고가 실려 가지 않는다.
    if version_type != "plan":
        for scope_code, category_code, memo in db.execute(
            select(CostEntry.scope_code, CostEntry.category_code, CostEntry.memo).where(
                CostEntry.account_key == ACCOUNT_KEY,
                CostEntry.version_type == version_type,
                CostEntry.yyyymm == yyyymm(year, month),
                CostEntry.memo.is_not(None),
                CostEntry.memo != "",
            )
        ):
            if scope_code in lab_pks:
                slot.memo.setdefault(scope_code, {})[category_code] = memo


def build_state(
    db: Session,
    basis_ym: int | None = None,
    version_type: str = "forecast",
    plan_version_code: str | None = None,
) -> OverseasState:
    """plan_version_code는 resolve_bases와 같은 뜻이다 — version_type=plan이면 보고 있는 차수,
    아니면 V["plan"](경영계획 대비)에 담을 차수. 안 주면 ★ 기본 차수."""
    labs = current_labs(db)
    lab_pks = {lab.pk for lab in labs}
    lab_codes = {lab.lab_code for lab in labs}

    V: dict[str, VersionData] = {v: VersionData(d={}) for v in ("cur", "prev", "prior", "plan")}
    # 기준월은 호출하는 쪽이 정한다 — 그 달에 행이 없어도 다른 달로 대체하지 않는다(안 올린 달에
    # 업로드 현황 ✓가 켜진다). 안 보내면 최신 속보 연월, 그것도 없으면 월 0(비교 기준을 풀지 않음).
    if basis_ym is None:
        basis_ym = current_basis_yyyymm(db) or yyyymm(date.today().year, 0)
    year, month = ym_year(basis_ym), ym_month(basis_ym)

    # 추가 행(label 있는 행)은 extra-rows가 따로 주므로 d[pk]에서 뺀다.
    custom_keys: set[tuple[str, str]] = set(
        db.execute(
            select(CostEntry.scope_code, CostEntry.category_code).where(
                CostEntry.account_key == ACCOUNT_KEY, CostEntry.label.is_not(None)
            )
        ).all()
    )

    actualV: dict[str, ActualSnapshot] = {}

    # cur · prev · prior · plan을 집계·증감분석과 같은 해석기(resolve_bases)로 푼다.
    # 규칙: 속보 M → 전실행 = 실적 M-1, 실적 M → 전실행 = 같은 달 속보 M.
    # V["plan"]의 실제 차수. 기준월을 모르면 빈 문자열.
    resolved_plan_version_code = ""
    # 자리마다 가리키는 달 — 증감사유 · 외주용역을 어느 자리로 내려줄지 고르는 데 쓴다.
    slot_ym: dict[str, int] = {}
    slots: dict[str, str] = {}
    if month:
        resolved = resolve_bases(db, basis_ym, version_type, plan_version_code)
        resolved_plan_version_code = next(
            (b.version_code for b in resolved.bases if b.key == "plan" and b.version_code), ""
                )
        cur_spec = (
            (year, month, "plan", resolved.version_code or resolved.default_plan_version_code)
            if version_type == "plan"
            else (year, month, version_type, "")
            )
        _slot_entries(db, cur_spec, lab_pks, custom_keys, V["cur"])
        # 경영계획 자리의 증감사유 · 외주용역은 yyyymm = 계획 연도*100+1에 담겨 있다(models/common.py PLAN_YYYYMM_CHECK).
        slot_ym["cur"] = yyyymm(year, 1 if version_type == "plan" else month)
        # cur가 무엇인지 — 화면이 받은 값을 넣을 버전 버킷을 이걸로 정한다. 경영계획이면 "2026|P02"여야
        # 한다(속보로 답하면 경영계획 값이 속보 버킷에 들어간다).
        slots["cur"] = (
            f"{year}|{resolved.version_code or resolved.default_plan_version_code or plan_version_code}"
            if version_type == "plan"
            else f"{slot_ym['cur']}|{'actual' if version_type == 'actual' else 'forecast'}"
        )
        for base in resolved.bases:
            if base.key in V and base.yyyymm:
                slot_ym[base.key] = base.yyyymm
                slots[base.key] = f"{slot_ym[base.key]}|{base.version_type}"
            elif base.key == "plan" and (base.version_code or version_type != "plan"):
                # 경영계획을 보고 있는데 이전 차수가 없으면(P00) 전실행 자리를 비워 둔다 — ★로 채우면
                # 자기 자신이나 뒤 차수와 비교하게 된다.
                slots["plan"] = f"{year}|{base.version_code or resolved.default_plan_version_code}"
                slot_ym["plan"] = yyyymm(year, 1)
            if base.key in V and base.has_data:
                _slot_entries(
                    db, basis_spec(base),
                    lab_pks, custom_keys, V[base.key],
                    )

    # cur의 "실적" 스냅샷 = actual 버전 중 올해(year) 안에서 가장 최근(마감월 최댓값) 확정분
    actual_rows = list(
        db.scalars(
            select(CostEntry).where(
                CostEntry.account_key == ACCOUNT_KEY,
                CostEntry.version_type == "actual",
                # 그 해 12개월 범위.
                CostEntry.yyyymm.between(yyyymm(year, 1), yyyymm(year, 12)),
            )
        )
    )
    if actual_rows:
        latest_yyyymm = max(e.yyyymm for e in actual_rows)
        athru = ym_month(latest_yyyymm)
        snap = ActualSnapshot(thru_month=athru, d={})
        latest_actual_entries = [
            entry
            for entry in actual_rows
            if entry.yyyymm == latest_yyyymm
            and entry.scope_code in lab_pks
            and (entry.scope_code, entry.category_code) not in custom_keys
        ]
        latest_actual_months = entry_months_bulk(db, latest_actual_entries, "orig")
        for entry in latest_actual_entries:
            pk = entry.scope_code
            months = latest_actual_months[entry.id]
            snap.d.setdefault(pk, {})[entry.category_code] = months
                # 이 스냅샷은 올해 어디까지 실적으로 마감됐나(thru_month)다. 전실행은 resolve_bases가 정한다.
        actualV["cur"] = snap

    # 어느 달이 어느 자리인지 뒤집은 표(한 달이 두 자리를 겸할 수 있다).
    roles_of_ym: dict[int, list[str]] = {}
    for role, ym in slot_ym.items():
        roles_of_ym.setdefault(ym, []).append(role)

    # 증감사유 · 외주용역의 자리는 달 + 버전(경영계획이면 차수)으로 정한다 — 실적 M의 전실행은 같은 달
    # 속보 M이고, 경영계획 행은 yyyymm이 1월 속보와 같아서 달만으로는 자리를 가를 수 없다.
    roles_of_slot: dict[tuple[int, str], list[str]] = {}
    for role, ym in slot_ym.items():
        roles_of_slot.setdefault((ym, slots.get(role, "").split("|")[-1]), []).append(role)

    def slot_of_row(r) -> tuple[int, str]:
        return (r.yyyymm, r.version_code or r.version_type)

    reason = [
        ReasonRow(
            lab_code=r.lab_code,
            version_type=r.version_type,
            version_code=r.version_code,
            slot=role,
            yyyymm=r.yyyymm,
            category_key=r.category_key,
            block=r.block,
            mon_label=r.mon_label,
            plan_value=float(r.plan_value),
            prev_value=float(r.prev_value),
            cur_value=float(r.cur_value),
            diff_plan=float(r.diff_plan),
            diff_prev=float(r.diff_prev),
            remark_plan=r.remark_plan,
            remark_prev=r.remark_prev,
            prev_label=r.prev_label,
            cur_label=r.cur_label,
            source_file=r.source_file,
            extra=r.extra or {},
        )
        # 유니크 키 순서로 정렬한다 — 안 하면 upsert 뒤 물리 순서가 바뀌어 표가 매번 섞인다.
        for r in db.scalars(
            select(OverseasReasonRow)
            .where(
                OverseasReasonRow.lab_code.in_(lab_codes),
                OverseasReasonRow.yyyymm.in_(roles_of_ym or [0]),
            )
            .order_by(
                OverseasReasonRow.lab_code,
                OverseasReasonRow.version_type,
                OverseasReasonRow.version_code,
                OverseasReasonRow.category_key,
                OverseasReasonRow.block,
            )
        )
        for role in roles_of_slot.get(slot_of_row(r), [])
    ]

    # 외주용역 상세 — 마스터(행) + 디테일(월 금액)을 12개월 배열로 합쳐 내려준다.
    vendor_rows = list(
        db.scalars(
            select(OverseasVendorRow)
            .where(
                OverseasVendorRow.lab_code.in_(lab_codes),
                OverseasVendorRow.yyyymm.in_(roles_of_ym or [0]),
            )
            # 한 달에 속보와 실적 행이 함께 있어, 구분까지 넣어야 순서가 늘 같다.
            .order_by(
                OverseasVendorRow.lab_code,
                OverseasVendorRow.yyyymm,
                OverseasVendorRow.version_type,
                OverseasVendorRow.version_code,
                OverseasVendorRow.row_no,
                OverseasVendorRow.id,
            )
        )
    )
    vendor_months: dict[int, list[float]] = {}
    if vendor_rows:
        for d in db.scalars(
            select(OverseasVendorRowDetail).where(
                OverseasVendorRowDetail.vendor_row_id.in_([r.id for r in vendor_rows]),
                OverseasVendorRowDetail.year == year,
            )
        ):
            vendor_months.setdefault(d.vendor_row_id, [0.0] * 12)[d.month - 1] = float(d.amount)
    vendor = [
        VendorRow(
            lab_code=r.lab_code, version_type=r.version_type, version_code=r.version_code, slot=role, yyyymm=r.yyyymm,
            row_no=r.row_no, category=r.category,
            project=r.project, company=r.company, description=r.description,
            m=vendor_months.get(r.id, [0.0] * 12), source_file=r.source_file, extra=r.extra or {},
        )
        for r in vendor_rows
        for role in roles_of_slot.get(slot_of_row(r), [])
    ]

    cp = [
        CpRow(
            year=r.year,
            poc_type=r.poc_type,
            poc_proj=r.poc_proj,
            poc_desc=r.poc_desc,
            title=r.title,
            dedicated=float(r.dedicated),
            common=float(r.common),
            man_month=float(r.man_month),
            cost_year=float(r.cost_year),
            poc_cost_sum=float(r.poc_cost_sum),
            poc_mm_sum=float(r.poc_mm_sum),
            poc_direct=float(r.poc_direct),
            poc_ovh=float(r.poc_ovh),
            poc_total=float(r.poc_total),
            source_file=r.source_file,
        )
        # 기준연도의, 이 버전 시점 세트 하나만 보낸다 — 시점별 스냅샷을 전부 보내면 계약액이 배로 보인다.
        for r in cp_rows_at(db, year, year * 100 + (month or 12))
    ]

    return OverseasState(
        yyyymm=yyyymm(year, month), version_type="actual" if version_type == "actual" else "forecast",
        V=V, actualV=actualV,
        reason=reason, vendor=vendor, cp=cp,
        # V["plan"]의 차수. 빈 문자열은 그 해 경영계획 차수가 없다는 뜻(0원이 아니라 데이터 없음).
        plan_version_code=resolved_plan_version_code,
        slots=slots,
        # 이 응답을 만든 시점의 지문. PUT이 이걸 돌려보내면 그 사이 다른 저장이 있었는지 알 수 있다.
        state_token=state_token(db),
    )


# ---------- 동시 편집 보호 (낙관적 잠금) ----------
# GET이 지문(state_token)을 내려주고 PUT이 돌려보낸다 — 그 사이 다른 저장이 있었으면 409.
# max(타임스탬프)에 count(*)도 섞는다 — 지우기만 하는 단위 교체는 max가 그대로일 수 있다.
# upsert는 타임스탬프를 같이 갱신해야 지문이 변화를 잡는다.
# now()는 트랜잭션 시작 시각이라 한 트랜잭션 안에서 두 번 쓰면 지문이 같다 — 그 사이 비교하지 말 것.
_TOKEN_PARTS: tuple[tuple[str, str], str] = (
    # 시나리오(원본이 아닌 행)는 뺀다 — 시나리오를 고쳤다고 취합 저장이 409로 막히면 안 된다.
    ("cost_entries", "updated_at", f"account_key = :acct AND scenario_code = '{SCENARIO_ORIGIN}'"),
    ("management_plan_entries", "updated_at", "account_key = :acct"),
    ("overseas_reason_rows", "uploaded_at", f"scenario_code = '{SCENARIO_ORIGIN}'"),
    ("overseas_vendor_rows", "uploaded_at", f"scenario_code = '{SCENARIO_ORIGIN}'"),
    ("overseas_cp_rows", "uploaded_at", ""),
)


def state_token(db: Session) -> str:
    """이 화면이 저장하는 행들의 지금 모습을 요약한 짧은 지문. 금액은 디테일에 있어 디테일도 같이 센다.
    """
    parts: list[str] = []
    for table, ts, cond in _TOKEN_PARTS:
        where = f" WHERE {cond}" if cond else ""
        row = db.execute(
            text(f"SELECT coalesce(max({ts})::text, '-'), count(*) FROM {table}{where}"),
            {"acct": ACCOUNT_KEY} if cond else {},
        ).one()
        parts.append(f"{table}:{row[0]}:{row[1]}")

    # 디테일(월 값)은 해당 계정 헤더에 달린 것만 본다.
    for detail, header, fk, acct_col, extra in (
        ("cost_entry_details", "cost_entries", "cost_entry_id", "account_key", f" AND h.scenario_code = '{SCENARIO_ORIGIN}'"),
        ("management_plan_entry_details", "management_plan_entries", "plan_entry_id", "account_key", ""),
    ):
        row = db.execute(
            text(
                f"SELECT coalesce(max(d.updated_at)::text, '-'), count(*) FROM {detail} d "
                f"JOIN {header} h ON h.id = d.{fk} WHERE h.{acct_col} = :acct{extra}"
            ),
            {"acct": ACCOUNT_KEY},
        ).one()
        parts.append(f"{detail}:{row[0]}:{row[1]}")

    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:16]


def changed_cells(db: Session, rows: list[tuple[str, str, str, int, list[float | None]]], ym: int, version_type: str) -> list[str]:
    """보낸 원본 값(rows) 중 저장된 값과 다른 줄("연구소/계정"). 빈칸과 0은 다르다(빈칸 = 미제출)."""
    pks = {r[0] for r in rows}
    if not pks:
        return []
    entries = list(db.scalars(select(CostEntry).where(
        CostEntry.account_key == ACCOUNT_KEY, CostEntry.yyyymm == ym, CostEntry.version_type == version_type,
        CostEntry.scope_code.in_(pks), CostEntry.is_derived.is_(False), CostEntry.label.is_(None),
    )))
    months = entry_months_bulk(db, entries, "orig")
    have = {(e.scope_code, e.category_code): (list(months.get(e.id) or []) + [None] * 12)[:12] for e in entries}
    out: list[str] = []
    for pk, _, cat, _, ms in rows:
        old = have.get((pk, cat), [None] * 12)
        new = (list(ms) + [None] * 12)[:12]
        if any((a is None) != (b is None) or (a is not None and abs(float(a) - float(b)) >= 0.005) for a, b in zip(old, new)):
            out.append(f"{pk}/{cat}")
    return out


def save_state(db: Session, state: OverseasState) -> dict[str, object]:
    """PUT /overseas/state의 저장 본체 — 화면 상태 전체를 한 트랜잭션으로 넣는다. 번역 예열은 호출부가 한다."""
    labs = current_labs(db)
    lab_pks = {lab.pk for lab in labs}
    lab_codes = {lab.lab_code for lab in labs}

    # 동시 편집 검사는 쓰기 전에 — 뒤에 하면 409인데 절반만 들어간다. 토큰이 비면 검사하지 않는다.
    if state.state_token:
        now_token = state_token(db)
        if state.state_token != now_token:
            raise HTTPException(
                status_code=409,
                detail=(
                    "저장 충돌 — 저장하지 않았습니다(DB는 그대로입니다). 이 화면을 불러온 뒤 저장된 값이 "
                    "바뀌었습니다. ① [다시 불러오기]로 저장된 값을 받고 ② 고친 금액은 [수정 중이던 값 복원]으로 "
                    "되살린 뒤 ③ [저장]을 다시 누르세요(지금 그대로 저장하면 그 사이 바뀐 값이 사라집니다)."
                ),
            )

    # 원본을 쓰기 전에 시나리오의 수정표를 떠 둔다 — 원본이 바뀐 연구소는 커밋 전에 시나리오가 따라간다.
    follow_snap = scenario_follow.snapshot(db)

    unknown_pks: set[str] = set()
    for version, vd in state.V.items():
        for pk in vd.d:
            if pk not in lab_pks:
                unknown_pks.add(pk)
    if unknown_pks:
        raise HTTPException(status_code=400, detail=f"알 수 없는 연구소 코드: {sorted(unknown_pks)}")

    # 1) 비용 데이터 — cur를 기준연월(state.yyyymm) · 종류(state.version_type, 속보 | 실적)로 저장한다.
    # 행을 모아 bulk_upsert_*에 한 번에 넘긴다(조합마다 upsert하면 DB 왕복이 많다).
    year = ym_year(state.yyyymm)
    cur_type = state.version_type
    if cur_type not in ("forecast", "actual"):
        raise HTTPException(status_code=400, detail=f"version_type은 forecast | actual만 쓸 수 있다: {cur_type!r}")
    cur_yyyymm = state.yyyymm if ym_month(state.yyyymm) else None
    cost_rows: list[tuple[str, str, str, str, list[float]]] = []
    # 연구소가 파일에 적어 보낸 1Q~4Q·연간. 월 합으로 덮지 않고 그대로 저장한다.
    cost_periods: dict[tuple[str, str, str, str], list[float | None]] = {}
    plan_rows: list[tuple[str, str, int, list[float]]] = []
    # 쓰는 자리는 cur(보고 있는 속보 · 실적)와 plan(경영계획)뿐이다 — 전실행 · 전년은 그 달 화면에서 저장된다.
    # 합계 시트(SARC:TOTAL)는 받은 값을 쓰지 않는다 — 저장 뒤 파트 합으로 다시 만든다.
    tot_pks = set(total_pks(db).values())
    for version, vd in state.V.items():
        if version == "cur":
            if not cur_yyyymm:
                continue
            for pk, cats in vd.d.items():
                if pk in tot_pks:
                    continue
                for category_key, months in cats.items():
                    # MARK UP %는 저장하지 않는다 — 읽는 쪽(집계 · 비용 표)이 개발비(B) ÷ 개발비(매출)로 계산한다.
                    if category_key == "pct":
                        continue
                    cost_rows.append((pk, cur_type, category_key, cur_yyyymm, months))
            # 업로드가 보낸 분기·연간(state.cost_periods)만 쓴다 — vd.per를 쓰면 지난 분기 값이 다시 박힌다.
            for pk, cats in (state.cost_periods or {}).items():
                if pk in tot_pks:
                    continue
                for category_key, cells in cats.items():
                    cost_periods[(pk, cur_type, category_key, cur_yyyymm)] = cells
        elif version == "plan":
            for pk, cats in vd.d.items():
                for category_key, months in cats.items():
                    if category_key == "pct":
                        continue
                    plan_rows.append((pk, category_key, year, months))
    # 보낸 배열이 그 칸의 전부다 — 빈칸(None)은 "미제출"이라 저장된 행을 지운다.
    # 월을 고친 행의 파일 분기·연간을 먼저 지워 월 합으로 재계산되게 한다(같은 저장의 업로드 값이 이긴다).
    # 전실행 잠금 — 고칠 값이 있는데 잠겼으면 저장 전체를 막는다.
    if cur_yyyymm and (cost_rows or state.cost_periods_clear):
        check_version_writable(db, cur_yyyymm, cur_type, ACCOUNT_KEY)
    # 계정 확정한 버전의 원본은 바꾸지 않는다. 시나리오 저장에도 전체 상태가 실려 오므로
    # 원본 값이 실제로 바뀔 때만 거절하고, 같으면 쓰지 않는다.
    if cur_yyyymm and lock_info(db, cur_yyyymm, cur_type, ACCOUNT_KEY)["confirmed"]:
        changed = changed_cells(db, cost_rows, cur_yyyymm, cur_type)
        if changed or cost_periods or state.cost_periods_clear:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"{version_label(cur_yyyymm, cur_type)}은(는) 계정 확정된 버전이라 원본 값을 바꿀 수 없습니다"
                    + (f"(바뀐 칸: {', '.join(changed[:5])}{' 외' if len(changed) > 5 else ''})" if changed else "")
                    + ". 확정을 취소한 뒤 다시 올리거나, 새 시나리오에서 고치세요."
                ),
            )
        cost_rows, cost_periods = [], {}
    if cur_yyyymm and state.cost_periods_clear:
        clear_periods(db, cur_type, cur_yyyymm, state.cost_periods_clear)
    bulk_upsert_cost_entries(db, cost_rows, clear_blanks=True, periods=cost_periods)
    if cur_yyyymm and cost_rows:
        sync_totals(db, cur_yyyymm, cur_type)
    # 경영계획은 ★ 확정되지 않은 차수에만 쓴다 — 덮으면 이미 보고한 숫자가 소급해서 바뀐다.
    # 쓸 수 없으면 막지 않고 건너뛰고 응답에 밝힌다(이 화면에서는 비교용 값이다).
    plan_skipped = ""
    if plan_rows and plan_year_closed(year):
        plan_skipped = closed_note(year)  # 지난해 경영계획 — 막지 않고 건너뛴다(core/plan_lock)
    elif plan_rows:
        rows = plan_version_rows(db, year)
        # 그 해 차수가 없으면 첫 차수를 만들어 쓴다.
        target = state.plan_version_code or writable_plan_version_code(db, year) or (FIRST_PLAN_VERSION_CODE if not rows else "")
        if not target:
            plan_skipped = (
                f"{year}년 경영계획은 저장하지 않았다 — 고칠 수 있는 차수가 없다"
                "(기준정보 › 경영계획에서 새 차수를 열어야 한다)."
            )
        elif any(r.version_code == target and plan_version_locked(r) for r in rows):
            plan_skipped = f"{year}년 경영계획 {target}은 최종(★)으로 확정된 차수라 덮어쓰지 않았다."
        else:
            bulk_upsert_plan_entries(db, plan_rows, target)

    # 1-1) "N월실적" 헤더로 업로드된 확정 실적 스냅샷 (있을 때만, cur만 사용)
    actual_cost_rows: list[tuple[str, str, str, str, list[float]]] = []
    for version, snap in state.actualV.items():
        actual_yyyymm = yyyymm(year, snap.thru_month)
        # 저장마다 실려 오는 실적 스냅샷이라, 잠겼거나 계정 확정된 실적이면 막지 않고 건너뛴다.
        info = lock_info(db, actual_yyyymm, "actual", ACCOUNT_KEY)
        if info["locked"] or info["confirmed"]:
            continue
        for pk, cats in snap.d.items():
            if pk in tot_pks:
                continue
            for category_key, months in cats.items():
                actual_cost_rows.append((pk, "actual", category_key, actual_yyyymm, months))
    bulk_upsert_cost_entries(db, actual_cost_rows)
    for ym in sorted({r[3] for r in actual_cost_rows}):
        sync_totals(db, ym, "actual")

    # 4-1) 증감사유 — 전용 저장 API와 같은 함수. 보낸 것만 누적 반영, 기준월 없는 행은 이 저장의 기준월.
    upsert_reason_rows(db, state.reason, lab_codes, state.yyyymm)

    # 4-2) 외주용역 상세 — 전용 저장 API(PUT /overseas/vendor-rows)와 같은 함수.
    replace_vendor_rows(
        db, year, state.vendor, lab_codes, state.yyyymm
    )

    # 4-3) CP 계약 — 전용 저장 API와 같은 함수. 지금 편성 중인 달부터 적용되고 지난 버전은 그대로다.
    cp_effective_from = edit_month(db)
    # 줄이는 교체는 확인 없이 지나가지 못한다(전용 API와 같은 규칙).
    guard_cp_shrink(db, state.cp, cp_effective_from, state.confirm_cp_shrink)
    replace_cp_rows(db, state.cp, cp_effective_from)
    scenario_follow.follow(db, follow_snap)

    try:
        db.commit()
    except IntegrityError as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=f"저장 실패 (제약조건 위반): {e.orig}") from e

    # 저장 뒤 새 토큰을 돌려준다 — 안 주면 두 번째 저장이 자기 자신과 충돌한다.
    out: dict[str, object] = {"status": "ok", "state_token": state_token(db)}
    if plan_skipped:
        # 건너뛴 사실을 알린다 — 안 알리면 경영계획이 안 들어간 걸 아무도 모른다.
        out["plan_skipped"] = plan_skipped
    return out
