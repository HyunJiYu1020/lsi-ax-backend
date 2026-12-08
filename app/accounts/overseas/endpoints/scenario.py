"""취합 › 시트 탭 위 [버전추가] · [수정] — 원본 대비 시뮬레이션 버전(비용 · 증감분석 · 외주용역비 내역).

원본(scenario_code='ORG')은 업로드 [원본 저장]이 쓰고, 여기는 그 복사본인 시나리오(SV01 · SV02 …)를 만든다 ·
읽는다 · 고친다. 증감분석 · 외주용역 표(/reason · /vendor)는 원본도 읽고 고친다(원본 [수정]). 규칙과 저장 방식은 services/scenarios.py 머리 주석에 있다.
"""

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.accounts.overseas.schemas import (
    CostScenarioIn,
    CostScenarioOut,
    CostScenarioSaveIn,
    CostScenarioTable,
    ScenarioReasonSaveIn,
    ScenarioReasonTable,
    ScenarioVendorSaveIn,
    ScenarioVendorTable,
)
from app.accounts.overseas.services import scenarios
from app.db.session import get_db

router = APIRouter()


@router.get("/overseas/cost-scenarios", response_model=list[CostScenarioOut])
def list_cost_scenarios(yyyymm: int, version_type: str = "forecast", db: Session = Depends(get_db)) -> list[CostScenarioOut]:
    """그 기준월의 버전 목록(원본 제외), 만든 순서대로."""
    return scenarios.list_scenarios(db, yyyymm, version_type)


@router.get("/overseas/version-lock")
def get_version_lock(yyyymm: int, version_type: str = "forecast", db: Session = Depends(get_db)) -> dict:
    """그 버전의 잠금 상태 — locked(전실행 잠금: 원본 · 추가 행/열 · 비고 · 증감사유 · 외주용역을 고칠 수 없다) ·
    locked_note(무엇 때문에) · confirmed(계정 확정) · cutoff(이 시각까지 만든 시나리오는 잠김).
    시나리오별 잠금은 GET /overseas/cost-scenarios의 locked. 규칙은 app/shared/core/version_lock.py."""
    from app.accounts.overseas.services.extra_rows import check_version_type
    from app.accounts.overseas.services.labs import ACCOUNT_KEY
    from app.shared.core.version_lock import lock_info

    return lock_info(db, yyyymm, check_version_type(version_type), ACCOUNT_KEY)


class UploadAppliedIn(BaseModel):
    yyyymm: int
    version_type: str  # forecast(속보) | actual(실적) — 엑셀을 반영한 버전


@router.post("/overseas/version-lock/upload")
def post_upload_applied(body: UploadAppliedIn, db: Session = Depends(get_db)) -> dict:
    """엑셀 업로드를 [원본 저장]으로 반영한 순간 화면이 부른다 — 그 버전의 전실행을 잠근다(속보 M → 실적 M-1,
    실적 M → 속보 M). 이미 잠겼으면 그대로다. 풀 수 없다. 돌려주는 값은 잠긴 쪽(전실행)의 잠금 상태."""
    from app.accounts.overseas.services.extra_rows import check_version_type
    from app.accounts.overseas.services.labs import ACCOUNT_KEY
    from app.shared.core.version_lock import check_version_writable, lock_info, lock_prev_of, prev_version

    version_type = check_version_type(body.version_type)
    check_version_writable(db, body.yyyymm, version_type, ACCOUNT_KEY)  # 잠긴 버전에는 반영할 수 없다
    newly = lock_prev_of(db, body.yyyymm, version_type, ACCOUNT_KEY)
    db.commit()
    prev = prev_version(body.yyyymm, version_type)
    return {"prev_yyyymm": prev[0], "prev_version_type": prev[1], "newly_locked": newly, **lock_info(db, *prev, ACCOUNT_KEY)}


@router.post("/overseas/cost-scenarios", response_model=CostScenarioOut)
def create_cost_scenario(body: CostScenarioIn, db: Session = Depends(get_db)) -> CostScenarioOut:
    """[버전추가] — 그 달 원본(전체 연구소)을 복사해 새 버전을 만든다."""
    return scenarios.create_scenario(db, body.yyyymm, body.version_type, body.scenario_name)


@router.delete("/overseas/cost-scenarios")
def delete_cost_scenario(
    yyyymm: int, scenario_code: str, version_type: str = "forecast", db: Session = Depends(get_db)
) -> dict[str, str]:
    scenarios.delete_scenario(db, yyyymm, version_type, scenario_code)
    return {"deleted": f"{yyyymm} {scenario_code}"}


@router.get("/overseas/cost-scenarios/table", response_model=CostScenarioTable)
def get_cost_scenario_table(
    yyyymm: int, scenario_code: str, lab_pk: str, version_type: str = "forecast", db: Session = Depends(get_db)
) -> CostScenarioTable:
    """연구소 한 곳의 원본 · 최종본 · 수정표(17칸, 소계까지 서버가 계산)."""
    return scenarios.scenario_table(db, yyyymm, version_type, scenario_code, lab_pk)


@router.put("/overseas/cost-scenarios/table", response_model=CostScenarioTable)
def save_cost_scenario_table(body: CostScenarioSaveIn, db: Session = Depends(get_db)) -> CostScenarioTable:
    """그 연구소의 시나리오 비용 행을 원본에서 다시 복사한다. 값이 든 cells는 400 — 바꿀 값은 PUT /overseas/cost-adjust."""
    return scenarios.save_scenario_lab(db, body)


@router.get("/overseas/cost-scenarios/reason", response_model=ScenarioReasonTable)
def get_scenario_reason(
    yyyymm: int, scenario_code: str, lab_code: str, version_type: str = "forecast", db: Session = Depends(get_db)
) -> ScenarioReasonTable:
    """증감분석 시트 — 연구소(lab_code) 한 곳의 원본 · 최종본 · 수정표."""
    return scenarios.reason_table(db, yyyymm, version_type, scenario_code, lab_code)


@router.put("/overseas/cost-scenarios/reason", response_model=ScenarioReasonTable)
def save_scenario_reason(body: ScenarioReasonSaveIn, db: Session = Depends(get_db)) -> ScenarioReasonTable:
    return scenarios.save_reason_lab(db, body)


@router.get("/overseas/cost-scenarios/vendor", response_model=ScenarioVendorTable)
def get_scenario_vendor(
    yyyymm: int, scenario_code: str, lab_code: str, version_type: str = "forecast", db: Session = Depends(get_db)
) -> ScenarioVendorTable:
    """외주용역비 내역 시트 — 연구소(lab_code) 한 곳의 원본 · 최종본 · 수정표."""
    return scenarios.vendor_table(db, yyyymm, version_type, scenario_code, lab_code)


@router.put("/overseas/cost-scenarios/vendor", response_model=ScenarioVendorTable)
def save_scenario_vendor(body: ScenarioVendorSaveIn, db: Session = Depends(get_db)) -> ScenarioVendorTable:
    return scenarios.save_vendor_lab(db, body)
