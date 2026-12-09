"""해외연구소 업로드 양식: 증감분석 · 외주용역 시트에도 열을 붙인다([업로드 양식 관리] › [+ 열 추가]).

Revision ID: 0023_form_cols_sheet
Revises: 0022_agg_manual
Create Date: 2026-12-08

- overseas_form_cols.sheet: 어느 시트 양식의 열인가(cost · rsn · outs). 기존 열은 모두 비용 시트(cost)다.
  이름 겹침 검사 · 순서는 시트마다 따로 본다.
- overseas_reason_rows.extra · overseas_vendor_rows.extra: 그 행에 연구소가 붙인 열에 채운 값 {열 머리글: 값}.
  비용 시트는 이미 업로드 추가 열(extra_cols)로 받고 있어 따로 두지 않는다.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0023_form_cols_sheet"
down_revision: Union[str, Sequence[str], None] = "0022_agg_manual"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "overseas_form_cols",
        sa.Column("sheet", sa.String(10), nullable=False, server_default=sa.text("'cost'"),
                  comment="어느 시트 양식의 열인가: cost(비용) | rsn(증감분석) | outs(외주용역). 이름 겹침 · 순서는 시트마다 따로 본다"),
    )
    op.create_check_constraint("ck_overseas_form_cols_sheet", "overseas_form_cols", "sheet IN ('cost', 'rsn', 'outs')")
    op.execute(
        "COMMENT ON TABLE overseas_form_cols IS "
        "'해외연구소 업로드 양식(비용 · 증감분석 · 외주용역 시트)에 붙인 열. 시트마다 목록이 따로다.'"
    )
    op.add_column(
        "overseas_reason_rows",
        sa.Column("extra", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb"),
                  comment="[업로드 양식 관리]로 증감분석 시트에 붙인 열에 연구소가 채운 값 {열 머리글: 값}. 연간 블록(y) 행에 담긴다"),
    )
    op.add_column(
        "overseas_vendor_rows",
        sa.Column("extra", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb"),
                  comment="[업로드 양식 관리]로 외주용역 시트에 붙인 열에 연구소가 채운 값 {열 머리글: 값}"),
    )


def downgrade() -> None:
    op.drop_column("overseas_vendor_rows", "extra")
    op.drop_column("overseas_reason_rows", "extra")
    # 증감분석 · 외주용역 열은 sheet 칸 없이는 비용 시트 열과 가를 수 없어 지운다.
    op.execute("DELETE FROM overseas_form_cols WHERE sheet <> 'cost'")
    op.drop_constraint("ck_overseas_form_cols_sheet", "overseas_form_cols", type_="check")
    op.drop_column("overseas_form_cols", "sheet")
    op.execute(
        "COMMENT ON TABLE overseas_form_cols IS "
        "'해외연구소 비용 시트 양식에 붙인 열(비고 오른쪽). 값은 업로드 추가 열로 들어온다.'"
    )
