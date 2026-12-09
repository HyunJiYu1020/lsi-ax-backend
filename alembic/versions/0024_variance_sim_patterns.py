"""시뮬레이션 [빠른 선택]에 담당자가 추가한 비교 버튼.

Revision ID: 0024_variance_sim_patterns
Revises: 0023_form_cols_sheet
Create Date: 2026-12-09

- variance_sim_patterns: A 기준 관계(B 버전 · A/B 기간)만 담는다. 기본 버튼 다섯 개는 코드에 있다.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0024_variance_sim_patterns"
down_revision: Union[str, Sequence[str], None] = "0023_form_cols_sheet"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "variance_sim_patterns",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("account_key", sa.String(30), sa.ForeignKey("accounts.key"), nullable=False,
                  comment="비용계정 키(accounts.key). 지금은 overseas만 쓴다"),
        sa.Column("name", sa.String(60), nullable=False, comment="버튼 이름"),
        sa.Column("b_rel", sa.String(10), nullable=False,
                  comment="B가 A의 무엇인가: same(같은 버전) | prev(전실행) | prior(전년) | plan(경영계획)"),
        sa.Column("a_period_rel", sa.String(20), nullable=False,
                  comment="A 기간: all | y | cur(당월) | pm(전월) | cq(당분기) | pq(전분기) | ytd(1~당월 누적) | fix:<기간 키>"),
        sa.Column("b_period_rel", sa.String(20), nullable=False, comment="B 기간 — a_period_rel과 같은 값들"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False, comment="추가한 시각"),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False, comment="마지막 갱신 시각"),
        sa.UniqueConstraint("account_key", "b_rel", "a_period_rel", "b_period_rel", name="uq_variance_sim_patterns_rule"),
        sa.CheckConstraint("b_rel IN ('same', 'prev', 'prior', 'plan')", name="ck_variance_sim_patterns_b_rel"),
        comment="시뮬레이션 [빠른 선택]에 추가한 비교 버튼. A 기준 관계(B 버전 · A/B 기간)만 담는다.",
    )
    op.create_index("ix_variance_sim_patterns_account_key", "variance_sim_patterns", ["account_key"])


def downgrade() -> None:
    op.drop_index("ix_variance_sim_patterns_account_key", table_name="variance_sim_patterns")
    op.drop_table("variance_sim_patterns")
