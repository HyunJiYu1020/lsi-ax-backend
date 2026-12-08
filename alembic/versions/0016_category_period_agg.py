"""해외연구소 계정: 1Q~4Q · 연간 집계 방식(합 | 평균) · 이번 달부터 행 삭제.

Revision ID: 0016_category_period_agg
Revises: 0015_vendor_sheet_name
Create Date: 2026-12-08

- overseas_category_settings: 계정마다 분기 · 연간을 월 합으로 낼지 월 평균으로 낼지. 모든 달 공통.
  행이 없는 계정은 합이다. 인력(hc)은 평균으로 넣어 둔다(지금 규칙 그대로).
- overseas_category_revisions.is_removed: [업로드 양식 관리]의 [행 삭제] — 그 달부터 계정이 없다.
  지난달 계층 · 값은 그대로다.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0016_category_period_agg"
down_revision: Union[str, Sequence[str], None] = "0015_vendor_sheet_name"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "overseas_category_settings",
        sa.Column("code", sa.String(40), primary_key=True,
                  comment="비용 계정 코드(common_codes.code, group_code='OVERSEAS_CATEGORY')"),
        sa.Column("period_agg", sa.String(3), nullable=False, server_default="sum",
                  comment="1Q~4Q · 연간을 내는 방식: sum(월 합) | avg(값이 있는 달의 평균)"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now(), comment="최초 입력 시각"),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now(), comment="마지막 갱신 시각"),
        sa.CheckConstraint("period_agg IN ('sum', 'avg')", name="ck_overseas_category_settings_period_agg"),
        comment="비용 계정별 분기 · 연간 집계 방식(모든 달 공통). 행이 없는 계정은 합이다.",
    )
    op.execute("INSERT INTO overseas_category_settings (code, period_agg) VALUES ('hc', 'avg')")
    op.add_column(
        "overseas_category_revisions",
        sa.Column("is_removed", sa.Boolean(), nullable=False, server_default=sa.false(),
                  comment="이 달부터 계정을 뺐다([업로드 양식 관리] 행 삭제). 지난달은 그대로다"),
    )


def downgrade() -> None:
    op.drop_column("overseas_category_revisions", "is_removed")
    op.drop_table("overseas_category_settings")
