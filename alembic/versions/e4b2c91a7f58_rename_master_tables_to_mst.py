"""기준정보 원천 마스터 테이블을 mst_ 접두어로 통일한다.

ref_* 8개 + fx_rates. 규칙은 "기준정보 화면에 있으면"이 아니라 **"원천 마스터 데이터면"**이다 —
그래서 fx_rates(업로드한 환율 원본)는 들어오고, fx_applied_rates(버전 확정 시 계산된 결과)와
close_dept_rules·overseas_fx_rule_overrides(도메인 규칙 — 각자 화면·수명주기가 그 도메인에
묶여 있다)는 들어오지 않는다.

이름만 바꾼다 — 데이터·제약 내용은 그대로다. 제약·인덱스·시퀀스 이름도 같이 바꾸는 이유:
테이블만 바꾸면 uq_ref_* 제약이 mst_* 테이블에 붙어 남는데, 그 이름은 alembic autogenerate가
모델(uq_mst_*)과 비교할 때마다 가짜 diff를 만든다.

Revision ID: e4b2c91a7f58
Revises: c7e1a93f45d2
Create Date: 2026-11-26
"""

from typing import Sequence, Union

from alembic import op

revision: str = "e4b2c91a7f58"
down_revision: Union[str, None] = "c7e1a93f45d2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# (옛 테이블, 새 테이블)
TABLES = [
    ("ref_cost_elements", "mst_cost_elements"),
    ("ref_cost_element_snapshots", "mst_cost_element_snapshots"),
    ("ref_asset_classes", "mst_asset_classes"),
    ("ref_dept_codes", "mst_dept_codes"),
    ("ref_plm_tasks", "mst_plm_tasks"),
    ("ref_products", "mst_products"),
    ("ref_change_logs", "mst_change_logs"),
    ("ref_change_rows", "mst_change_rows"),
    ("fx_rates", "mst_fx_rates"),
]

# (테이블(새 이름 기준), 옛 제약명, 새 제약명) — PK·UNIQUE·CHECK·FK 전부 RENAME CONSTRAINT로 간다
CONSTRAINTS = [
    # PK
    *[(new, f"{old}_pkey", f"{new}_pkey") for old, new in TABLES],
    # UNIQUE
    ("mst_cost_elements", "uq_ref_cost_elements_key", "uq_mst_cost_elements_key"),
    ("mst_cost_element_snapshots", "uq_ref_cost_element_snapshots_key", "uq_mst_cost_element_snapshots_key"),
    ("mst_asset_classes", "uq_ref_asset_classes_key", "uq_mst_asset_classes_key"),
    ("mst_dept_codes", "uq_ref_dept_codes_key", "uq_mst_dept_codes_key"),
    ("mst_plm_tasks", "uq_ref_plm_tasks_key", "uq_mst_plm_tasks_key"),
    ("mst_products", "uq_ref_products_key", "uq_mst_products_key"),
    ("mst_fx_rates", "uq_fx_rates_ym_currency_kind", "uq_mst_fx_rates_ym_currency_kind"),
    # CHECK
    ("mst_cost_elements", "ck_ref_cost_elements_code_not_empty", "ck_mst_cost_elements_code_not_empty"),
    ("mst_cost_element_snapshots", "ck_ref_cost_element_snapshots_kind", "ck_mst_cost_element_snapshots_kind"),
    ("mst_cost_element_snapshots", "ck_ref_cost_element_snapshots_seq", "ck_mst_cost_element_snapshots_seq"),
    ("mst_asset_classes", "ck_ref_asset_classes_class_not_empty", "ck_mst_asset_classes_class_not_empty"),
    ("mst_dept_codes", "ck_ref_dept_codes_kind", "ck_mst_dept_codes_kind"),
    ("mst_dept_codes", "ck_ref_dept_codes_seq", "ck_mst_dept_codes_seq"),
    ("mst_dept_codes", "ck_ref_dept_codes_state", "ck_mst_dept_codes_state"),
    ("mst_plm_tasks", "ck_ref_plm_tasks_code_not_empty", "ck_mst_plm_tasks_code_not_empty"),
    ("mst_plm_tasks", "ck_ref_plm_tasks_kind", "ck_mst_plm_tasks_kind"),
    ("mst_plm_tasks", "ck_ref_plm_tasks_seq", "ck_mst_plm_tasks_seq"),
    ("mst_products", "ck_ref_products_device_not_empty", "ck_mst_products_device_not_empty"),
    ("mst_products", "ck_ref_products_kind", "ck_mst_products_kind"),
    ("mst_products", "ck_ref_products_seq", "ck_mst_products_seq"),
    ("mst_change_logs", "ck_ref_change_logs_how", "ck_mst_change_logs_how"),
    ("mst_change_logs", "ck_ref_change_logs_table_key", "ck_mst_change_logs_table_key"),
    ("mst_change_rows", "ck_ref_change_rows_change", "ck_mst_change_rows_change"),
    ("mst_fx_rates", "ck_fx_rates_kind", "ck_mst_fx_rates_kind"),
    ("mst_fx_rates", "ck_fx_rates_year_month_format", "ck_mst_fx_rates_year_month_format"),
    # FK (ref_change_rows → ref_change_logs)
    ("mst_change_rows", "ref_change_rows_log_id_fkey", "mst_change_rows_log_id_fkey"),
]

# 단독 인덱스 (제약에 딸린 인덱스는 위 RENAME CONSTRAINT가 같이 바꾼다)
INDEXES = [
    ("ix_ref_cost_elements_year_code", "ix_mst_cost_elements_year_code"),
    ("ix_ref_plm_tasks_status", "ix_mst_plm_tasks_status"),
    ("ix_ref_change_logs_table_scope", "ix_mst_change_logs_table_scope"),
    ("ix_ref_change_rows_log", "ix_mst_change_rows_log"),
]

# id 시퀀스 — 테이블 RENAME은 owned 시퀀스 이름을 안 바꾼다. 남겨 두면 덤프·장애 분석 때
# ref_* 시퀀스가 mst_* 테이블에 붙어 있는 수수께끼가 된다.
SEQUENCES = [(f"{old}_id_seq", f"{new}_id_seq") for old, new in TABLES]


def upgrade() -> None:
    for old, new in TABLES:
        op.rename_table(old, new)
    for table, old, new in CONSTRAINTS:
        op.execute(f'ALTER TABLE {table} RENAME CONSTRAINT "{old}" TO "{new}"')
    for old, new in INDEXES:
        op.execute(f'ALTER INDEX "{old}" RENAME TO "{new}"')
    for old, new in SEQUENCES:
        op.execute(f'ALTER SEQUENCE "{old}" RENAME TO "{new}"')


def downgrade() -> None:
    for old, new in SEQUENCES:
        op.execute(f'ALTER SEQUENCE "{new}" RENAME TO "{old}"')
    for old, new in INDEXES:
        op.execute(f'ALTER INDEX "{new}" RENAME TO "{old}"')
    for table, old, new in CONSTRAINTS:
        op.execute(f'ALTER TABLE {table} RENAME CONSTRAINT "{new}" TO "{old}"')
    for old, new in TABLES:
        op.rename_table(new, old)
