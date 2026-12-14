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
        "comment": "해외연구소 증감사유 영문 원문 → 한국어 번역 캐시(정규화한 원문 해시로 식별, 원문 같이 보관)."
    }

    id: Mapped[int] = mapped_column(primary_key=True)
    source_hash: Mapped[str] = mapped_column(
        String(64), unique=True, comment="정규화(연속 공백 1칸)한 원문의 SHA-256 16진 문자열 — 같은 문장을 두 번 번역하지 않게 하는 키"
    )
    source_text: Mapped[str] = mapped_column(String(600), comment="정규화한 영문 원문(보관용). 번역이 이상할 때 되짚는 근거")
    ko_text: Mapped[str] = mapped_column(String(600), comment="한국어 번역문(보고용 명사형 간결체)")
    engine: Mapped[str] = mapped_column(
        String(40), default="", comment='번역한 모델("gemini:gemini-3.5-flash-lite" 등). 모델을 바꾼 뒤 옛 번역을 구분·재번역할 때 쓴다'
        )
    guide_hash: Mapped[str] = mapped_column(
        String(16), default="",
        comment="이 번역에 적용된 번역 지침(guidelines, applies_to='translate')의 지문. 빈 문자열이면 "
        "지침 없이 번역한 것이다.\n"
        "왜 필요한가: 캐시는 원문 해시로만 찾으므로 담당자가 번역 지침을 바꿔도(\"Headcount는 인원으로 "
        "써\") 이미 캐시된 번역은 옛 규칙 그대로 계속 나온다 — 지침을 등록했는데 번역이 안 바뀌는 걸 "
        "담당자는 기능이 안 되는 것으로 읽는다. 조회할 때 이 값이 지금 지침과 다르면 캐시를 못 쓴 것으로 "
        "보고 다시 번역해 덮어쓴다(원문 1건 = 번역 1개는 그대로 유지한다)",
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), comment="처음 번역한 시각")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), comment="다시 번역해서 덮어쓴 시각"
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
            "comment": "업로드 파일의 행 이름 → 이미 있는 행 매핑(사람이 확인한 결과). "
            "target_kind=category(고정 계정) | extra_row(추가 행) | distinct(별개 행이라고 답함)."
        },
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    account_key: Mapped[str] = mapped_column(
        String(30), ForeignKey("accounts.key"), index=True,
        comment="비용계정 키(accounts.key). 이 테이블은 전 계정 공용이라 계정을 명시해야 한다 — "
        "기본값을 두지 않는 이유는 새 계정이 'overseas'를 조용히 물려받는 것을 막기 위함이다",
    )
    alias_norm: Mapped[str] = mapped_column(
        String(100), comment="파일에 적혀 온 이름을 정규화한 값(공백·기호 제거 + 소문자). 계정과 묶여 매칭 키가 된다"
    )
    alias_label: Mapped[str] = mapped_column(String(100), comment="파일에 적혀 온 이름 원문(보관용 — 어떤 표기에 답한 건지 되짚을 때)")
    target_kind: Mapped[str] = mapped_column(
        String(12), comment="category(고정 계정과 같은 행) | extra_row(이미 있는 추가 행과 같은 행) | distinct(별개 행)"
    )
    target_key: Mapped[str] = mapped_column(
        String(100), default="", comment="category면 비용항목 키(travel 등), extra_row면 정식 이름의 정규화값. distinct면 빈 값"
    )
    target_label: Mapped[str] = mapped_column(
        String(100), default="", comment="합쳐 넣을 정식 이름(화면·집계에서 쓰는 이름). distinct면 빈 값"
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), comment="처음 답한 시각")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), comment="답을 바꿔서 덮어쓴 시각"
    )


class CarryDef(Base):
    """집계 화면에서 만든 파생 행·열 중 "다음 버전에도 유지"를 승인한 것(1건당 1행).

    새 버전을 열 때 승인한 것만 복제한다(일회성 지표까지 끌려가지 않게). 값이 아니라 계산식만
    따라간다. def_key는 파생 행이면 row_key, 파생 열이면 label이다."""

    __tablename__ = "carry_defs"
    __table_args__ = (
        UniqueConstraint("account_key", "kind", "def_key", name="uq_carry_defs_key"),
        CheckConstraint("kind IN ('row', 'col')", name="ck_overseas_carry_defs_kind"),
        {"comment": "다음 버전에도 유지하기로 승인한 집계 파생 행·열. 새 버전을 열 때 이 정의만 복제한다."},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    account_key: Mapped[str] = mapped_column(
        String(30), ForeignKey("accounts.key"), index=True,
        comment="비용계정 키(accounts.key). 이 테이블은 전 계정 공용이라 계정을 명시해야 한다 — "
        "기본값을 두지 않는 이유는 새 계정이 'overseas'를 조용히 물려받는 것을 막기 위함이다",
    )
    kind: Mapped[str] = mapped_column(String(3), comment="row(파생 행) | col(파생 열)")
    def_key: Mapped[str] = mapped_column(String(100), comment="파생 행이면 row_key, 파생 열이면 label")
    label: Mapped[str] = mapped_column(String(100), default="", comment="사람이 읽을 이름(어떤 지표를 유지 중인지 보여줄 때)")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), comment="승인한 시각")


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
            "comment": "증감분석 증감사유 한 칸의 전체 상태(회신 원문·번역·AI 초안·확정 문장). "
            "저장 시점 증감액(saved_diff)을 같이 남겨 재업로드로 금액이 바뀌면 needs_recheck로 '재확인 필요'를 띄운다. "
            "경영계획 사유는 version_type=plan, yyyymm=계획 연도*100+1, version_code=차수."
        },
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    account_key: Mapped[str] = mapped_column(
        String(30), ForeignKey("accounts.key"), index=True,
        comment="비용계정 키(accounts.key). 이 테이블은 전 계정 공용이라 계정을 명시해야 한다 — "
        "기본값을 두지 않는 이유는 새 계정이 'overseas'를 조용히 물려받는 것을 막기 위함이다",
    )
    yyyymm: Mapped[int] = mapped_column(
        Integer, comment="편성 기준연월 YYYYMM 6자리 정수 (예: 202609). 경영계획은 계획 연도*100+1 (2027년 계획 → 202701)"
    )
    version_type: Mapped[str] = mapped_column(
        String(10), comment="forecast(속보) | actual(실적) | plan(경영계획) — versions.version_type과 같은 값"
    )
    version_code: Mapped[str] = mapped_column(
        String(4), default="", server_default=text("''"), comment=VERSION_CODE_COMMENT
    )
    stage: Mapped[str] = mapped_column(
        String(8), default="", comment="실적 분석 단계: first(1차 ERP 약식) | second(2차 PL). 속보는 빈 문자열"
    )
    base_version: Mapped[str] = mapped_column(String(10), comment="비교 기준: prev(전실행) | prior(전년) | plan(경영계획)")
    period: Mapped[str] = mapped_column(String(4), comment="기간: y(연간) | q1~q4 | m1~m12")
    lab_scope: Mapped[str] = mapped_column(
        String(20), comment='화면에서 고른 연구소 범위. "ALL"(전체) | 연구소 코드 | 연구소 pk("SARC:CPU")'
    )
    category_key: Mapped[str] = mapped_column(String(40), comment="비용항목 키(labor · travel · tot ...)")
    source_text: Mapped[str] = mapped_column(
        Text, default="", comment="연구소가 써 보낸 회신 원문(보통 영문). 번역·초안의 근거라 지우지 않고 같이 남긴다"
    )
    source_ko: Mapped[str] = mapped_column(Text, default="", comment="회신 원문의 한국어 번역(text_translations와 같은 규칙)")
    ai_draft: Mapped[str] = mapped_column(Text, default="", comment="번역 + 증감 숫자로 AI가 만든 보고용 사유 초안")
    reason_text: Mapped[str] = mapped_column(
        Text, default="", comment="담당자가 고쳐서 [저장]한 확정 사유. 보고서에 실리는 문장이다"
    )
    saved_diff: Mapped[float | None] = mapped_column(
        Numeric(18, 2),
        comment="[저장] 시점의 증감액(원). 지금 증감액과 다르면 재업로드로 금액이 바뀐 것이라 needs_recheck를 켠다",
    )
    needs_recheck: Mapped[bool] = mapped_column(
        Boolean, default=False, comment='True면 저장 뒤 금액이 바뀌었다는 뜻 — 화면에 "재확인 필요"로 표시한다(사유는 유지)'
    )
    saved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), comment="[저장]을 누른 시각. 초안만 있으면 NULL")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), comment="이 칸이 처음 생긴 시각")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), comment="마지막 갱신 시각"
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
            "comment": "증감분석 화면에 AI가 덧붙인 증감 동인 분해 표. carry_over=True면 다음 버전에도 따라온다. "
            "금액이 아니라 계산식(factors)만 담아 원본이 바뀌면 같이 바뀐다."
        },
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    account_key: Mapped[str] = mapped_column(
        String(30), ForeignKey("accounts.key"), index=True,
        comment="비용계정 키(accounts.key). 이 테이블은 전 계정 공용이라 계정을 명시해야 한다 — "
        "기본값을 두지 않는 이유는 새 계정이 'overseas'를 조용히 물려받는 것을 막기 위함이다",
    )
    yyyymm: Mapped[int] = mapped_column(Integer, comment="이 표를 붙인 편성 기준연월 YYYYMM 6자리 정수 (예: 202609)")
    version_type: Mapped[str] = mapped_column(String(10), comment="forecast(속보) | actual(실적)")
    lab_scope: Mapped[str] = mapped_column(String(20), default="ALL", comment='연구소 범위("ALL" | 연구소 코드 | pk)')
    driver_key: Mapped[str] = mapped_column(String(40), comment='표 식별 키(같은 버전 안에서 유일). 예: "labor_hc_rate"')
    title: Mapped[str] = mapped_column(String(100), comment='표 제목("인건비 동인 — 인력수 × 인당 단가")')
    target_key: Mapped[str] = mapped_column(String(40), comment="분해 대상 비용항목 키(labor 등). 이 행 아래에 표를 붙인다")
    factors: Mapped[list] = mapped_column(
        JSONB,
        comment='동인 행 목록. [{"label":"인력수","op":"ref","operands":["hc"],"unit":"hc"}, '
        '{"label":"인당 단가","op":"div_elementwise","operands":["labor","hc"],"unit":"krw"}]',
    )
    requested_text: Mapped[str] = mapped_column(
        String(500), default="", comment="담당자가 요청한 원문 문장. 나중에 이 표가 왜 생겼는지 되짚는 근거"
    )
    carry_over: Mapped[bool] = mapped_column(
        Boolean, default=False, comment='True면 "다음 버전에도?"에 승인한 표 — 이후 버전 조회에도 따라온다'
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), comment="표를 붙인 시각")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), comment="마지막 갱신 시각"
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
        {"comment": "시뮬레이션 [빠른 선택]에 추가한 비교 버튼. A 기준 관계(B 버전 · A/B 기간)만 담는다."},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    account_key: Mapped[str] = mapped_column(
        String(30), ForeignKey("accounts.key"), index=True, comment="비용계정 키(accounts.key). 지금은 overseas만 쓴다",
    )
    name: Mapped[str] = mapped_column(String(60), comment="버튼 이름")
    b_rel: Mapped[str] = mapped_column(
        String(10), comment="B가 A의 무엇인가: same(같은 버전) | prev(전실행) | prior(전년) | plan(경영계획)",
    )
    a_period_rel: Mapped[str] = mapped_column(
        String(20), comment="A 기간: all | y | cur(당월) | pm(전월) | cq(당분기) | pq(전분기) | ytd(1~당월 누적) | fix:<기간 키>",
    )
    b_period_rel: Mapped[str] = mapped_column(String(20), comment="B 기간 — a_period_rel과 같은 값들")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), comment="추가한 시각")


class SavedQuery(Base):
    """저장한 조회 하나 — 비용 기간 조회(POST /overseas/cost-query)의 조건에 이름을 붙여 둔 것(QUERY.md).

    기준 버전(기준연월 · 속보/실적 · 시나리오)과 금액은 담지 않는다 — 다음 달에 화면 버전만 바꿔 열면 같은 조건으로
    그 달 표를 다시 읽는다. 담는 것은 연도 범위 · 단위 · 연구소 · 계정 · 값 종류뿐이다."""

    __tablename__ = "saved_queries"
    __table_args__ = (
        UniqueConstraint("account_key", "name", name="uq_saved_queries_name"),
        {"comment": "저장한 조회. 비용 기간 조회의 조건(연도 범위 · 단위 · 연구소 · 계정 · 값 종류)에 이름을 붙여 둔다. 기준 버전과 금액은 담지 않는다."},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    account_key: Mapped[str] = mapped_column(
        String(30), ForeignKey("accounts.key"), index=True, comment="비용계정 키(accounts.key). 지금은 overseas만 쓴다",
    )
    name: Mapped[str] = mapped_column(String(60), comment="조회 이름(계정 안에서 겹치지 않는다)")
    spec: Mapped[dict] = mapped_column(
        JSONB, comment="조회 조건 {from_year, to_year, grain, labs, split, categories, value} — 기준 버전은 없다",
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
        "comment": "이상 감지 기준. 검증 항목마다 기본 행(시트 전체)이 하나씩 있고, 특정 계정 행 · 기간 열에만 "
            "다르게 거는 조건 행이 그 아래 붙는다. 금액 단위는 $(저장 단위와 같다)."
        },
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    account_key: Mapped[str] = mapped_column(
        String(30), ForeignKey("accounts.key"), index=True,
        comment="비용계정 키(accounts.key). 이 테이블은 전 계정 공용이라 계정을 명시해야 한다 — "
        "기본값을 두지 않는 이유는 새 계정이 'overseas'를 조용히 물려받는 것을 막기 위함이다",
    )
    rule_key: Mapped[str] = mapped_column(
        String(20), comment="검증 항목 키 — jump(급변) | sum_mismatch(합계 불일치) | missing_cell(빈칸) 등. "
        "판정 로직은 app/shared/core/anomaly.py에 이 키로 있다"
    )
    category_key: Mapped[str] = mapped_column(
        String(40), default="", server_default="",
        comment="이 기준을 거는 계정 행(비용항목 키 sal · travel ...). 빈 글자면 모든 행",
    )
    col_key: Mapped[str] = mapped_column(
        String(3), default="", server_default="",
        comment="이 기준을 거는 기간 열(m1~m12 월 · q1~q4 분기 · y 연간). 빈 글자면 모든 열",
    )
    label: Mapped[str] = mapped_column(
        String(40), default="", server_default="",
        comment="검증 항목 이름(화면 표시). 추가한 항목(조건 행)은 사용자가 붙인 이름 — 비어 있으면 기본 행 이름을 쓴다",
    )
    description: Mapped[str] = mapped_column(
        String(200), default="", server_default="",
        comment="기준 설명 문장. {pct} · {amount} · {ratio} 자리에 지금 값이 들어간다. 기본 행만 채운다",
    )
    sheet: Mapped[str] = mapped_column(
        String(20), default="", server_default="", comment="이 항목이 보는 시트(비용 · 증감분석 · 외주용역). 기본 행만 채운다"
    )
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, comment="사용 여부. false면 그 대상에는 이 기준을 검사하지 않는다")
    pct: Mapped[float | None] = mapped_column(
        Numeric(6, 2), comment="비율 기준(%). 그 항목이 안 쓰면 NULL. 조건 행의 NULL은 더 넓은 대상의 값을 따른다"
    )
    amount: Mapped[float | None] = mapped_column(
        Numeric(14, 2), comment="금액 기준($). 급변=변동액 하한, 합계 불일치=허용 오차, 단위 의심=절대값 상한. "
        "조건 행의 NULL은 더 넓은 대상의 값을 따른다"
    )
    ratio: Mapped[float | None] = mapped_column(
        Numeric(10, 2), comment="배수 기준. 단위 의심만 쓴다(전 버전 대비 N배·1/N). 조건 행의 NULL은 더 넓은 대상의 값을 따른다"
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), comment="마지막으로 바꾼 시각"
    )


class AnomalyRuleLog(Base):
    """이상 감지 기준 변경 이력(변경 1건당 1행). 경고 개수가 왜 달라졌는지 되짚도록 before/after를 남긴다."""

    __tablename__ = "anomaly_rule_logs"
    __table_args__ = {"comment": "이상 감지 기준 변경 이력(before/after + 누가 어떤 경로로 바꿨는지)."}

    id: Mapped[int] = mapped_column(primary_key=True)
    account_key: Mapped[str] = mapped_column(
        String(30), ForeignKey("accounts.key"), index=True,
        comment="비용계정 키(accounts.key). 이 테이블은 전 계정 공용이라 계정을 명시해야 한다 — "
        "기본값을 두지 않는 이유는 새 계정이 'overseas'를 조용히 물려받는 것을 막기 위함이다",
    )
    rule_key: Mapped[str] = mapped_column(String(20), comment="바뀐 기준 키(anomaly_rules.rule_key)")
    category_key: Mapped[str] = mapped_column(
        String(40), default="", server_default="", comment="바뀐 기준의 계정 행(anomaly_rules.category_key). 빈 글자면 모든 행"
    )
    col_key: Mapped[str] = mapped_column(
        String(3), default="", server_default="", comment="바뀐 기준의 기간 열(anomaly_rules.col_key). 빈 글자면 모든 열"
    )
    before: Mapped[dict | None] = mapped_column(
        JSONB, comment="바뀌기 전 값(enabled·pct·amount·ratio). 조건 행을 새로 추가했으면 NULL"
    )
    after: Mapped[dict | None] = mapped_column(JSONB, comment="바뀐 뒤 값. 조건 행을 지웠으면 NULL")
    source: Mapped[str] = mapped_column(String(10), default="screen", comment="chat(챗봇) | screen(화면) | reset(기본값 복구)")
    note: Mapped[str] = mapped_column(String(200), default="", comment='무슨 말로 바꿨는지(예: 챗봇 요청 "50% 넘는것만 알려줘")')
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
        "comment": "담당자가 말로 등록한 업무 지침(AI-18). 주제(topic)를 키로 잡아 같은 주제를 "
        "다시 등록하면 덮어쓴다. account_key=''는 전 계정 공통, applies_to로 적용 범위를 가른다."
        },
        )

    id: Mapped[int] = mapped_column(primary_key=True)
    account_key: Mapped[str] = mapped_column(
        String(30), default="", index=True,
        comment="비용계정 키(accounts.key). 빈 문자열이면 전 계정 공통 지침 — 그 값을 FK로 "
        "표현할 수 없어 FK를 걸지 않고 엔드포인트가 확인한다",
        )
    applies_to: Mapped[str] = mapped_column(
        String(20), default="all",
        comment="적용 범위: all(어디서나) | chat(대화 답변) | variance_reason(증감사유 초안) | "
        "translate(회신 번역). 번역 지침이 대화 답변까지 바꾸면 엉뚱한 곳에 적용된다",
        )
    topic: Mapped[str] = mapped_column(
        String(40),
        comment='지침의 주제("금액 단위" · "사유 길이"). 같은 주제를 다시 등록하면 덮어쓰는 키다 — '
        "같은 주제 지침이 둘 이상 살아 있으면 모델이 매번 다른 걸 고른다",
        )
    text: Mapped[str] = mapped_column(
        String(300), comment='지침 문장 그대로("금액은 억원 단위로 쓴다"). 프롬프트에 이 문장이 그대로 들어간다'
        )
    source: Mapped[str] = mapped_column(
        String(10), default="chat", comment="chat(챗봇으로 등록) | screen(화면에서 등록)"
        )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), comment="처음 등록한 시각"
        )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), comment="같은 주제로 덮어쓴 시각"
        )
