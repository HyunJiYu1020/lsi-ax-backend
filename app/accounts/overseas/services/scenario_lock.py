"""해외연구소 시나리오 잠금 — 규칙은 app/shared/core/version_lock.py 머리 주석.

시나리오(원본 ORG 포함)는 그 버전의 잠금 시각(전실행 잠금 · 계정 확정 중 늦은 쪽) **이전에 만든 것**이면 잠긴다:
조정 · 수정표 저장 · 삭제를 막는다. 그 뒤에 만든 시나리오는 자유롭다. 새 시나리오는 언제든 만들 수 있다.
★ 최종은 잠금 시각이 있는 동안 바꿀 수 없다 — 확정(또는 다음 버전 업로드)으로 굳힌 숫자가 보고 · 분석에서 바뀌면
안 되기 때문이다.
"""

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.accounts.overseas.services.labs import ACCOUNT_KEY
from app.shared.core.version_lock import _status, scenario_cutoff, version_label
from app.shared.models.common import SCENARIO_ORIGIN, CostScenario


def _why(db: Session, yyyymm: int, version_type: str) -> str:
    row = _status(db, yyyymm, version_type, ACCOUNT_KEY)
    if row is not None and row.locked_at is not None and (
        row.status != "done" or row.confirmed_at is None or row.locked_at >= row.confirmed_at
    ):
        return row.locked_note or "다음 버전 업로드"
    return "계정 확정"


def scenario_locked(db: Session, yyyymm: int, version_type: str, code: str, cutoff=...) -> bool:
    """그 시나리오가 잠겼나. cutoff를 넘기면 다시 읽지 않는다(목록에서 여러 개를 볼 때)."""
    if cutoff is ...:
        cutoff = scenario_cutoff(db, yyyymm, version_type, ACCOUNT_KEY)
    if cutoff is None:
        return False
    if code == SCENARIO_ORIGIN:
        return True
    sc = db.get(CostScenario, (ACCOUNT_KEY, yyyymm, version_type, code))
    return sc is not None and sc.created_at <= cutoff


def check_scenario_writable(db: Session, yyyymm: int, version_type: str, code: str) -> None:
    if scenario_locked(db, yyyymm, version_type, code):
        if code == SCENARIO_ORIGIN:
            raise HTTPException(
                status_code=409,
                detail=f"{version_label(yyyymm, version_type)} 원본은 {_why(db, yyyymm, version_type)}로 잠겨 있습니다(수정 불가). 새 시나리오를 만들어 고치세요.",
            )
        sc = db.get(CostScenario, (ACCOUNT_KEY, yyyymm, version_type, code))
        name = sc.scenario_name if sc else code
        raise HTTPException(
            status_code=409,
            detail=(
                f"{version_label(yyyymm, version_type)} 시나리오 '{name}'은(는) {_why(db, yyyymm, version_type)} 전에 만든 시나리오라 "
                "잠겨 있습니다(수정 · 삭제 불가). 새 시나리오를 만들어 고치세요."
            ),
        )


def check_final_changeable(db: Session, yyyymm: int, version_type: str) -> None:
    if scenario_cutoff(db, yyyymm, version_type, ACCOUNT_KEY) is not None:
        raise HTTPException(
            status_code=409,
            detail=f"{version_label(yyyymm, version_type)}은(는) {_why(db, yyyymm, version_type)}로 굳어 ★ 최종 시나리오를 바꿀 수 없습니다.",
        )
