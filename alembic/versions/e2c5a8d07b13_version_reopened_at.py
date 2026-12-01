"""versions · management_plan_versions.reopened_at — 완료됐던 버전이 다시 작성 중으로 돌아간 날

버전 완료를 사람이 누르지 않고 계정 확정에서 따라오게 바꿨다(모든 계정 완료 → 버전 완료, 완료된
계정을 하나라도 확정 취소 → 작성 중 + 완료 일자 삭제). 완료 일자를 지우면 "한 번 완료됐다가 값이
바뀌었다"는 사실이 같이 사라지므로 그 날을 따로 남긴다 — 다음 버전 화면은 이 값으로 "직전 버전 값
변경됨, 전실행 비교 값이 바뀌었습니다"를 띄운다.

compare_plan_no: 경영계획 버전을 볼 때 "전실행"은 같은 해 이전 차수다. 어느 차수와 맞댈지 담당자가
고를 수 있게 하고, 그 선택을 버전 행에 둔다(브라우저에 두면 자리마다 다른 비교가 보인다).

Revision ID: e2c5a8d07b13
Revises: d4e8b2a6c913
Create Date: 2026-11-30
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "e2c5a8d07b13"
down_revision: Union[str, None] = "d4e8b2a6c913"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "versions",
        sa.Column("reopened_at", sa.Date(), nullable=True, comment="완료됐다가 작성 중으로 돌아간 날 (마지막 한 번)"),
    )
    op.add_column(
        "management_plan_versions",
        sa.Column("reopened_at", sa.Date(), nullable=True, comment="확정됐다가 작성 중으로 돌아간 날 (마지막 한 번)"),
    )
    op.add_column(
        "management_plan_versions",
        sa.Column(
            "compare_plan_no", sa.String(length=4), nullable=True,
            comment="이 차수를 볼 때 전실행으로 비교할 같은 해 이전 차수 (NULL이면 바로 앞 차수)",
        ),
    )


def downgrade() -> None:
    op.drop_column("management_plan_versions", "compare_plan_no")
    op.drop_column("management_plan_versions", "reopened_at")
    op.drop_column("versions", "reopened_at")
