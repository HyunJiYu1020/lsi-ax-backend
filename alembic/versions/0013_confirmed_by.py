"""버전 · 계정 확정에 확정자 칸을 더한다.

Revision ID: 0013_confirmed_by
Revises: 0012_drop_account_steps
Create Date: 2026-12-03

확정일자는 이미 있다(versions.confirmed_at · management_plan_versions.finalized_at · 계정별 confirmed_at).
확정자는 로그인이 생기면 채운다 — 그 전까지는 NULL이다.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0013_confirmed_by"
down_revision: Union[str, Sequence[str], None] = "0012_drop_account_steps"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_VERSION_BY = "확정자 — 마지막 계정을 확정해 버전을 완료시킨 사람. 로그인이 생기기 전에는 NULL"
_ACCOUNT_BY = "확정자. 작성중으로 되돌리면 NULL로 지운다. 로그인이 생기기 전에는 NULL"

COLS = [
    ("versions", "confirmed_by", _VERSION_BY),
    ("version_account_status", "confirmed_by", _ACCOUNT_BY),
    ("management_plan_versions", "finalized_by", _VERSION_BY),
    ("management_plan_account_status", "confirmed_by", _ACCOUNT_BY),
]


def upgrade() -> None:
    for table, col, comment in COLS:
        op.add_column(table, sa.Column(col, sa.String(50), nullable=True, comment=comment))


def downgrade() -> None:
    for table, col, _ in COLS:
        op.drop_column(table, col)
