"""해외연구소 기준정보 이력을 yyyymm(INTEGER) 하나로 — 연구소 · 인력/임금인상률 · CP 계약

- overseas_lab_revisions · overseas_cp_rows · overseas_cp_rates: effective_from("YYYY-MM") → yyyymm(INTEGER).
  "처음부터"('0000-01')는 0.
- overseas_lab_revisions: memo · country · is_deleted를 이력에 같이 남긴다(그 달 값으로 조회되게).
- overseas_labs: is_deleted — 삭제해도 행을 지우지 않는다(지난 달 조회에는 남아 있어야 한다).
- overseas_lab_hr_metrics: year + month → yyyymm(버전이 만들어진 편성 기준월). year는 차수(V1 …)를 세는 단위라 남긴다.

Revision ID: b3e8d1a4c7f2
Revises: a7c2e4f19b38
Create Date: 2026-12-01
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "b3e8d1a4c7f2"
down_revision: Union[str, None] = "a7c2e4f19b38"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

YYYYMM_CHECK = "yyyymm / 100 BETWEEN 2000 AND 2999 AND yyyymm % 100 BETWEEN 1 AND 12"
REF_CHECK = f"yyyymm = 0 OR ({YYYYMM_CHECK})"
REF_COMMENT = "이 값이 적용되기 시작하는 편성 기준연월 YYYYMM 정수. 0 = 처음부터(이력이 생기기 전부터 쓰던 값)"

# (테이블, 지울 유니크, 새 유니크 칼럼, 지울 체크)
SNAPSHOT_TABLES = (
    ("overseas_lab_revisions", "uq_overseas_lab_revisions_key", ["lab_code", "yyyymm"], "ck_overseas_lab_revisions_effective_from_format"),
    ("overseas_cp_rows", "uq_overseas_cp_rows_key", ["year", "yyyymm", "poc_type", "poc_proj", "title"], "ck_overseas_cp_rows_effective_from_format"),
    ("overseas_cp_rates", "uq_overseas_cp_rates_key", ["year", "yyyymm", "cl"], "ck_overseas_cp_rates_effective_from_format"),
)


def upgrade() -> None:
    for table, uq, cols, ck in SNAPSHOT_TABLES:
        op.add_column(table, sa.Column("yyyymm", sa.Integer(), nullable=True, comment=REF_COMMENT))
        op.execute(
            f"UPDATE {table} SET yyyymm = CASE WHEN effective_from = '0000-01' THEN 0 "
            f"ELSE replace(effective_from, '-', '')::int END"
        )
        op.alter_column(table, "yyyymm", nullable=False)
        op.drop_constraint(uq, table, type_="unique")
        op.drop_constraint(ck, table, type_="check")
        op.drop_column(table, "effective_from")
        op.create_unique_constraint(uq, table, cols)
        op.create_check_constraint(f"ck_{table}_yyyymm", table, REF_CHECK)

    op.add_column(
        "overseas_lab_revisions",
        sa.Column("memo", sa.Text(), nullable=False, server_default="", comment="그 시점의 메모"),
    )
    op.add_column(
        "overseas_lab_revisions",
        sa.Column("country", sa.String(20), nullable=False, server_default="", comment="그 시점의 소재 국가"),
    )
    op.add_column(
        "overseas_lab_revisions",
        sa.Column("is_deleted", sa.Boolean(), nullable=False, server_default=sa.false(), comment="그 시점에 삭제된 연구소인가"),
    )
    # 지금까지의 이력에는 메모 · 국가가 없었다 — 지금 값으로 채워 둔다(그 전 값은 남아 있지 않다).
    op.execute(
        "UPDATE overseas_lab_revisions r SET memo = l.memo, country = l.country "
        "FROM (SELECT DISTINCT ON (lab_code) lab_code, memo, country FROM overseas_labs ORDER BY lab_code, pk) l "
        "WHERE l.lab_code = r.lab_code"
    )
    op.add_column(
        "overseas_labs",
        sa.Column(
            "is_deleted", sa.Boolean(), nullable=False, server_default=sa.false(),
            comment="삭제됨. 행은 지우지 않는다 — 지난 달 기준정보를 조회하면 삭제 전 값이 나와야 한다",
        ),
    )

    op.add_column(
        "overseas_lab_hr_metrics",
        sa.Column("yyyymm", sa.Integer(), nullable=True, comment="이 버전이 저장된 편성 기준연월 YYYYMM 정수. 이 달에만 고칠 수 있다"),
    )
    op.execute("UPDATE overseas_lab_hr_metrics SET yyyymm = year * 100 + month")
    op.alter_column("overseas_lab_hr_metrics", "yyyymm", nullable=False)
    op.drop_constraint("ck_overseas_lab_hr_metrics_month", "overseas_lab_hr_metrics", type_="check")
    op.drop_column("overseas_lab_hr_metrics", "month")
    op.create_check_constraint("ck_overseas_lab_hr_metrics_yyyymm", "overseas_lab_hr_metrics", YYYYMM_CHECK)


def downgrade() -> None:
    op.add_column("overseas_lab_hr_metrics", sa.Column("month", sa.SmallInteger(), nullable=True, comment="기준 월 (1~12)"))
    op.execute("UPDATE overseas_lab_hr_metrics SET month = yyyymm % 100")
    op.alter_column("overseas_lab_hr_metrics", "month", nullable=False)
    op.drop_constraint("ck_overseas_lab_hr_metrics_yyyymm", "overseas_lab_hr_metrics", type_="check")
    op.drop_column("overseas_lab_hr_metrics", "yyyymm")
    op.create_check_constraint("ck_overseas_lab_hr_metrics_month", "overseas_lab_hr_metrics", "month BETWEEN 1 AND 12")

    op.drop_column("overseas_labs", "is_deleted")
    for col in ("is_deleted", "country", "memo"):
        op.drop_column("overseas_lab_revisions", col)

    old_cols = {
        "overseas_lab_revisions": ["lab_code", "effective_from"],
        "overseas_cp_rows": ["year", "effective_from", "poc_type", "poc_proj", "title"],
        "overseas_cp_rates": ["year", "effective_from", "cl"],
    }
    for table, uq, _cols, ck in SNAPSHOT_TABLES:
        op.add_column(table, sa.Column("effective_from", sa.String(7), nullable=True))
        op.execute(
            f"UPDATE {table} SET effective_from = CASE WHEN yyyymm = 0 THEN '0000-01' "
            f"ELSE (yyyymm / 100)::text || '-' || lpad((yyyymm % 100)::text, 2, '0') END"
        )
        op.alter_column(table, "effective_from", nullable=False)
        op.drop_constraint(uq, table, type_="unique")
        op.drop_constraint(f"ck_{table}_yyyymm", table, type_="check")
        op.drop_column(table, "yyyymm")
        op.create_unique_constraint(uq, table, old_cols[table])
        op.create_check_constraint(ck, table, r"effective_from ~ '^\d{4}-(0[1-9]|1[0-2])$'")
