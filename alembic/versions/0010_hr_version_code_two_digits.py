"""인력 · 임금인상률 차수를 두 자리(V01 … V99)로 — 시나리오 코드(SV01 …)와 같은 모양.

Revision ID: 0010_hr_version_code_two_digits
Revises: 0009_drop_final_views
Create Date: 2026-12-03

한 자리(V1 … V9) 값은 앞에 0을 붙인다. 글자 순 정렬이 차수 순과 같아진다(V10이 V2 뒤).
"""
from typing import Sequence, Union

from alembic import op

revision: str = "0010_hr_version_code_two_digits"
down_revision: Union[str, Sequence[str], None] = "0009_drop_final_views"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

COMMENT = '차수 "V01", "V02" … "V99" 서버가 매긴다. 구분 · 연도마다 따로 세고 해가 바뀌면 V01부터 다시. (구분, 연도, 버전코드)가 같은 행들이 버전 하나다'
OLD_COMMENT = '차수 "V1", "V2" … 서버가 매긴다. 구분 · 연도마다 따로 세고 해가 바뀌면 V1부터 다시. (구분, 연도, 버전코드)가 같은 행들이 버전 하나다'


def upgrade() -> None:
    op.execute("UPDATE overseas_lab_hr_metrics SET version_code = 'V0' || substr(version_code, 2) WHERE version_code ~ '^V[1-9]$'")
    op.create_check_constraint(
        "ck_overseas_lab_hr_metrics_version_code", "overseas_lab_hr_metrics", "version_code ~ '^V(0[1-9]|[1-9][0-9])$'"
    )
    op.execute(f"COMMENT ON COLUMN overseas_lab_hr_metrics.version_code IS '{COMMENT}'")


def downgrade() -> None:
    op.drop_constraint("ck_overseas_lab_hr_metrics_version_code", "overseas_lab_hr_metrics", type_="check")
    op.execute("UPDATE overseas_lab_hr_metrics SET version_code = 'V' || substr(version_code, 3) WHERE version_code ~ '^V0[1-9]$'")
    op.execute(f"COMMENT ON COLUMN overseas_lab_hr_metrics.version_code IS '{OLD_COMMENT}'")
