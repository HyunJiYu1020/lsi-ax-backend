from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    false,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base
from app.shared.models.common import (
    PLAN_VERSION_CODE_CHECK,
    PLAN_YYYYMM_CHECK,
    SCENARIO_CODE_CHECK,
    SCENARIO_ORIGIN,
    VERSION_CODE_COMMENT,
    YYYYMM_CHECK,
    scenario_fk,
)

# 인력 · 임금인상률 차수 — 시나리오(SV01 … SV99)와 같은 두 자리 모양.
HR_VERSION_CODE_CHECK = "version_code ~ '^V(0[1-9]|[1-9][0-9])$'"

# 증감사유 회신 · 외주용역 행의 버전 종류. 경영계획 행은 시나리오가 없어 늘 원본(ORG)이다.
UPLOAD_VERSION_TYPE_CHECK = "version_type IN ('forecast', 'actual', 'plan')"
PLAN_ORIGIN_CHECK = "version_type <> 'plan' OR scenario_code = 'ORG'"

# 해외연구소 기준정보(연구소 · CP 계약)의 월별 이력 키. 값은 "이 값이 적용되기 시작한 편성 기준연월"이고,
# 어떤 달을 조회하면 yyyymm이 그 달 이하인 가장 최근 값을 쓴다. 0은 "처음부터"(이력이 생기기 전 값).
REF_EPOCH = 0
REF_YYYYMM_CHECK = f"yyyymm = 0 OR ({YYYYMM_CHECK})"
REF_YYYYMM_COMMENT = "적용 시작 연월: 다음 변경 전까지 적용. 0 = 처음부터"


class OverseasLab(Base):
    """연구소·파트의 식별 정보만 둔다(속성은 overseas_lab_revisions에 달마다).
    공용 테이블의 scope_key가 이 pk를 가리키지만 FK로 못 걸어 애플리케이션이 검증한다."""

    __tablename__ = "overseas_labs"
    __table_args__ = {
        "comment": "연구소: 해외연구소·파트 목록"
    }

    id: Mapped[int] = mapped_column(primary_key=True, comment="고유번호: 자동 증가 번호")
    pk: Mapped[str] = mapped_column(
        String(20), unique=True, comment="식별 코드: 연구소:파트 (예: SARC:CPU). 파트 없는 연구소는 연구소 코드"
    )
    lab_code: Mapped[str] = mapped_column(
        String(10), comment="연구소 코드 (예: SARC)"
    )
    part_code: Mapped[str | None] = mapped_column(String(10), comment="파트 코드 (예: CPU, GPU, TOTAL). 파트 없는 연구소는 빈칸")


class OverseasLabRevision(Base):
    """연구소·파트 속성의 월별 값. 어떤 달은 yyyymm이 그 달 이하인 가장 최근 행을 쓴다(없으면 없던 연구소,
    같은 달 재저장은 덮어씀, 0 = 처음부터). 파트명(name)만 파트마다 다르고 나머지는 파트 전부 같은 값이다."""

    __tablename__ = "overseas_lab_revisions"
    __table_args__ = (
        UniqueConstraint("lab_pk", "yyyymm", name="uq_overseas_lab_revisions_key"),
        CheckConstraint(REF_YYYYMM_CHECK, name="ck_overseas_lab_revisions_yyyymm"),
        {
            "comment": "연구소 정보 이력: 연구소의 월별 이름, 통화, 사용 여부 등"
        },
    )

    id: Mapped[int] = mapped_column(primary_key=True, comment="고유번호: 자동 증가 번호")
    lab_pk: Mapped[str] = mapped_column(
        String(20), ForeignKey("overseas_labs.pk", ondelete="CASCADE"),
        comment="연구소·파트: overseas_labs의 식별 코드 (예: SARC:CPU)",
    )
    yyyymm: Mapped[int] = mapped_column(Integer, comment=REF_YYYYMM_COMMENT)
    lab_name: Mapped[str] = mapped_column(String(50), comment="연구소명 (예: SARC+ACL)")
    name: Mapped[str] = mapped_column(String(50), comment="파트명 (예: CPU). 파트 없는 연구소는 연구소명과 동일")
    currency: Mapped[str] = mapped_column(String(3), comment="현지 통화 (예: USD)")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, comment="사용 여부: false = 화면 숨김, 데이터 유지")
    sort_order: Mapped[int] = mapped_column(SmallInteger, default=0, comment="표시 순서")
    memo: Mapped[str] = mapped_column(Text, default="", server_default="", comment="메모")
    is_deleted: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false(), comment="삭제 여부: true = 적용 시작 연월부터 삭제")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), comment="등록 시각")


class OverseasCategoryRevision(Base):
    """비용 계정의 상위 계정 · 순서의 월별 값(overseas_lab_revisions와 같은 규칙, 0 = 처음부터).
    바꾸면 편성 중인 달부터 적용되고 지난 달 계층 · 소계는 그대로다. 이름 등은 공통코드에 있다."""

    __tablename__ = "overseas_category_revisions"
    __table_args__ = (
        UniqueConstraint("code", "yyyymm", name="uq_overseas_category_revisions_key"),
        CheckConstraint(REF_YYYYMM_CHECK, name="ck_overseas_category_revisions_yyyymm"),
        {
            "comment": "비용항목 계층 이력: 비용항목의 월별 상위 항목과 순서"
        },
    )

    id: Mapped[int] = mapped_column(primary_key=True, comment="고유번호: 자동 증가 번호")
    code: Mapped[str] = mapped_column(
        String(40), comment="비용항목: 공통코드 OVERSEAS_CATEGORY의 코드"
    )
    yyyymm: Mapped[int] = mapped_column(Integer, comment=REF_YYYYMM_COMMENT)
    parent_code: Mapped[str | None] = mapped_column(
        String(40), comment="상위 비용항목: 빈칸은 최상위"
    )
    sort_order: Mapped[int] = mapped_column(SmallInteger, default=0, comment="표시 순서")
    is_removed: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=false(), comment="삭제 여부: true = 적용 시작 연월부터 제외. 이전 월은 유지"
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), comment="등록 시각")


class OverseasCategorySetting(Base):
    """비용 계정별 1Q~4Q · 연간 집계 방식 — 월 합(sum)인가 월 평균(avg)인가. 모든 달 공통이고, 행이 없는 계정은 합이다.
    표(비용 · 집계 · 시나리오)와 업로드 검사(기간 합 불일치 · [계산값으로 반영])가 같이 쓴다."""

    __tablename__ = "overseas_category_settings"
    __table_args__ = (
        CheckConstraint("period_agg IN ('sum', 'avg')", name="ck_overseas_category_settings_period_agg"),
        {"comment": "비용항목 집계 방식: 비용항목별 분기·연간 계산 방식"},
    )

    code: Mapped[str] = mapped_column(
        String(40), primary_key=True, comment="비용항목: 공통코드 OVERSEAS_CATEGORY의 코드"
    )
    period_agg: Mapped[str] = mapped_column(
        String(3), default="sum", server_default="sum", comment="집계 방식: sum = 월 합계, avg = 월평균(값이 있는 달만)"
    )


class OverseasLabSheet(Base):
    """연구소(lab_code)별 워크북 시트 구성. 시트 수가 연구소마다 달라 행으로 둔다."""

    __tablename__ = "overseas_lab_sheets"
    __table_args__ = (
        UniqueConstraint("lab_code", "sheet_key"),
        {"comment": "연구소별 시트: 연구소별 사용 시트 목록"},
    )

    id: Mapped[int] = mapped_column(primary_key=True, comment="고유번호: 자동 증가 번호")
    lab_code: Mapped[str] = mapped_column(String(10), comment="연구소 코드: 파트 없이 연구소 단위 (예: SARC)")
    sheet_key: Mapped[str] = mapped_column(
        String(20), comment="시트 종류: cost = 비용, variance = 증감분석, vendor = 외주용역"
    )
    sheet_order: Mapped[int] = mapped_column(SmallInteger, default=0, comment="표시 순서")


class OverseasReasonRow(Base):
    """증감사유 업로드 — 연구소×버전×비용항목×구간(y | m) 하나당 1행(upsert). lab_code는 파트 없는 연구소 코드.
    경영계획 회신은 version_type='plan', yyyymm = 계획 연도*100+1, version_code = 차수로 담는다."""

    __tablename__ = "overseas_reason_rows"
    __table_args__ = (
        UniqueConstraint(
            "lab_code", "yyyymm", "version_type", "version_code", "category_key", "block", "scenario_code",
            name="uq_overseas_reason_rows_key",
        ),
        CheckConstraint(YYYYMM_CHECK, name="ck_overseas_reason_rows_yyyymm_format"),
        CheckConstraint(SCENARIO_CODE_CHECK, name="ck_overseas_reason_rows_scenario_code"),
        CheckConstraint(UPLOAD_VERSION_TYPE_CHECK, name="ck_overseas_reason_rows_version_type"),
        CheckConstraint(PLAN_VERSION_CODE_CHECK, name="ck_overseas_reason_rows_version_code"),
        CheckConstraint(PLAN_YYYYMM_CHECK, name="ck_overseas_reason_rows_plan_yyyymm"),
        CheckConstraint(PLAN_ORIGIN_CHECK, name="ck_overseas_reason_rows_plan_origin"),
        scenario_fk("overseas_reason_rows"),
        {"comment": "연구소 증감사유: 연구소가 제출한 증감분석 금액과 사유"},
    )

    id: Mapped[int] = mapped_column(primary_key=True, comment="고유번호: 자동 증가 번호")
    lab_code: Mapped[str] = mapped_column(String(10), comment="연구소 코드: 파트 없이 연구소 단위 (예: SARC)")
    version_type: Mapped[str] = mapped_column(String(10), comment="버전 구분: forecast = 속보, actual = 실적, plan = 경영계획")
    version_code: Mapped[str] = mapped_column(
        String(4), default="", server_default=text("''"), comment=VERSION_CODE_COMMENT
    )
    # 어느 달 회신인지 — 없으면 읽는 쪽이 월을 짐작하게 된다. 비용(cost_entries.yyyymm)과 같은 기준.
    # 기본값을 두지 않는다(값이 없으면 호출부가 400으로 멈춘다).
    yyyymm: Mapped[int] = mapped_column(
        Integer,
        comment="기준연월: 경영계획은 계획 연도의 1월 (2027년 계획 = 202701)",
    )
    category_key: Mapped[str] = mapped_column(String(40), comment="비용항목 (예: travel)")
    block: Mapped[str] = mapped_column(String(1), comment="표 구분: y = 연간 표, m = 월 표")
    mon_label: Mapped[str] = mapped_column(String(10), default="", comment="월 표 이름: 파일 원문")
    plan_value: Mapped[float] = mapped_column(Numeric(14, 2), default=0, comment="경영계획 금액")
    prev_value: Mapped[float] = mapped_column(Numeric(14, 2), default=0, comment="전기 금액")
    cur_value: Mapped[float] = mapped_column(Numeric(14, 2), default=0, comment="당기 금액")
    diff_plan: Mapped[float] = mapped_column(Numeric(14, 2), default=0, comment="경영계획 대비 증감: 당기 - 경영계획")
    diff_prev: Mapped[float] = mapped_column(Numeric(14, 2), default=0, comment="전기 대비 증감: 당기 - 전기")
    remark_plan: Mapped[str] = mapped_column(String(500), default="", comment="경영계획 대비 사유")
    remark_prev: Mapped[str] = mapped_column(String(500), default="", comment="전기 대비 사유")
    prev_label: Mapped[str] = mapped_column(String(20), default="", comment="전기 열 이름: 파일 원문 (예: M2608A)")
    cur_label: Mapped[str] = mapped_column(String(20), default="", comment="당기 열 이름: 파일 원문 (예: M2609A)")
    source_file: Mapped[str] = mapped_column(String(255), default="", comment="파일명: 업로드한 원본 파일")
    extra: Mapped[dict] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb"),
        comment="추가 열 값: 양식 추가 열의 값 (JSON)",
    )
    # 어느 시나리오의 행인가 — cost_scenarios 한 줄을 (account_key, yyyymm, version_type, scenario_code)로 가리킨다(FK).
    # 읽을 때 기본은 원본만이다(app/db/session.py). 시나리오는 services/scenarios.py만 다룬다.
    account_key: Mapped[str] = mapped_column(
        String(32), default="overseas", server_default=text("'overseas'"),
        comment="비용계정: accounts의 계정 코드 (예: overseas = 해외연구소)",
    )
    scenario_code: Mapped[str] = mapped_column(
        String(10), default=SCENARIO_ORIGIN, server_default=text("'ORG'"),
        comment="시나리오: ORG = 원본, SV01부터 = 시나리오",
    )
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), comment="업로드 시각")


# "처음부터" — CP 계약 이력이 생기기 전부터 쓰던 세트를 가리키는 yyyymm(연구소 이력과 같은 관례).
CP_EPOCH = REF_EPOCH


class OverseasCpRow(Base):
    """CP 계약 업로드 — POC 헤더 값을 각 직급 행에 반복 저장하는 flat 방식, (연도 × 적용 시점)당 POC+직급 1행.
    분기 정산액은 조회 때 계산되므로 시점별 스냅샷으로 둬야 지난 버전이 소급해서 바뀌지 않는다 —
    yyyymm이 그 버전 시점 이하인 가장 최근 세트를 통째로 쓰고, 같은 달에 다시 올리면 덮는다."""

    __tablename__ = "overseas_cp_rows"
    __table_args__ = (
        UniqueConstraint("year", "yyyymm", "poc_type", "poc_proj", "title", name="uq_overseas_cp_rows_key"),
        CheckConstraint(REF_YYYYMM_CHECK, name="ck_overseas_cp_rows_yyyymm"),
        {
            "comment": "CP 계약: CP 계약의 과제·직급별 인원과 금액"
        },
    )

    id: Mapped[int] = mapped_column(primary_key=True, comment="고유번호: 자동 증가 번호")
    year: Mapped[str] = mapped_column(String(4), comment="계약 연도")
    yyyymm: Mapped[int] = mapped_column(Integer, default=REF_EPOCH, comment=REF_YYYYMM_COMMENT)
    poc_type: Mapped[str] = mapped_column(String(40), default="", comment="POC 구분: Type")
    poc_proj: Mapped[str] = mapped_column(String(100), default="", comment="프로젝트명: Projects")
    poc_desc: Mapped[str] = mapped_column(String(500), default="", comment="POC 설명: POC Description")
    title: Mapped[str] = mapped_column(String(100), comment="직급: Job Title")
    dedicated: Mapped[float] = mapped_column(Numeric(10, 2), default=0, comment="전담 인원: Dedicated")
    common: Mapped[float] = mapped_column(Numeric(10, 2), default=0, comment="공통 인원: Common")
    man_month: Mapped[float] = mapped_column(Numeric(10, 2), default=0, comment="투입 인월: Man-month")
    cost_year: Mapped[float] = mapped_column(Numeric(14, 2), default=0, comment="연간 비용($): Cost Year")
    poc_cost_sum: Mapped[float] = mapped_column(Numeric(14, 2), default=0, comment="POC 비용 합계($): 같은 POC는 동일 값")
    poc_mm_sum: Mapped[float] = mapped_column(Numeric(10, 2), default=0, comment="POC 인월 합계: 같은 POC는 동일 값")
    poc_direct: Mapped[float] = mapped_column(Numeric(14, 2), default=0, comment="POC 직접비($): Direct R&D. 같은 POC는 동일 값")
    poc_ovh: Mapped[float] = mapped_column(Numeric(14, 2), default=0, comment="POC 간접비($): Overhead. 같은 POC는 동일 값")
    poc_total: Mapped[float] = mapped_column(Numeric(14, 2), default=0, comment="POC 총액($): 같은 POC는 동일 값")
    overhead_pct: Mapped[float | None] = mapped_column(
        Numeric(6, 2),
        nullable=True,
        comment="간접비 비율(%): 빈칸은 계약서에 비율 없음. 파일의 간접비 사용",
    )
    source_file: Mapped[str] = mapped_column(String(255), default="", comment="파일명: 업로드한 원본 파일")
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), comment="업로드 시각")


class OverseasCpRate(Base):
    """CP 계약 ① 인건비 단가표 — 직급(CLs)별 Labor Cost와 P/M. Cost Year의 재료라
    overseas_cp_rows와 같은 yyyymm 스냅샷으로 같이 바꾼다."""

    __tablename__ = "overseas_cp_rates"
    __table_args__ = (
        UniqueConstraint("year", "yyyymm", "cl", name="uq_overseas_cp_rates_key"),
        CheckConstraint(REF_YYYYMM_CHECK, name="ck_overseas_cp_rates_yyyymm"),
        {"comment": "CP 인건비 단가: CP 계약의 직급별 인건비 단가표"},
    )

    id: Mapped[int] = mapped_column(primary_key=True, comment="고유번호: 자동 증가 번호")
    year: Mapped[str] = mapped_column(String(4), comment="계약 연도")
    yyyymm: Mapped[int] = mapped_column(Integer, comment=REF_YYYYMM_COMMENT)
    row_no: Mapped[int] = mapped_column(SmallInteger, comment="줄 순서: 계약서 표의 순서")
    cl: Mapped[str] = mapped_column(String(40), comment="직급: CLs")
    labor_cost: Mapped[float] = mapped_column(Numeric(14, 2), default=0, comment="인건비 단가($): 1 P/M당 금액")
    pm: Mapped[float] = mapped_column(Numeric(10, 2), default=0, comment="P/M: 투입 인월")
    labor: Mapped[float] = mapped_column(Numeric(14, 2), default=0, comment="인건비($): 단가 × P/M")
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), comment="업로드 시각")


class OverseasVendorRow(Base):
    """외주용역 업로드 — 연구소×버전×행 하나당 1건, 월 금액은 overseas_vendor_row_details(마스터-디테일).
    lab_code는 파트 없는 연구소 코드. 행 수가 매번 달라 연구소×버전 단위 전체 교체로 저장한다.
    경영계획은 version_type='plan', yyyymm = 계획 연도*100+1, version_code = 차수(교체도 차수 단위)."""

    __tablename__ = "overseas_vendor_rows"
    __table_args__ = (
        UniqueConstraint(
            "lab_code", "yyyymm", "version_type", "version_code", "row_no", "scenario_code", name="uq_overseas_vendor_rows_key"
        ),
        CheckConstraint(YYYYMM_CHECK, name="ck_overseas_vendor_rows_yyyymm_format"),
        CheckConstraint(SCENARIO_CODE_CHECK, name="ck_overseas_vendor_rows_scenario_code"),
        CheckConstraint(UPLOAD_VERSION_TYPE_CHECK, name="ck_overseas_vendor_rows_version_type"),
        CheckConstraint(PLAN_VERSION_CODE_CHECK, name="ck_overseas_vendor_rows_version_code"),
        CheckConstraint(PLAN_YYYYMM_CHECK, name="ck_overseas_vendor_rows_plan_yyyymm"),
        CheckConstraint(PLAN_ORIGIN_CHECK, name="ck_overseas_vendor_rows_plan_origin"),
        scenario_fk("overseas_vendor_rows"),
        {"comment": "외주용역: 연구소가 제출한 외주용역 목록"},
    )

    id: Mapped[int] = mapped_column(primary_key=True, comment="고유번호: 자동 증가 번호")
    lab_code: Mapped[str] = mapped_column(String(10), comment="연구소 코드: 파트 없이 연구소 단위 (예: SARC)")
    version_type: Mapped[str] = mapped_column(String(10), comment="버전 구분: forecast = 속보, actual = 실적, plan = 경영계획")
    version_code: Mapped[str] = mapped_column(
        String(4), default="", server_default=text("''"), comment=VERSION_CODE_COMMENT
    )
    # OverseasReasonRow.yyyymm과 같은 이유로 둔 컬럼이다(기본값 없음).
    yyyymm: Mapped[int] = mapped_column(
        Integer,
        comment="기준연월: 경영계획은 계획 연도의 1월 (2027년 계획 = 202701)",
    )
    row_no: Mapped[int] = mapped_column(SmallInteger, comment="줄 순서: 파일 내 순서")
    category: Mapped[str] = mapped_column(String(50), default="", comment="용역 구분: Category")
    project: Mapped[str] = mapped_column(String(100), default="", comment="과제명: Project name")
    company: Mapped[str] = mapped_column(String(100), default="", comment="업체·기관명: Company/Institution")
    description: Mapped[str] = mapped_column(String(500), default="", comment="내용·목적: Description/Purpose")
    source_file: Mapped[str] = mapped_column(String(255), default="", comment="파일명: 업로드한 원본 파일")
    extra: Mapped[dict] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb"),
        comment="추가 열 값: 양식 추가 열의 값 (JSON)",
    )
    # 어느 시나리오의 행인가 — cost_scenarios 한 줄을 (account_key, yyyymm, version_type, scenario_code)로 가리킨다(FK).
    # 읽을 때 기본은 원본만이다(app/db/session.py). 시나리오는 services/scenarios.py만 다룬다.
    account_key: Mapped[str] = mapped_column(
        String(32), default="overseas", server_default=text("'overseas'"),
        comment="비용계정: accounts의 계정 코드 (예: overseas = 해외연구소)",
    )
    scenario_code: Mapped[str] = mapped_column(
        String(10), default=SCENARIO_ORIGIN, server_default=text("'ORG'"),
        comment="시나리오: ORG = 원본, SV01부터 = 시나리오",
    )
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), comment="업로드 시각")


class OverseasVendorRowDetail(Base):
    """외주용역 행의 월별 금액(월 1행). 월 금액만 받으므로 period_type 구분이 없다."""

    __tablename__ = "overseas_vendor_row_details"
    __table_args__ = (
        UniqueConstraint("vendor_row_id", "year", "month", name="uq_overseas_vendor_row_details_key"),
        CheckConstraint("month BETWEEN 1 AND 12", name="ck_overseas_vendor_row_details_month"),
        {"comment": "외주용역 금액: 외주용역 건별 월 금액"},
    )

    id: Mapped[int] = mapped_column(primary_key=True, comment="고유번호: 자동 증가 번호")
    vendor_row_id: Mapped[int] = mapped_column(
        ForeignKey("overseas_vendor_rows.id", ondelete="CASCADE"), comment="외주용역 번호: overseas_vendor_rows.id. 외주용역 삭제 시 함께 삭제"
    )
    year: Mapped[int] = mapped_column(SmallInteger, comment="금액 연도")
    month: Mapped[int] = mapped_column(SmallInteger, comment="금액 월: 1~12")
    amount: Mapped[float] = mapped_column(Numeric(14, 2), default=0, comment="금액($)")


class OverseasActualFirstRow(Base):
    """실적 1차 분석(ERP 약식) — 연구소 하나의 그 달 총액 한 줄. cost_entries에 넣으면 2차가 덮어써
    1차 → 2차 변동을 못 보여서 따로 둔다. 금액은 현지통화(환차를 현지→$ / $→원으로 가르려고),
    usd_amount는 ERP가 준 경우만 채운다. 누계(YTD)는 월 합으로 내므로 저장하지 않는다."""

    __tablename__ = "overseas_actual_first_rows"
    __table_args__ = (
        UniqueConstraint("yyyymm", "lab_code", name="uq_overseas_actual_first_rows_key"),
        CheckConstraint(YYYYMM_CHECK, name="ck_overseas_actual_first_rows_yyyymm_format"),
        {
            "comment": "실적 1차 금액: 연구소별 1차 실적 총액과 사유 (ERP 약식 파일)"
        },
    )

    id: Mapped[int] = mapped_column(primary_key=True, comment="고유번호: 자동 증가 번호")
    yyyymm: Mapped[int] = mapped_column(Integer, comment="실적 연월 (예: 202609)")
    lab_code: Mapped[str] = mapped_column(
        String(10), comment="연구소 코드: 파트 없이 연구소 단위 (예: SARC)"
    )
    local_amount: Mapped[float] = mapped_column(
        Numeric(18, 2), default=0, comment="현지통화 금액: 해당 월 연구소 총액"
    )
    usd_amount: Mapped[float | None] = mapped_column(
        Numeric(18, 2), comment="달러 금액(K$): ERP 수신 값. 빈칸은 환율로 계산"
    )
    reason_text: Mapped[str] = mapped_column(
        Text, default="", comment="1차 사유"
    )
    source_file: Mapped[str] = mapped_column(String(255), default="", comment="파일명: 업로드한 원본 파일")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), comment="등록 시각")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), comment="수정 시각"
    )




class OverseasCostHeader(Base):
    """연구소가 보낸 비용 시트의 기간 열 머리글 원문 — 취합 › 비용 표가 파일과 같은 머리글을 보이게.
    여러 연구소를 합친 집계·증감분석 표에는 쓰지 않는다. lab_pk는 파트까지 포함한 키,
    업로드 한 번이 그 시트의 머리글 전체를 교체한다(열별 upsert면 지난 열이 남는다).
    """

    __tablename__ = "overseas_cost_headers"
    __table_args__ = (
        UniqueConstraint("lab_pk", "version_type", "yyyymm", "col_key", name="uq_overseas_cost_headers_key"),
        CheckConstraint("version_type IN ('forecast', 'actual')", name="ck_overseas_cost_headers_version_type"),
        CheckConstraint(YYYYMM_CHECK, name="ck_overseas_cost_headers_yyyymm_format"),
        CheckConstraint(r"col_key ~ '^(m[1-9][0-9]?|q[1-4]|y)$'", name="ck_overseas_cost_headers_col_key"),
        {
            "comment": "비용 시트 열 이름: 연구소 비용 파일의 월·분기·연간 열 이름"
        },
    )

    id: Mapped[int] = mapped_column(primary_key=True, comment="고유번호: 자동 증가 번호")
    lab_pk: Mapped[str] = mapped_column(
        String(20), comment="연구소·파트: overseas_labs의 식별 코드 (예: SARC:CPU)"
    )
    version_type: Mapped[str] = mapped_column(String(10), comment="버전 구분: forecast = 속보, actual = 실적")
    yyyymm: Mapped[int] = mapped_column(
        Integer, comment="기준연월: 자료의 기준 연월 (예: 202609)"
    )
    col_key: Mapped[str] = mapped_column(
        String(10),
        comment="열 위치: m1~m12 = 월, q1~q4 = 분기, y = 연간",
    )
    label: Mapped[str] = mapped_column(String(100), comment="열 이름: 파일 원문 (예: '26.1월 실적)")
    source_file: Mapped[str] = mapped_column(String(255), default="", comment="파일명: 업로드한 원본 파일")
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), comment="업로드 시각")


class OverseasLabHrMetric(Base):
    """연구소별 임금인상률 · 인력 기준값. 모양이 같아 한 테이블에 두고 category로 가른다.
    버전 하나 = (category, year, version_code)가 같은 행 묶음(헤더 테이블 없음). 버전코드는 차수(V01 …),
    구분 · 연도마다 따로 세고 해가 바뀌면 V01부터 다시 시작한다."""

    __tablename__ = "overseas_lab_hr_metrics"
    __table_args__ = (
        UniqueConstraint("category", "year", "version_code", "lab_name", name="uq_overseas_lab_hr_metrics_key"),
        CheckConstraint(YYYYMM_CHECK, name="ck_overseas_lab_hr_metrics_yyyymm"),
        CheckConstraint(HR_VERSION_CODE_CHECK, name="ck_overseas_lab_hr_metrics_version_code"),
        {
            "comment": "임금인상률·인력: 연구소별 임금인상률과 인력 기준값"
        },
    )

    id: Mapped[int] = mapped_column(primary_key=True, comment="고유번호: 자동 증가 번호")
    year: Mapped[int] = mapped_column(SmallInteger, comment="기준 연도")
    yyyymm: Mapped[int] = mapped_column(
        Integer, comment="등록 연월: 참고용. 조회 조건 미사용"
    )
    category: Mapped[str] = mapped_column(
        String(20), comment="구분: wage_rate = 임금인상률(%), headcount = 인력(명)"
    )
    version_code: Mapped[str] = mapped_column(
        String(10), comment="버전 번호: V01, V02 … 구분·연도별 순번"
    )
    version_name: Mapped[str] = mapped_column(String(100), comment="버전 이름: 사용자 입력 이름")
    # 연구소 목록과 맞춰 보지 않는다 — 목록에 없는 단위로도 올라와서 코드로 묶으면 붙여넣기가 막힌다.
    lab_name: Mapped[str] = mapped_column(String(100), comment="연구소명: 엑셀 원문")
    sort_order: Mapped[int] = mapped_column(SmallInteger, default=0, comment="표시 순서")
    # 값 세 칸. 임금인상률은 % 숫자(3.5 = 3.5%), 인력은 명. 빈칸은 NULL(0과 달리 평균 · 합계에서 빠진다).
    prev_year: Mapped[float | None] = mapped_column(Numeric(18, 4), comment="전년 값")
    plan: Mapped[float | None] = mapped_column(Numeric(18, 4), comment="경영계획 값")
    cur_year: Mapped[float | None] = mapped_column(Numeric(18, 4), comment="올해 값")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), comment="등록 시각"
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), comment="수정 시각"
    )


class OverseasExtraSheet(Base):
    """[+ 시트 추가]로 만든 자유 양식 시트 — 머리글(columns)만 정한다. 올린 값은 원문 그대로 저장하고 계산에는 쓰지 않는다.
    만든 달(from_yyyymm)부터 붙고, 지우면 지운 달(to_yyyymm)부터 빠진다(지난달 양식 · 값은 그대로)."""

    __tablename__ = "overseas_extra_sheets"
    __table_args__ = (
        CheckConstraint("from_yyyymm / 100 BETWEEN 2000 AND 2999 AND from_yyyymm % 100 BETWEEN 1 AND 12",
                        name="ck_overseas_extra_sheets_from_yyyymm"),
        CheckConstraint("to_yyyymm IS NULL OR to_yyyymm > from_yyyymm", name="ck_overseas_extra_sheets_to_yyyymm"),
        {"comment": "추가 시트: 업로드 양식의 추가 시트 목록"},
    )

    id: Mapped[int] = mapped_column(primary_key=True, comment="고유번호: 자동 증가 번호")
    sheet_name: Mapped[str] = mapped_column(String(31), comment="시트 이름: 업로드 파일의 시트 인식 기준")
    columns: Mapped[list] = mapped_column(JSONB, default=list, comment="열 이름 목록")
    sort_order: Mapped[int] = mapped_column(SmallInteger, default=0, comment="표시 순서")
    from_yyyymm: Mapped[int] = mapped_column(Integer, comment="시작 연월: 양식 적용 시작 월")
    to_yyyymm: Mapped[int | None] = mapped_column(
        Integer, nullable=True, comment="종료 연월: 양식에서 제외되는 월. 빈칸은 계속 사용"
    )


class OverseasFormCol(Base):
    """시트 양식에서 월 열 오른쪽에 오는 열(시트마다 목록이 따로) — 처음부터 있던 열(fixed_key: 1Q · 2Q · 3Q · 4Q · 연간 ·
    비고)과 [+ 열 추가]로 붙인 열이 한 목록에서 순서를 정한다. 붙인 열 값은 비용이면 extra_cols, 증감분석 · 외주용역이면 그 행의 extra로 들어온다.
    만든 달부터 붙고 지운 달부터 빠진다(올린 값은 그대로)."""

    __tablename__ = "overseas_form_cols"
    __table_args__ = (
        CheckConstraint("from_yyyymm / 100 BETWEEN 2000 AND 2999 AND from_yyyymm % 100 BETWEEN 1 AND 12",
                        name="ck_overseas_form_cols_from_yyyymm"),
        CheckConstraint("to_yyyymm IS NULL OR to_yyyymm > from_yyyymm", name="ck_overseas_form_cols_to_yyyymm"),
        CheckConstraint("sheet IN ('cost', 'rsn', 'outs')", name="ck_overseas_form_cols_sheet"),
        CheckConstraint(
            "fixed_key IS NULL OR fixed_key IN ('q1', 'q2', 'q3', 'q4', 'y', 'memo')", name="ck_overseas_form_cols_fixed_key"
        ),
        {"comment": "업로드 양식 열: 업로드 양식의 분기·연간·비고 열과 추가 열"},
    )

    id: Mapped[int] = mapped_column(primary_key=True, comment="고유번호: 자동 증가 번호")
    sheet: Mapped[str] = mapped_column(
        String(10), default="cost", server_default=text("'cost'"),
        comment="대상 시트: cost = 비용, rsn = 증감분석, outs = 외주용역",
    )
    fixed_key: Mapped[str | None] = mapped_column(
        String(10), nullable=True,
        comment="기본 열 종류: q1~q4 = 분기, y = 연간, memo = 비고. 빈칸은 추가 열",
    )
    label: Mapped[str] = mapped_column(String(60), comment="열 이름: 업로드 파일의 열 인식 기준")
    sort_order: Mapped[int] = mapped_column(SmallInteger, default=0, comment="표시 순서")
    from_yyyymm: Mapped[int] = mapped_column(Integer, comment="시작 연월: 양식 적용 시작 월")
    to_yyyymm: Mapped[int | None] = mapped_column(
        Integer, nullable=True, comment="종료 연월: 양식에서 제외되는 월. 빈칸은 계속 사용"
    )


class OverseasOutsRow(Base):
    """외주용역 시트의 [+ 행 추가]로 양식 Total 줄 위에 미리 적어 두는 줄(양식 모양만 정한다, 월 금액은 연구소가 채운다).
    만든 달(from_yyyymm)부터 붙고, 지우면 지운 달(to_yyyymm)부터 빠진다."""

    __tablename__ = "overseas_outs_rows"
    __table_args__ = (
        CheckConstraint("from_yyyymm / 100 BETWEEN 2000 AND 2999 AND from_yyyymm % 100 BETWEEN 1 AND 12",
                        name="ck_overseas_outs_rows_from_yyyymm"),
        CheckConstraint("to_yyyymm IS NULL OR to_yyyymm > from_yyyymm", name="ck_overseas_outs_rows_to_yyyymm"),
        {"comment": "외주용역 양식 줄: 외주용역 양식의 사전 입력 줄. 금액은 연구소 입력"},
    )

    id: Mapped[int] = mapped_column(primary_key=True, comment="고유번호: 자동 증가 번호")
    category: Mapped[str] = mapped_column(String(100), default="", comment="용역 구분: Category")
    project: Mapped[str] = mapped_column(String(200), default="", comment="과제명: Project name")
    company: Mapped[str] = mapped_column(String(200), default="", comment="업체·기관명: Company/Institution")
    description: Mapped[str] = mapped_column(String(500), default="", comment="내용·목적: Description/Purpose")
    sort_order: Mapped[int] = mapped_column(SmallInteger, default=0, comment="표시 순서")
    from_yyyymm: Mapped[int] = mapped_column(Integer, comment="시작 연월: 양식 적용 시작 월")
    to_yyyymm: Mapped[int | None] = mapped_column(
        Integer, nullable=True, comment="종료 연월: 양식에서 제외되는 월. 빈칸은 계속 사용"
    )


class OverseasExtraSheetData(Base):
    """추가 시트에 연구소가 올린 값 — 시트 한 장을 원문 그대로(행 × 칸 문자열/숫자) 담는다.
    (시트, 연구소, 버전) 하나당 1건이고, 다시 올리면 통째로 바꾼다. 경영계획 자리는 외주용역과 같다
    (version_type=plan, yyyymm=계획 연도*100+1, version_code=차수)."""

    __tablename__ = "overseas_extra_sheet_data"
    __table_args__ = (
        UniqueConstraint("sheet_id", "lab_code", "version_type", "yyyymm", "version_code",
                         name="uq_overseas_extra_sheet_data_key"),
        CheckConstraint(YYYYMM_CHECK, name="ck_overseas_extra_sheet_data_yyyymm_format"),
        CheckConstraint(UPLOAD_VERSION_TYPE_CHECK, name="ck_overseas_extra_sheet_data_version_type"),
        CheckConstraint(PLAN_VERSION_CODE_CHECK, name="ck_overseas_extra_sheet_data_version_code"),
        CheckConstraint(PLAN_YYYYMM_CHECK, name="ck_overseas_extra_sheet_data_plan_yyyymm"),
        {"comment": "추가 시트 내용: 연구소가 제출한 추가 시트 내용"},
    )

    id: Mapped[int] = mapped_column(primary_key=True, comment="고유번호: 자동 증가 번호")
    sheet_id: Mapped[int] = mapped_column(
        ForeignKey("overseas_extra_sheets.id", ondelete="CASCADE"), comment="추가 시트 번호: overseas_extra_sheets.id. 시트 삭제 시 함께 삭제"
    )
    lab_code: Mapped[str] = mapped_column(String(10), comment="연구소 코드: 파트 없이 연구소 단위 (예: SARC)")
    version_type: Mapped[str] = mapped_column(String(10), comment="버전 구분: forecast = 속보, actual = 실적, plan = 경영계획")
    yyyymm: Mapped[int] = mapped_column(Integer, comment="기준연월: 경영계획은 계획 연도의 1월 (2027년 계획 = 202701)")
    version_code: Mapped[str] = mapped_column(
        String(4), default="", server_default=text("''"), comment=VERSION_CODE_COMMENT
    )
    grid: Mapped[list] = mapped_column(JSONB, default=list, comment="시트 내용: 엑셀 원문 (JSON). 첫 줄은 열 이름")
    source_file: Mapped[str] = mapped_column(String(255), default="", comment="파일명: 업로드한 원본 파일")
    uploaded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), comment="업로드 시각"
    )


class OverseasAggManual(Base):
    """집계 ①~④ 탭에 담당자가 직접 추가한 행 · 열. (버전, 집계표) 하나당 1건, [저장]마다 통째로 바꾼다.
    합계에는 들어가지 않는다 — 업로드 원본과 집계가 어긋나지 않게."""

    __tablename__ = "overseas_agg_manual"
    __table_args__ = (
        UniqueConstraint("yyyymm", "version_type", "version_code", "table_key", name="uq_overseas_agg_manual"),
        {"comment": "집계표 직접 입력: 담당자가 추가한 집계표 행·열. 합계 미포함"},
    )

    id: Mapped[int] = mapped_column(primary_key=True, comment="고유번호: 자동 증가 번호")
    yyyymm: Mapped[int] = mapped_column(Integer, comment="기준연월: 경영계획은 계획 연도의 1월 (2027년 계획 = 202701)")
    version_type: Mapped[str] = mapped_column(String(10), comment="버전 구분: forecast = 속보, actual = 실적, plan = 경영계획")
    version_code: Mapped[str] = mapped_column(String(10), default="", comment="경영계획 차수: P00, P01 … 속보·실적은 빈칸")
    table_key: Mapped[str] = mapped_column(String(16), comment="집계표 종류: 행·열을 추가한 집계표")
    payload: Mapped[dict] = mapped_column(JSONB, default=dict, comment="추가한 내용: 행, 열, 칸 값 (JSON)")
