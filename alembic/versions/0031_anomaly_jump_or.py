"""검증 항목 급변 · 인력 증감 · 외주용역 건별 변동의 설명 — 비율 또는 금액 중 하나만 넘어도 알린다.

판정은 app/shared/core/anomaly.py(_over)가 하고, 이 마이그레이션은 기본 행에 저장된 설명 문장만 맞춘다.

Revision ID: 0031_anomaly_jump_or
Revises: 0030_anomaly_hc_jump
Create Date: 2026-12-14
"""
from typing import Sequence, Union

from alembic import op

revision: str = "0031_anomaly_jump_or"
down_revision: Union[str, Sequence[str], None] = "0030_anomaly_hc_jump"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_RULES = "('jump', 'hc_jump', 'outs_prev')"


def upgrade() -> None:
    op.execute(
        f"UPDATE anomaly_rules SET description = REPLACE(description, '% 이상 그리고 ', '% 이상 또는 ') "
        f"WHERE rule_key IN {_RULES}"
    )


def downgrade() -> None:
    op.execute(
        f"UPDATE anomaly_rules SET description = REPLACE(description, '% 이상 또는 ', '% 이상 그리고 ') "
        f"WHERE rule_key IN {_RULES}"
    )
