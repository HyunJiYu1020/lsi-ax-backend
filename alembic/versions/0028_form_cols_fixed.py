"""업로드 양식 고정 열(1Q~4Q · 연간 · 비고)도 overseas_form_cols의 줄로 둔다 — 붙인 열과 한 줄로 순서를 정하고 뺄 수 있다.

Revision ID: 0028_form_cols_fixed
Revises: 0027_reason_vendor_version_type
Create Date: 2026-12-14
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0028_form_cols_fixed"
down_revision: Union[str, Sequence[str], None] = "0027_reason_vendor_version_type"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# 처음부터 양식에 있던 고정 열 — 붙인 열보다 앞(sort_order가 작다)에 둔다.
SEED = (
    ("cost", "q", "1Q ~ 4Q", -3), ("cost", "y", "연간", -2), ("cost", "memo", "비고", -1),
    ("outs", "q", "1Q ~ 4Q", -2), ("outs", "y", "연간", -1),
)


def upgrade() -> None:
    op.add_column(
        "overseas_form_cols",
        sa.Column("fixed_key", sa.String(10), nullable=True,
                  comment="고정 열이면 그 종류: q(1Q~4Q) | y(연간) | memo(비고). NULL이면 [+ 열 추가]로 붙인 열"),
    )
    op.create_check_constraint(
        "ck_overseas_form_cols_fixed_key", "overseas_form_cols", "fixed_key IS NULL OR fixed_key IN ('q', 'y', 'memo')"
    )
    t = sa.table("overseas_form_cols", sa.column("sheet", sa.String), sa.column("fixed_key", sa.String),
                 sa.column("label", sa.String), sa.column("sort_order", sa.SmallInteger),
                 sa.column("from_yyyymm", sa.Integer))
    op.bulk_insert(t, [dict(sheet=s, fixed_key=k, label=l, sort_order=o, from_yyyymm=200001) for s, k, l, o in SEED])


def downgrade() -> None:
    op.execute("DELETE FROM overseas_form_cols WHERE fixed_key IS NOT NULL")
    op.drop_constraint("ck_overseas_form_cols_fixed_key", "overseas_form_cols", type_="check")
    op.drop_column("overseas_form_cols", "fixed_key")
