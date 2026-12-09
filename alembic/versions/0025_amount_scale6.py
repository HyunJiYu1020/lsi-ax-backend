"""금액 칸 소수 자릿수 확대 — $ 소수 넷째 자리까지 담는다.

Revision ID: 0025_amount_scale6
Revises: 0024_variance_sim_patterns
Create Date: 2026-12-09

- 업로드는 K$로 받아 $로 바꿔 저장한다(×1000). 계정 값은 반올림 없이 그대로, 소계는 하위 합을 낸 뒤
  소수 다섯째 자리에서 반올림한다. Numeric(14,2)는 둘째 자리에서 깎이므로 Numeric(20,6)으로 넓힌다.
- cost_entry_details.amount, cost_adjustments.amount
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0025_amount_scale6"
down_revision: Union[str, Sequence[str], None] = "0024_variance_sim_patterns"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_COLS = (("cost_entry_details", "amount"), ("cost_adjustments", "amount"))


def upgrade() -> None:
    for t, c in _COLS:
        op.alter_column(t, c, type_=sa.Numeric(20, 6), existing_type=sa.Numeric(14, 2))


def downgrade() -> None:
    for t, c in _COLS:
        op.alter_column(t, c, type_=sa.Numeric(14, 2), existing_type=sa.Numeric(20, 6))
