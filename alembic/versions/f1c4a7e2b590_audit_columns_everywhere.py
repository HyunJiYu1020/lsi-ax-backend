"""모든 테이블에 생성자 · 생성일시 · 수정자 · 수정일시(created_by_id · created_at · updated_by_id · updated_at)

모델 공통 부모(app/db/session.AuditColumns)가 네 칸을 모든 테이블에 준다. 빠져 있던 칸만 더한다. 일시 칸은
지금 시각으로 채워 두고(NOT NULL), *_by_id는 비워 둔다(로그인이 붙으면 채운다).

Revision ID: f1c4a7e2b590
Revises: e7b3d9f1a428
Create Date: 2026-12-01
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "f1c4a7e2b590"
down_revision: Union[str, None] = "e7b3d9f1a428"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# 테이블 → 빠져 있던 칸
MISSING: dict[str, tuple[str, ...]] = {
    "account_progress": ('created_at', 'created_by_id'),
    "account_steps": ('created_at', 'created_by_id', 'updated_at', 'updated_by_id'),
    "accounts": ('created_at', 'created_by_id'),
    "anomaly_rule_logs": ('created_at', 'created_by_id', 'updated_at', 'updated_by_id'),
    "anomaly_rules": ('created_at', 'created_by_id', 'updated_by_id'),
    "carry_defs": ('created_by_id', 'updated_at', 'updated_by_id'),
    "close_account_criteria": ('created_at', 'created_by_id', 'updated_by_id'),
    "close_account_stages": ('created_at', 'created_by_id', 'updated_by_id'),
    "close_match_rules": ('created_by_id', 'updated_at', 'updated_by_id'),
    "close_voucher_maps": ('created_at', 'created_by_id', 'updated_by_id'),
    "close_vouchers": ('created_at', 'created_by_id', 'updated_at', 'updated_by_id'),
    "common_code_groups": ('created_at', 'created_by_id', 'updated_at', 'updated_by_id'),
    "cost_adjustments": ('created_at', 'created_by_id'),
    "cost_entry_details": ('created_at', 'created_by_id'),
    "error_logs": ('created_by_id', 'updated_at', 'updated_by_id'),
    "fx_applied_rates": ('created_at', 'created_by_id', 'updated_at', 'updated_by_id'),
    "guidelines": ('created_by_id', 'updated_by_id'),
    "management_plan_account_status": ('created_at', 'created_by_id'),
    "management_plan_entry_details": ('created_at', 'created_by_id'),
    "mst_asset_classes": ('created_at', 'created_by_id', 'updated_by_id'),
    "mst_change_logs": ('created_at', 'created_by_id', 'updated_at', 'updated_by_id'),
    "mst_change_rows": ('created_at', 'created_by_id', 'updated_at', 'updated_by_id'),
    "mst_cost_element_snapshots": ('created_by_id', 'updated_at', 'updated_by_id'),
    "mst_cost_elements": ('created_at', 'created_by_id', 'updated_by_id'),
    "mst_dept_codes": ('created_at', 'created_by_id', 'updated_by_id'),
    "mst_fx_rates": ('created_at', 'created_by_id', 'updated_at', 'updated_by_id'),
    "mst_plm_tasks": ('created_at', 'created_by_id', 'updated_by_id'),
    "mst_products": ('created_at', 'created_by_id', 'updated_by_id'),
    "overseas_actual_first_rows": ('created_by_id', 'updated_by_id'),
    "overseas_cost_headers": ('created_at', 'created_by_id', 'updated_at', 'updated_by_id'),
    "overseas_cp_rows": ('created_at', 'created_by_id', 'updated_at', 'updated_by_id'),
    "overseas_fx_rule_overrides": ('created_by_id', 'updated_by_id'),
    "overseas_lab_revisions": ('created_by_id', 'updated_at', 'updated_by_id'),
    "overseas_lab_sheets": ('created_at', 'created_by_id', 'updated_at', 'updated_by_id'),
    "overseas_labs": ('created_at', 'created_by_id', 'updated_at', 'updated_by_id'),
    "overseas_reason_rows": ('created_at', 'created_by_id', 'updated_at', 'updated_by_id'),
    "overseas_vendor_row_details": ('created_at', 'created_by_id', 'updated_at', 'updated_by_id'),
    "overseas_vendor_rows": ('created_at', 'created_by_id', 'updated_at', 'updated_by_id'),
    "row_aliases": ('created_by_id', 'updated_by_id'),
    "text_translations": ('created_by_id', 'updated_by_id'),
    "uploads": ('created_at', 'created_by_id', 'updated_at', 'updated_by_id'),
    "users": ('created_by_id', 'updated_at', 'updated_by_id'),
    "variance_drivers": ('created_by_id', 'updated_by_id'),
    "variance_reasons": ('created_by_id', 'updated_by_id'),
    "version_account_status": ('created_at', 'created_by_id', 'updated_by_id')
}

COMMENTS = {
    "created_at": "최초 입력 시각",
    "created_by_id": "최초 입력한 사용자 (users.id)",
    "updated_at": "마지막 갱신 시각",
    "updated_by_id": "마지막으로 수정한 사용자 (users.id)",
}


def _column(name: str) -> sa.Column:
    if name.endswith("_at"):
        return sa.Column(name, sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now(), comment=COMMENTS[name])
    return sa.Column(name, sa.Integer(), nullable=True, comment=COMMENTS[name])


def upgrade() -> None:
    for table, cols in MISSING.items():
        for col in cols:
            op.add_column(table, _column(col))
            if col.endswith("_by_id"):
                op.create_foreign_key(f"fk_{table}_{col}_users", table, "users", [col], ["id"])


def downgrade() -> None:
    for table, cols in MISSING.items():
        for col in reversed(cols):
            if col.endswith("_by_id"):
                op.drop_constraint(f"fk_{table}_{col}_users", table, type_="foreignkey")
            op.drop_column(table, col)
