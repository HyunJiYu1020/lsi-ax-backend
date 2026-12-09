"""해외연구소 집계 ①~④ 탭에 담당자가 직접 추가한 행 · 열([+ 행 추가] · [+ 열 추가] · [수정] → [저장]).

Revision ID: 0022_agg_manual
Revises: 0021_anomaly_rule_scope
Create Date: 2026-12-08

- overseas_agg_manual: (버전, 집계표) 하나당 1건. 직접 입력 행(이름 + 1~12월 값)과 직접 입력 열(이름 + 행별 칸)을
  통째로 담는다. 서버가 합산하는 집계 칸과는 따로 있고, 합계에 들어가지 않는다.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0022_agg_manual"
down_revision: Union[str, Sequence[str], None] = "0021_anomaly_rule_scope"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "overseas_agg_manual",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("yyyymm", sa.Integer(), nullable=False, comment="버전 기준연월 YYYYMM(경영계획은 계획 연도*100+1)"),
        sa.Column("version_type", sa.String(10), nullable=False, comment="forecast | actual | plan"),
        sa.Column("version_code", sa.String(10), nullable=False, server_default="", comment="경영계획 차수(P00…), 아니면 빈 문자열"),
        sa.Column("table_key", sa.String(16), nullable=False, comment="집계표 키(t2u · t2k · t5 · … · t1:usd · t1:krw)"),
        sa.Column("payload", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb"),
                  comment="{rows:[{id,label,v[12]}], cols:[{id,label}], cells:{col_id:{row_key:글자}}}"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now(), comment="최초 입력 시각"),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now(), comment="마지막 갱신 시각"),
        sa.UniqueConstraint("yyyymm", "version_type", "version_code", "table_key", name="uq_overseas_agg_manual"),
        comment="해외연구소 집계표에 담당자가 직접 추가한 행 · 열. 집계 합계에는 들어가지 않는다.",
    )


def downgrade() -> None:
    op.drop_table("overseas_agg_manual")
