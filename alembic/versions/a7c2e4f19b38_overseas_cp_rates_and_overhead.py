"""CP 계약 ① 인건비 단가표(overseas_cp_rates) + ② Overhead 비중(overseas_cp_rows.overhead_pct)

- overseas_cp_rates: 직급(CLs)별 Labor Cost · P/M · 인건비. overseas_cp_rows와 같은 연도 × 적용 시점 스냅샷.
- overseas_cp_rows.overhead_pct: 세트 하나에 값 하나라 각 행에 반복 저장(POC 헤더값과 같은 방식). NULL = 계약서에 없음.

Revision ID: a7c2e4f19b38
Revises: e5a9c3f17d42
Create Date: 2026-12-01
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "a7c2e4f19b38"
down_revision: Union[str, None] = "e5a9c3f17d42"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "overseas_cp_rows",
        sa.Column(
            "overhead_pct",
            sa.Numeric(6, 2),
            nullable=True,
            comment="② Overhead 비중(%). 세트 전체에 하나라 각 행에 반복 저장. NULL = 계약서에 없음 — "
            "그때는 Overhead and markup을 다시 계산하지 않고 파일 값을 그대로 쓴다",
        ),
    )
    op.create_table(
        "overseas_cp_rates",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("year", sa.String(4), nullable=False, comment="CP 계약 연도"),
        sa.Column("effective_from", sa.String(7), nullable=False, comment='적용 시작 편성 기준연월 "YYYY-MM"(overseas_cp_rows와 같다)'),
        sa.Column("version", sa.SmallInteger(), nullable=False, comment="차수(overseas_cp_rows.version과 같다)"),
        sa.Column("row_no", sa.SmallInteger(), nullable=False, comment="계약서 표 안의 행 순서(1부터)"),
        sa.Column("cl", sa.String(40), nullable=False, comment="직급(CLs) — ③의 Job Title과 맞춰 Labor Cost를 찾는다"),
        sa.Column("labor_cost", sa.Numeric(14, 2), nullable=False, comment="Labor Cost($, 1 P/M 단가)"),
        sa.Column("pm", sa.Numeric(10, 2), nullable=False, comment="P/M"),
        sa.Column("labor", sa.Numeric(14, 2), nullable=False, comment="인건비($) = Labor Cost × P/M"),
        sa.Column("uploaded_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False, comment="최초 입력 시각"),
        sa.Column("created_by_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True, comment="최초 입력한 사용자 (users.id)"),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False, comment="마지막 갱신 시각"),
        sa.Column("updated_by_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True, comment="마지막으로 수정한 사용자 (users.id)"),
        sa.UniqueConstraint("year", "effective_from", "cl", name="uq_overseas_cp_rates_key"),
        sa.CheckConstraint(
            r"effective_from ~ '^\d{4}-(0[1-9]|1[0-2])$'", name="ck_overseas_cp_rates_effective_from_format"
        ),
        comment="CP 계약 ① 인건비 단가표(직급별 Labor Cost · P/M). overseas_cp_rows와 같은 연도 × 적용 시점 스냅샷",
    )


def downgrade() -> None:
    op.drop_table("overseas_cp_rates")
    op.drop_column("overseas_cp_rows", "overhead_pct")
