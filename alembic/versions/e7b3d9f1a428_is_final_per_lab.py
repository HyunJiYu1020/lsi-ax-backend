"""cost_entries.is_final을 연구소(범위)마다 — 트리거가 같은 scope_code 안에서만 본다

최종 확정을 연구소(파트)마다 따로 한다(SARC CPU는 버전 B, DSRA는 원본 …). 확정 버전 행만 is_final = true인
규칙은 그대로이고, "그 달에 다른 버전이 확정돼 있나"를 같은 연구소(scope_code) 안에서만 본다.

Revision ID: e7b3d9f1a428
Revises: d5a8c2e6f913
Create Date: 2026-11-30
"""

from typing import Sequence, Union

from alembic import op

revision: str = "e7b3d9f1a428"
down_revision: Union[str, None] = "d5a8c2e6f913"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _fn(per_scope: bool) -> str:
    scope = " AND c.scope_code = NEW.scope_code" if per_scope else ""
    return f"""
CREATE OR REPLACE FUNCTION cost_entries_is_final_default() RETURNS trigger AS $$
BEGIN
  IF NEW.scenario_code <> 'A' THEN
    NEW.is_final := false;
  ELSIF EXISTS (
    SELECT 1 FROM cost_entries c
    WHERE c.account_key = NEW.account_key AND c.yyyymm = NEW.yyyymm AND c.version = NEW.version{scope}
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
    op.execute(_fn(True))


def downgrade() -> None:
    op.execute(_fn(False))
