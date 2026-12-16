"""전 계정 공용 테이블 — 테이블은 하나고 계정은 account_key 행으로 구분한다.

account_key는 기본값 없는 NOT NULL이다(기본값을 두면 새 계정이 'overseas'를 조용히 물려받는다).
text_translations만 전역 캐시라 account_key가 없다.
"""

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base
from app.shared.models.common import PLAN_VERSION_CODE_CHECK, PLAN_YYYYMM_CHECK, VERSION_CODE_COMMENT, YYYYMM_CHECK

class TextTranslation(Base):
    """증감사유 영문 원문 → 한국어 번역 캐시(원문 1건당 1행).

    같은 문장이 매번 같은 한국어로 보이도록 한 번 번역한 값을 계속 쓴다. 원문도 같이 보관하고,
    식별은 정규화한 원문 해시로 한다(줄바꿈·공백 차이로 같은 문장이 갈라지지 않게)."""

    __tablename__ = "text_translations"
    __table_args__ = {
        "comment": "번역 보관: 영문 증감사유의 번역 결과. 같은 문장 재사용"
    }

    id: Mapped[int] = mapped_column(primary_key=True, comment="고유번호: 자동 증가 번호")
    source_hash: Mapped[str] = mapped_column(
        String(64), unique=True, comment="원문 식별값: 같은 문장 검색용 값 (SHA-256)"
    )
    source_text: Mapped[str] = mapped_column(String(600), comment="영문 원문")
    ko_text: Mapped[str] = mapped_column(String(600), comment="한국어 번역")
    engine: Mapped[str] = mapped_column(
        String(40), default="", comment="번역한 AI 모델"
        )
    guide_hash: Mapped[str] = mapped_column(
        String(16), default="",
        comment="번역 지침 식별값: 지침 변경 여부 확인용. 빈칸은 지침 없이 번역",
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), comment="등록 시각")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), comment="수정 시각"
    )


class RowAlias(Base):
    """"이 행 이름은 저 행과 같은 행"이라고 사람이 한 번 답한 결과(원문 이름 1개당 1행).

    같은 질문을 매달 다시 묻지 않으려고 저장한다. "별개 행"(target_kind='distinct') 답도 남긴다.
    alias_norm은 정규화한(공백·기호 뺀 소문자) 이름이고 unique다 — 바꾸려면 덮어쓴다."""

    __tablename__ = "row_aliases"
    __table_args__ = (
        # account_key를 키에 넣어야 계정마다 같은 이름을 따로 답할 수 있다.
        UniqueConstraint("account_key", "alias_norm", name="uq_row_aliases_norm"),
        CheckConstraint("target_kind IN ('category', 'extra_row', 'distinct')", name="ck_overseas_row_aliases_target_kind"),
        {
            "comment": "행 이름 연결: 업로드 파일의 행 이름과 기존 행의 연결 정보"
        },
    )

    id: Mapped[int] = mapped_column(primary_key=True, comment="고유번호: 자동 증가 번호")
    account_key: Mapped[str] = mapped_column(
        String(30), ForeignKey("accounts.key"), index=True,
        comment="비용계정: accounts의 계정 코드 (예: overseas = 해외연구소)",
    )
    alias_norm: Mapped[str] = mapped_column(
        String(100), comment="비교용 이름: 띄어쓰기·기호 제거, 소문자 변환 이름"
    )
    alias_label: Mapped[str] = mapped_column(String(100), comment="파일의 원래 이름")
    target_kind: Mapped[str] = mapped_column(
        String(12), comment="연결 방식: category = 기본 비용항목, extra_row = 추가한 행, distinct = 연결하지 않음"
    )
    target_key: Mapped[str] = mapped_column(
        String(100), default="", comment="연결한 행 코드: 미연결 시 빈칸"
    )
    target_label: Mapped[str] = mapped_column(
        String(100), default="", comment="연결한 행 이름: 미연결 시 빈칸"
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), comment="등록 시각")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), comment="수정 시각"
    )


class CarryDef(Base):
    """집계 화면에서 만든 파생 행·열 중 "다음 버전에도 유지"를 승인한 것(1건당 1행).

    새 버전을 열 때 승인한 것만 복제한다(일회성 지표까지 끌려가지 않게). 값이 아니라 계산식만
    따라간다. def_key는 파생 행이면 row_key, 파생 열이면 label이다."""

    __tablename__ = "carry_defs"
    __table_args__ = (
        UniqueConstraint("account_key", "kind", "def_key", name="uq_carry_defs_key"),
        CheckConstraint("kind IN ('row', 'col')", name="ck_overseas_carry_defs_kind"),
        {"comment": "이어서 쓸 행·열: 다음 버전에도 유지할 집계표의 계산 행·열"},
    )

    id: Mapped[int] = mapped_column(primary_key=True, comment="고유번호: 자동 증가 번호")
    account_key: Mapped[str] = mapped_column(
        String(30), ForeignKey("accounts.key"), index=True,
        comment="비용계정: accounts의 계정 코드 (예: overseas = 해외연구소)",
    )
    kind: Mapped[str] = mapped_column(String(3), comment="종류: row = 행, col = 열")
    def_key: Mapped[str] = mapped_column(String(100), comment="행·열 코드: 행 = 행 코드, 열 = 열 이름")
    label: Mapped[str] = mapped_column(String(100), default="", comment="화면 이름")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), comment="등록 시각")


class VarianceReason(Base):
    """증감분석 화면의 증감사유 한 칸 — "회신 원문 → 번역 + AI 초안 → 담당자 수정 → [저장]"의 상태 전부.

    원문·번역·초안·확정 문장을 다 남긴다(원문 보관). 기준연월이 키라 다른 달 사유가 붙지 않는다.
    연구소별 요약 표 사유는 lab_scope=연구소 코드, category_key='tot', period='y'.
    saved_diff는 저장 시점 증감액 — 금액이 바뀌면 사유는 두고 needs_recheck만 켠다.
    stage는 실적 1차/2차(서로 덮어쓰면 안 된다), 속보는 빈 문자열.
    경영계획은 version_type='plan', yyyymm=계획 연도*100+1, version_code=차수. 속보·실적의 version_code는 빈 문자열."""

    __tablename__ = "variance_reasons"
    __table_args__ = (
        UniqueConstraint(
            "account_key", "yyyymm", "version_type", "version_code", "stage", "base_version", "period",
            "lab_scope", "category_key",
            name="uq_variance_reasons_key",
        ),
        CheckConstraint(YYYYMM_CHECK, name="ck_variance_reasons_yyyymm_format"),
        CheckConstraint("version_type IN ('forecast', 'actual', 'plan')", name="ck_overseas_variance_reasons_version_type"),
        CheckConstraint(PLAN_VERSION_CODE_CHECK, name="ck_variance_reasons_version_code"),
        CheckConstraint(PLAN_YYYYMM_CHECK, name="ck_variance_reasons_plan_yyyymm"),
        CheckConstraint("stage IN ('', 'first', 'second')", name="ck_overseas_variance_reasons_stage"),
        CheckConstraint("base_version IN ('prev', 'prior', 'plan')", name="ck_overseas_variance_reasons_base_version"),
        {
            "comment": "증감사유: 증감분석의 증감사유. 원문, 번역, AI 초안, 최종 문장 포함"
        },
    )

    id: Mapped[int] = mapped_column(primary_key=True, comment="고유번호: 자동 증가 번호")
    account_key: Mapped[str] = mapped_column(
        String(30), ForeignKey("accounts.key"), index=True,
        comment="비용계정: accounts의 계정 코드 (예: overseas = 해외연구소)",
    )
    yyyymm: Mapped[int] = mapped_column(
        Integer, comment="기준연월: 경영계획은 계획 연도의 1월 (2027년 계획 = 202701)"
    )
    version_type: Mapped[str] = mapped_column(
        String(10), comment="버전 구분: forecast = 속보, actual = 실적, plan = 경영계획"
    )
    version_code: Mapped[str] = mapped_column(
        String(4), default="", server_default=text("''"), comment=VERSION_CODE_COMMENT
    )
    stage: Mapped[str] = mapped_column(
        String(8), default="", comment="실적 단계: first = 1차, second = 2차. 속보는 빈칸"
    )
    base_version: Mapped[str] = mapped_column(String(10), comment="비교 대상: prev = 전실행, prior = 전년, plan = 경영계획")
    period: Mapped[str] = mapped_column(String(4), comment="기간: m1~m12 = 월, q1~q4 = 분기, y = 연간")
    lab_scope: Mapped[str] = mapped_column(
        String(20), comment="연구소 범위: ALL = 전체, 또는 연구소·파트 코드"
    )
    category_key: Mapped[str] = mapped_column(String(40), comment="비용항목 (예: travel, tot = 합계)")
    source_text: Mapped[str] = mapped_column(
        Text, default="", comment="연구소 원문: 연구소 제출 사유. 보통 영문"
    )
    source_ko: Mapped[str] = mapped_column(Text, default="", comment="원문 번역")
    ai_draft: Mapped[str] = mapped_column(Text, default="", comment="AI 초안")
    reason_text: Mapped[str] = mapped_column(
        Text, default="", comment="최종 사유: 담당자가 저장한 보고서용 문장"
    )
    saved_diff: Mapped[float | None] = mapped_column(
        Numeric(18, 2),
        comment="저장 당시 증감액(원): 현재 증감액과 다르면 재확인 대상",
    )
    needs_recheck: Mapped[bool] = mapped_column(
        Boolean, default=False, comment="재확인 필요 여부: true = 저장 후 금액 변경"
    )
    saved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), comment="저장 시각: 초안 상태는 빈칸")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), comment="등록 시각")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), comment="수정 시각"
    )


class VarianceDriver(Base):
    """증감 동인 표 — "인건비를 인력수 × 인당 단가로 쪼개 보여줘" 같은 요청으로 증감분석 화면에
    덧붙인 분해 표 하나.

    carry_over를 승인한 표만 다음 버전에도 따라온다. factors에는 계산식만 담는다(파일을 다시
    올리면 동인 금액도 따라 바뀌어야 한다)."""

    __tablename__ = "variance_drivers"
    __table_args__ = (
        UniqueConstraint(
            "account_key", "yyyymm", "version_type", "lab_scope", "driver_key",
            name="uq_variance_drivers_key",
        ),
        CheckConstraint(YYYYMM_CHECK, name="ck_variance_drivers_yyyymm_format"),
        CheckConstraint("version_type IN ('forecast', 'actual')", name="ck_overseas_variance_drivers_version_type"),
        {
            "comment": "증감 원인 분해: AI가 만든 증감 원인별 분해 표 (예: 인건비 = 인력수 × 단가)"
        },
    )

    id: Mapped[int] = mapped_column(primary_key=True, comment="고유번호: 자동 증가 번호")
    account_key: Mapped[str] = mapped_column(
        String(30), ForeignKey("accounts.key"), index=True,
        comment="비용계정: accounts의 계정 코드 (예: overseas = 해외연구소)",
    )
    yyyymm: Mapped[int] = mapped_column(Integer, comment="기준연월: 자료의 기준 연월 (예: 202609)")
    version_type: Mapped[str] = mapped_column(String(10), comment="버전 구분: forecast = 속보, actual = 실적")
    lab_scope: Mapped[str] = mapped_column(String(20), default="ALL", comment="연구소 범위: ALL = 전체, 또는 연구소·파트 코드")
    driver_key: Mapped[str] = mapped_column(String(40), comment="표 코드 (예: labor_hc_rate)")
    title: Mapped[str] = mapped_column(String(100), comment="표 제목")
    target_key: Mapped[str] = mapped_column(String(40), comment="대상 비용항목: 분해 표를 표시할 비용항목")
    factors: Mapped[list] = mapped_column(
        JSONB,
        comment="계산식 목록: 원인별 계산식 (JSON). 금액 미저장",
    )
    requested_text: Mapped[str] = mapped_column(
        String(500), default="", comment="요청 내용: 담당자 요청 문장"
    )
    carry_over: Mapped[bool] = mapped_column(
        Boolean, default=False, comment="계속 사용 여부: true = 다음 버전에도 표시"
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), comment="등록 시각")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), comment="수정 시각"
    )


class VarianceSimPattern(Base):
    """분석 › 증감분석 › 시뮬레이션의 [빠른 선택]에 담당자가 추가한 비교 버튼 하나.

    버전이나 금액은 담지 않고 "A 기준으로 B · 기간을 어떻게 고르는가"만 담는다 — 다음 달에 A만 바꾸고 누르면 같은
    방식으로 다시 비교된다. 기본 버튼 다섯 개(전월비 · 전분기비 · 전년 동기비 · 전실행比 · 경영계획比)는 코드에 있고
    여기에는 없다(services/variance_sim.BUILTIN_PATTERNS)."""

    __tablename__ = "variance_sim_patterns"
    __table_args__ = (
        UniqueConstraint("account_key", "b_rel", "a_period_rel", "b_period_rel", name="uq_variance_sim_patterns_rule"),
        CheckConstraint("b_rel IN ('same', 'prev', 'prior', 'plan')", name="ck_variance_sim_patterns_b_rel"),
        {"comment": "시뮬레이션 빠른 선택: 시뮬레이션 화면의 사용자 추가 비교 버튼"},
    )

    id: Mapped[int] = mapped_column(primary_key=True, comment="고유번호: 자동 증가 번호")
    account_key: Mapped[str] = mapped_column(
        String(30), ForeignKey("accounts.key"), index=True, comment="비용계정: accounts의 계정 코드 (예: overseas = 해외연구소)",
    )
    name: Mapped[str] = mapped_column(String(60), comment="버튼 이름")
    b_rel: Mapped[str] = mapped_column(
        String(10), comment="비교 버전: same = 같은 버전, prev = 전실행, prior = 전년, plan = 경영계획",
    )
    a_period_rel: Mapped[str] = mapped_column(
        String(20), comment="A 기간: all = 전체, y = 연간, cur = 당월, pm = 전월, cq = 당분기, pq = 전분기, ytd = 누적, fix: = 특정 기간",
    )
    b_period_rel: Mapped[str] = mapped_column(String(20), comment="B 기간: 값 종류는 A 기간과 동일")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), comment="등록 시각")


class SavedQuery(Base):
    """저장한 조회 하나 — 비용 기간 조회(POST /overseas/cost-query)의 조건에 이름을 붙여 둔 것(QUERY.md).

    기준 버전(기준연월 · 속보/실적 · 시나리오)과 금액은 담지 않는다 — 다음 달에 화면 버전만 바꿔 열면 같은 조건으로
    그 달 표를 다시 읽는다. 담는 것은 연도 범위 · 단위 · 연구소 · 계정 · 값 종류뿐이다."""

    __tablename__ = "saved_queries"
    __table_args__ = (
        UniqueConstraint("account_key", "name", name="uq_saved_queries_name"),
        {"comment": "저장한 조회: 비용 기간 조회의 저장 조건"},
    )

    id: Mapped[int] = mapped_column(primary_key=True, comment="고유번호: 자동 증가 번호")
    account_key: Mapped[str] = mapped_column(
        String(30), ForeignKey("accounts.key"), index=True, comment="비용계정: accounts의 계정 코드 (예: overseas = 해외연구소)",
    )
    name: Mapped[str] = mapped_column(String(60), comment="조회 이름")
    spec: Mapped[dict] = mapped_column(
        JSONB, comment="조회 조건: 연도, 연구소, 비용항목 등 (JSON)",
    )


class AnomalyRule(Base):
    """이상 감지 기준. 급변 몇 % · 합계 오차 얼마 같은 값을 담는다.

    기본 행(category_key · col_key 빈 글자)은 시트 전체 기준이라 지우지 않는다(enabled=false로 끈다).
    조건 행은 특정 계정 행 · 기간 열에만 거는 기준이고, 한 칸에 여럿이면 좁은 대상이 이긴다(anomaly.rule_at).
    쓰는 파라미터만 채우고 나머지는 NULL. 기본값은 anomaly.py의 DEFAULTS(행이 없으면 그 값)."""

    __tablename__ = "anomaly_rules"
    __table_args__ = (
        # 같은 항목 · 같은 대상에는 행이 하나다. 대상 없음을 빈 글자로 두는 이유:
        # NULL은 서로 다른 값으로 쳐서 기본 행이 두 개 들어가도 이 제약이 막지 못한다.
        UniqueConstraint("account_key", "rule_key", "category_key", "col_key", name="uq_anomaly_rules_key"),
        {
        "comment": "검증 기준: 업로드 값의 이상 여부 검증 기준"
        },
    )

    id: Mapped[int] = mapped_column(primary_key=True, comment="고유번호: 자동 증가 번호")
    account_key: Mapped[str] = mapped_column(
        String(30), ForeignKey("accounts.key"), index=True,
        comment="비용계정: accounts의 계정 코드 (예: overseas = 해외연구소)",
    )
    rule_key: Mapped[str] = mapped_column(
        String(20), comment="검증 항목: jump = 급변, sum_mismatch = 합계 불일치, missing_cell = 빈칸 등"
    )
    category_key: Mapped[str] = mapped_column(
        String(40), default="", server_default="",
        comment="대상 비용항목: 기준을 적용할 비용항목. 빈칸은 전체",
    )
    col_key: Mapped[str] = mapped_column(
        String(3), default="", server_default="",
        comment="대상 기간: m1~m12 = 월, q1~q4 = 분기, y = 연간. 빈칸은 전체",
    )
    label: Mapped[str] = mapped_column(
        String(40), default="", server_default="",
        comment="화면 이름: 빈칸은 기본 기준의 이름 사용",
    )
    description: Mapped[str] = mapped_column(
        String(200), default="", server_default="",
        comment="기준 설명: 화면 표시 문장. {pct} 등은 기준값 자리",
    )
    sheet: Mapped[str] = mapped_column(
        String(20), default="", server_default="", comment="대상 시트: 비용, 증감분석, 외주용역"
    )
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, comment="사용 여부: false = 검증 제외")
    pct: Mapped[float | None] = mapped_column(
        Numeric(6, 2), comment="비율 기준(%): 미사용 항목은 빈칸"
    )
    amount: Mapped[float | None] = mapped_column(
        Numeric(14, 2), comment="금액 기준($): 인력 증감 항목만 명 단위. 미사용 항목은 빈칸"
    )
    ratio: Mapped[float | None] = mapped_column(
        Numeric(10, 2), comment="배수 기준: 단위 오류 검증용 (예: 전 버전의 N배 이상)"
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), comment="수정 시각"
    )


class AnomalyRuleLog(Base):
    """이상 감지 기준 변경 이력(변경 1건당 1행). 경고 개수가 왜 달라졌는지 되짚도록 before/after를 남긴다."""

    __tablename__ = "anomaly_rule_logs"
    __table_args__ = {"comment": "검증 기준 변경 이력: 검증 기준의 변경 전후 기록"}

    id: Mapped[int] = mapped_column(primary_key=True, comment="고유번호: 자동 증가 번호")
    account_key: Mapped[str] = mapped_column(
        String(30), ForeignKey("accounts.key"), index=True,
        comment="비용계정: accounts의 계정 코드 (예: overseas = 해외연구소)",
    )
    rule_key: Mapped[str] = mapped_column(String(20), comment="검증 항목: 변경된 검증 항목 코드")
    category_key: Mapped[str] = mapped_column(
        String(40), default="", server_default="", comment="대상 비용항목: 빈칸은 모든 비용항목"
    )
    col_key: Mapped[str] = mapped_column(
        String(3), default="", server_default="", comment="대상 기간: 빈칸은 모든 기간"
    )
    before: Mapped[dict | None] = mapped_column(
        JSONB, comment="바꾸기 전 값: 신규 조건은 빈칸"
    )
    after: Mapped[dict | None] = mapped_column(JSONB, comment="바꾼 뒤 값: 삭제된 조건은 빈칸")
    source: Mapped[str] = mapped_column(String(10), default="screen", comment="바꾼 곳: chat = 챗봇, screen = 화면, reset = 기본값 복구")
    note: Mapped[str] = mapped_column(String(200), default="", comment="요청 내용: 챗봇에 입력한 변경 요청 문장")
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), comment="바꾼 시각")


class Guideline(Base):
    """담당자가 챗봇에 말로 등록한 업무 지침 — "사유는 3줄 이내", "금액은 억원으로 써".

    topic이 키라 같은 주제를 다시 등록하면 덮어쓴다(상충 지침이 두 줄로 살아 있지 않게).
    account_key는 FK 없이 빈 문자열이 "전 계정 공통"이다(NULL이면 UNIQUE가 중복을 못 막는다).
    비어 있지 않을 때 accounts.key 확인은 엔드포인트가 한다."""

    __tablename__ = "guidelines"
    __table_args__ = (
        UniqueConstraint("account_key", "applies_to", "topic", name="uq_guidelines_topic"),
        CheckConstraint(
        "applies_to IN ('all', 'chat', 'variance_reason', 'translate')", name="ck_guidelines_applies_to"
        ),
        CheckConstraint("topic <> ''", name="ck_guidelines_topic_not_empty"),
        CheckConstraint("text <> ''", name="ck_guidelines_text_not_empty"),
        {
        "comment": "업무 지침: 담당자가 등록한 AI 지침"
        },
        )

    id: Mapped[int] = mapped_column(primary_key=True, comment="고유번호: 자동 증가 번호")
    account_key: Mapped[str] = mapped_column(
        String(30), default="", index=True,
        comment="비용계정: 빈칸은 모든 계정 공통",
        )
    applies_to: Mapped[str] = mapped_column(
        String(20), default="all",
        comment="적용할 곳: all = 전체, chat = 챗봇 답변, variance_reason = 증감사유 초안, translate = 번역",
        )
    topic: Mapped[str] = mapped_column(
        String(40),
        comment="주제: 같은 주제 재등록 시 덮어쓰기 (예: 금액 단위)",
        )
    text: Mapped[str] = mapped_column(
        String(300), comment="지침 내용: AI 전달 문장"
        )
    source: Mapped[str] = mapped_column(
        String(10), default="chat", comment="등록한 곳: chat = 챗봇, screen = 화면"
        )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), comment="등록 시각"
        )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), comment="수정 시각"
        )
