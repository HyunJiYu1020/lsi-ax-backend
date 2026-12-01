"""overseas_reason_rows · overseas_vendor_rows에도 sel_code

증감분석 · 외주용역업체 시트도 비용(cost_entries)과 같은 회차 코드로 집어 읽을 수 있게 한다.
cost_entries.sel_code와 **같은 식**의 생성 칼럼이다 — 속보 M | 실적 A + 기준연월 YYMM + scenario_code
(26.09 속보 원본 'M2609A'). 두 테이블 모두 version · yyyymm · scenario_code를 갖고 있어서 DB가 만들어 넣는다.

Revision ID: b1d5f8a2c647
Revises: a9c4e1f7b382
Create Date: 2026-11-30
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "b1d5f8a2c647"
down_revision: Union[str, None] = "a9c4e1f7b382"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLES = ("overseas_reason_rows", "overseas_vendor_rows")
SEL_CODE = (
    "CASE version WHEN 'forecast' THEN 'M' ELSE 'A' END"
    " || lpad((yyyymm % 10000)::text, 4, '0') || scenario_code"
)


def upgrade() -> None:
    for table in TABLES:
        op.add_column(
            table,
            sa.Column(
                "sel_code", sa.String(10), sa.Computed(SEL_CODE, persisted=True), nullable=False,
                comment='회차 코드 = 속보 M | 실적 A + 기준연월 YYMM + scenario_code ("M2609A", "A2609A"). '
                "cost_entries.sel_code와 같은 값. DB 생성 칼럼",
            ),
        )
        op.create_index(f"ix_{table}_sel_code", table, ["sel_code"])


def downgrade() -> None:
    for table in TABLES:
        op.drop_index(f"ix_{table}_sel_code", table_name=table)
        op.drop_column(table, "sel_code")
