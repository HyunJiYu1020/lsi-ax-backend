"""cost_entries.scenario_code · scenario_name — 원본 대비 시뮬레이션 버전

해외연구소 취합에서 올린 값(원본)을 그대로 두고, 그 복사본에 일부 칸을 고쳐 가며 시뮬레이션해
보는 "버전"을 같은 테이블에 둔다. 가르는 값이 scenario_code다 — 'ORG'가 원본, 'S01'·'S02'…가
시뮬레이션 버전이고 scenario_name이 사용자가 적은 버전명이다. 이미 있는 행은 전부 원본이다.

유니크 키에 scenario_code를 넣는다 — 같은 (계정·연구소·비용항목·기준월·속보|실적)에 원본 한 줄과
버전마다 한 줄이 같이 있어야 한다.

Revision ID: a3d7f2c81e46
Revises: c4e2a7d91f36
Create Date: 2026-11-30
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "a3d7f2c81e46"
down_revision: Union[str, None] = "c4e2a7d91f36"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

OLD_KEY = "uq_cost_entries_account_scope_category_yyyymm_version"
NEW_KEY = "uq_cost_entries_account_scope_category_yyyymm_version_scenario"


def upgrade() -> None:
    op.add_column(
        "cost_entries",
        sa.Column(
            "scenario_code", sa.String(10), nullable=False, server_default=sa.text("'ORG'"),
            comment="ORG(원본 — 연구소가 올린 값) | S01 · S02 …(시뮬레이션 버전, 서버가 기준월 안에서 매긴다)",
        ),
    )
    op.add_column(
        "cost_entries",
        sa.Column(
            "scenario_name", sa.String(100), nullable=False, server_default=sa.text("'원본'"),
            comment="시뮬레이션 버전명(사용자 입력). 원본은 '원본'. 같은 scenario_code의 행은 전부 같은 값",
        ),
    )
    op.drop_constraint(OLD_KEY, "cost_entries", type_="unique")
    op.create_unique_constraint(
        NEW_KEY, "cost_entries",
        ["account_key", "scope_code", "category_code", "yyyymm", "version", "scenario_code"],
    )


def downgrade() -> None:
    # 시뮬레이션 버전 행은 옛 유니크 키에 원본과 겹친다 — 먼저 지운다(디테일은 CASCADE).
    op.execute("DELETE FROM cost_entries WHERE scenario_code <> 'ORG'")
    op.drop_constraint(NEW_KEY, "cost_entries", type_="unique")
    op.create_unique_constraint(
        OLD_KEY, "cost_entries", ["account_key", "scope_code", "category_code", "yyyymm", "version"]
    )
    op.drop_column("cost_entries", "scenario_name")
    op.drop_column("cost_entries", "scenario_code")
