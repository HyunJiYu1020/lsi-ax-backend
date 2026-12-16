"""모든 테이블·컬럼 코멘트를 '이름: 짧은 설명' 모양으로 맞춘다.

같은 이름의 .sql 파일에 모든 COMMENT ON 문이 있다(모델의 comment= 글자 그대로). 구조와 데이터는 건드리지 않는다.

Revision ID: 0032_plain_comments
Revises: 0031_anomaly_jump_or
Create Date: 2026-12-16
"""
from pathlib import Path
from typing import Sequence, Union

from alembic import op

revision: str = "0032_plain_comments"
down_revision: Union[str, Sequence[str], None] = "0031_anomaly_jump_or"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

COMMENTS_SQL = Path(__file__).with_suffix(".sql")


def upgrade() -> None:
    # 드라이버 연결에 파라미터 없이 넘긴다 — 코멘트 속 '%'를 자리표시자로 읽지 않는다.
    op.get_bind().connection.driver_connection.execute(COMMENTS_SQL.read_text(encoding="utf-8"))


def downgrade() -> None:
    """설명 글자만 바꿨으므로 되돌릴 구조가 없다."""
