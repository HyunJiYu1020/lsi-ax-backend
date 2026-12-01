"""조정값 부호 — 최종 = 원본 + 조정. cost_adjustments 표 설명을 그 규칙으로 맞추고, 저장된 조정값의 부호를 뒤집어
이미 넣은 조정의 최종이 그대로 남게 한다

Revision ID: c7d2e9a4b118
Revises: b4e8a1d3c602
Create Date: 2026-12-01
"""

from typing import Sequence, Union

from alembic import op

revision: str = "c7d2e9a4b118"
down_revision: Union[str, None] = "b4e8a1d3c602"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TAIL = "계정×범위×비용항목×기준연월×속보/실적×버전×월. 19개 계정 공용."
NEW = "편성표 조정값(최종 = 원본 + 조정). " + TAIL
OLD = "편성표 조정값(최종 = 원본 − 조정). " + TAIL


def upgrade() -> None:
    op.execute("UPDATE cost_adjustments SET amount = -amount")
    op.create_table_comment("cost_adjustments", NEW, existing_comment=OLD)


def downgrade() -> None:
    op.execute("UPDATE cost_adjustments SET amount = -amount")
    op.create_table_comment("cost_adjustments", OLD, existing_comment=NEW)
