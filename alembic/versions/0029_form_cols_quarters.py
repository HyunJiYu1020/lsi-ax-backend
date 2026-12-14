"""업로드 양식의 1Q~4Q를 분기마다 한 열로 나눈다 — 1Q · 2Q · 3Q · 4Q · 연간이 각각 순서를 정한다.

Revision ID: 0029_form_cols_quarters
Revises: 0028_form_cols_fixed
Create Date: 2026-12-14
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0029_form_cols_quarters"
down_revision: Union[str, Sequence[str], None] = "0028_form_cols_fixed"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _check(keys) -> str:
    return "fixed_key IS NULL OR fixed_key IN (" + ", ".join(f"'{k}'" for k in keys) + ")"


def upgrade() -> None:
    op.drop_constraint("ck_overseas_form_cols_fixed_key", "overseas_form_cols", type_="check")
    op.create_check_constraint("ck_overseas_form_cols_fixed_key", "overseas_form_cols",
                               _check(("q", "q1", "q2", "q3", "q4", "y", "memo")))
    # 사이에 네 칸이 들어갈 자리를 만든다 — 순서는 시트 안에서만 센다.
    op.execute("UPDATE overseas_form_cols SET sort_order = sort_order * 10")
    for i in range(1, 5):
        op.execute(
            "INSERT INTO overseas_form_cols (sheet, fixed_key, label, sort_order, from_yyyymm, to_yyyymm) "
            f"SELECT sheet, 'q{i}', '{i}Q', sort_order + {i - 1}, from_yyyymm, to_yyyymm FROM overseas_form_cols WHERE fixed_key = 'q'"
        )
    op.execute("DELETE FROM overseas_form_cols WHERE fixed_key = 'q'")
    op.drop_constraint("ck_overseas_form_cols_fixed_key", "overseas_form_cols", type_="check")
    op.create_check_constraint("ck_overseas_form_cols_fixed_key", "overseas_form_cols",
                               _check(("q1", "q2", "q3", "q4", "y", "memo")))
    op.alter_column(
        "overseas_form_cols", "fixed_key",
        comment="양식에 처음부터 있던 열이면 그 종류: q1~q4(1Q~4Q) | y(연간) | memo(비고). NULL이면 [+ 열 추가]로 붙인 열",
        existing_type=sa.String(10), existing_nullable=True,
    )


def downgrade() -> None:
    """네 분기 열을 1Q~4Q 한 열로 다시 묶는다 — 1Q 자리에 둔다."""
    op.drop_constraint("ck_overseas_form_cols_fixed_key", "overseas_form_cols", type_="check")
    op.create_check_constraint("ck_overseas_form_cols_fixed_key", "overseas_form_cols",
                               _check(("q", "q1", "q2", "q3", "q4", "y", "memo")))
    op.execute("UPDATE overseas_form_cols SET fixed_key = 'q', label = '1Q ~ 4Q' WHERE fixed_key = 'q1'")
    op.execute("DELETE FROM overseas_form_cols WHERE fixed_key IN ('q2', 'q3', 'q4')")
    op.drop_constraint("ck_overseas_form_cols_fixed_key", "overseas_form_cols", type_="check")
    op.create_check_constraint("ck_overseas_form_cols_fixed_key", "overseas_form_cols", _check(("q", "y", "memo")))
