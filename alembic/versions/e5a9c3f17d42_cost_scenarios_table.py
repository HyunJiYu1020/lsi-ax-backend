"""시나리오를 테이블 하나(cost_scenarios)로 — 시나리오 한 개 = 한 줄, 값 테이블은 FK로 가리킨다

- cost_scenarios(account_key, yyyymm, version, scenario_code, scenario_name, is_final): 최종은 달마다 하나(부분 유니크).
- 시나리오 코드: 원본 A → ORG, 시나리오 B · C … → SV01 · SV02 …(글자 순서 그대로 번호).
- 값 테이블(cost_entries · cost_adjustments · overseas_reason_rows · overseas_vendor_rows)이 (account_key, yyyymm,
  version, scenario_code)로 cost_scenarios를 가리킨다(ON DELETE CASCADE). 증감분석 · 외주용역 행에는 account_key를 더한다.
- 행마다 있던 sel_code(생성 칼럼) · is_final · scenario_name과 is_final 트리거를 지운다.
- 원본 줄은 값이 처음 들어올 때 트리거(trg_*_origin_scenario)가 만든다.
- 조회용 뷰 v_cost_entries_final · v_overseas_reason_rows_final · v_overseas_vendor_rows_final(최종 시나리오의 행만).

Revision ID: e5a9c3f17d42
Revises: d3f8b1c6a925
Create Date: 2026-12-01
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "e5a9c3f17d42"
down_revision: Union[str, None] = "d3f8b1c6a925"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

VALUE_TABLES = ("cost_entries", "cost_adjustments", "overseas_reason_rows", "overseas_vendor_rows")
SHEETS = ("overseas_reason_rows", "overseas_vendor_rows")
# 원본 줄을 자동으로 만드는 테이블 — 원본 값이 처음 들어오는 곳. 조정은 시나리오에만 들어가서 cost_adjustments는 뺀다.
ORIGIN_TABLES = ("cost_entries", "overseas_reason_rows", "overseas_vendor_rows")
NEW_CHECK = "scenario_code ~ '^(ORG|SV(0[1-9]|[1-9][0-9]))$'"
OLD_CHECK = "scenario_code ~ '^[A-Z]$'"
SEL_CODE_EXPR = (
    "CASE version WHEN 'forecast' THEN 'M' ELSE 'A' END"
    " || lpad((yyyymm % 10000)::text, 4, '0') || scenario_code"
)
TO_NEW = "CASE WHEN scenario_code = 'A' THEN 'ORG' ELSE 'SV' || lpad((ascii(scenario_code) - 65)::text, 2, '0') END"
TO_OLD = "CASE WHEN scenario_code = 'ORG' THEN 'A' ELSE chr(65 + substr(scenario_code, 3)::int) END"

ORIGIN_FN = """
CREATE OR REPLACE FUNCTION ensure_origin_scenario() RETURNS trigger AS $$
BEGIN
  -- 그 달의 원본 줄이 없으면 만든다. 그 달에 최종이 아직 없으면 원본이 최종이다.
  IF NEW.scenario_code = 'ORG' THEN
    INSERT INTO cost_scenarios (account_key, yyyymm, version, scenario_code, scenario_name, is_final)
    SELECT NEW.account_key, NEW.yyyymm, NEW.version, 'ORG', '원본',
           NOT EXISTS (SELECT 1 FROM cost_scenarios s
                        WHERE s.account_key = NEW.account_key AND s.yyyymm = NEW.yyyymm
                          AND s.version = NEW.version AND s.is_final)
    ON CONFLICT DO NOTHING;
  END IF;
  RETURN NEW;
END $$ LANGUAGE plpgsql;
"""

# 되돌리기용 — d3f8b1c6a925의 is_final 트리거(그 달 최종 시나리오 코드를 따른다)
def _old_final_fn(table: str, month_where: str) -> str:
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


OLD_MONTH = {
    "cost_entries": "c.account_key = NEW.account_key AND c.yyyymm = NEW.yyyymm AND c.version = NEW.version",
    "overseas_reason_rows": "c.yyyymm = NEW.yyyymm AND c.version = NEW.version",
    "overseas_vendor_rows": "c.yyyymm = NEW.yyyymm AND c.version = NEW.version",
}


def _view(table: str) -> str:
    return (
        f"CREATE VIEW v_{table}_final AS SELECT t.* FROM {table} t "
        "JOIN cost_scenarios s USING (account_key, yyyymm, version, scenario_code) WHERE s.is_final"
    )


def upgrade() -> None:
    # 1) 행마다 있던 최종 트리거 · sel_code · 옛 코드 CHECK를 걷는다(코드를 바꾸기 전에)
    for t in ORIGIN_TABLES:
        op.execute(f"DROP TRIGGER IF EXISTS trg_{t}_is_final ON {t}")
        op.execute(f"DROP FUNCTION IF EXISTS {t}_is_final_default()")
    for t in VALUE_TABLES:
        op.execute(f"DROP INDEX IF EXISTS ix_{t}_sel_code")
        op.drop_column(t, "sel_code")
        op.drop_constraint(f"ck_{t}_scenario_code", t, type_="check")

    # 2) 증감분석 · 외주용역 행에 account_key(늘 overseas)
    for t in SHEETS:
        op.add_column(
            t,
            sa.Column(
                "account_key", sa.String(32), nullable=False, server_default=sa.text("'overseas'"),
                comment="accounts.key — 늘 overseas. cost_scenarios를 가리키는 FK의 한 칸",
            ),
        )

    # 3) cost_scenarios — 지금 있는 (계정 · 달 · 속보/실적 · 시나리오) 조합마다 한 줄. 이름 · 최종은 행에서 가져온다.
    op.create_table(
        "cost_scenarios",
        sa.Column("account_key", sa.String(32), sa.ForeignKey("accounts.key"), primary_key=True, comment='accounts.key ("overseas" …)'),
        sa.Column("yyyymm", sa.Integer, primary_key=True, comment="편성 기준 연월 YYYYMM 6자리 정수 (예: 202611)"),
        sa.Column("version", sa.String(10), primary_key=True, comment="forecast(속보) | actual(실적)"),
        sa.Column("scenario_code", sa.String(10), primary_key=True, comment="ORG(원본 — 연구소가 올린 값) | SV01 · SV02 …(시나리오, 그 달 안에서 만든 순서)"),
        sa.Column("scenario_name", sa.String(100), nullable=False, comment="시나리오 이름(사용자 입력). 원본은 '원본'"),
        sa.Column("is_final", sa.Boolean, nullable=False, server_default=sa.text("false"),
                  comment="그 달(계정·기준연월·속보/실적)의 최종 시나리오인가. 달마다 하나(uq_cost_scenarios_final). 보고·분석은 이 시나리오를 읽는다"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now(), comment="최초 입력 시각"),
        sa.Column("created_by_id", sa.Integer, sa.ForeignKey("users.id"), comment="최초 입력한 사용자 (users.id)"),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now(), comment="마지막 갱신 시각"),
        sa.Column("updated_by_id", sa.Integer, sa.ForeignKey("users.id"), comment="마지막으로 수정한 사용자 (users.id)"),
        sa.CheckConstraint("yyyymm / 100 BETWEEN 2000 AND 2999 AND yyyymm % 100 BETWEEN 1 AND 12", name="ck_cost_scenarios_yyyymm_format"),
        sa.CheckConstraint("version IN ('forecast', 'actual')", name="ck_cost_scenarios_version"),
        comment="시나리오(원본 ORG · 시나리오 SV01…) 한 개 = 한 줄. 계정×기준연월×속보/실적마다 최종(is_final)은 하나. "
                "값 테이블이 (account_key, yyyymm, version, scenario_code)로 가리킨다.",
    )
    op.execute("""
        INSERT INTO cost_scenarios (account_key, yyyymm, version, scenario_code, scenario_name, is_final, created_at)
        SELECT account_key, yyyymm, version, scenario_code, max(scenario_name), bool_or(is_final), min(created_at)
          FROM (
            SELECT account_key, yyyymm, version, scenario_code, scenario_name, is_final, created_at FROM cost_entries
            UNION ALL SELECT account_key, yyyymm, version, scenario_code, scenario_name, is_final, created_at FROM overseas_reason_rows
            UNION ALL SELECT account_key, yyyymm, version, scenario_code, scenario_name, is_final, created_at FROM overseas_vendor_rows
          ) x
         GROUP BY account_key, yyyymm, version, scenario_code
    """)
    # 조정만 있고 값 행이 없는 시나리오는 없다(조정은 값 행 위에 붙는다) — 혹시 있으면 이름 없는 줄로 만들어 FK를 맞춘다.
    op.execute("""
        INSERT INTO cost_scenarios (account_key, yyyymm, version, scenario_code, scenario_name, is_final)
        SELECT DISTINCT account_key, yyyymm, version, scenario_code, scenario_code, false FROM cost_adjustments
        ON CONFLICT DO NOTHING
    """)
    # 원본 줄이 없는 달(시나리오만 남은 달)에도 원본 줄을 둔다
    op.execute("""
        INSERT INTO cost_scenarios (account_key, yyyymm, version, scenario_code, scenario_name, is_final)
        SELECT DISTINCT account_key, yyyymm, version, 'A', '원본', false FROM cost_scenarios
        ON CONFLICT DO NOTHING
    """)
    # 최종이 둘 이상이면 원본만 남기고, 하나도 없으면 원본을 최종으로 — 달마다 정확히 하나
    op.execute("""
        UPDATE cost_scenarios s SET is_final = (s.scenario_code = 'A')
         WHERE (SELECT count(*) FROM cost_scenarios f
                 WHERE f.account_key = s.account_key AND f.yyyymm = s.yyyymm AND f.version = s.version AND f.is_final) <> 1
    """)

    # 4) 코드: A → ORG, B · C … → SV01 · SV02 …
    for t in ("cost_scenarios",) + VALUE_TABLES:
        op.execute(f"UPDATE {t} SET scenario_code = {TO_NEW}")
    for t in ("cost_entries", "overseas_reason_rows", "overseas_vendor_rows"):
        op.alter_column(t, "scenario_code", server_default=sa.text("'ORG'"))

    # 5) CHECK · 최종 하나 · FK · 원본 줄 트리거
    for t in ("cost_scenarios",) + VALUE_TABLES:
        op.create_check_constraint(f"ck_{t}_scenario_code", t, NEW_CHECK)
    op.execute("CREATE UNIQUE INDEX uq_cost_scenarios_final ON cost_scenarios (account_key, yyyymm, version) WHERE is_final")
    for t in VALUE_TABLES:
        op.create_foreign_key(
            f"fk_{t}_scenario", t, "cost_scenarios",
            ["account_key", "yyyymm", "version", "scenario_code"], ["account_key", "yyyymm", "version", "scenario_code"],
            ondelete="CASCADE",
        )
    op.execute(ORIGIN_FN)
    for t in ORIGIN_TABLES:
        op.execute(f"CREATE TRIGGER trg_{t}_origin_scenario BEFORE INSERT ON {t} FOR EACH ROW EXECUTE FUNCTION ensure_origin_scenario()")

    # 6) 행마다 있던 is_final · scenario_name을 지운다(cost_scenarios로 옮겼다)
    for t in ORIGIN_TABLES:
        op.drop_column(t, "is_final")
        op.drop_column(t, "scenario_name")

    # 7) 조회용 뷰 — 최종 시나리오의 행만(다른 개발 · 리포트가 조인 없이 쓴다)
    for t in ORIGIN_TABLES:
        op.execute(_view(t))
        op.execute(f"COMMENT ON VIEW v_{t}_final IS '{t} 중 그 달 최종 시나리오(cost_scenarios.is_final)의 행만'")


def downgrade() -> None:
    for t in ORIGIN_TABLES:
        op.execute(f"DROP VIEW IF EXISTS v_{t}_final")
    # is_final · scenario_name을 행으로 되돌린다
    for t in ORIGIN_TABLES:
        op.add_column(t, sa.Column("scenario_name", sa.String(100), nullable=False, server_default=sa.text("'원본'")))
        op.add_column(t, sa.Column("is_final", sa.Boolean, nullable=False, server_default=sa.text("true")))
        op.execute(f"""
            UPDATE {t} x SET scenario_name = s.scenario_name, is_final = s.is_final
              FROM cost_scenarios s
             WHERE s.account_key = x.account_key AND s.yyyymm = x.yyyymm AND s.version = x.version
               AND s.scenario_code = x.scenario_code
        """)
    for t in ORIGIN_TABLES:
        op.execute(f"DROP TRIGGER IF EXISTS trg_{t}_origin_scenario ON {t}")
    op.execute("DROP FUNCTION IF EXISTS ensure_origin_scenario()")
    for t in VALUE_TABLES:
        op.drop_constraint(f"fk_{t}_scenario", t, type_="foreignkey")
        op.drop_constraint(f"ck_{t}_scenario_code", t, type_="check")
        op.execute(f"UPDATE {t} SET scenario_code = {TO_OLD}")
        op.create_check_constraint(f"ck_{t}_scenario_code", t, OLD_CHECK)
    for t in ORIGIN_TABLES:
        op.alter_column(t, "scenario_code", server_default=sa.text("'A'"))
    op.drop_table("cost_scenarios")
    for t in SHEETS:
        op.drop_column(t, "account_key")
    for t in VALUE_TABLES:
        op.add_column(t, sa.Column("sel_code", sa.String(10), sa.Computed(SEL_CODE_EXPR, persisted=True)))
        op.execute(f"CREATE INDEX ix_{t}_sel_code ON {t} (sel_code)") if t != "cost_adjustments" else None
    for t, where in OLD_MONTH.items():
        op.execute(_old_final_fn(t, where))
        op.execute(f"CREATE TRIGGER trg_{t}_is_final BEFORE INSERT ON {t} FOR EACH ROW EXECUTE FUNCTION {t}_is_final_default()")
