"""집계 화면의 시나리오 셀렉트 — 요청 하나 동안 "보고 있는 달은 최종 대신 이 시나리오로 읽는다"(session.SCENARIO_PICK).

집계 API(요약 카드 · 전체 계정 표 · 연구소별 표 · 인건비율 표)가 scenario_pick을, 증감분석 API(표 · 연구소별 요약)가
prev_scenario_pick을 dependencies로 단다."""

from fastapi import Depends, HTTPException
from sqlalchemy.orm import Session

from app.accounts.overseas.services.labs import ACCOUNT_KEY
from app.db.session import SCENARIO_PICK, get_db
from app.shared.models.common import is_scenario_code


def scenario_pick(
    basis_year: int | None = None, basis_month: int | None = None, kind: str = "forecast", sc: str | None = None,
    db: Session = Depends(get_db),
) -> None:
    """sc를 주면 보고 있는 달(basis_year · basis_month · kind)은 최종 대신 그 시나리오로 읽는다. 다른 달(비교용 전월 ·
    전년 등)은 그대로 최종. 안 주면 지금처럼 최종 시나리오. 경영계획은 시나리오가 없어 무시한다."""
    if not sc or kind not in ("forecast", "actual") or not basis_year or not basis_month:
        return
    if not is_scenario_code(sc):
        raise HTTPException(400, f"시나리오 코드가 올바르지 않습니다: {sc}")
    db.info[SCENARIO_PICK] = (ACCOUNT_KEY, basis_year * 100 + basis_month, kind, sc)


def prev_scenario_pick(
    basis_year: int | None = None, basis_month: int | None = None, kind: str = "forecast",
    base_version: str = "prev", plan_no: str | None = None, prev_sc: str | None = None,
    db: Session = Depends(get_db),
) -> None:
    """증감분석의 '전실행 시나리오' 셀렉트(prev_sc) — 비교 기준이 전실행일 때 그 전실행 버전(속보 M ← 실적 M-1 등)을
    최종 대신 그 시나리오로 읽는다. 기준(보고 있는 달)은 그대로 최종 시나리오다. 안 주면 전실행도 최종."""
    if not prev_sc or base_version != "prev" or not basis_year:
        return
    if not is_scenario_code(prev_sc):
        raise HTTPException(400, f"시나리오 코드가 올바르지 않습니다: {prev_sc}")
    from app.accounts.overseas.services.entries import current_basis_month
    from app.accounts.overseas.services.versions import resolve_bases

    month = basis_month or current_basis_month(db) or 1
    b = next((x for x in resolve_bases(db, basis_year, month, kind, plan_no).bases if x.key == "prev"), None)
    if b is None or b.kind not in ("forecast", "actual") or not b.year or not b.month:
        return
    db.info[SCENARIO_PICK] = (ACCOUNT_KEY, b.year * 100 + b.month, b.kind, prev_sc)
