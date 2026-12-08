"""외주용역비를 소계(outx)로 — 연구소가 적는 줄은 그 밑의 외주용역(업체 목록, outs)이 된다.

Revision ID: 0011_outs_subtotal
Revises: 0010_hr_version_code_two_digits
Create Date: 2026-12-03

외주용역비 = 업체 목록 + 밑으로 옮겨 넣은 계정(EDA Tool 등). 업체 목록 줄(outs)은 지금까지 외주용역비 줄에
저장된 값을 그대로 이어받으므로 금액을 옮기지 않는다. 계층은 지금 편성 중인 달부터다 — 지난달 계층 · 소계는
그대로다(그 달에는 outx 이력이 없어 계정 자체가 없다).
"""
from typing import Sequence, Union

from alembic import op

revision: str = "0011_outs_subtotal"
down_revision: Union[str, Sequence[str], None] = "0010_hr_version_code_two_digits"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# 지금 편성 중인 달 = 속보 값이 있는 가장 늦은 달, 없으면 오늘이 속한 달(services/labs.current_basis_yyyymm).
EDIT_YM = (
    "(SELECT COALESCE(MAX(yyyymm), (EXTRACT(YEAR FROM now()) * 100 + EXTRACT(MONTH FROM now()))::int) "
    "FROM cost_entries WHERE account_key = 'overseas' AND version_type = 'forecast')"
)


def upgrade() -> None:
    op.execute(
        "INSERT INTO common_codes (group_code, code, name, description, parent_code, sort_order, is_active) "
        "SELECT 'OVERSEAS_CATEGORY', 'outx', '외주용역비', 'Outsourcing Expense(Only for R&D)', NULL, sort_order, true "
        "FROM common_codes WHERE group_code = 'OVERSEAS_CATEGORY' AND code = 'outs' "
        "AND NOT EXISTS (SELECT 1 FROM common_codes WHERE group_code = 'OVERSEAS_CATEGORY' AND code = 'outx')"
    )
    op.execute(
        "UPDATE common_codes SET name = '외주용역(업체 목록)', description = 'Outsourcing Expense - Vendor List' "
        "WHERE group_code = 'OVERSEAS_CATEGORY' AND code = 'outs'"
    )
    # outx는 outs가 그 달에 있던 자리, outs는 outx 바로 밑.
    op.execute(
        f"""
        WITH ym AS (SELECT {EDIT_YM} AS v),
        cur AS (
            SELECT r.parent_code, r.sort_order FROM overseas_category_revisions r, ym
            WHERE r.code = 'outs' AND r.yyyymm <= ym.v ORDER BY r.yyyymm DESC LIMIT 1
        )
        INSERT INTO overseas_category_revisions (code, yyyymm, parent_code, sort_order)
        SELECT 'outx', ym.v, cur.parent_code, cur.sort_order FROM ym, cur
        UNION ALL
        SELECT 'outs', ym.v, 'outx', cur.sort_order + 5 FROM ym, cur
        ON CONFLICT (code, yyyymm) DO UPDATE
            SET parent_code = EXCLUDED.parent_code, sort_order = EXCLUDED.sort_order, updated_at = now()
        """
    )


def downgrade() -> None:
    op.execute("DELETE FROM overseas_category_revisions WHERE code = 'outx'")
    op.execute(
        "DELETE FROM overseas_category_revisions r WHERE r.code = 'outs' AND r.parent_code = 'outx'"
    )
    op.execute("DELETE FROM common_codes WHERE group_code = 'OVERSEAS_CATEGORY' AND code = 'outx'")
    op.execute(
        "UPDATE common_codes SET name = '외주용역비', description = 'Outsourcing Expense(Only for R&D)' "
        "WHERE group_code = 'OVERSEAS_CATEGORY' AND code = 'outs'"
    )
