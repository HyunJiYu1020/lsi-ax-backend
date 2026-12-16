from datetime import date, datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Numeric,
    SmallInteger,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base


# 해외연구소 화면 API(state · 집계 · 증감분석 · 대시보드 등)에서 경영계획 차수를 가리키는 파라미터는
# plan_version_code다 — 속보·실적 화면에서는 '경영계획 대비'에 쓸 차수, 경영계획 화면(version_type=plan)에서는
# 지금 보는 차수. /management-plan/* API는 칸 이름 그대로 version_code를 쓴다.


class ManagementPlanVersion(Base):
    """경영계획 버전 목록 (연도별 P00, P01, P02, ...). 확정되면 그 시점 값을 영구 보관한다.
    version_code("P01" 등)는 매년 반복되는 값이라 year와 묶어야 유일해서, 둘을 합쳐 복합 PK로 쓴다
    (year만 또는 version_code만 따로 떼서 의미 있는 키가 아니라 별도 surrogate id를 두지 않음)."""

    __tablename__ = "management_plan_versions"
    __table_args__ = {"comment": "경영계획 차수: 연도별 경영계획 차수 목록"}

    year: Mapped[int] = mapped_column(SmallInteger, primary_key=True, comment="계획 연도")
    version_code: Mapped[str] = mapped_column(
        String(4),
        primary_key=True,
        comment="경영계획 차수: P00, P01 …",
    )
    is_confirmed: Mapped[bool] = mapped_column(Boolean, default=False, comment="확정 여부")
    is_final: Mapped[bool] = mapped_column(
        Boolean, default=False, comment="최종 차수 여부: 속보·실적의 경영계획 비교 기준 차수"
    )
    finalized_at: Mapped[date | None] = mapped_column(Date, comment="확정일")
    finalized_by: Mapped[str | None] = mapped_column(
        String(50), comment="확정한 사람: 로그인 기능 도입 전에는 빈칸"
    )
    reopened_at: Mapped[date | None] = mapped_column(Date, comment="확정 취소일: 최근 확정 취소 날짜")
    compare_version_code: Mapped[str | None] = mapped_column(
        String(4),
        comment="비교할 이전 차수: 빈칸은 바로 앞 차수",
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), comment="등록 시각"
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), comment="수정 시각"
    )


class ManagementPlanAccountStatus(Base):
    """경영계획 버전 × 계정의 "계정 확정" 상태. 속보·실적의 version_account_status와 같은 층이고,
    가리키는 버전만 다르다 — 경영계획 버전은 versions가 아니라 management_plan_versions(year+version_code)에
    살기 때문에 그 복합 키를 그대로 FK로 받는다(그래서 테이블을 따로 둔다).

    왜 서버에 두나: 담당자 19명이 각자 자기 계정을 확정하고 전부 완료돼야 버전을 확정한다 —
    여럿이 같이 보는 값이라 브라우저에 두면 옆자리에서 다른 상태가 보이고 저장소를 지우면 사라진다.

    행이 없으면 "작성 중"이다 — 계정 19개 × 버전마다 미리 행을 만들지 않는다."""

    __tablename__ = "management_plan_account_status"
    __table_args__ = (
        UniqueConstraint("year", "version_code", "account_key", name="uq_management_plan_account_status_key"),
        CheckConstraint("status IN ('drafting', 'done')", name="ck_management_plan_account_status_status"),
        ForeignKeyConstraint(
            ["year", "version_code"],
            ["management_plan_versions.year", "management_plan_versions.version_code"],
            ondelete="CASCADE",
            name="fk_management_plan_account_status_year_version_code",
        ),
        {"comment": "경영계획 계정 확정: 경영계획 차수별 계정 확정 상태"},
    )

    id: Mapped[int] = mapped_column(primary_key=True, comment="고유번호: 자동 증가 번호")
    year: Mapped[int] = mapped_column(SmallInteger, comment="계획 연도")
    version_code: Mapped[str] = mapped_column(String(4), comment="경영계획 차수: P00, P01 …")
    account_key: Mapped[str] = mapped_column(String(32), comment="비용계정: accounts의 계정 코드 (예: overseas = 해외연구소)")
    status: Mapped[str] = mapped_column(String(10), default="drafting", comment="확정 상태: drafting = 작성 중, done = 완료")
    confirmed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), comment="확정 시각: 확정 취소 시 빈칸"
    )
    confirmed_by: Mapped[str | None] = mapped_column(
        String(50), comment="확정한 사람: 로그인 기능 도입 전에는 빈칸"
    )
    note: Mapped[str] = mapped_column(
        String(200), default="", comment="확정 메모 (예: 미업로드 2개 포함 확정)"
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), comment="수정 시각"
    )


class ManagementPlanEntry(Base):
    """계정×행×비용항목×경영계획버전의 헤더 한 장. cost_entries와 같은 구조로, "편성 시점" 역할을
    yyyymm 대신 year+version_code가 맡는다. 실제 월별 금액은 이 헤더를 FK로 참조하는
    ManagementPlanEntryDetail에 행으로 들어간다(period_type=MONTH|QUARTER|YEAR|CUSTOM)."""

    __tablename__ = "management_plan_entries"
    __table_args__ = (
        UniqueConstraint(
            "account_key", "scope_code", "category_code", "year", "version_code",
            name="uq_management_plan_entries_account_scope_category_year_version",
        ),
        ForeignKeyConstraint(
            ["year", "version_code"],
            ["management_plan_versions.year", "management_plan_versions.version_code"],
            name="fk_management_plan_entries_year_version_code",
        ),
        {"comment": "경영계획 항목: 경영계획의 비용항목별 기본 정보"},
    )

    id: Mapped[int] = mapped_column(primary_key=True, comment="고유번호: 자동 증가 번호")
    year: Mapped[int] = mapped_column(SmallInteger, comment="계획 연도")
    version_code: Mapped[str] = mapped_column(String(4), comment="경영계획 차수: P00, P01 …")
    account_key: Mapped[str] = mapped_column(
        String(32), ForeignKey("accounts.key"), comment="비용계정: accounts의 계정 코드 (예: overseas = 해외연구소)"
    )
    scope_code: Mapped[str] = mapped_column(
        String(40), comment="연구소·행 묶음: 해외연구소는 연구소 코드 (예: SARC:CPU). 구분 없는 계정은 ALL"
    )
    category_code: Mapped[str] = mapped_column(
        String(40), comment="비용항목 (예: travel). 추가 행은 자동 생성 코드"
    )
    label: Mapped[str | None] = mapped_column(
        String(100), comment="추가 행 이름: 기본 항목은 빈칸"
    )
    label_en: Mapped[str | None] = mapped_column(
        String(100), comment="추가 행 영문 이름: 기본 항목은 빈칸"
    )
    anchor_key: Mapped[str | None] = mapped_column(
        String(40), comment="추가 행 위치: 바로 위에 올 비용항목. 빈칸은 맨 끝"
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), comment="수정 시각"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), comment="등록 시각"
    )


class ManagementPlanEntryDetail(Base):
    """ManagementPlanEntry 헤더 1장에 달리는 디테일 행. cost_entry_details와 동일한 모양
    (period_type=MONTH|QUARTER|YEAR|CUSTOM) — 경영계획은 연도 하나만 다루므로 year는 항상 헤더의
    year와 같지만, cost_entry_details와 완전히 같은 구조를 유지하려고 그대로 둔다."""

    __tablename__ = "management_plan_entry_details"
    __table_args__ = (
        UniqueConstraint(
            "plan_entry_id", "year", "period_type", "period", "col_name",
            name="uq_management_plan_entry_details_entry_year_period_col",
        ),
        CheckConstraint(
            "period_type IN ('MONTH', 'QUARTER', 'YEAR', 'CUSTOM')", name="ck_management_plan_entry_details_period_type"
        ),
        {"comment": "경영계획 금액: 경영계획 항목별 월·분기·연간 금액"},
    )

    id: Mapped[int] = mapped_column(primary_key=True, comment="고유번호: 자동 증가 번호")
    plan_entry_id: Mapped[int] = mapped_column(
        ForeignKey("management_plan_entries.id", ondelete="CASCADE"),
        comment="경영계획 항목 번호: management_plan_entries.id. 항목 삭제 시 함께 삭제",
    )
    year: Mapped[int] = mapped_column(SmallInteger, default=0, comment="금액 연도")
    period_type: Mapped[str] = mapped_column(String(10), comment="기간 종류: MONTH = 월, QUARTER = 분기, YEAR = 연간, CUSTOM = 추가 열")
    period: Mapped[int] = mapped_column(
        SmallInteger, default=0, comment="기간 번호: 월은 1~12, 분기는 1~4, 연간과 추가 열은 0"
    )
    col_name: Mapped[str] = mapped_column(
        String(100), default="", comment="추가 열 이름: 추가 열 전용"
    )
    amount: Mapped[float] = mapped_column(Numeric(14, 2), default=0, comment="금액($): 인력 항목은 명")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), comment="수정 시각"
    )
