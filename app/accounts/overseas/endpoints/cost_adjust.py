"""편성표 원본 · 조정 · 최종 — 취합 › 비용 표의 [조정값 입력].

계산과 규칙은 services/cost_adjust.py 머리 주석에 있다. 최종 = 원본 + 조정."""

from fastapi import APIRouter, Depends
from sqlalchemy import select
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.accounts.overseas.schemas import (
    CostAdjustBulkIn, CostAdjustBulkOut, CostAdjustLoadAllIn, CostAdjustLoadAllOut, CostAdjustPreviewIn, CostAdjustSaveIn,
    CostAdjustTable,
)
from app.accounts.overseas.services import cost_adjust
from app.accounts.overseas.services.state import state_token
from app.db.session import get_db

router = APIRouter()


@router.get("/overseas/cost-adjust", response_model=CostAdjustTable)
def get_cost_adjust(
    yyyymm: int, pk: str, version: str = "forecast", scenario_code: str = "A", plan_no: str | None = None,
    db: Session = Depends(get_db),
) -> CostAdjustTable:
    """한 범위(연구소(파트) · 연구소 코드(총계) · ALL)의 비용 표 계산 칸 전부 — 원본 · 조정 · 최종(17칸 × 연도),
    모달용 1년차 원본 · 조정 12칸, 소계 불일치. version=plan이면 경영계획(plan_no) 원본 표(조정 없음)."""
    return cost_adjust.adjust_table(db, yyyymm, version, scenario_code, pk, plan_no)


@router.put("/overseas/cost-adjust", response_model=CostAdjustTable)
def put_cost_adjust(body: CostAdjustSaveIn, db: Session = Depends(get_db)) -> CostAdjustTable:
    """[조정값 입력] 확인 — 그 연구소(파트)의 조정을 바꾸고, 다시 계산한 표를 돌려준다."""
    out = cost_adjust.save_adjust(db, body)
    # 조정도 cost_entry_details를 고친다 — 새 지문을 실어 보내야 화면의 다음 저장이 "다른 사람이 바꿨다"로 막히지 않는다.
    out.state_token = state_token(db)
    return out


# ---------- 최종 버전 — 달(속보/실적) 전체에 하나 ----------
class FinalIn(BaseModel):
    yyyymm: int
    version: str = "forecast"
    scenario_code: str


@router.get("/overseas/cost-scenarios/final")
def get_final_versions(yyyymm: int, version: str = "forecast", db: Session = Depends(get_db)) -> dict:
    """그 달(속보/실적)의 최종 버전 코드(final, 없으면 원본 A)와 최종 행이 있는 연구소 → 코드(finals). 최종 버전에
    행이 없는 연구소는 finals에 없다(그 버전에서 0). 집계 · 증감분석 · 챗봇 · 결산은 최종 행을 읽는다."""
    return {
        "yyyymm": yyyymm, "version": version,
        "final": cost_adjust.final_month(db, yyyymm, version), "finals": cost_adjust.final_map(db, yyyymm, version),
    }


@router.put("/overseas/cost-scenarios/final")
def put_final_versions(body: FinalIn, db: Session = Depends(get_db)) -> dict:
    """버전 칸의 [최종] — 그 달 모든 연구소의 최종을 그 버전으로 옮긴다(원본으로 되돌리기도 같은 길).
    missing: 그 달에 값은 있는데 최종 버전에는 행이 없는 연구소 — 그 버전에서 0이라 화면이 알린다."""
    final = cost_adjust.set_final(db, body.yyyymm, body.version, body.scenario_code)
    return {
        "yyyymm": body.yyyymm, "version": body.version, "final": final,
        "finals": cost_adjust.final_map(db, body.yyyymm, body.version),
        "missing": cost_adjust.final_missing(db, body.yyyymm, body.version), "state_token": state_token(db),
    }


# ---------- [조정 불러오기] ----------
@router.get("/overseas/cost-adjust/sources")
def get_adjust_sources(
    yyyymm: int, version: str = "forecast", pk: str | None = None,
    src_yyyymm: int | None = None, src_version: str | None = None, scenario_code: str | None = None,
    db: Session = Depends(get_db),
) -> dict:
    """[조정 불러오기] — 시나리오가 있는 버전 목록(versions)과 고른 버전(src_yyyymm · src_version, 안 주면 속보 M ← 실적 M-1,
    실적 M ← 속보 M)의 시나리오 목록 · 최종 시나리오 · 가져올 달. 원본은 조정이 없어 목록에 없다."""
    return cost_adjust.load_sources(db, yyyymm, version, pk, src_yyyymm, src_version, scenario_code)


@router.get("/overseas/cost-adjust/load")
def get_adjust_load(
    yyyymm: int, version: str, scenario_code: str, pk: str,
    src_yyyymm: int | None = None, src_version: str | None = None, db: Session = Depends(get_db),
) -> dict:
    """[불러오기](이 연구소) — yyyymm · version은 **불러 넣을 달**이다. 불러올 곳(속보 M ← 실적 M-1, 실적 M ← 속보 M)의
    시나리오 scenario_code에서 그 연구소(파트) 조정값의 전망 달만 — {months: [바꿀 달 1~12], cells: {행 키: 12칸}}.
    저장은 모달의 [확인]이 한다."""
    return cost_adjust.load_adjust(db, yyyymm, version, scenario_code, pk, src_yyyymm, src_version)


@router.post("/overseas/cost-adjust/load-all", response_model=CostAdjustLoadAllOut)
def post_adjust_load_all(body: CostAdjustLoadAllIn, db: Session = Depends(get_db)) -> CostAdjustLoadAllOut:
    """[모든 연구소에 불러오기] — 모든 연구소(파트)의 전망 달 조정을 불러올 곳 시나리오의 그 연구소 값으로 바꾼다.
    dry_run=true면 바뀔 칸만 센다(화면이 확인 창에 보여 준다), false면 저장한다."""
    out = cost_adjust.load_adjust_all(db, body)
    # 저장했으면 새 지문을 실어 보낸다 — 화면의 다음 저장이 "다른 사람이 바꿨다"로 막히지 않게
    if not body.dry_run:
        out.state_token = state_token(db)
    return out


@router.post("/overseas/cost-adjust/preview", response_model=CostAdjustTable)
def preview_cost_adjust(body: CostAdjustPreviewIn, db: Session = Depends(get_db)) -> CostAdjustTable:
    """수정 모드에서 조정 · 최종 칸을 고칠 때마다 — 저장 없이 다시 계산한 표(조정 ↔ 최종 역산, 소계 · 분기 · 연간 포함).
    저장은 [저장]이 PUT /overseas/cost-adjust로 한다."""
    return cost_adjust.adjust_table(
        db, body.yyyymm, body.version, body.scenario_code, body.pk,
        pending_adjust=body.adjust, pending_final=body.final, pending_orig=body.orig, pending_per=body.per,
    )


@router.post("/overseas/cost-adjust/bulk", response_model=CostAdjustBulkOut)
def bulk_cost_adjust(body: CostAdjustBulkIn, db: Session = Depends(get_db)) -> CostAdjustBulkOut:
    """[값 일괄 수정] — 고른 계정 × 고른 월의 최종을 value(금액 $ 또는 원본의 %)만큼 바꾸는 새 조정 12칸.
    저장하지 않는다 — 모달이 그리드 칸을 바꾸고, 저장은 [확인]이 PUT /overseas/cost-adjust로 한다."""
    return cost_adjust.bulk_adjust(db, body)


# ---------- 엑셀로 받기 ----------
@router.get("/overseas/cost-adjust/export")
def export_cost_adjust(
    yyyymm: int, version: str = "forecast", scenario_code: str = "A", plan_no: str | None = None,
    db: Session = Depends(get_db),
) -> list[dict]:
    """취합 비용 표를 연구소(파트)마다 한 벌씩 — 줄마다 원본 · 조정 · 최종 17칸과 추가 열 값. 화면이 연구소당 시트
    하나로 엑셀을 만든다(원본 덩어리 · 조정 덩어리 · 최종 덩어리를 가로로, 추가 열은 최종 뒤).
    계산은 adjust_table 그대로다. 합계 시트(…:TOTAL)는 넣지 않는다."""
    from app.accounts.overseas.endpoints.collect import list_cost_extras, list_extra_cols
    from app.accounts.overseas.models import OverseasLab

    out = []
    labs = db.scalars(select(OverseasLab).where(OverseasLab.is_deleted.is_(False)).order_by(OverseasLab.sort_order, OverseasLab.id))
    for lab in labs:
        if (lab.part_code or "").upper() == "TOTAL" or not lab.is_active:
            continue
        t = cost_adjust.adjust_table(db, yyyymm, version, scenario_code, lab.pk, plan_no)
        if not any(v is not None for r in t.rows for v in r.orig):
            continue  # 아무것도 안 올라온 연구소는 시트를 만들지 않는다
        cols, extra = [], {}
        if version != "plan":
            cols = [c.label for c in list_extra_cols(yyyymm, version, lab.pk, db) if not c.is_derived]
            for v in list_cost_extras(yyyymm, version, lab.pk, db):
                extra.setdefault(v.row_key, {})[v.label] = v.value
        out.append({
            "pk": lab.pk, "name": lab.name, "cols": cols,
            "rows": [
                {
                    "key": r.key, "label": r.label, "label_en": r.label_en, "level": r.level,
                    "orig": r.orig[:17], "adjust": r.adjust[:17], "final": r.final[:17],
                    "extra": extra.get(r.key[2:], {}),
                }
                for r in t.rows
            ],
        })
    return out
