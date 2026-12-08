"""DB 코멘트를 모델과 같게 맞춘다 + 공통코드 그룹 설명을 seed와 같게 맞춘다.

Revision ID: 0002_sync_comments
Revises: 0001_baseline
Create Date: 2026-12-02

1) 테이블·컬럼 코멘트: 같은 이름의 .sql 파일에 모든 테이블·컬럼의 COMMENT ON 문이 있다. 모델(Base.metadata)의
   comment= 글자를 그대로 뽑은 것이라, 적용 뒤 `alembic check`가 코멘트 차이를 보고하지 않는다.
2) common_code_groups: 설명(description)을 app/db/seed.py의 CODE_GROUPS와 같게 고치고, 코드가 하나도 없고
   seed에도 없는 VERSION 그룹(cur·prev·prior·plan 자리 설명 — 그 값은 공통코드로 쓰지 않는다)을 지운다.
"""
from pathlib import Path
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0002_sync_comments"
down_revision: Union[str, Sequence[str], None] = "0001_baseline"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

COMMENTS_SQL = Path(__file__).with_suffix(".sql")

GROUP_DESCRIPTIONS = {
    "OVERSEAS_CATEGORY": (
        "cost_entries.category_code(account_key=overseas)에 저장되는 고정 비용항목 코드. "
        "사용자 추가(커스텀) 행은 이 목록 밖의 값을 쓸 수 있다"
    ),
    "OVERSEAS_CATEGORY_ALIAS": (
        "연구소 워크북이 쓰는 행 표기 중 공통코드 이름(name·description)과 다른 것. parent_code가 가리키는 "
        "비용항목으로 매칭된다. 양식에는 'Education & Trainning Exp'처럼 철자가 굳은 자리가 있어서, 비용항목 "
        "이름을 고치면 지금까지 읽히던 파일이 '계정 목록에 없는 행'으로 떨어진다 — 그 표기를 여기 둬서 화면 "
        "하드코딩 없이 DB가 들고 있게 한다."
    ),
    "OVERSEAS_FX_RULE": (
        "해외연구소 화면이 실적 구간(마감된 달) 환산에 말일(last)·월평균(avg) 중 뭘 쓸지. code='default' 행의 "
        "name이 예외가 없는 모든 달에 적용되는 기본값이고, 특정 달만 다르게 쓸 때는 overseas_fx_rule_overrides에 "
        "그 연월 행을 넣는다."
    ),
}


def upgrade() -> None:
    # 드라이버 연결에 파라미터 없이 넘긴다 — 코멘트 속 '%'를 자리표시자로 읽지 않는다.
    raw = op.get_bind().connection.driver_connection
    raw.execute(COMMENTS_SQL.read_text(encoding="utf-8"))

    bind = op.get_bind()
    for code, desc in GROUP_DESCRIPTIONS.items():
        bind.execute(
            sa.text("UPDATE common_code_groups SET description = :d WHERE group_code = :g"), {"d": desc, "g": code}
        )
    bind.execute(
        sa.text(
            "DELETE FROM common_code_groups g WHERE g.group_code = 'VERSION' "
            "AND NOT EXISTS (SELECT 1 FROM common_codes c WHERE c.group_code = g.group_code)"
        )
    )


def downgrade() -> None:
    raise NotImplementedError("코멘트 동기화는 되돌리지 않는다 — slsi.dump로 복원")
