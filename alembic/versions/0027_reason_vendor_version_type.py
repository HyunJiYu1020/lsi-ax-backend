"""증감사유 · 외주용역 행의 유일키에 version_type을 넣는다 — 같은 달의 속보와 실적을 따로 저장한다.

Revision ID: 0027_reason_vendor_version_type
Revises: 0026_saved_queries
Create Date: 2026-12-10
"""
from typing import Sequence, Union

from alembic import op

revision: str = "0027_reason_vendor_version_type"
down_revision: Union[str, Sequence[str], None] = "0026_saved_queries"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

KEYS = (
    ("overseas_reason_rows", "uq_overseas_reason_rows_key", ["version_code", "category_key", "block", "scenario_code"]),
    ("overseas_vendor_rows", "uq_overseas_vendor_rows_key", ["version_code", "row_no", "scenario_code"]),
)


def upgrade() -> None:
    for table, name, rest in KEYS:
        op.drop_constraint(name, table, type_="unique")
        op.create_unique_constraint(name, table, ["lab_code", "yyyymm", "version_type", *rest])


def downgrade() -> None:
    """같은 달에 속보와 실적이 둘 다 있으면 옛 유일키를 만들 수 없어 실패한다(한쪽을 지우지 않는다)."""
    for table, name, rest in KEYS:
        op.drop_constraint(name, table, type_="unique")
        op.create_unique_constraint(name, table, ["lab_code", "yyyymm", *rest])
