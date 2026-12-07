"""비용 계정 계층(상위 계정 · 순서)을 월별 이력으로 옮기고, 양식 시트명을 공통코드에 둔다.

Revision ID: 0008_category_revisions
Revises: 0007_drop_lab_country
Create Date: 2026-12-02

- overseas_category_revisions를 만들고, 지금 공통코드(OVERSEAS_CATEGORY)의 상위 계정 · 순서를 "처음부터"(yyyymm=0)
  행으로 옮긴다. 옮긴 뒤 공통코드의 parent_code는 비운다 — 계층을 두 군데 두면 어느 쪽이 맞는지 알 수 없다.
- 시트 종류 공통코드(OVERSEAS_SHEET_TYPE)의 description에 양식 시트명을 넣는다(지금까지 화면 코드에 박혀 있던 이름).
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0008_category_revisions"
down_revision: Union[str, Sequence[str], None] = "0007_drop_lab_country"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SHEET_NAMES = {"cost": "Format", "variance": "Analysis", "vendor": "LIST of Outsourcing Expenses"}


def upgrade() -> None:
    op.create_table(
        "overseas_category_revisions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("code", sa.String(40), nullable=False,
                  comment="비용 계정 코드(common_codes.code, group_code='OVERSEAS_CATEGORY')"),
        sa.Column("yyyymm", sa.Integer(), nullable=False,
                  comment="이 값이 적용되기 시작하는 편성 기준연월 YYYYMM 정수. 0 = 처음부터(이력이 생기기 전부터 쓰던 값)"),
        sa.Column("parent_code", sa.String(40), nullable=True,
                  comment="그 시점의 상위 계정 코드. NULL이면 최상위(개발비 합계 밖 참고 행 포함)"),
        sa.Column("sort_order", sa.SmallInteger(), nullable=False, comment="그 시점의 표시 순서(같은 상위 안에서의 순서)"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False,
                  comment="이 이력이 기록된 시각"),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False,
                  comment="마지막 갱신 시각"),
        sa.UniqueConstraint("code", "yyyymm", name="uq_overseas_category_revisions_key"),
        sa.CheckConstraint(
            "yyyymm = 0 OR (yyyymm / 100 BETWEEN 2000 AND 2999 AND yyyymm % 100 BETWEEN 1 AND 12)",
            name="ck_overseas_category_revisions_yyyymm",
        ),
        comment="비용 계정의 상위 계정 · 순서의 월별 값 — 계층은 이 테이블에만 있다. 어떤 달을 볼 때 yyyymm이 "
        "그 달 이하인 가장 최근 행을 쓰고, 그런 행이 없으면 그 달에는 없던 계정이다.",
    )
    op.execute(
        "INSERT INTO overseas_category_revisions (code, yyyymm, parent_code, sort_order) "
        "SELECT code, 0, parent_code, sort_order FROM common_codes WHERE group_code = 'OVERSEAS_CATEGORY'"
    )
    op.execute("UPDATE common_codes SET parent_code = NULL WHERE group_code = 'OVERSEAS_CATEGORY'")
    for code, name in SHEET_NAMES.items():
        op.execute(
            sa.text(
                "UPDATE common_codes SET description = :n WHERE group_code = 'OVERSEAS_SHEET_TYPE' "
                "AND code = :c AND COALESCE(description, '') = ''"
            ).bindparams(n=name, c=code)
        )


def downgrade() -> None:
    # 처음부터(0) 값만 공통코드로 되돌린다 — 그 뒤 달에 바꾼 계층은 되돌릴 자리가 없어 버린다.
    op.execute(
        "UPDATE common_codes c SET parent_code = r.parent_code, sort_order = r.sort_order "
        "FROM overseas_category_revisions r WHERE c.group_code = 'OVERSEAS_CATEGORY' AND r.code = c.code AND r.yyyymm = 0"
    )
    op.drop_table("overseas_category_revisions")
