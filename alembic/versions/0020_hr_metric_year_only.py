"""해외연구소 인력 · 임금인상률: 조회는 연도만 탄다 — yyyymm 열 설명만 바꾼다.

Revision ID: 0020_hr_metric_year_only
Revises: 0019_outs_rows
Create Date: 2026-12-08
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0020_hr_metric_year_only"
down_revision: Union[str, Sequence[str], None] = "0019_outs_rows"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

T = "overseas_lab_hr_metrics"
NEW = "이 버전을 등록한 편성 기준연월 YYYYMM 정수(참고용). 조회는 연도만 타고 월은 쓰지 않는다"
OLD = "이 버전이 저장된 편성 기준연월 YYYYMM 정수. 이 달에만 고칠 수 있다(지난 달 버전은 조회 전용)"


def upgrade() -> None:
    op.alter_column(T, "yyyymm", existing_type=sa.Integer(), existing_nullable=False, comment=NEW, existing_comment=OLD)


def downgrade() -> None:
    op.alter_column(T, "yyyymm", existing_type=sa.Integer(), existing_nullable=False, comment=OLD, existing_comment=NEW)
