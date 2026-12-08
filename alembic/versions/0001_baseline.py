"""기준 스키마 — 테이블·제약·인덱스·코멘트·뷰 3개·트리거 함수 ensure_origin_scenario를 한 번에 만든다.

Revision ID: 0001_baseline
Revises:
Create Date: 2026-12-02

스키마 본문은 같은 이름의 .sql 파일에 있다(pg_dump --schema-only 결과에서 SET·소유자 줄을 뺀 것).
"""
from pathlib import Path
from typing import Sequence, Union

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0001_baseline"
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SCHEMA_SQL = Path(__file__).with_suffix(".sql")


def upgrade() -> None:
    # 드라이버 연결에 파라미터 없이 넘긴다 — 여러 문장을 한 번에 실행하고, 코멘트 속 '%'를 자리표시자로 읽지 않는다.
    raw = op.get_bind().connection.driver_connection
    raw.execute(SCHEMA_SQL.read_text(encoding="utf-8"))


def downgrade() -> None:
    raise NotImplementedError("기준 스키마는 되돌리지 않는다 — slsi.dump로 복원")
