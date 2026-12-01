"""overseas_reason_rows · overseas_vendor_rows에도 is_final — 증감분석 · 외주용역업체 시트도 확정 버전을 따른다

비용(cost_entries.is_final)과 같은 규칙이다. 연구소(lab_code) · 기준연월 · 속보/실적마다 확정 버전의 행만 true.
지금 있는 원본(A) 행은 true, 버전 행은 false. 새 행은 트리거가 정한다(버전 행 false, 원본 행은 그 연구소에 다른
버전이 확정돼 있으면 false).

Revision ID: a2d6f8c1e357
Revises: f1c4a7e2b590
Create Date: 2026-12-01
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "a2d6f8c1e357"
down_revision: Union[str, None] = "f1c4a7e2b590"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLES = ("overseas_reason_rows", "overseas_vendor_rows")


def _fn(table: str) -> str:
    return f"""
CREATE OR REPLACE FUNCTION {table}_is_final_default() RETURNS trigger AS $$
BEGIN
  IF NEW.scenario_code <> 'A' THEN
    NEW.is_final := false;
  ELSIF EXISTS (
    SELECT 1 FROM {table} c
    WHERE c.lab_code = NEW.lab_code AND c.yyyymm = NEW.yyyymm AND c.version = NEW.version
      AND c.scenario_code <> 'A' AND c.is_final
  ) THEN
    NEW.is_final := false;
  ELSE
    NEW.is_final := true;
  END IF;
  RETURN NEW;
END $$ LANGUAGE plpgsql;
"""


def upgrade() -> None:
    for t in TABLES:
        op.add_column(
            t,
            sa.Column(
                "is_final", sa.Boolean(), nullable=False, server_default=sa.text("true"),
                comment="그 연구소·기준연월·속보/실적의 확정 버전 행인가(cost_entries.is_final과 같은 규칙). 새 행은 트리거가 정한다",
            ),
        )
        op.execute(f"UPDATE {t} SET is_final = (scenario_code = 'A')")
        op.execute(_fn(t))
        op.execute(f"CREATE TRIGGER trg_{t}_is_final BEFORE INSERT ON {t} FOR EACH ROW EXECUTE FUNCTION {t}_is_final_default()")


def downgrade() -> None:
    for t in TABLES:
        op.execute(f"DROP TRIGGER IF EXISTS trg_{t}_is_final ON {t}")
        op.execute(f"DROP FUNCTION IF EXISTS {t}_is_final_default()")
        op.drop_column(t, "is_final")
