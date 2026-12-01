"""overseas_lab_hr_metrics — 연구소별 인사 지표(임금인상률 · 인력) (+ 공통코드 OVERSEAS_LAB_HR_METRIC)

연구소 기준정보 화면에 [연구소 목록 | 임금인상률 | 인력] 토글이 생겼다. 임금인상률과 인력은 모양이
"버전 × 연구소 × (전년도 · 경영계획 · 당해년도)"로 같아서 한 테이블에 두고 category로 가른다.

공통코드(그룹 + 두 코드)도 여기서 넣는다 — seed.py에도 있지만, 이미 시드를 돌린 DB는 마이그레이션만
받으므로 그룹이 없으면 화면이 구분 이름을 못 받는다.

Revision ID: c3d9a7e1f520
Revises: b7e2f49a1c05
Create Date: 2026-11-27
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "c3d9a7e1f520"
down_revision: Union[str, None] = "b7e2f49a1c05"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "overseas_lab_hr_metrics",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("year", sa.SmallInteger(), nullable=False, comment="기준 연도 (2026)"),
        sa.Column("month", sa.SmallInteger(), nullable=False, comment="기준 월 (1~12)"),
        sa.Column(
            "category", sa.String(length=20), nullable=False,
            comment="구분. common_codes(group_code='OVERSEAS_LAB_HR_METRIC')의 code 값 (wage_rate | headcount)",
        ),
        sa.Column(
            "version_code", sa.String(length=10), nullable=False,
            comment='차수 "V1", "V2" … 서버가 매긴다. 구분 · 연도마다 따로 세고 해가 바뀌면 V1부터 다시. (구분, 연도, 버전코드)가 같은 행들이 버전 하나다',
        ),
        sa.Column("version_name", sa.String(length=100), nullable=False, comment="버전명 (사용자 입력)"),
        sa.Column("lab_name", sa.String(length=100), nullable=False, comment="연구소명 (엑셀에 적힌 그대로, 연구소 목록과 대조하지 않는다)"),
        sa.Column("sort_order", sa.SmallInteger(), nullable=False, server_default="0", comment="버전 안에서의 행 순서 (붙여넣은 순서)"),
        sa.Column("prev_year", sa.Numeric(18, 4), nullable=True, comment="전년도 값 (임금인상률 % | 인력 명). 빈칸은 NULL"),
        sa.Column("plan", sa.Numeric(18, 4), nullable=True, comment="경영계획 값 (임금인상률 % | 인력 명). 빈칸은 NULL"),
        sa.Column("cur_year", sa.Numeric(18, 4), nullable=True, comment="당해년도 값 (임금인상률 % | 인력 명). 빈칸은 NULL"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False, comment="등록일시"),
        sa.Column("created_by_id", sa.Integer(), nullable=True, comment="등록자 (users.id)"),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False, comment="수정일시"),
        sa.Column("updated_by_id", sa.Integer(), nullable=True, comment="수정자 (users.id)"),
        sa.CheckConstraint("month BETWEEN 1 AND 12", name="ck_overseas_lab_hr_metrics_month"),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["updated_by_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("category", "year", "version_code", "lab_name", name="uq_overseas_lab_hr_metrics_key"),
        comment="해외연구소 연구소별 임금인상률 · 인력 기준값(버전 × 연구소 1행). category로 "
        "임금인상률 | 인력을 가르고, 버전 정보(년 · 월 · 버전코드 · 버전명)는 행마다 같이 싣는다.",
    )
    op.execute(
        "INSERT INTO common_code_groups (group_code, name, description) VALUES "
        "('OVERSEAS_LAB_HR_METRIC', '해외연구소 연구소 인사지표 구분', "
        "'overseas_lab_hr_metrics.category에 저장되는 구분(임금인상률 | 인력). 연구소 기준정보 화면의 토글이 이 목록으로 갈린다.') "
        "ON CONFLICT (group_code) DO NOTHING"
    )
    op.execute(
        "INSERT INTO common_codes (group_code, code, name, sort_order, is_active) VALUES "
        "('OVERSEAS_LAB_HR_METRIC', 'wage_rate', '임금인상률', 10, true), "
        "('OVERSEAS_LAB_HR_METRIC', 'headcount', '인력', 20, true) "
        "ON CONFLICT (group_code, code) DO NOTHING"
    )


def downgrade() -> None:
    op.drop_table("overseas_lab_hr_metrics")
    op.execute("DELETE FROM common_codes WHERE group_code = 'OVERSEAS_LAB_HR_METRIC'")
    op.execute("DELETE FROM common_code_groups WHERE group_code = 'OVERSEAS_LAB_HR_METRIC'")
