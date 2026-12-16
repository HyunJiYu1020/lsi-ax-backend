from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, Integer, Numeric, SmallInteger, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base
from app.shared.models.common import YYYYMM_CHECK


class FxRate(Base):
    """실적(월평균·말일)·속보·경영 환율의 원본 입력(연월×통화×종류). kind로 구분한다 —
    actual_avg(실적 월평균) | actual_eom(실적 말일) | forecast(속보=실행) | plan(경영)."""

    __tablename__ = "mst_fx_rates"
    __table_args__ = (
        UniqueConstraint("yyyymm", "currency_code", "kind", name="uq_mst_fx_rates_yyyymm_currency_kind"),
        CheckConstraint(YYYYMM_CHECK, name="ck_mst_fx_rates_yyyymm_format"),
        CheckConstraint(
            "kind IN ('actual_avg', 'actual_eom', 'forecast', 'plan')", name="ck_mst_fx_rates_kind"
        ),
        {"comment": "환율 원본: 월별 환율 입력값"},
    )

    id: Mapped[int] = mapped_column(primary_key=True, comment="고유번호: 자동 증가 번호")
    yyyymm: Mapped[int] = mapped_column(Integer, comment="환율 연월 (예: 202609)")
    currency_code: Mapped[str] = mapped_column(String(3), comment="통화 (예: USD)")
    kind: Mapped[str] = mapped_column(String(10), comment="환율 종류: actual_avg = 실적 월평균, actual_eom = 실적 말일, forecast = 속보, plan = 경영계획")
    rate: Mapped[float] = mapped_column(Numeric(14, 6), default=0, comment="환율(원): 통화 1단위당 원화")
    source_file: Mapped[str | None] = mapped_column(String(255), comment="파일명: 업로드한 원본 파일")
    uploaded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), comment="업로드 시각")


class FxAppliedRate(Base):
    """적용 환율(버전 × 대상월 × 통화) — 실적/속보를 화면의 "적용 환율" 탭과 같은 날짜 규칙으로
    조합한 계산 결과. 버전(yyyymm·version_type, 예: 202611·forecast = 26.11 속보)이 가리키는 시점 이전
    대상월은 실적(rule에 따라 평균 또는 말일), 이후 대상월은 그 시점 속보 값을 쓴다. 원본이 아니라
    파생값이라 원본(mst_fx_rates)이 바뀌면 다시 계산해 채워야 한다 — source of truth는 mst_fx_rates 하나다.
    파생 테이블이므로 mst_ 접두어를 받지 않는다(mst_는 원천 마스터만).

    yyyymm·version_type은 cost_entries와 같은 이름·같은 규칙이다(YYYYMM_CHECK, forecast|actual).
    그 칸이 실적인지 속보인지는 따로 적지 않는다 — version_type·yyyymm·target_month로 늘 정해진다
    (속보면 target_month < 기준월, 실적이면 target_month ≤ 기준월이 실적 칸)."""

    __tablename__ = "fx_applied_rates"
    __table_args__ = (
        UniqueConstraint(
            "yyyymm", "version_type", "rule", "target_month", "currency_code",
            name="uq_fx_applied_rates_yyyymm_version_type_rule_month_currency",
        ),
        CheckConstraint(YYYYMM_CHECK, name="ck_fx_applied_rates_yyyymm_format"),
        CheckConstraint("version_type IN ('forecast', 'actual')", name="ck_fx_applied_rates_version_type"),
        {"comment": "적용 환율: 버전별 월 적용 환율. 서버 계산값"},
    )

    id: Mapped[int] = mapped_column(primary_key=True, comment="고유번호: 자동 증가 번호")
    yyyymm: Mapped[int] = mapped_column(Integer, comment="기준연월: 자료의 기준 연월 (예: 202609)")
    version_type: Mapped[str] = mapped_column(String(10), comment="버전 구분: forecast = 속보, actual = 실적")
    rule: Mapped[str] = mapped_column(String(10), default="avg", comment="환율 기준: avg = 월평균, last = 말일")
    target_month: Mapped[int] = mapped_column(SmallInteger, comment="대상 월: 1~12")
    currency_code: Mapped[str] = mapped_column(String(3), comment="통화 (예: USD)")
    rate: Mapped[float | None] = mapped_column(
        Numeric(14, 4),
        nullable=True,
        comment="환율(원): 통화 1단위당 원화. NULL = 환율 없음(0과 구분)",
    )
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), comment="계산 시각")


class OverseasFxRuleOverride(Base):
    """해외연구소 실적 구간 환산 기준(말일 vs 월평균)의 월 단위 예외 — "이 달만" 기본값과 다르게 쓸 때
    그 연월로 한 줄 넣는다. 예외가 없는 달은 common_codes(group_code='OVERSEAS_FX_RULE', code='default')의
    name을 기본값으로 쓴다. 즉 어떤 달의 rule은 "예외가 있으면 그 rule, 없으면 기본값"이다."""

    __tablename__ = "overseas_fx_rule_overrides"
    __table_args__ = (
        UniqueConstraint("yyyymm", name="uq_overseas_fx_rule_overrides_yyyymm"),
        CheckConstraint(YYYYMM_CHECK, name="ck_overseas_fx_rule_overrides_yyyymm_format"),
        CheckConstraint("rule IN ('avg', 'last')", name="ck_overseas_fx_rule_overrides_rule"),
        {"comment": "환율 기준 예외: 월별 환율 기준 예외"},
    )

    id: Mapped[int] = mapped_column(primary_key=True, comment="고유번호: 자동 증가 번호")
    yyyymm: Mapped[int] = mapped_column(Integer, comment="예외 연월: 예외 기준을 적용할 월")
    rule: Mapped[str] = mapped_column(String(10), comment="환율 기준: avg = 월평균, last = 말일")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), comment="등록 시각")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), comment="수정 시각"
    )
