"""cost_entries.memo — 비용 표 맨 오른쪽 '비고' 칸

해외연구소 취합 비용 표(개발비 표 · IT 관련 비용 / 외주용역비 표) 맨 오른쪽에 비고 열이 생겼다.
행(연구소×버전×기준월×비용항목) 하나에 글 하나라 헤더(cost_entries)에 둔다. 계산에는 쓰이지 않는다.

Revision ID: f6a1c3e9b204
Revises: e2c5a8d07b13
Create Date: 2026-11-30
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "f6a1c3e9b204"
down_revision: Union[str, None] = "e2c5a8d07b13"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "cost_entries",
        sa.Column(
            "memo", sa.Text(), nullable=True,
            comment="비고 (비용 표 맨 오른쪽 칸, 화면 입력 또는 업로드 파일의 비고 열). NULL이면 비고 없음. 계산에 쓰이지 않음",
        ),
    )


def downgrade() -> None:
    op.drop_column("cost_entries", "memo")
