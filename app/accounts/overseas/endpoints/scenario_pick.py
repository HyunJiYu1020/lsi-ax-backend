"""집계 화면의 시나리오 셀렉트 — 요청 하나 동안 "보고 있는 달은 최종 대신 이 시나리오로 읽는다"(session.SCENARIO_PICK).

집계 API(요약 카드 · 전체 계정 표 · 연구소별 표 · 인건비율 표)가 scenario_pick을, 증감분석 API(표 · 연구소별 요약)가
prev_scenario_pick을 dependencies로 단다. 시뮬레이션은 A · B를 쪽마다 따로 읽는다(services/variance_sim._read_side)."""

from fastapi import Depends, HTTPException
from sqlalchemy.orm import Session

from app.accounts.overseas.services.labs import ACCOUNT_KEY
from app.db.session import SCENARIO_PICK, get_db
from app.shared.models.common import is_scenario_code


def scenario_pick(
    yyyymm: int | None = None, version_type: str = "forecast", sc: str | None = None,
    db: Session = Depends(get_db),
) -> None:
    """sc를 주면 보고 있는 달(편성 기준연월 yyyymm · version_type)은 최종 대신 그 시나리오로 읽는다. 다른 달(비교용 전월 ·
    전년 등)은 그대로 최종. 안 주면 지금처럼 최종 시나리오. 경영계획은 시나리오가 없어 무시한다."""
    if not sc or version_type not in ("forecast", "actual") or not yyyymm or not yyyymm % 100:
        return
    if not is_scenario_code(sc):
        raise HTTPException(400, f"시나리오 코드가 올바르지 않습니다: {sc}")
    db.info[SCENARIO_PICK] = [(ACCOUNT_KEY, yyyymm, version_type, sc)]


def prev_scenario_pick(
    yyyymm: int | None = None, version_type: str = "forecast",
    base_version: str = "prev", plan_version_code: str | None = None, prev_sc: str | None = None,
    db: Session = Depends(get_db),
) -> None:
    """증감분석의 '전실행 시나리오' 셀렉트(prev_sc) — 비교 기준이 전실행일 때 그 전실행 버전(속보 M ← 실적 M-1 등)을
    최종 대신 그 시나리오로 읽는다. 기준(보고 있는 달)은 그대로 최종 시나리오다. 안 주면 전실행도 최종.

    plan_version_code: 속보·실적 화면에서는 '경영계획 대비'에 쓸 차수, 경영계획 화면(version_type=plan)에서는
    지금 보는 차수다. 안 주면 ★ 기본 차수."""
    if not prev_sc or base_version != "prev":
        return
    if not is_scenario_code(prev_sc):
        raise HTTPException(400, f"시나리오 코드가 올바르지 않습니다: {prev_sc}")
    from app.accounts.overseas.services.versions import basis_yyyymm, resolve_bases

    b = next((x for x in resolve_bases(db, basis_yyyymm(db, yyyymm), version_type, plan_version_code).bases if x.key == "prev"), None)
    if b is None or b.version_type not in ("forecast", "actual") or not b.yyyymm:
        return
    db.info[SCENARIO_PICK] = [(ACCOUNT_KEY, b.yyyymm, b.version_type, prev_sc)]

