"""해외연구소 업로드 양식: 비용 시트에 붙이는 열([업로드 양식 관리] › [+ 열 추가]).

Revision ID: 0017_form_cols
Revises: 0016_category_period_agg
Create Date: 2026-12-08

- overseas_form_cols: 비고 오른쪽에 붙는 머리글. 만든 달부터 양식에 붙고, 지운 달부터 빠진다.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0017_form_cols"
down_revision: Union[str, Sequence[str], None] = "0016_category_period_agg"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "overseas_form_cols",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("label", sa.String(60), nullable=False, comment="열 머리글. 업로드 때 이 글자로 열을 찾는다"),
        sa.Column("sort_order", sa.SmallInteger(), nullable=False, server_default="0", comment="양식 열 순서"),
        sa.Column("from_yyyymm", sa.Integer(), nullable=False, comment="이 열이 붙기 시작하는 편성 기준연월 YYYYMM(만든 달)"),
        sa.Column("to_yyyymm", sa.Integer(), nullable=True, comment="이 달부터 빠진다(삭제한 달). NULL이면 계속 쓴다"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now(), comment="최초 입력 시각"),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now(), comment="마지막 갱신 시각"),
        sa.CheckConstraint("from_yyyymm / 100 BETWEEN 2000 AND 2999 AND from_yyyymm % 100 BETWEEN 1 AND 12",
                           name="ck_overseas_form_cols_from_yyyymm"),
        sa.CheckConstraint("to_yyyymm IS NULL OR to_yyyymm > from_yyyymm", name="ck_overseas_form_cols_to_yyyymm"),
        comment="해외연구소 비용 시트 양식에 붙인 열(비고 오른쪽). 값은 업로드 추가 열로 들어온다.",
    )


def downgrade() -> None:
    op.drop_table("overseas_form_cols")
