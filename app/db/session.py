from collections.abc import Generator

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, and_, create_engine, event, exists, func, or_
from sqlalchemy.orm import DeclarativeBase, Mapped, ORMExecuteState, Session, mapped_column, sessionmaker, with_loader_criteria

from app.shared.core.config import settings

# pool_pre_ping: 꺼내 쓰기 전에 연결이 살아 있는지 한 번 확인한다. 없으면 DB가 연결을 끊은 뒤
# (재시작·유휴 정리·네트워크 끊김) 풀에 남은 죽은 연결을 그대로 건네서, 서버를 다시 띄울 때까지
# 모든 요청이 실패한다.
# pool_size/max_overflow: 화면 한 장이 첫 로드에 10여 개 요청을 던진다(기준정보 · 계정 현황 ·
# 편성값 묶음 · 결산 전표). 기본값(5+10)이면 두 사람이 같이 새로고침하는 것만으로 풀이 마른다.
engine = create_engine(settings.database_url, pool_pre_ping=True, pool_size=10, max_overflow=20)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


class AuditColumns:
    """모든 테이블이 갖는 네 칸 — 생성자 · 생성일시 · 수정자 · 수정일시. 모델에 같은 이름을 직접 적으면
    그 정의가 이긴다(설명 문구만 다른 경우). *_by_id는 로그인이 붙으면 채운다 — 지금은 비어 있다."""

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), comment="최초 입력 시각"
    )
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), comment="최초 입력한 사용자 (users.id)")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), comment="마지막 갱신 시각"
    )
    updated_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), comment="마지막으로 수정한 사용자 (users.id)")


class Base(AuditColumns, DeclarativeBase):
    pass


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# ---------- 값 테이블은 기본이 "원본만" ----------
# 값 테이블(cost_entries · overseas_reason_rows · overseas_vendor_rows)에는 연구소가 올린 원본(scenario_code='ORG')과,
# 그 복사본에 칸을 고쳐 본 시나리오(SV01 · SV02 …)가 같이 들어 있다. 집계 · 증감분석 · 챗봇 · 결산이 전부 이
# 테이블들을 읽는데, 그중 한 쿼리라도 조건을 빠뜨리면 시나리오를 하나 만든 순간 같은 금액이 두 번 세어진다 —
# 쿼리마다 조건을 적게 하지 않고 **세션이 붙인다**. 읽거나(SELECT) 고치는(UPDATE · DELETE) 모든 ORM 문장에
# scenario_code='ORG'가 걸리고, 시나리오를 다루는 쪽(accounts/overseas/services/scenarios.py ·
# cost_adjust.py)만 execution_options(include_scenarios=True)로 뗀다.
# INSERT는 건드리지 않는다(새 행의 scenario_code는 컬럼 기본값 'ORG'이거나 쓰는 쪽이 적는다).
INCLUDE_SCENARIOS = "include_scenarios"
# 보고 · 분석 쪽(집계 · 증감분석 · 챗봇 · 결산)은 원본이 아니라 그 달의 **최종 시나리오**(cost_scenarios.is_final)를
# 읽는다. 그 읽기에만 execution_options(final_view=True)를 붙인다 — 그러면 조건이 scenario_code='ORG' 대신 "그 행의
# 시나리오가 cost_scenarios에서 최종"이 된다. 기본(원본)을 그대로 두는 이유: 업로드 · 취합 화면 · 행 추가처럼
# **원본을 고치는** 쪽은 최종이 SV01이어도 늘 ORG를 찾고 고쳐야 한다(UPDATE · DELETE도 이 조건을 탄다).
FINAL_VIEW = "final_view"
# 집계 화면의 시나리오 셀렉트 · 증감분석의 전실행 시나리오 — 그 요청 동안 "이 달은 최종 대신 이 시나리오"로 읽는다.
# Session.info[SCENARIO_PICK] = (account_key, yyyymm, version, scenario_code). 다른 달은 그대로 최종을 읽는다.
# 요청마다 세션이 새로 열리고 닫히므로(get_db) 다른 요청으로 새지 않는다.
SCENARIO_PICK = "scenario_pick"


@event.listens_for(Session, "do_orm_execute")
def _values_origin_only(state: ORMExecuteState) -> None:
    if not (state.is_select or state.is_update or state.is_delete):
        return
    # 이미 읽어 둔 객체의 칼럼을 다시 채우는 읽기(커밋 뒤 만료된 속성 등)는 그대로 둔다 — 조건을
    # 붙이면 시나리오 행 객체가 "지워진 행"으로 보인다.
    if state.is_column_load or state.is_relationship_load:
        return
    if state.execution_options.get(INCLUDE_SCENARIOS):
        return
    # 모델이 이 파일의 Base를 쓴다 — 위에서 import하면 순환 참조가 된다.
    from app.accounts.overseas.models import OverseasReasonRow, OverseasVendorRow
    from app.shared.models.common import SCENARIO_ORIGIN, CostEntry, CostScenario

    final = bool(state.execution_options.get(FINAL_VIEW))
    pick = state.session.info.get(SCENARIO_PICK) if final else None

    def is_final(m):
        # 그 행의 시나리오(같은 계정 · 달 · 속보/실적 · 코드)가 cost_scenarios에서 최종인가
        return exists().where(
            CostScenario.account_key == m.account_key, CostScenario.yyyymm == m.yyyymm,
            CostScenario.version == m.version, CostScenario.scenario_code == m.scenario_code,
            CostScenario.is_final.is_(True),
        )

    def crit(m):
        if not final:
            return m.scenario_code == SCENARIO_ORIGIN
        if not pick:
            return is_final(m)
        acct, ym, ver, code = pick
        here = and_(m.account_key == acct, m.yyyymm == ym, m.version == ver)
        return or_(and_(here, m.scenario_code == code), and_(~here, is_final(m)))

    state.statement = state.statement.options(
        *(with_loader_criteria(m, crit(m), include_aliases=True) for m in (CostEntry, OverseasReasonRow, OverseasVendorRow)),
    )
