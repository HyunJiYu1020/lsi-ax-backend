"""19개 비용계정이 공유하는 범용 데이터 테이블. account_key로 계정을 구분한다.
scope_key는 계정 안의 행 단위 식별자(해외연구소는 연구소 pk)로, 계정마다 의미가 달라 FK로 강제하지
않고 애플리케이션이 검증한다."""

from datetime import datetime

from sqlalchemy import (
    Index,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base

# yyyymm(편성 기준연월)은 202609처럼 6자리 정수다 — 연도 4자리 + 월 2자리. 정수라 "숫자인지"는
# 타입이 보장하고, CHECK는 자리수와 월 범위만 본다. `/ 100`이 연도, `% 100`이 월이다
# (app/shared/core/periods.py의 ym_year · ym_month와 같은 규칙).
YYYYMM_CHECK = "yyyymm / 100 BETWEEN 2000 AND 2999 AND yyyymm % 100 BETWEEN 1 AND 12"


# 시나리오 코드 — 원본은 ORG, 시나리오는 SV01 · SV02 …(그 달 안에서 만든 순서). cost_scenarios가 한 줄씩 갖고,
# 값 테이블(cost_entries · cost_adjustments · overseas_reason_rows · overseas_vendor_rows)이 같은 코드로 그 줄을 가리킨다.
SCENARIO_ORIGIN = "ORG"
SCENARIO_ORIGIN_NAME = "원본"
SCENARIO_CODE_RE = r"^(ORG|SV(0[1-9]|[1-9][0-9]))$"
SCENARIO_CODE_CHECK = "scenario_code ~ '" + SCENARIO_CODE_RE + "'"


def is_scenario_code(code: str | None, origin: bool = True) -> bool:
    """시나리오 코드 모양인가 — ORG · SV01 ~ SV99. origin=False면 원본(ORG)은 뺀다."""
    import re

    return bool(code and re.match(SCENARIO_CODE_RE, code)) and (origin or code != SCENARIO_ORIGIN)


def scenario_fk(table: str) -> ForeignKeyConstraint:
    """값 테이블 → cost_scenarios. (계정 · 기준연월 · 속보/실적 · 시나리오 코드) 네 칸으로 그 시나리오 줄을 가리킨다.
    시나리오를 지우면 그 시나리오의 행도 같이 지워진다."""
    return ForeignKeyConstraint(
        ["account_key", "yyyymm", "version", "scenario_code"],
        ["cost_scenarios.account_key", "cost_scenarios.yyyymm", "cost_scenarios.version", "cost_scenarios.scenario_code"],
        ondelete="CASCADE", name=f"fk_{table}_scenario",
    )


class CostScenario(Base):
    """시나리오 한 개 = 한 줄 — 계정 × 기준연월 × 속보/실적 안의 원본(ORG)과 시나리오(SV01 · SV02 …).

    값 테이블(cost_entries · cost_adjustments · overseas_reason_rows · overseas_vendor_rows)의 행은 (account_key, yyyymm,
    version, scenario_code) 네 칸으로 이 줄을 가리킨다(FK). 시나리오 이름과 "그 달의 최종인가"는 여기 한 곳에만 있다.
    - 최종(is_final)은 달(계정 · 기준연월 · 속보/실적)마다 하나 — 부분 유니크 인덱스가 막는다. 집계 · 증감분석 · 챗봇 ·
      결산은 최종 시나리오의 행을 읽는다(session.FINAL_VIEW).
    - 원본 줄은 그 달의 값이 처음 들어올 때 DB 트리거(trg_*_origin_scenario)가 만든다(이때 최종 = 원본).
    - 시나리오 줄은 [＋ 새 시나리오]가 만든다(services/scenarios.py). 번호는 그 달에서 가장 큰 번호 + 1.
    - 시나리오 줄을 지우면 그 시나리오의 값 행이 FK(ON DELETE CASCADE)로 같이 지워진다."""

    __tablename__ = "cost_scenarios"
    __table_args__ = (
        CheckConstraint(YYYYMM_CHECK, name="ck_cost_scenarios_yyyymm_format"),
        CheckConstraint("version IN ('forecast', 'actual')", name="ck_cost_scenarios_version"),
        CheckConstraint(SCENARIO_CODE_CHECK, name="ck_cost_scenarios_scenario_code"),
        Index(
            "uq_cost_scenarios_final", "account_key", "yyyymm", "version",
            unique=True, postgresql_where=text("is_final"),
        ),
        {"comment": "시나리오(원본 ORG · 시나리오 SV01…) 한 개 = 한 줄. 계정×기준연월×속보/실적마다 최종(is_final)은 하나. "
                    "값 테이블이 (account_key, yyyymm, version, scenario_code)로 가리킨다."},
    )

    account_key: Mapped[str] = mapped_column(
        String(32), ForeignKey("accounts.key"), primary_key=True, comment='accounts.key ("overseas" …)'
    )
    yyyymm: Mapped[int] = mapped_column(Integer, primary_key=True, comment="편성 기준 연월 YYYYMM 6자리 정수 (예: 202611)")
    version: Mapped[str] = mapped_column(String(10), primary_key=True, comment="forecast(속보) | actual(실적)")
    scenario_code: Mapped[str] = mapped_column(
        String(10), primary_key=True, comment="ORG(원본 — 연구소가 올린 값) | SV01 · SV02 …(시나리오, 그 달 안에서 만든 순서)"
    )
    scenario_name: Mapped[str] = mapped_column(String(100), comment="시나리오 이름(사용자 입력). 원본은 '원본'")
    is_final: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"),
        comment="그 달(계정·기준연월·속보/실적)의 최종 시나리오인가. 달마다 하나(uq_cost_scenarios_final). 보고·분석은 이 시나리오를 읽는다",
    )


class SheetRow(Base):
    """열 구성이 확정되지 않은 시트(해외연구소 '증감분석' 등)의 원본 행을 헤더 행 키 기준 JSON 한
    덩어리로 보관한다. 열 구성이 확정되면 전용 테이블로 옮긴다(외주용역 → overseas_vendor_rows)."""

    __tablename__ = "sheet_rows"
    __table_args__ = (
        UniqueConstraint("account_key", "scope_key", "version", "sheet_key", "row_key"),
        {
            "comment": "열 구성이 아직 확정되지 않은 새 시트의 원본 행(JSON) 보관소. 19개 계정이 공유. "
            "구성이 확정되면 전용 테이블로 옮긴다(외주용역 → overseas_vendor_rows)."
        },
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    account_key: Mapped[str] = mapped_column(String(32), ForeignKey("accounts.key"), comment="accounts.key")
    scope_key: Mapped[str] = mapped_column(String(40), comment="계정 안에서의 행 단위 식별자 (해외연구소는 연구소 pk)")
    version: Mapped[str] = mapped_column(String(10), comment="cur | prev | prior | plan")
    sheet_key: Mapped[str] = mapped_column(String(20), comment="시트 종류 (해외연구소는 variance|vendor 등)")
    row_key: Mapped[str] = mapped_column(String(40), comment="시트 안에서의 행 식별자 (업로드 시 행 순서 등)")
    sort_order: Mapped[int] = mapped_column(SmallInteger, default=0, comment="시트 내 표시 순서")
    data: Mapped[dict] = mapped_column(JSONB, comment="열이름 -> 값. 열 구조가 확정되지 않아 구조화 테이블 대신 JSON으로 보관")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), comment="최초 입력 시각"
    )
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), comment="최초 입력한 사용자 (users.id)")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), comment="마지막 갱신 시각"
    )
    updated_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), comment="마지막으로 수정한 사용자 (users.id)")


class CostEntry(Base):
    """계정×행×비용항목×시점의 편성 회차 헤더. yyyymm은 편성 기준 연월(예: 202609), version은
    forecast(속보)|actual(실적)만 저장한다(경영계획은 ManagementPlanEntry가 따로 담당).
    scenario_code는 **원본인가 시나리오인가**를 가른다 — 'ORG'가 연구소가 올린 원본이고,
    'SV01'·'SV02'…는 원본을 복사해 일부 칸을 고쳐 본 시나리오다(services/scenarios.py). (account_key, yyyymm,
    version, scenario_code)로 cost_scenarios 한 줄을 가리킨다(FK) — 시나리오 이름 · 최종 여부는 거기 있다.
    version(속보|실적)과는 다른 축이라 이름을 따로 쓴다. **읽을 때는 기본이 원본만이다** —
    app/db/session.py가 cost_entries를 읽는 모든 ORM 쿼리에 scenario_code='ORG'를 붙이고,
    시나리오를 읽는 쿼리만 execution_options(include_scenarios=True)로 그 조건을 뗀다.
    scope_code는 계정 안의 행 단위 식별자로 계정마다 의미가 달라 FK로 강제하지 않고 애플리케이션이
    검증한다. label·label_en·anchor_key는 사용자가 추가한 커스텀 행일 때만 채워지고, 고정 항목은
    NULL이다."""

    __tablename__ = "cost_entries"
    __table_args__ = (
        UniqueConstraint(
            "account_key", "scope_code", "category_code", "yyyymm", "version", "scenario_code",
            name="uq_cost_entries_account_scope_category_yyyymm_version_scenario",
        ),
        CheckConstraint(YYYYMM_CHECK, name="ck_cost_entries_yyyymm_format"),
        CheckConstraint("version IN ('forecast', 'actual')", name="ck_cost_entries_version"),
        CheckConstraint(SCENARIO_CODE_CHECK, name="ck_cost_entries_scenario_code"),
        # 읽기 핫패스 인덱스(마이그레이션 f2b7c9d14e08). 위 UNIQUE는 (account_key, scope_code, ...)
        # 순서라 selectivity가 거의 없는 account_key만 걸러지고 version·yyyymm은 못 쓴다 —
        # /overseas/state와 list_cost_entries가 쓰는 조합으로 따로 둔다.
        Index("ix_cost_entries_account_version_yyyymm", "account_key", "version", "yyyymm"),
        # 사용자가 추가한 행(label IS NOT NULL)만 담는 부분 인덱스 — 전체의 1% 미만이라 아주 작다.
        # 상태 조립의 custom_keys · 추가 행 조회 · 비용항목 검증이 모두 이 조건을 쓴다.
        Index(
            "ix_cost_entries_custom_rows", "account_key", "scope_code", "category_code",
            postgresql_where=text("label IS NOT NULL"),
        ),
        scenario_fk("cost_entries"),
        {"comment": "계정×행×비용항목×편성시점 헤더. 실제 월별 금액은 cost_entry_details 참조. 19개 계정이 공유."},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    yyyymm: Mapped[int] = mapped_column(Integer, comment="편성 기준 연월 YYYYMM 6자리 정수 (예: 202609)")
    account_key: Mapped[str] = mapped_column(
        String(32), ForeignKey("accounts.key"), comment='accounts.key ("overseas", "dep", ...) — 가장 큰 분류'
    )
    scope_code: Mapped[str] = mapped_column(
        String(40), comment="계정 안의 행 그룹 식별자 (해외연구소는 연구소 pk, 없는 계정은 상수 \"ALL\")"
    )
    version: Mapped[str] = mapped_column(String(10), comment="forecast(속보) | actual(실적)")
    # 어느 시나리오의 행인가 — cost_scenarios 한 줄을 (account_key, yyyymm, version, scenario_code)로 가리킨다(FK).
    # version(속보|실적) · uploads.version(v1·v2) · 경영계획 차수(P00)와 겹치지 않게 scenario라고 부른다.
    # 시나리오 이름 · 최종 여부는 cost_scenarios에 있다.
    scenario_code: Mapped[str] = mapped_column(
        String(10), default=SCENARIO_ORIGIN, server_default=text("'ORG'"),
        comment="ORG(원본 — 연구소가 올린 값) | SV01 · SV02 …(시나리오). cost_scenarios를 가리킨다",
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
    # 취합에서 추가한 행(원시값)과 집계에서 추가한 행(파생값)을 저장 후에도 구분하기 위한 플래그.
    # 추가 당시의 화면 단계가 아니라 "이 값이 원시냐 파생이냐"를 저장한다 — 단계는 종류가 만들어지는
    # 장소일 뿐이고, 단계가 개편돼도 종류는 그대로라서 삭제 권한·표시 규칙을 여기서 다 끌어낼 수 있다.
    is_derived: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default=text("false"),
        comment="True면 다른 항목에서 계산해 만든 파생 행(집계 전용). 월별 금액을 저장하지 않고 formula로 매번 계산",
    )
    formula: Mapped[dict | None] = mapped_column(
        JSONB,
        comment='파생 행의 계산식 {"op":"div_elementwise","operands":["labor","hc"]}. 원시 행은 NULL',
    )
    # 비용 표 맨 오른쪽 '비고' 칸. 행 하나에 글 하나라 디테일이 아니라 헤더에 둔다. 계산에 안 쓰인다.
    memo: Mapped[str | None] = mapped_column(
        Text,
        comment="비고 (비용 표 맨 오른쪽 칸, 화면 입력 또는 업로드 파일의 비고 열). NULL이면 비고 없음. 계산에 쓰이지 않음",
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), comment="마지막 갱신 시각"
    )
    updated_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), comment="마지막으로 수정한 사용자 (users.id)")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), comment="최초 입력 시각"
    )
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), comment="최초 입력한 사용자 (users.id)")


class CostAdjustment(Base):
    """편성표의 **조정값** — 최종 = 원본(cost_entry_details.amount) − 조정. 19개 계정 공용.

    cost_entries와 같은 열쇠(계정 · 범위 · 비용항목 · 기준연월 · 속보/실적 · 버전)에 연도 · 월을 더한 한 칸이
    한 행이다. 원본과 따로 두는 이유: 원본을 다시 올려도 조정이 그대로 남고, 원본이 없는 달에도 조정을 넣을 수
    있고, 다른 버전 · 다른 달의 조정을 그대로 불러올 수 있어야 해서다. 행이 없으면 조정 없음(0)이다."""

    __tablename__ = "cost_adjustments"
    __table_args__ = (
        UniqueConstraint(
            "account_key", "scope_code", "category_code", "yyyymm", "version", "scenario_code", "year", "month",
            name="uq_cost_adjustments_key",
        ),
        CheckConstraint(YYYYMM_CHECK, name="ck_cost_adjustments_yyyymm_format"),
        CheckConstraint("version IN ('forecast', 'actual')", name="ck_cost_adjustments_version"),
        CheckConstraint(SCENARIO_CODE_CHECK, name="ck_cost_adjustments_scenario_code"),
        CheckConstraint("month BETWEEN 1 AND 12", name="ck_cost_adjustments_month"),
        Index("ix_cost_adjustments_lookup", "account_key", "yyyymm", "version", "scenario_code"),
        scenario_fk("cost_adjustments"),
        {"comment": "편성표 조정값(최종 = 원본 + 조정). 계정×범위×비용항목×기준연월×속보/실적×버전×월. 19개 계정 공용."},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    account_key: Mapped[str] = mapped_column(String(32), ForeignKey("accounts.key"), comment="accounts.key")
    scope_code: Mapped[str] = mapped_column(String(40), comment="cost_entries.scope_code와 같은 값(해외연구소는 연구소 pk)")
    category_code: Mapped[str] = mapped_column(String(40), comment="cost_entries.category_code와 같은 값(추가 행은 행 키)")
    yyyymm: Mapped[int] = mapped_column(Integer, comment="편성 기준 연월 YYYYMM 6자리 정수")
    version: Mapped[str] = mapped_column(String(10), comment="forecast(속보) | actual(실적)")
    scenario_code: Mapped[str] = mapped_column(
        String(10), comment="SV01 · SV02 …(조정은 시나리오에만 넣는다 — 원본 ORG에는 없다). cost_scenarios를 가리킨다"
    )
    year: Mapped[int] = mapped_column(SmallInteger, comment="이 조정이 속한 연도")
    month: Mapped[int] = mapped_column(SmallInteger, comment="월(1~12)")
    amount: Mapped[float] = mapped_column(Numeric(14, 2), comment="조정값(저장 단위 $). 최종 = 원본 + 이 값")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), comment="마지막 갱신 시각"
    )
    updated_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), comment="마지막으로 수정한 사용자 (users.id)")


class CostEntryDetail(Base):
    """CostEntry 헤더에 달리는 디테일 행. period_type으로 월·분기·연간·커스텀열을 구분한다 —
    MONTH(period 1~12) | QUARTER(period 1~4) | YEAR(period 0) | CUSTOM(period 0, col_name에 라벨).
    분기·연간 행은 월 값을 쓸 때마다 그 해 12개월 합으로 재계산돼 덮어쓰인다 — 공용 엔드포인트는
    cost.py의 _resync_summary가 한다. 해외연구소는 **만들지 않는다** — 연구소가 파일에 적어 보낸
    칸만 저장하고 분기·연간은 보는 쪽이 월에서 계산한다(services/overseas/entries.py 머리 주석).
    col_name은 CUSTOM이 아니면 빈 문자열(NULL 아님) — Postgres UNIQUE/ON CONFLICT가 NULL을 서로 다른 값으로
    취급해 중복 삽입될 수 있기 때문이다."""

    __tablename__ = "cost_entry_details"
    __table_args__ = (
        UniqueConstraint("cost_entry_id", "year", "period_type", "period", "col_name"),
        CheckConstraint("period_type IN ('MONTH', 'QUARTER', 'YEAR', 'CUSTOM')", name="ck_cost_entry_details_period_type"),
        CheckConstraint("data_type IN ('number', 'text')", name="ck_cost_entry_details_data_type"),
        {"comment": "cost_entries 헤더별 디테일 행(월·분기·연간·커스텀열). 분기·연간도 원본 숫자를 그대로 저장."},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    cost_entry_id: Mapped[int] = mapped_column(
        ForeignKey("cost_entries.id", ondelete="CASCADE"), comment="cost_entries.id (헤더 삭제 시 디테일도 같이 삭제)"
    )
    year: Mapped[int] = mapped_column(SmallInteger, default=0, comment="이 금액이 속한 연도")
    period_type: Mapped[str] = mapped_column(String(10), comment="MONTH | QUARTER | YEAR | CUSTOM")
    period: Mapped[int] = mapped_column(
        SmallInteger, default=0, comment="MONTH:1~12, QUARTER:1~4, YEAR:0, CUSTOM:0"
    )
    col_name: Mapped[str] = mapped_column(
        String(100), default="", comment='CUSTOM일 때만 그 열의 라벨, 나머지는 ""'
    )
    amount: Mapped[float] = mapped_column(Numeric(14, 2), default=0, comment="금액")
    # 추가 열(CUSTOM) 칸은 연구소가 뭘 적어 보낼지 모른다 — 금액일 수도, 사용률(0.825)일 수도,
    # "환율 반영" 같은 글자일 수도 있다. 숫자를 amount에만 담으면 Numeric(14,2)가 소수 2자리에서
    # 깎고(0.825 → 0.83) 글자는 담을 자리가 없어서, 원문은 value에 글자 그대로 두고 어느 쪽인지를
    # data_type으로 박아 둔다. 타입 판정(숫자로 읽히는가)은 쓰는 쪽 한 곳(services/extra_rows.
    # classify_extra_value)에서만 하고, 읽는 쪽은 저장된 data_type을 믿고 분기만 한다 — 숫자면
    # 계산에 쓰고 글자면 그대로 그린다. 검증 대상 기간 행(MONTH·QUARTER·YEAR)은 지금처럼 amount가
    # 참값이고 value는 NULL이다(이 컬럼이 생기기 전 저장분도 같다).
    data_type: Mapped[str] = mapped_column(
        String(10), default="number", server_default=text("'number'"),
        comment="number | text — 읽는 쪽 분기 기준. CUSTOM 칸만 text가 될 수 있다",
    )
    value: Mapped[str | None] = mapped_column(
        String(500), comment='CUSTOM 칸의 원문("0.825" · "환율 반영"). NULL이면 amount가 참값(월·분기·연간 행과 과거 저장분)'
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), comment="마지막 갱신 시각"
    )
    updated_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), comment="마지막으로 수정한 사용자 (users.id)")


class Upload(Base):
    """업로드 이력 (계정×행×기준월별로 받은 파일명·시각).

    기준월(yyyymm)이 키다 — 비용(cost_entries) · 증감사유 · 외주용역과 같은 축이다. 자리
    이름(cur|prev|prior|plan)은 저장하지 않고 읽을 때 달로 정한다: 자리는 보는 달에 따라 달라지는
    값이라(9월에 올린 파일이 11월 화면에서도 cur이다) 저장 키로 쓰면 같은 행이 아무 달에나
    "이번에 받은 파일"로 보인다."""

    __tablename__ = "uploads"
    __table_args__ = (
        # 읽기 핫패스 인덱스(마이그레이션 f2b7c9d14e08 · a7c4e0f21d58). PK 말고 인덱스가 없었다 —
        # 지울 일 없이 계속 쌓이는 이력 테이블이라, (scope_key, yyyymm)별 최신 1건을 뽑는
        # DISTINCT ON 쿼리가 쌓인 만큼 정렬 비용을 그대로 떠안았다.
        Index(
            "ix_uploads_account_scope_month_recent",
            "account_key", "scope_key", "yyyymm", "uploaded_at",
        ),
        {"comment": "계정×행×기준월별 업로드 이력. 19개 계정이 공유."},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    account_key: Mapped[str] = mapped_column(String(32), ForeignKey("accounts.key"), comment="accounts.key")
    scope_key: Mapped[str] = mapped_column(String(40), comment="계정 안에서의 행 단위 식별자")
    # 달이 없는 자료(경영계획)는 NULL이고, 그때는 version이 그 해의 차수(P02)를 가리킨다.
    # 여기만 nullable인 이유: 정수에는 "빈 문자열"에 해당하는 자리가 없다. 0을 센티넬로 쓰면
    # CHECK(월 1~12)와 싸우고, 날짜순 정렬에서 맨 앞에 끼어든다. 이 칼럼은 UNIQUE 제약에
    # 들어가지 않고(ix_uploads_account_scope_month_recent 인덱스에만 쓴다) ON CONFLICT 대상도
    # 아니라서, NULL을 서로 다른 값으로 보는 Postgres 성질이 중복 삽입을 낼 자리가 없다.
    yyyymm: Mapped[int | None] = mapped_column(
        Integer, comment="이 파일이 속한 기준연월 YYYYMM 6자리 정수. 경영계획처럼 달이 없는 자료는 NULL"
    )
    # 같은 달에 **몇 번째로 받은 파일인지**. 경영계획이 차수를 P00·P01·P02로 관리하는 것과 같은
    # 관례다 — 연구소가 같은 달에 두 번 보내면 v1 · v2로 남아 "무엇을 받아 지금 숫자가 됐나"를
    # 되짚을 수 있다 — 최신 파일명만 남기면 그 전 파일은 자리를 잃는다.
    version: Mapped[str] = mapped_column(String(10), comment="그 기준월의 차수(v1 · v2 …). 경영계획은 P02 같은 계획 차수")
    filename: Mapped[str] = mapped_column(String(255), comment="업로드한 원본 파일명")
    s3_key: Mapped[str | None] = mapped_column(
        String(512), comment="원본 파일이 보관된 S3 객체 키. S3 미설정이거나 업로드 실패 시 NULL(파일명·파싱 결과만 남음)"
    )
    uploaded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), comment="업로드 시각"
    )
    uploaded_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), comment="업로드한 사용자 (users.id)")


class Note(Base):
    """증감분석 비고(사유) 메모."""

    __tablename__ = "notes"
    __table_args__ = (
        UniqueConstraint("account_key", "base_version", "period", "scope", "category_key"),
        {"comment": "증감분석 화면의 비고(사유) 메모. 19개 계정이 공유."},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    account_key: Mapped[str] = mapped_column(String(32), ForeignKey("accounts.key"), comment="accounts.key")
    base_version: Mapped[str] = mapped_column(String(10), comment="비교 기준: prev | prior | plan")
    period: Mapped[str] = mapped_column(String(4), comment="기간: y(연간) | q1~q4(분기) | m1~m12(월)")
    scope: Mapped[str] = mapped_column(String(20), comment='"ALL"(전체) 또는 특정 행 scope_key')
    category_key: Mapped[str] = mapped_column(String(40), comment="비용항목 키")
    note_text: Mapped[str] = mapped_column(Text, comment="증감 사유 텍스트")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), comment="최초 작성 시각"
    )
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), comment="최초 작성한 사용자 (users.id)")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), comment="마지막 갱신 시각"
    )
    updated_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), comment="마지막으로 수정한 사용자 (users.id)")


class ExtraCol(Base):
    """편성 그리드에 추가한 열(행×열 교차점에 숫자가 들어가는, 화면에 실제로 보이는 열).

    열 자체를 행으로 갖는 레지스트리다. 이 테이블이 없으면 같은 col_name을 가진
    cost_entry_details(period_type="CUSTOM") 칸들의 집합이 곧 "그 열"이어서, 열 단위 속성
    (파생 여부·계산식)을 걸 자리가 없다.

    원시 열(is_derived=False)의 칸 값은 cost_entry_details에 저장되고 여기는
    존재·이름만 관리한다. 파생 열(is_derived=True)은 칸 값을 저장하지 않고 formula로 매번 계산한다.
    label 자체가 열 식별자라 이름 변경은 지원하지 않는다(지우고 새 이름으로 다시 만들면 된다)."""

    __tablename__ = "extra_cols"
    __table_args__ = (
        UniqueConstraint("account_key", "scope_key", "version", "yyyymm", "label"),
        CheckConstraint("version IN ('forecast', 'actual')", name="ck_extra_cols_version"),
        CheckConstraint(YYYYMM_CHECK, name="ck_extra_cols_yyyymm_format"),
        CheckConstraint("fmt IN ('raw', 'pct_ratio', 'pct_plain')", name="ck_extra_cols_fmt"),
        {"comment": "편성 그리드 추가 열(존재·이름·파생 여부). 원시 열의 칸 값은 cost_entry_details 참조."},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    account_key: Mapped[str] = mapped_column(String(32), ForeignKey("accounts.key"), comment="accounts.key")
    scope_key: Mapped[str] = mapped_column(String(40), comment="계정 안에서의 행 단위 식별자 (해외연구소는 연구소 pk)")
    version: Mapped[str] = mapped_column(String(10), comment="forecast(속보) | actual(실적)")
    yyyymm: Mapped[int] = mapped_column(Integer, comment="편성 기준 연월 YYYYMM 6자리 정수 (예: 202609)")
    label: Mapped[str] = mapped_column(String(100), comment="사용자가 입력한 열 이름. 이 값 자체가 열 식별자")
    is_derived: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default=text("false"),
        comment="True면 월을 묶어 계산한 파생 열(집계 전용). 칸 값을 저장하지 않고 formula로 매번 계산",
    )
    formula: Mapped[dict | None] = mapped_column(
        JSONB,
        comment='파생 열의 계산식 {"op":"sum_months","months":[7,8,9]}. 원시 열은 NULL',
    )
    # 값이 아니라 **그리는 방법**이다. 양식 밖 열에는 비율이 연구소마다 다른 모양으로 오는데
    # ("0.825" · "82.5"), 값만 보고는 어느 쪽인지 알 수 없어 사람이 열마다 한 번 골라 둔다.
    # 글자 값은 어떤 형식이든 원문 그대로 그린다(형식은 숫자 칸에만 걸린다).
    fmt: Mapped[str] = mapped_column(
        String(16),
        default="raw",
        server_default=text("'raw'"),
        comment="raw(그대로) | pct_ratio(0.825→82.5%) | pct_plain(82.5→82.5%)",
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), comment="열 추가 시각"
    )
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), comment="열을 추가한 사용자 (users.id)")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), comment="마지막 갱신 시각"
    )
    updated_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), comment="마지막으로 수정한 사용자 (users.id)")
