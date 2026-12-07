"""해외연구소 시트 표시명: 외주용역 시트를 '외주용역비 내역'으로.

Revision ID: 0015_vendor_sheet_name
Revises: 0014_overseas_extra_sheets
Create Date: 2026-12-07

연구소 양식의 시트명(LIST of Outsourcing Expenses)은 업체 목록이 아니라 외주용역비 목록이다.
화면 탭 · 안내문이 쓰는 표시명(common_codes.name)을 원문 뜻에 맞춘다. 엑셀 시트명(description)은 그대로다.
"""
from typing import Sequence, Union

from alembic import op

revision: str = "0015_vendor_sheet_name"
down_revision: Union[str, Sequence[str], None] = "0014_overseas_extra_sheets"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("UPDATE common_codes SET name = '외주용역비 내역' "
               "WHERE group_code = 'OVERSEAS_SHEET_TYPE' AND code = 'vendor' AND name = '외주용역업체'")
    op.execute("COMMENT ON TABLE overseas_lab_sheets IS "
               "'연구소(lab_code)별 워크북 시트 구성(비용|증감분석|외주용역비 내역 등). 시트가 늘어도 행만 추가하면 된다.'")


def downgrade() -> None:
    op.execute("UPDATE common_codes SET name = '외주용역업체' "
               "WHERE group_code = 'OVERSEAS_SHEET_TYPE' AND code = 'vendor' AND name = '외주용역비 내역'")
    op.execute("COMMENT ON TABLE overseas_lab_sheets IS "
               "'연구소(lab_code)별 워크북 시트 구성(비용|증감분석|외주용역업체 등). 시트가 늘어도 행만 추가하면 된다.'")
