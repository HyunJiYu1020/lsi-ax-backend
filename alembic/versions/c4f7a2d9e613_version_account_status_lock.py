"""version_account_status — 전실행 잠금(locked_at · locked_note)

다음 버전에 업로드를 반영한 순간 그 버전의 전실행을 잠근다(app/shared/core/version_lock.py). 풀지 않는다.

Revision ID: c4f7a2d9e613
Revises: b3e8d1a4c7f2
Create Date: 2026-12-02
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "c4f7a2d9e613"
down_revision: Union[str, None] = "b3e8d1a4c7f2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "version_account_status",
        sa.Column(
            "locked_at", sa.DateTime(timezone=True), nullable=True,
            comment="전실행 잠금 시각(다음 버전 업로드 반영 시). 이후 이 버전 값은 고칠 수 없다. 풀지 않는다",
        ),
    )
    op.add_column(
        "version_account_status",
        sa.Column(
            "locked_note", sa.String(100), nullable=False, server_default="",
            comment='무엇 때문에 잠겼나("26.11 속보 업로드")',
        ),
    )


def downgrade() -> None:
    op.drop_column("version_account_status", "locked_note")
    op.drop_column("version_account_status", "locked_at")
