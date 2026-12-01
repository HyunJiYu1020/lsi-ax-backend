"""최종 버전은 달(계정 · 기준연월 · 속보/실적) 전체에 하나 — 새 행의 is_final을 그 달의 최종 버전 코드로 정한다

새 행은 그 달에 이미 최종인 행의 버전과 같으면 true, 아니면 false다(그 달에 행이 하나도 없으면 원본 A가 최종).
버전이 최종인 달에 원본으로 새로 올라온 행은 최종이 아니다 — 그 연구소는 최종 버전에 값을 넣어야 읽힌다.
증감분석 · 외주용역업체 시트 행도 같은 규칙이다.

Revision ID: d3f8b1c6a925
Revises: c7d2e9a4b118
Create Date: 2026-12-01
"""

from typing import Sequence, Union

from alembic import op

revision: str = "d3f8b1c6a925"
down_revision: Union[str, None] = "c7d2e9a4b118"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SHEETS = ("overseas_reason_rows", "overseas_vendor_rows")


def _month_fn(table: str, month_where: str) -> str:
    return f"""
CREATE OR REPLACE FUNCTION {table}_is_final_default() RETURNS trigger AS $$
DECLARE fin text;
BEGIN
  SELECT c.scenario_code INTO fin FROM {table} c
   WHERE {month_where} AND c.is_final
   LIMIT 1;
  NEW.is_final := NEW.scenario_code = COALESCE(fin, 'A');
  RETURN NEW;
END $$ LANGUAGE plpgsql;
"""


def _scope_fn(table: str, scope_where: str) -> str:
    return f"""
CREATE OR REPLACE FUNCTION {table}_is_final_default() RETURNS trigger AS $$
BEGIN
  IF NEW.scenario_code <> 'A' THEN
    NEW.is_final := false;
  ELSIF EXISTS (
    SELECT 1 FROM {table} c
    WHERE {scope_where} AND c.scenario_code <> 'A' AND c.is_final
  ) THEN
    NEW.is_final := false;
  ELSE
    NEW.is_final := true;
  END IF;
  RETURN NEW;
END $$ LANGUAGE plpgsql;
"""


COST_MONTH = "c.account_key = NEW.account_key AND c.yyyymm = NEW.yyyymm AND c.version = NEW.version"
SHEET_MONTH = "c.yyyymm = NEW.yyyymm AND c.version = NEW.version"


def upgrade() -> None:
    op.execute(_month_fn("cost_entries", COST_MONTH))
    for t in SHEETS:
        op.execute(_month_fn(t, SHEET_MONTH))


def downgrade() -> None:
    op.execute(_scope_fn("cost_entries", COST_MONTH + " AND c.scope_code = NEW.scope_code"))
    for t in SHEETS:
        op.execute(_scope_fn(t, "c.lab_code = NEW.lab_code AND " + SHEET_MONTH))
