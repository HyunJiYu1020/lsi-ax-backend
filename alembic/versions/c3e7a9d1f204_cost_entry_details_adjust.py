"""cost_entry_details.adjust — 편성표의 조정(최종 = 원본 − 조정)

편성표가 월마다 원본 · 조정 · 최종 세 칸이 된다. amount는 연구소가 올린 원본 그대로 두고, 담당자가
[조정값 입력]으로 넣은 값을 adjust에 따로 담는다. 집계 · 증감분석 · 챗봇은 amount − adjust(최종)를 읽는다.
NULL = 조정 없음. 이미 있는 행은 전부 조정 없음이라 최종 = 원본으로 지금과 같다.

Revision ID: c3e7a9d1f204
Revises: b1d5f8a2c647
Create Date: 2026-11-30
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "c3e7a9d1f204"
down_revision: Union[str, None] = "b1d5f8a2c647"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "cost_entry_details",
        sa.Column(
            "adjust", sa.Numeric(14, 2), nullable=True,
            comment="조정값(MONTH 행만). 최종 = amount(원본) − adjust. NULL이면 조정 없음",
        ),
    )


def downgrade() -> None:
    op.drop_column("cost_entry_details", "adjust")
