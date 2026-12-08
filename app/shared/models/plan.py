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


# 경영계획 차수를 가리키는 API 이름이 화면마다 뜻이 둘이라 DB 코멘트에도 같이 적는다.
PLAN_VERSION_CODE_NOTE = (
    "해외연구소 화면 API(state · 집계 · 증감분석 · 대시보드 등)에서 경영계획 차수를 가리키는 파라미터는 "
    "plan_version_code — 속보·실적 화면에서는 '경영계획 대비'에 쓸 차수, 경영계획 화면(version_type=plan)에서는 "
    "지금 보는 차수. /management-plan/* API는 이 칸 이름 그대로 version_code를 쓴다"
)


class ManagementPlanVersion(Base):
    """경영계획 버전 목록 (연도별 P00, P01, P02, ...). 확정되면 그 시점 값을 영구 보관한다.
    version_code("P01" 등)는 매년 반복되는 값이라 year와 묶어야 유일해서, 둘을 합쳐 복합 PK로 쓴다
    (year만 또는 version_code만 따로 떼서 의미 있는 키가 아니라 별도 surrogate id를 두지 않음)."""

    __tablename__ = "management_plan_versions"
    __table_args__ = {"comment": "경영계획 버전(P00~P03 등) 목록 — 연도별로 여러 버전이 쌓이고 확정되면 보관된다"}

    year: Mapped[int] = mapped_column(SmallInteger, primary_key=True, comment="경영계획 대상 연도")
    version_code: Mapped[str] = mapped_column(
        String(4),
        primary_key=True,
        comment='연도 안에서의 차수 ("P00" | "P01" | ...). ' + PLAN_VERSION_CODE_NOTE,
    )
    is_confirmed: Mapped[bool] = mapped_column(Boolean, default=False, comment="확정 여부 (false=작성 중)")
    is_final: Mapped[bool] = mapped_column(
        Boolean, default=False, comment="그 연도의 경영계획 대비 비교 기준이 되는 공식 버전인지"
    )
    finalized_at: Mapped[date | None] = mapped_column(Date, comment="확정일")
    finalized_by: Mapped[str | None] = mapped_column(
        String(50), comment="확정자 — 마지막 계정을 확정해 버전을 완료시킨 사람. 로그인이 생기기 전에는 NULL"
    )
    reopened_at: Mapped[date | None] = mapped_column(Date, comment="확정됐다가 작성 중으로 돌아간 날 (마지막 한 번)")
    compare_version_code: Mapped[str | None] = mapped_column(
        String(4),
        comment=(
            "이 차수를 볼 때 전실행으로 비교할 같은 해 이전 차수 (NULL이면 바로 앞 차수). " + PLAN_VERSION_CODE_NOTE
        ),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), comment="최초 생성 시각"
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), comment="마지막 갱신 시각"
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
        {"comment": "경영계획 버전×계정의 계정 확정 상태·확정 일시·확정 당시 단서(note). 행이 없으면 작성 중."},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    year: Mapped[int] = mapped_column(SmallInteger, comment="management_plan_versions.year")
    version_code: Mapped[str] = mapped_column(String(4), comment="management_plan_versions.version_code")
    account_key: Mapped[str] = mapped_column(String(32), comment="accounts.key (overseas, dep, outsource ...)")
    status: Mapped[str] = mapped_column(String(10), default="drafting", comment="drafting(작성 중) | done(완료)")
    confirmed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), comment="완료로 바꾼 시각. 작성중으로 되돌리면 NULL로 지운다"
    )
    confirmed_by: Mapped[str | None] = mapped_column(
        String(50), comment="확정자. 작성중으로 되돌리면 NULL로 지운다. 로그인이 생기기 전에는 NULL"
    )
    note: Mapped[str] = mapped_column(
        String(200), default="", comment='확정 당시 단서 (예: "미업로드 2개 포함 확정"). 작성중으로 되돌리면 비운다'
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), comment="마지막 갱신 시각"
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
        {"comment": "계정×행×비용항목×경영계획버전 헤더. 실제 금액은 management_plan_entry_details 참조. 19개 계정이 공유."},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    year: Mapped[int] = mapped_column(SmallInteger, comment="management_plan_versions.year")
    version_code: Mapped[str] = mapped_column(String(4), comment="management_plan_versions.version_code")
    account_key: Mapped[str] = mapped_column(
        String(32), ForeignKey("accounts.key"), comment='accounts.key ("overseas", "dep", ...) — 가장 큰 분류'
    )
    scope_code: Mapped[str] = mapped_column(
        String(40), comment="계정 안의 행 그룹 식별자 (해외연구소는 연구소 pk, 없는 계정은 상수 \"ALL\")"
    )
    category_code: Mapped[str] = mapped_column(
        String(40), comment="scope 안의 세부 비용항목 키. 고정 enum 아닌 자유 문자열(커스텀 행은 임의 id)"
    )
    label: Mapped[str | None] = mapped_column(
        String(100), comment="커스텀 category_code의 표시명(한글). 고정 항목은 NULL"
    )
    label_en: Mapped[str | None] = mapped_column(
        String(100), comment="커스텀 category_code의 표시명(영문). 고정 항목은 NULL"
    )
    anchor_key: Mapped[str | None] = mapped_column(
        String(40), comment="커스텀 행을 끼워 넣을 고정 category_code 바로 뒤. NULL이면 표 맨 끝"
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), comment="마지막 갱신 시각"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), comment="최초 입력 시각"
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
        {"comment": "management_plan_entries 헤더별 디테일 행(월·분기·연간·커스텀열)."},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    plan_entry_id: Mapped[int] = mapped_column(
        ForeignKey("management_plan_entries.id", ondelete="CASCADE"),
        comment="management_plan_entries.id (헤더 삭제 시 디테일도 같이 삭제)",
    )
    year: Mapped[int] = mapped_column(SmallInteger, default=0, comment="이 금액이 속한 연도(헤더의 year와 동일)")
    period_type: Mapped[str] = mapped_column(String(10), comment="MONTH | QUARTER | YEAR | CUSTOM")
    period: Mapped[int] = mapped_column(
        SmallInteger, default=0, comment="MONTH:1~12, QUARTER:1~4, YEAR:0, CUSTOM:0"
    )
    col_name: Mapped[str] = mapped_column(
        String(100), default="", comment='CUSTOM일 때만 그 열의 라벨, 나머지는 ""'
    )
    amount: Mapped[float] = mapped_column(Numeric(14, 2), default=0, comment="금액")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), comment="마지막 갱신 시각"
    )
