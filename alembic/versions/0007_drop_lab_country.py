"""연구소 국가(country)를 지운다.

Revision ID: 0007_drop_lab_country
Revises: 0006_drop_stored_calc_rows
Create Date: 2026-12-02

환산은 연구소의 현지통화로만 한다 — 국가는 계산에 쓰이지 않고 화면 글자(표 제목 · 인건비 표 라벨)로만 붙어 있었다.
"""
from pathlib import Path
from typing import Sequence, Union

from alembic import op

revision: str = "0007_drop_lab_country"
down_revision: Union[str, Sequence[str], None] = "0006_drop_stored_calc_rows"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

COMMENTS_SQL = Path(__file__).with_suffix(".sql")


def upgrade() -> None:
    op.execute("ALTER TABLE overseas_lab_revisions DROP COLUMN country")
    raw = op.get_bind().connection.driver_connection
    raw.execute(COMMENTS_SQL.read_text(encoding="utf-8"))


def downgrade() -> None:
    # 값은 돌아오지 않는다(빈 글자) — 필요하면 시드 이력에서 다시 채운다.
    op.execute("ALTER TABLE overseas_lab_revisions ADD COLUMN country VARCHAR(20) NOT NULL DEFAULT ''")
