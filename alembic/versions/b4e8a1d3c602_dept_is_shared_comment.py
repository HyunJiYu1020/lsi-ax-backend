"""mst_dept_codes.is_shared 칼럼 설명에서 지난 이력 문장을 뺀다 — 설명은 지금 뜻만 적는다

Revision ID: b4e8a1d3c602
Revises: a2d6f8c1e357
Create Date: 2026-12-01
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "b4e8a1d3c602"
down_revision: Union[str, None] = "a2d6f8c1e357"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

NEW = (
    "공용 부서코드 여부(NRE 공용 등). True면 전표만 보고 연구소를 가를 수 없어 실적결산 "
    "2단계가 적요의 CP 표시까지 본다 — 있으면 CP(미청구 NRE), 없으면 해외연구소 실적 제외"
)
OLD = NEW + ". 전에는 close_dept_rules에 있었는데 넣는 화면이 없어 한 번도 켜지지 않았다(d6c92b8e4a37)"


def upgrade() -> None:
    op.alter_column("mst_dept_codes", "is_shared", existing_type=sa.Boolean(), existing_nullable=False, comment=NEW)


def downgrade() -> None:
    op.alter_column("mst_dept_codes", "is_shared", existing_type=sa.Boolean(), existing_nullable=False, comment=OLD)
