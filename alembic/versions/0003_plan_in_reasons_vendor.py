"""경영계획(version_type=plan)을 증감사유 · 외주용역 · 연구소 증감사유 회신 테이블에 담는다.

Revision ID: 0003_plan_in_reasons_vendor
Revises: 0002_sync_comments
Create Date: 2026-12-02

세 테이블(variance_reasons · overseas_vendor_rows · overseas_reason_rows)에 version_code를 둔다.
- 속보 · 실적 행은 ''(빈 문자열), 경영계획 행은 그 차수('P00' · 'P02' — management_plan_versions.version_code).
- 경영계획 행의 yyyymm은 계획 연도*100+1(2027년 계획 → 202701). 같은 연도의 차수는 version_code가 가른다.
- version_type CHECK에 plan을 더하고, "plan ⇔ version_code가 비어 있지 않음" · "plan이면 yyyymm의 월 자리가 01"을 CHECK로 둔다.
- 유니크 키에 version_code를 넣는다 — 2027년 계획 행(202701, 'P00')과 2027년 1월 속보 행(202701, '')이 갈린다.

시나리오 FK(account_key, yyyymm, version_type, scenario_code → cost_scenarios): 경영계획은 시나리오가 없다.
그래서 cost_scenarios에 plan을 허용하되 원본(ORG) 한 줄만 두게 하고(ck_cost_scenarios_plan_origin), 값 테이블의
경영계획 행도 늘 ORG다(ck_*_plan_origin). 그 한 줄은 트리거 ensure_origin_scenario()가 첫 행이 들어올 때 만든다
(트리거는 NEW.version_type을 그대로 쓰므로 바꿀 것이 없다). 차수는 cost_scenarios 키에 넣지 않는다 — 같은 연도
차수들이 원본 한 줄을 같이 가리킨다. FK · 트리거 · 최종 시나리오 읽기(session.FINAL_VIEW)가 속보 · 실적과 같은 길로 돈다.

뷰 v_overseas_reason_rows_final · v_overseas_vendor_rows_final은 칸 목록이 만들 때 박히므로 다시 만들어 version_code를 싣는다.
"""
from pathlib import Path
from typing import Sequence, Union

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0003_plan_in_reasons_vendor"
down_revision: Union[str, Sequence[str], None] = "0002_sync_comments"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

COMMENTS_SQL = Path(__file__).with_suffix(".sql")

PLAN_VERSION_CODE_CHECK = "(version_type = 'plan') = (version_code <> '')"
PLAN_YYYYMM_CHECK = "version_type <> 'plan' OR yyyymm % 100 = 1"
PLAN_ORIGIN_CHECK = "version_type <> 'plan' OR scenario_code = 'ORG'"

VIEWS = {
    "v_overseas_reason_rows_final": "overseas_reason_rows",
    "v_overseas_vendor_rows_final": "overseas_vendor_rows",
}


def upgrade() -> None:
    for view in VIEWS:
        op.execute(f"DROP VIEW {view}")

    # cost_scenarios — 경영계획은 원본 한 줄만
    op.execute("ALTER TABLE cost_scenarios DROP CONSTRAINT ck_cost_scenarios_version_type")
    op.execute(
        "ALTER TABLE cost_scenarios ADD CONSTRAINT ck_cost_scenarios_version_type "
        "CHECK (version_type IN ('forecast', 'actual', 'plan'))"
    )
    op.execute(f"ALTER TABLE cost_scenarios ADD CONSTRAINT ck_cost_scenarios_plan_origin CHECK ({PLAN_ORIGIN_CHECK})")

    # variance_reasons
    op.execute("ALTER TABLE variance_reasons ADD COLUMN version_code VARCHAR(4) NOT NULL DEFAULT ''")
    op.execute("ALTER TABLE variance_reasons DROP CONSTRAINT ck_overseas_variance_reasons_version_type")
    op.execute(
        "ALTER TABLE variance_reasons ADD CONSTRAINT ck_overseas_variance_reasons_version_type "
        "CHECK (version_type IN ('forecast', 'actual', 'plan'))"
    )
    op.execute(f"ALTER TABLE variance_reasons ADD CONSTRAINT ck_variance_reasons_version_code CHECK ({PLAN_VERSION_CODE_CHECK})")
    op.execute(f"ALTER TABLE variance_reasons ADD CONSTRAINT ck_variance_reasons_plan_yyyymm CHECK ({PLAN_YYYYMM_CHECK})")
    op.execute("ALTER TABLE variance_reasons DROP CONSTRAINT uq_variance_reasons_key")
    op.execute(
        "ALTER TABLE variance_reasons ADD CONSTRAINT uq_variance_reasons_key UNIQUE "
        "(account_key, yyyymm, version_type, version_code, stage, base_version, period, lab_scope, category_key)"
    )

    # overseas_reason_rows · overseas_vendor_rows
    keys = {
        "overseas_reason_rows": "lab_code, yyyymm, version_code, category_key, block, scenario_code",
        "overseas_vendor_rows": "lab_code, yyyymm, version_code, row_no, scenario_code",
    }
    for t, key in keys.items():
        op.execute(f"ALTER TABLE {t} ADD COLUMN version_code VARCHAR(4) NOT NULL DEFAULT ''")
        op.execute(f"ALTER TABLE {t} DROP CONSTRAINT ck_{t}_version_type")
        op.execute(f"ALTER TABLE {t} ADD CONSTRAINT ck_{t}_version_type CHECK (version_type IN ('forecast', 'actual', 'plan'))")
        op.execute(f"ALTER TABLE {t} ADD CONSTRAINT ck_{t}_version_code CHECK ({PLAN_VERSION_CODE_CHECK})")
        op.execute(f"ALTER TABLE {t} ADD CONSTRAINT ck_{t}_plan_yyyymm CHECK ({PLAN_YYYYMM_CHECK})")
        op.execute(f"ALTER TABLE {t} ADD CONSTRAINT ck_{t}_plan_origin CHECK ({PLAN_ORIGIN_CHECK})")
        op.execute(f"ALTER TABLE {t} DROP CONSTRAINT uq_{t}_key")
        op.execute(f"ALTER TABLE {t} ADD CONSTRAINT uq_{t}_key UNIQUE ({key})")

    for view, t in VIEWS.items():
        op.execute(
            f"CREATE VIEW {view} AS SELECT t.* FROM {t} t "
            "JOIN cost_scenarios s USING (account_key, yyyymm, version_type, scenario_code) WHERE s.is_final"
        )
        op.execute(f"COMMENT ON VIEW {view} IS '{t} 중 그 달 최종 시나리오(cost_scenarios.is_final)의 행만'")

    # 코멘트 — 드라이버 연결에 파라미터 없이 넘긴다(코멘트 속 '%'를 자리표시자로 읽지 않게).
    raw = op.get_bind().connection.driver_connection
    raw.execute(COMMENTS_SQL.read_text(encoding="utf-8"))


def downgrade() -> None:
    raise NotImplementedError("경영계획 칸(version_code)은 되돌리지 않는다 — slsi.dump로 복원")
