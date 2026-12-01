"""overseas_labs.memo — 연구소 목록에 메모 열

연구소 목록 화면에 사람이 적어 두는 메모 칸이 생겼다. 계산에 안 쓰이므로 시점별 이력
(overseas_lab_revisions)에는 넣지 않는다 — 언제 보든 지금 메모가 보인다.

Revision ID: d4e8b2a6c913
Revises: c3d9a7e1f520
Create Date: 2026-11-30
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "d4e8b2a6c913"
down_revision: Union[str, None] = "c3d9a7e1f520"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "overseas_labs",
        sa.Column(
            "memo", sa.Text(), nullable=False, server_default="",
            comment="메모 (연구소 목록 화면에서 입력, 계산에 쓰이지 않음, 시점 이력 없음)",
        ),
    )


def downgrade() -> None:
    op.drop_column("overseas_labs", "memo")
