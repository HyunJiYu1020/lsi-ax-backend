"""scenario_code를 영문 한 글자로(원본 A · 버전 B · C …) + cost_entries.sel_code

회차를 (version · yyyymm · scenario_code) 세 칼럼으로만 가리키던 것을 SC_FMMS와 같은 모양의 코드
하나로도 가리킬 수 있게 한다 — 26.09 속보 원본이 'M2609A', 26.09 실적 원본이 'A2609A'.

1) scenario_code 값을 바꾼다: 'ORG' → 'A', 'S01' → 'B', 'S02' → 'C' … 'S25' → 'Z'.
   cost_entries · overseas_reason_rows · overseas_vendor_rows 세 테이블이 같은 코드를 쓴다.
2) 세 테이블에 CHECK(scenario_code가 영문 대문자 한 글자)를 건다 — sel_code의 자리수가 여기 달려 있다.
3) cost_entries.sel_code를 **생성 칼럼**으로 더한다. 세 칼럼에서 DB가 만들어 넣으므로 서로 어긋날 수 없다.

Revision ID: a9c4e1f7b382
Revises: d8b3f1a6c925
Create Date: 2026-11-30
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "a9c4e1f7b382"
down_revision: Union[str, None] = "d8b3f1a6c925"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLES = ("cost_entries", "overseas_reason_rows", "overseas_vendor_rows")
CHECK = "scenario_code ~ '^[A-Z]$'"
SEL_CODE = (
    "CASE version WHEN 'forecast' THEN 'M' ELSE 'A' END"
    " || lpad((yyyymm % 10000)::text, 4, '0') || scenario_code"
)
# 옛 코드 → 새 코드. ORG = A, S01 = B(chr(66)) … S25 = Z(chr(90)).
TO_LETTER = (
    "CASE WHEN scenario_code = 'ORG' THEN 'A' "
    "ELSE chr(65 + substring(scenario_code from 2)::int) END"
)
# 새 코드 → 옛 코드. A = ORG, B = S01 …
TO_OLD = (
    "CASE WHEN scenario_code = 'A' THEN 'ORG' "
    "ELSE 'S' || lpad((ascii(scenario_code) - 65)::text, 2, '0') END"
)
COMMENT = {
    "cost_entries": "A(원본 — 연구소가 올린 값) | B · C · D …(시뮬레이션 버전, 서버가 기준월 안에서 매긴다)",
    "overseas_reason_rows": "A(원본 — 연구소가 올린 값) | B · C · D …(시뮬레이션 버전, cost_entries.scenario_code와 같은 코드)",
    "overseas_vendor_rows": "A(원본 — 연구소가 올린 값) | B · C · D …(시뮬레이션 버전, cost_entries.scenario_code와 같은 코드)",
}
OLD_COMMENT = {
    "cost_entries": "ORG(원본 — 연구소가 올린 값) | S01 · S02 …(시뮬레이션 버전, 서버가 기준월 안에서 매긴다)",
    "overseas_reason_rows": "ORG(원본 — 연구소가 올린 값) | S01 · S02 …(시뮬레이션 버전, cost_entries.scenario_code와 같은 코드)",
    "overseas_vendor_rows": "ORG(원본 — 연구소가 올린 값) | S01 · S02 …(시뮬레이션 버전, cost_entries.scenario_code와 같은 코드)",
}


def upgrade() -> None:
    bind = op.get_bind()
    for table in TABLES:
        # 글자로 못 옮기는 코드(S26 이상, 또는 모르는 모양)가 있으면 조용히 깨뜨리지 않고 멈춘다.
        bad = bind.execute(
            sa.text(
                f"SELECT DISTINCT scenario_code FROM {table} WHERE scenario_code <> 'ORG' "
                f"AND NOT (scenario_code ~ '^S[0-9]+$' AND substring(scenario_code from 2)::int BETWEEN 1 AND 25)"
            )
        ).scalars().all()
        if bad:
            raise RuntimeError(f"{table}: 영문 한 글자로 옮길 수 없는 scenario_code가 있습니다: {sorted(bad)}")
        op.execute(f"UPDATE {table} SET scenario_code = {TO_LETTER}")
        op.alter_column(
            table, "scenario_code", server_default=sa.text("'A'"),
            existing_type=sa.String(10), existing_nullable=False, comment=COMMENT[table],
        )
        op.create_check_constraint(f"ck_{table}_scenario_code", table, CHECK)

    op.add_column(
        "cost_entries",
        sa.Column(
            "sel_code", sa.String(10), sa.Computed(SEL_CODE, persisted=True), nullable=False,
            comment='회차 코드 = 속보 M | 실적 A + 기준연월 YYMM + scenario_code ("M2609A", "A2609A"). DB 생성 칼럼',
        ),
    )
    op.create_index("ix_cost_entries_sel_code", "cost_entries", ["sel_code"])


def downgrade() -> None:
    op.drop_index("ix_cost_entries_sel_code", table_name="cost_entries")
    op.drop_column("cost_entries", "sel_code")
    for table in TABLES:
        op.drop_constraint(f"ck_{table}_scenario_code", table, type_="check")
        op.execute(f"UPDATE {table} SET scenario_code = {TO_OLD}")
        op.alter_column(
            table, "scenario_code", server_default=sa.text("'ORG'"),
            existing_type=sa.String(10), existing_nullable=False, comment=OLD_COMMENT[table],
        )
