"""분류 조건 비교를 equals · contains 둘로 (화면 연산자 4종).

앞 리비전(e8b16d3f9c04)에서 contains 하나로 좁혔다가 되돌린다 — '~로 시작'만 빼는 게 맞았고
'같음'은 필요하다. 코스트센터·계정코드는 **코드 목록**이라 포함으로 비교하면 짧은 코드가 긴 코드에
걸린다(C10I381이 C10I3810·C10I3815를 집는다). 반대로 적요·거래처는 자유 텍스트라 포함이 맞다.

negate와 조합해 화면 연산자가 4종이 된다: 같음 · 같지 않음 · 포함 · 포함하지 않음.
starts_with는 넣지 않는다 — 앞자리로 거는 규칙이 지금 자료에 없고, 필요하면
"포함 X AND 포함하지 않음 Y"로 좁힐 수 있다.

기존 22행은 e8b16d3f9c04가 contains로 바꿔 둔 것이고, 전부 비용계정 **전체 코드**를 값으로 갖는다 —
코드 비교는 equals가 맞으므로 되돌린다(짧은 코드가 긴 코드에 걸리는 사고를 막는다).

Revision ID: f1a73c58e9d2
Revises: e8b16d3f9c04
Create Date: 2026-11-26
"""

from typing import Sequence, Union

from alembic import op

revision: str = "f1a73c58e9d2"
down_revision: Union[str, None] = "e8b16d3f9c04"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_constraint("ck_close_account_criteria_match_op", "close_account_criteria", type_="check")
    op.drop_constraint("ck_close_account_criteria_ref_filter_op", "close_account_criteria", type_="check")
    op.create_check_constraint(
        "ck_close_account_criteria_match_op",
        "close_account_criteria",
        "match_op IN ('equals', 'contains')",
    )
    op.create_check_constraint(
        "ck_close_account_criteria_ref_filter_op",
        "close_account_criteria",
        "ref_filter_op IN ('', 'equals', 'contains')",
    )
    # 비용계정 전체 코드를 값으로 갖는 줄은 equals가 맞다.
    op.execute(
        "UPDATE close_account_criteria SET match_op = 'equals' "
        "WHERE voucher_field IN ('account_code', 'cost_center') AND match_op = 'contains'"
    )


def downgrade() -> None:
    op.execute("UPDATE close_account_criteria SET match_op = 'contains' WHERE match_op <> 'contains'")
    op.execute(
        "UPDATE close_account_criteria SET ref_filter_op = 'contains' "
        "WHERE ref_filter_op NOT IN ('', 'contains')"
    )
    op.drop_constraint("ck_close_account_criteria_match_op", "close_account_criteria", type_="check")
    op.drop_constraint("ck_close_account_criteria_ref_filter_op", "close_account_criteria", type_="check")
    op.create_check_constraint(
        "ck_close_account_criteria_match_op", "close_account_criteria", "match_op = 'contains'"
    )
    op.create_check_constraint(
        "ck_close_account_criteria_ref_filter_op",
        "close_account_criteria",
        "ref_filter_op IN ('', 'contains')",
    )
