"""CP 계약에 차수(version) — "6월부터 2차"를 사람이 부를 수 있게.

연 1회 올리는 파일이지만 한 해에 여러 번 올라온다. 지금도 그 상황은 맞게 돌고 있었다 —
effective_from이 보고 있는 버전 이하인 최신 세트를 읽으니, 6월에 올린 세트는 6월 이후 버전만
보고 1~5월 버전은 그 전 세트를 본다. 없던 건 그 세트를 **부를 이름**이다. 화면에서 과거 계약을
꺼내 보려면 "2026-06 세트" 대신 "2차"라고 말할 수 있어야 한다.

차수를 계산해 내지 않고 컬럼으로 두는 이유: "effective_from 순번"으로 매길 수도 있지만, 뒤늦게
과거 달 세트를 끼워 넣는 순간 이미 "2차"로 보고한 세트가 "3차"가 된다. 번호가 소급해서 흔들리면
사람이 부르던 이름과 화면이 보여주는 이름이 갈린다.

차수 ↔ 적용 시점은 1:1이다(uq_overseas_cp_rows_version_key가 지킨다) — 같은 달에 다시 올리면
새 차수가 생기지 않고 그 달 차수를 덮는다. 오타를 고쳐 다시 올린 것까지 차수가 되면, 같은 달에
2·3·4차가 생겨서 "6월부터 2차"라는 말이 어느 세트를 가리키는지 정해지지 않는다.

기존 행 채우기: 연도별로 effective_from 오름차순 순번을 준다. 지금까지 올라온 세트는 적용 순서와
업로드 순서가 같으므로(과거 달로 끼워 넣는 경로는 챗봇의 계약액 변경뿐이고 그것도 지금 기준월을
쓴다), 이 번호가 곧 올라온 순서다.

Revision ID: b7e2f49a1c05
Revises: f1a73c58e9d2
Create Date: 2026-11-27
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "b7e2f49a1c05"
down_revision: Union[str, None] = "f1a73c58e9d2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_VERSION_COMMENT = (
    "차수(1 = 1차). 그 해에 몇 번째로 올라온 계약인가. effective_from과 1:1 — 같은 달에 "
    "다시 올리면 새 차수가 생기지 않고 그 달 차수를 덮는다. 계산에는 쓰이지 않는 표시용 번호다"
)
_TABLE_COMMENT = (
    "CP 계약 업로드(연간) 시점별 스냅샷. POC(프로젝트)×직급 하나당 1행, POC 헤더값은 "
    "각 행에 반복 저장. 어떤 버전을 볼 때 effective_from이 그 버전 시점 이하인 가장 최근 "
    "세트를 통째로 쓴다 — 계약액을 고쳐도 지난 버전의 분기 정산액이 소급해서 바뀌지 않게 한다. "
    "version은 그 세트의 차수(1차 · 2차…)로 effective_from과 1:1인 표시용 이름이다."
)
_TABLE_COMMENT_OLD = (
    "CP 계약 업로드(연간) 시점별 스냅샷. POC(프로젝트)×직급 하나당 1행, POC 헤더값은 "
    "각 행에 반복 저장. 어떤 버전을 볼 때 effective_from이 그 버전 시점 이하인 가장 최근 "
    "세트를 통째로 쓴다 — 계약액을 고쳐도 지난 버전의 분기 정산액이 소급해서 바뀌지 않게 한다."
)


def upgrade() -> None:
    # nullable로 넣고 채운 뒤 NOT NULL로 조인다 — 기존 행이 있는 테이블에 바로 NOT NULL을 걸면
    # 기본값 1이 전부 1차가 돼서, 뒤에 유니크 제약이 깨진다(세트가 여럿이면 같은 키가 겹친다).
    op.add_column(
        "overseas_cp_rows",
        sa.Column("version", sa.SmallInteger(), nullable=True, comment=_VERSION_COMMENT),
    )
    # 연도별 effective_from 오름차순 순번. 같은 세트(= 같은 effective_from)의 모든 행은 같은 번호다.
    op.execute(
        """
        UPDATE overseas_cp_rows AS r
        SET version = s.seq
        FROM (
            SELECT year, effective_from,
                   ROW_NUMBER() OVER (PARTITION BY year ORDER BY effective_from) AS seq
            FROM (SELECT DISTINCT year, effective_from FROM overseas_cp_rows) AS d
        ) AS s
        WHERE r.year = s.year AND r.effective_from = s.effective_from
        """
    )
    op.alter_column("overseas_cp_rows", "version", nullable=False)
    op.create_unique_constraint(
        "uq_overseas_cp_rows_version_key",
        "overseas_cp_rows",
        ["year", "version", "poc_type", "poc_proj", "title"],
    )
    op.create_table_comment("overseas_cp_rows", _TABLE_COMMENT, existing_comment=_TABLE_COMMENT_OLD)


def downgrade() -> None:
    op.create_table_comment("overseas_cp_rows", _TABLE_COMMENT_OLD, existing_comment=_TABLE_COMMENT)
    op.drop_constraint("uq_overseas_cp_rows_version_key", "overseas_cp_rows", type_="unique")
    op.drop_column("overseas_cp_rows", "version")
