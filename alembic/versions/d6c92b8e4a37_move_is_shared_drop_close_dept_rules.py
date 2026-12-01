"""공용 부서코드(is_shared)를 부서코드 기준정보로 옮기고 close_dept_rules를 지운다.

close_dept_rules는 1단계 전표 분류 기준정보였는데, 그 역할을 close_account_criteria(c3a85f21d9b4)가
완전히 대체했다(22행 전부 조건으로 이사). 남은 쓸모는 is_shared 하나였다.

**is_shared를 옮기는 이유**: 2026-11-15에 테이블이 생길 때부터 지금까지 app/ 어디서도 is_shared를
True로 넣은 적이 없다. 화면에 입력 UI가 없고(/close/dept-rules를 부르는 프런트 코드가 0건), 시드도
안 넣는다. 서버는 읽기만 하니 shared_centers가 늘 빈 집합이고, NRE 공용 부서코드 가리기는 한 번도
동작한 적이 없다 — 그 일을 화면이 OVCL_NRE="C10I8000" 하드코딩으로 혼자 하고 있었다.

mst_dept_codes로 옮기면 "넣는 곳이 없다"가 풀린다: 부서코드 기준정보는 담당자가 화면에서 엑셀로
올리는 표라서, 열 하나를 더하면 거기서 채워진다. is_rep(대표코드)·state(사용/폐기)와 같은 층의
'부서코드의 성질'이기도 하다.

C10I8000을 바로 True로 찍는다 — 화면이 이미 그 코드를 NRE 공용으로 보고 있으니, 서버와 화면이
같은 값을 보게 맞춘다(진실이 둘이던 자리를 하나로).

Revision ID: d6c92b8e4a37
Revises: c3a85f21d9b4
Create Date: 2026-11-26
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "d6c92b8e4a37"
down_revision: Union[str, None] = "c3a85f21d9b4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

NRE_CENTER = "C10I8000"


def upgrade() -> None:
    op.add_column(
        "mst_dept_codes",
        sa.Column(
            "is_shared",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
            comment="공용 부서코드 여부(NRE 공용 등). True면 전표만 보고 연구소를 가를 수 없어 2단계가 "
            "적요의 CP 표시까지 본다 — 있으면 CP(미청구 NRE), 없으면 해외연구소 실적 제외",
        ),
    )
    # 화면이 하드코딩으로 공용 취급하던 코드를 서버에도 찍어 둔다(진실을 하나로).
    op.execute(
        sa.text("UPDATE mst_dept_codes SET is_shared = true WHERE code = :c").bindparams(c=NRE_CENTER)
    )
    op.drop_table("close_dept_rules")


def downgrade() -> None:
    op.create_table(
        "close_dept_rules",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("cost_center", sa.String(20), nullable=False, server_default=""),
        sa.Column("account_code", sa.String(20), nullable=False),
        sa.Column("account_key", sa.String(32), nullable=False),
        sa.Column("is_shared", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("note", sa.String(200), nullable=False, server_default=""),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("cost_center", "account_code", name="uq_close_dept_rules_key"),
        comment="전표 계정 자동 분류 기준정보(되돌림용 빈 표 — 행은 복구되지 않는다)",
    )
    op.drop_column("mst_dept_codes", "is_shared")
