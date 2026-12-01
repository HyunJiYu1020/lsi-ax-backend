"""분류 조건의 비교를 '포함' 하나로 좁힌다(부정은 negate가 뒤집는다).

equals·starts_with를 뺀 이유: 값을 기준정보에서 **전체 코드**로 골라 넣으므로 부분 문자열이 조건에
들어갈 일이 없고(C10I381처럼 잘린 값이 안 들어온다), 직접 입력하는 적요·거래처는 애초에 포함이
맞는 비교다. 화면 연산자가 둘(포함 · 포함하지 않음)로 줄었다.

match_op 칸 자체는 남긴다 — close_match_rules.match_op와 어휘를 맞춰 두면 두 테이블이 같은 말을
쓰고, 나중에 비교 방식이 다시 필요해지면 CHECK만 넓히면 된다.

기존 행은 전부 match_op='equals'다(close_dept_rules에서 이사해 온 22행). 코드 전체를 값으로 갖고
있으므로 contains로 바꿔도 결과가 같다 — "53450100을 포함하는 53450100"은 참이다.

Revision ID: e8b16d3f9c04
Revises: d6c92b8e4a37
Create Date: 2026-11-26
"""

from typing import Sequence, Union

from alembic import op

revision: str = "e8b16d3f9c04"
down_revision: Union[str, None] = "d6c92b8e4a37"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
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


def downgrade() -> None:
    op.drop_constraint("ck_close_account_criteria_match_op", "close_account_criteria", type_="check")
    op.drop_constraint("ck_close_account_criteria_ref_filter_op", "close_account_criteria", type_="check")
    op.create_check_constraint(
        "ck_close_account_criteria_match_op",
        "close_account_criteria",
        "match_op IN ('equals', 'contains', 'starts_with')",
    )
    op.create_check_constraint(
        "ck_close_account_criteria_ref_filter_op",
        "close_account_criteria",
        "ref_filter_op IN ('', 'equals', 'contains', 'starts_with')",
    )
