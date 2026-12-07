"""안 쓰는 최종 시나리오 조회용 뷰 3개를 지운다.

Revision ID: 0009_drop_final_views
Revises: 0008_category_revisions
Create Date: 2026-12-02

v_cost_entries_final · v_overseas_reason_rows_final · v_overseas_vendor_rows_final — 앱 · 챗봇 · 화면 어디서도
읽지 않는다(최종 시나리오는 services/cost_adjust.final_month · final_map으로 고른다). 칸 목록이 만들 때 박혀서
원본 테이블에 칸을 더할 때마다 다시 만들어야 하는 비용만 남아 있었다. 뷰 코멘트는 뷰와 같이 지워진다.
"""
from typing import Sequence, Union

from alembic import op

revision: str = "0009_drop_final_views"
down_revision: Union[str, Sequence[str], None] = "0008_category_revisions"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

VIEWS = {
    "v_cost_entries_final": "cost_entries",
    "v_overseas_reason_rows_final": "overseas_reason_rows",
    "v_overseas_vendor_rows_final": "overseas_vendor_rows",
}


def upgrade() -> None:
    for view in VIEWS:
        op.execute(f"DROP VIEW IF EXISTS {view}")


def downgrade() -> None:
    for view, t in VIEWS.items():
        op.execute(
            f"CREATE VIEW {view} AS SELECT t.* FROM {t} t "
            "JOIN cost_scenarios s USING (account_key, yyyymm, version_type, scenario_code) WHERE s.is_final"
        )
        op.execute(f"COMMENT ON VIEW {view} IS '{t} 중 그 달 최종 시나리오(cost_scenarios.is_final)의 행만'")
