"""cost_entries.is_final(확정 버전) + cost_adjustments(조정값 공용 테이블), cost_entry_details.adjust 제거

1) cost_entries.is_final — 그 달(계정·기준연월·속보/실적)의 확정 버전 행인가. 경영계획 버전의 is_final과 같은
   뜻. 지금 있는 원본(A) 행은 true, 버전(B·C…) 행은 false로 시작한다(원본이 확정 상태).
   새 행은 트리거가 정한다 — 버전 행은 false, 원본 행은 그 달에 다른 버전이 확정돼 있으면 false.
2) cost_adjustments — 조정값(최종 = 원본 − 조정). cost_entries와 같은 열쇠 + 연도·월. 19개 계정 공용.
3) cost_entry_details.adjust에 있던 조정값을 cost_adjustments로 옮기고 그 칸을 지운다.

Revision ID: d5a8c2e6f913
Revises: c3e7a9d1f204
Create Date: 2026-11-30
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "d5a8c2e6f913"
down_revision: Union[str, None] = "c3e7a9d1f204"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SEL_CODE = (
    "CASE version WHEN 'forecast' THEN 'M' ELSE 'A' END"
    " || lpad((yyyymm % 10000)::text, 4, '0') || scenario_code"
)
TRIGGER_FN = """
CREATE OR REPLACE FUNCTION cost_entries_is_final_default() RETURNS trigger AS $$
BEGIN
  IF NEW.scenario_code <> 'A' THEN
    NEW.is_final := false;
  ELSIF EXISTS (
    SELECT 1 FROM cost_entries c
    WHERE c.account_key = NEW.account_key AND c.yyyymm = NEW.yyyymm AND c.version = NEW.version
      AND c.scenario_code <> 'A' AND c.is_final
  ) THEN
    NEW.is_final := false;
  ELSE
    NEW.is_final := true;
  END IF;
  RETURN NEW;
END $$ LANGUAGE plpgsql;
"""


def upgrade() -> None:
    op.add_column(
        "cost_entries",
        sa.Column(
            "is_final", sa.Boolean(), nullable=False, server_default=sa.text("true"),
            comment="그 달(계정·기준연월·속보/실적)의 확정 버전 행인가. 보고·분석은 이 행을 읽는다. 새 행은 트리거가 정한다",
        ),
    )
    op.execute("UPDATE cost_entries SET is_final = (scenario_code = 'A')")
    op.execute(TRIGGER_FN)
    op.execute(
        "CREATE TRIGGER trg_cost_entries_is_final BEFORE INSERT ON cost_entries "
        "FOR EACH ROW EXECUTE FUNCTION cost_entries_is_final_default()"
    )

    op.create_table(
        "cost_adjustments",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("account_key", sa.String(32), sa.ForeignKey("accounts.key"), nullable=False, comment="accounts.key"),
        sa.Column("scope_code", sa.String(40), nullable=False, comment="cost_entries.scope_code와 같은 값(해외연구소는 연구소 pk)"),
        sa.Column("category_code", sa.String(40), nullable=False, comment="cost_entries.category_code와 같은 값(추가 행은 행 키)"),
        sa.Column("yyyymm", sa.Integer(), nullable=False, comment="편성 기준 연월 YYYYMM 6자리 정수"),
        sa.Column("version", sa.String(10), nullable=False, comment="forecast(속보) | actual(실적)"),
        sa.Column("scenario_code", sa.String(10), nullable=False, comment="A(원본) | B · C …(버전) — cost_entries.scenario_code"),
        sa.Column(
            "sel_code", sa.String(10), sa.Computed(SEL_CODE, persisted=True), nullable=False,
            comment='회차 코드("M2611A") — cost_entries.sel_code와 같은 식. DB 생성 칼럼',
        ),
        sa.Column("year", sa.SmallInteger(), nullable=False, comment="이 조정이 속한 연도"),
        sa.Column("month", sa.SmallInteger(), nullable=False, comment="월(1~12)"),
        sa.Column("amount", sa.Numeric(14, 2), nullable=False, comment="조정값(저장 단위 $). 최종 = 원본 − 이 값"),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False, comment="마지막 갱신 시각"),
        sa.Column("updated_by_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True, comment="마지막으로 수정한 사용자 (users.id)"),
        sa.UniqueConstraint(
            "account_key", "scope_code", "category_code", "yyyymm", "version", "scenario_code", "year", "month",
            name="uq_cost_adjustments_key",
        ),
        sa.CheckConstraint("yyyymm / 100 BETWEEN 2000 AND 2999 AND yyyymm % 100 BETWEEN 1 AND 12", name="ck_cost_adjustments_yyyymm_format"),
        sa.CheckConstraint("version IN ('forecast', 'actual')", name="ck_cost_adjustments_version"),
        sa.CheckConstraint("scenario_code ~ '^[A-Z]$'", name="ck_cost_adjustments_scenario_code"),
        sa.CheckConstraint("month BETWEEN 1 AND 12", name="ck_cost_adjustments_month"),
        comment="편성표 조정값(최종 = 원본 − 조정). 계정×범위×비용항목×기준연월×속보/실적×버전×월. 19개 계정 공용.",
    )
    op.create_index("ix_cost_adjustments_lookup", "cost_adjustments", ["account_key", "yyyymm", "version", "scenario_code"])
    op.execute(
        "INSERT INTO cost_adjustments (account_key, scope_code, category_code, yyyymm, version, scenario_code, year, month, amount) "
        "SELECT e.account_key, e.scope_code, e.category_code, e.yyyymm, e.version, e.scenario_code, d.year, d.period, d.adjust "
        "FROM cost_entry_details d JOIN cost_entries e ON e.id = d.cost_entry_id "
        "WHERE d.period_type = 'MONTH' AND d.adjust IS NOT NULL AND d.adjust <> 0"
    )
    op.drop_column("cost_entry_details", "adjust")


def downgrade() -> None:
    op.add_column(
        "cost_entry_details",
        sa.Column("adjust", sa.Numeric(14, 2), nullable=True, comment="조정값(MONTH 행만). 최종 = amount(원본) − adjust. NULL이면 조정 없음"),
    )
    op.execute(
        "UPDATE cost_entry_details d SET adjust = a.amount FROM cost_adjustments a JOIN cost_entries e ON "
        "e.account_key = a.account_key AND e.scope_code = a.scope_code AND e.category_code = a.category_code AND "
        "e.yyyymm = a.yyyymm AND e.version = a.version AND e.scenario_code = a.scenario_code "
        "WHERE d.cost_entry_id = e.id AND d.period_type = 'MONTH' AND d.year = a.year AND d.period = a.month"
    )
    op.drop_index("ix_cost_adjustments_lookup", table_name="cost_adjustments")
    op.drop_table("cost_adjustments")
    op.execute("DROP TRIGGER IF EXISTS trg_cost_entries_is_final ON cost_entries")
    op.execute("DROP FUNCTION IF EXISTS cost_entries_is_final_default()")
    op.drop_column("cost_entries", "is_final")
