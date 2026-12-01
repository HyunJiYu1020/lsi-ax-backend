"""경영계획 버전×계정의 "계정 확정" 상태 테이블

왜: 계정 확정(19개 계정 담당자가 각자 끝냈다고 누르는 것)은 속보·실적만 서버에 남고
경영계획은 **브라우저에만** 남아 있었다 — 화면 코드가 계획 버전이면 저장·조회를 건너뛰었다
(core.js verAcctApiSave · verAcctApiLoad의 `if(v.kind==="plan")return`). 그래서 P02에서 해외연구소를
확정해도 다른 PC에서는 안 보이고, 저장소를 지우면 사라졌다. 여럿이 같이 보는 값이라 서버에 둔다.

왜 version_account_status를 같이 쓰지 않나: 그 테이블은 versions.id(속보·실적)를 FK로 받는다.
경영계획 버전은 management_plan_versions(year+plan_no 복합 PK)에 따로 살아서 가리킬 id가 없다.
versions 쪽으로 합치는 길(계획도 versions에 넣기)도 있지만 그건 편성 데이터 전체가 걸린 큰 이사라,
여기서는 경영계획 버전이 사는 자리에 같은 모양의 표를 하나 둔다.

Revision ID: c7e1a93f45d2
Revises: b3d8f1a05c92
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "c7e1a93f45d2"
down_revision: Union[str, None] = "b3d8f1a05c92"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "management_plan_account_status",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("year", sa.SmallInteger(), nullable=False, comment="management_plan_versions.year"),
        sa.Column("plan_no", sa.String(length=4), nullable=False, comment="management_plan_versions.plan_no"),
        sa.Column("account_code", sa.String(length=32), nullable=False, comment="accounts.key (overseas, dep ...)"),
        sa.Column("status", sa.String(length=10), nullable=False, comment="drafting(작성 중) | done(완료)"),
        sa.Column(
            "confirmed_at", sa.DateTime(timezone=True), nullable=True,
            comment="완료로 바꾼 시각. 작성중으로 되돌리면 NULL로 지운다",
        ),
        sa.Column(
            "note", sa.String(length=200), nullable=False, server_default="",
            comment='확정 당시 단서 (예: "미업로드 2개 포함 확정"). 작성중으로 되돌리면 비운다',
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()"),
            comment="마지막 갱신 시각",
        ),
        sa.Column("updated_by_id", sa.Integer(), nullable=True, comment="마지막으로 바꾼 사용자 (users.id)"),
        sa.ForeignKeyConstraint(
            ["year", "plan_no"],
            ["management_plan_versions.year", "management_plan_versions.plan_no"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(["updated_by_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("year", "plan_no", "account_code", name="uq_management_plan_account_status_key"),
        sa.CheckConstraint("status IN ('drafting', 'done')", name="ck_management_plan_account_status_status"),
        comment="경영계획 버전×계정의 계정 확정 상태·확정 일시·확정 당시 단서(note). 행이 없으면 작성 중.",
    )


def downgrade() -> None:
    op.drop_table("management_plan_account_status")
