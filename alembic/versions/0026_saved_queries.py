"""저장한 조회 — 비용 기간 조회의 조건에 이름을 붙여 둔다.

Revision ID: 0026_saved_queries
Revises: 0025_amount_scale6
Create Date: 2026-12-10

- saved_queries: 조건(연도 범위 · 단위 · 연구소 · 계정 · 값 종류)만 담는다. 기준 버전과 금액은 담지 않는다.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0026_saved_queries"
down_revision: Union[str, Sequence[str], None] = "0025_amount_scale6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "saved_queries",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("account_key", sa.String(30), sa.ForeignKey("accounts.key"), nullable=False,
                  comment="비용계정 키(accounts.key). 지금은 overseas만 쓴다"),
        sa.Column("name", sa.String(60), nullable=False, comment="조회 이름(계정 안에서 겹치지 않는다)"),
        sa.Column("spec", JSONB(), nullable=False,
                  comment="조회 조건 {from_year, to_year, grain, labs, split, categories, value} — 기준 버전은 없다"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False, comment="최초 입력 시각"),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False, comment="마지막 갱신 시각"),
        sa.UniqueConstraint("account_key", "name", name="uq_saved_queries_name"),
        comment="저장한 조회. 비용 기간 조회의 조건(연도 범위 · 단위 · 연구소 · 계정 · 값 종류)에 이름을 붙여 둔다. 기준 버전과 금액은 담지 않는다.",
    )
    op.create_index("ix_saved_queries_account_key", "saved_queries", ["account_key"])


def downgrade() -> None:
    op.drop_index("ix_saved_queries_account_key", table_name="saved_queries")
    op.drop_table("saved_queries")
