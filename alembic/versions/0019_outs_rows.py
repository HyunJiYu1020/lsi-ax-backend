"""해외연구소 업로드 양식: 외주용역 시트에 미리 적어 두는 줄([업로드 양식 관리] › [+ 행 추가]).

Revision ID: 0019_outs_rows
Revises: 0017_form_cols
Create Date: 2026-12-08

- overseas_outs_rows: Total 줄 위에 나가는 줄(Category · Project · 업체 · 내용). 만든 달부터 양식에 붙고, 지운 달부터 빠진다.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0019_outs_rows"
down_revision: Union[str, Sequence[str], None] = "0017_form_cols"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "overseas_outs_rows",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("category", sa.String(100), nullable=False, server_default="", comment="Category"),
        sa.Column("project", sa.String(200), nullable=False, server_default="", comment="Project name"),
        sa.Column("company", sa.String(200), nullable=False, server_default="", comment="Name of Company/Institution"),
        sa.Column("description", sa.String(500), nullable=False, server_default="", comment="Description / Purpose"),
        sa.Column("sort_order", sa.SmallInteger(), nullable=False, server_default="0", comment="양식 줄 순서"),
        sa.Column("from_yyyymm", sa.Integer(), nullable=False, comment="이 줄이 붙기 시작하는 편성 기준연월 YYYYMM(만든 달)"),
        sa.Column("to_yyyymm", sa.Integer(), nullable=True, comment="이 달부터 빠진다(삭제한 달). NULL이면 계속 쓴다"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now(), comment="최초 입력 시각"),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now(), comment="마지막 갱신 시각"),
        sa.CheckConstraint("from_yyyymm / 100 BETWEEN 2000 AND 2999 AND from_yyyymm % 100 BETWEEN 1 AND 12",
                           name="ck_overseas_outs_rows_from_yyyymm"),
        sa.CheckConstraint("to_yyyymm IS NULL OR to_yyyymm > from_yyyymm", name="ck_overseas_outs_rows_to_yyyymm"),
        comment="해외연구소 외주용역 시트 양식에 미리 적어 두는 줄(Category · Project · 업체 · 내용). 금액은 연구소가 채운다.",
    )


def downgrade() -> None:
    op.drop_table("overseas_outs_rows")
