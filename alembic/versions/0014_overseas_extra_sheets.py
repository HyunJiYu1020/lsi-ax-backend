"""해외연구소 업로드 양식의 추가 시트(자유 양식)와 그 업로드 값.

Revision ID: 0014_overseas_extra_sheets
Revises: 0013_confirmed_by
Create Date: 2026-12-07

[업로드 양식 관리]의 [+ 시트 추가]로 머리글만 정한 시트를 양식에 붙이고, 연구소가 올린 그 시트를
원문 그대로 연구소×버전별로 저장한다. 집계 · 증감분석 계산에는 쓰지 않는다.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0014_overseas_extra_sheets"
down_revision: Union[str, Sequence[str], None] = "0013_confirmed_by"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_VC = "경영계획 버전의 차수(P00, P01 …). 속보·실적은 빈 문자열"


def upgrade() -> None:
    op.create_table(
        "overseas_extra_sheets",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("sheet_name", sa.String(31), nullable=False, comment="엑셀 시트명(31자까지). 업로드 때 이 이름으로 시트를 찾는다"),
        sa.Column("columns", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb"), comment="양식 머리글(문자열 배열)"),
        sa.Column("sort_order", sa.SmallInteger(), nullable=False, server_default="0", comment="양식 · 탭 순서"),
        sa.Column("from_yyyymm", sa.Integer(), nullable=False, comment="이 시트가 붙기 시작하는 편성 기준연월 YYYYMM(만든 달)"),
        sa.Column("to_yyyymm", sa.Integer(), nullable=True, comment="이 달부터 빠진다(삭제한 달). NULL이면 계속 쓴다"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False, comment="최초 입력 시각"),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False, comment="마지막 갱신 시각"),
        sa.CheckConstraint("from_yyyymm / 100 BETWEEN 2000 AND 2999 AND from_yyyymm % 100 BETWEEN 1 AND 12",
                           name="ck_overseas_extra_sheets_from_yyyymm"),
        sa.CheckConstraint("to_yyyymm IS NULL OR to_yyyymm > from_yyyymm", name="ck_overseas_extra_sheets_to_yyyymm"),
        comment="해외연구소 업로드 양식의 추가 시트(자유 양식). 값은 overseas_extra_sheet_data.",
    )
    op.create_table(
        "overseas_extra_sheet_data",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("sheet_id", sa.Integer(), sa.ForeignKey("overseas_extra_sheets.id", ondelete="CASCADE"), nullable=False,
                  comment="overseas_extra_sheets.id"),
        sa.Column("lab_code", sa.String(10), nullable=False, comment="연구소 코드(overseas_labs.lab_code, 파트 없이)"),
        sa.Column("version_type", sa.String(10), nullable=False, comment="forecast(속보) | actual(실적) | plan(경영계획)"),
        sa.Column("yyyymm", sa.Integer(), nullable=False, comment="편성 기준연월 YYYYMM. 경영계획은 계획 연도*100+1"),
        sa.Column("version_code", sa.String(4), nullable=False, server_default=sa.text("''"), comment=_VC),
        sa.Column("grid", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb"),
                  comment="시트 원문(행 배열, 각 행은 칸 배열). 첫 줄이 머리글"),
        sa.Column("source_file", sa.String(255), nullable=False, server_default="", comment="업로드한 원본 파일명"),
        sa.Column("uploaded_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False,
                  comment="마지막으로 올린 시각"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False, comment="최초 입력 시각"),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False, comment="마지막 갱신 시각"),
        sa.UniqueConstraint("sheet_id", "lab_code", "version_type", "yyyymm", "version_code",
                            name="uq_overseas_extra_sheet_data_key"),
        sa.CheckConstraint("yyyymm / 100 BETWEEN 2000 AND 2999 AND yyyymm % 100 BETWEEN 1 AND 12",
                           name="ck_overseas_extra_sheet_data_yyyymm_format"),
        sa.CheckConstraint("version_type IN ('forecast', 'actual', 'plan')", name="ck_overseas_extra_sheet_data_version_type"),
        sa.CheckConstraint("(version_type = 'plan') = (version_code <> '')", name="ck_overseas_extra_sheet_data_version_code"),
        sa.CheckConstraint("version_type <> 'plan' OR yyyymm % 100 = 1", name="ck_overseas_extra_sheet_data_plan_yyyymm"),
        comment="해외연구소 추가 시트 업로드 값(시트×연구소×버전, 원문 그대로).",
    )


def downgrade() -> None:
    op.drop_table("overseas_extra_sheet_data")
    op.drop_table("overseas_extra_sheets")
