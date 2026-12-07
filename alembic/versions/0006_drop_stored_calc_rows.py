"""해외연구소 cost_entries에서 저장하지 않는 값을 걷어낸다.

Revision ID: 0006_drop_stored_calc_rows
Revises: 0005_lab_name_in_revisions
Create Date: 2026-12-02

- MARK UP %(category_code='pct') 행: 저장하는 계정이 아니라 개발비(B) ÷ 개발비(매출)로 계산하는 줄이다.
  화면 · 집계 모두 계산값을 쓰고 저장된 값은 읽지 않는다.
- 합계 시트(scope_code가 ':TOTAL'로 끝남)의 소계 줄(개발비(매출) tot · 그룹 A · hr · labor …)과 1Q~4Q · 연간 칸:
  합계 시트는 파트의 입력 계정 월 값을 더해서만 만들고, 소계와 분기 · 연간은 보는 쪽이 계산한다
  (services/total_sheet.py). 소계 줄 = 공통코드에서 다른 코드의 상위(parent_code)인 코드 + tot.

둘 다 화면 [저장]이 지우는 값이라, 남아 있으면 같은 상태를 저장했는데 다시 읽은 값이 달라진다.
"""
from typing import Sequence, Union

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0006_drop_stored_calc_rows"
down_revision: Union[str, Sequence[str], None] = "0005_lab_name_in_revisions"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 디테일은 cost_entry_id FK CASCADE로 같이 지워진다.
    op.execute("DELETE FROM cost_entries WHERE account_key = 'overseas' AND category_code = 'pct'")
    # ':TOTAL'의 콜론을 바인드 변수로 읽지 않게 드라이버 SQL로 보낸다.
    bind = op.get_bind()
    bind.exec_driver_sql(
        "DELETE FROM cost_entries e WHERE e.account_key = 'overseas' AND right(e.scope_code, 6) = ':TOTAL' "
        "AND NOT e.is_derived AND e.label IS NULL AND (e.category_code = 'tot' OR e.category_code IN "
        "(SELECT parent_code FROM common_codes WHERE group_code = 'OVERSEAS_CATEGORY' AND parent_code IS NOT NULL))"
    )
    bind.exec_driver_sql(
        "DELETE FROM cost_entry_details d USING cost_entries e "
        "WHERE d.cost_entry_id = e.id AND e.account_key = 'overseas' AND right(e.scope_code, 6) = ':TOTAL' "
        "AND d.period_type IN ('QUARTER', 'YEAR') AND d.col_name = ''"
    )


def downgrade() -> None:
    raise NotImplementedError("지운 계산 값은 되돌리지 않는다 — _backup/2026-12-02-before-lab-rev/slsi_before_0006.dump로 복원")
