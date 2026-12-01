"""overseas_reason_rows · overseas_vendor_rows에도 scenario_code · scenario_name

취합의 시뮬레이션 버전이 비용(cost_entries)뿐 아니라 증감분석 · 외주용역업체 시트도 같이 담는다.
cost_entries와 같은 값·같은 규칙이다 — 'ORG'가 원본, 'S01'…이 버전. 이미 있는 행은 전부 원본이다.
유니크 키에 scenario_code를 넣어 원본 한 줄과 버전마다 한 줄이 같이 있을 수 있게 한다.

Revision ID: b5e9c3a17d20
Revises: a3d7f2c81e46
Create Date: 2026-11-30
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "b5e9c3a17d20"
down_revision: Union[str, None] = "a3d7f2c81e46"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLES = {
    "overseas_reason_rows": ("uq_overseas_reason_rows_key", ["lab_code", "yyyymm", "category_key", "block"]),
    "overseas_vendor_rows": ("uq_overseas_vendor_rows_key", ["lab_code", "yyyymm", "row_no"]),
}


def upgrade() -> None:
    for table, (key, cols) in TABLES.items():
        op.add_column(
            table,
            sa.Column(
                "scenario_code", sa.String(10), nullable=False, server_default=sa.text("'ORG'"),
                comment="ORG(원본 — 연구소가 올린 값) | S01 · S02 …(시뮬레이션 버전, cost_entries.scenario_code와 같은 코드)",
            ),
        )
        op.add_column(
            table,
            sa.Column(
                "scenario_name", sa.String(100), nullable=False, server_default=sa.text("'원본'"),
                comment="시뮬레이션 버전명. 원본은 '원본'",
            ),
        )
        op.drop_constraint(key, table, type_="unique")
        op.create_unique_constraint(key, table, cols + ["scenario_code"])


def downgrade() -> None:
    for table, (key, cols) in TABLES.items():
        op.execute(f"DELETE FROM {table} WHERE scenario_code <> 'ORG'")
        op.drop_constraint(key, table, type_="unique")
        op.create_unique_constraint(key, table, cols)
        op.drop_column(table, "scenario_name")
        op.drop_column(table, "scenario_code")
