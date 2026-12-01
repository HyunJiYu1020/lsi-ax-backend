"""해외연구소 편성 단계에서 3단계(증감분석)를 뺀다

증감분석 화면은 분석 메뉴(#/ana/overseas)로 옮겨가서 편성 화면에는 취합 · 집계 두 단계만 있다.
DB에 3단계가 남아 있으면 챗봇이 "3단계 중 1단계"라고 답하고, 진행 단계를 화면에 없는 3단계로
옮길 수도 있다. account_progress가 3단계를 가리키고 있으면 FK에 걸리므로 먼저 2단계로 내린다.

Revision ID: d8b3f1a6c925
Revises: b5e9c3a17d20
Create Date: 2026-11-30
"""

from typing import Sequence, Union

from alembic import op

revision: str = "d8b3f1a6c925"
down_revision: Union[str, None] = "b5e9c3a17d20"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

OVERSEAS = "(SELECT id FROM accounts WHERE key = 'overseas')"


def upgrade() -> None:
    op.execute(
        f"UPDATE account_progress SET current_step_order = 2 "
        f"WHERE account_id = {OVERSEAS} AND current_step_order > 2"
    )
    op.execute(f"DELETE FROM account_steps WHERE account_id = {OVERSEAS} AND step_order > 2")


def downgrade() -> None:
    op.execute(
        f"INSERT INTO account_steps (account_id, step_order, tag, title) "
        f"SELECT id, 3, '증감분석', '증감분석' FROM accounts WHERE key = 'overseas' "
        f"AND NOT EXISTS (SELECT 1 FROM account_steps s WHERE s.account_id = accounts.id AND s.step_order = 3)"
    )
