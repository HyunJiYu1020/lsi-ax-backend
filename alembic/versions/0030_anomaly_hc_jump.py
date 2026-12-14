"""검증 항목 '인력 증감'(hc_jump) 기본 행 — 인력(명) 행을 월 칸마다 전실행 인원과 맞댄다.

amount는 이 항목만 금액($)이 아니라 인원(명)이다.

Revision ID: 0030_anomaly_hc_jump
Revises: 0029_form_cols_quarters
Create Date: 2026-12-14
"""
from typing import Sequence, Union

from alembic import op

revision: str = "0030_anomaly_hc_jump"
down_revision: Union[str, Sequence[str], None] = "0029_form_cols_quarters"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        "INSERT INTO anomaly_rules (account_key, rule_key, category_key, col_key, label, description, sheet, enabled, pct, amount) "
        "SELECT 'overseas', 'hc_jump', '', '', '인력 증감', '월 인원이 전실행 대비 {pct}% 이상 그리고 {amount} 이상 차이', '비용', "
        "true, 10.0, 1.0 WHERE EXISTS (SELECT 1 FROM accounts WHERE key = 'overseas') "
        "ON CONFLICT (account_key, rule_key, category_key, col_key) DO NOTHING"
    )


def downgrade() -> None:
    op.execute("DELETE FROM anomaly_rules WHERE rule_key = 'hc_jump'")
