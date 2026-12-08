"""계정별 편성 단계 정의(account_steps)와 현재 단계(account_progress)를 지운다.

Revision ID: 0012_drop_account_steps
Revises: 0011_outs_subtotal
Create Date: 2026-12-03

대시보드 카드에 단계 표시가 없다. 화면의 단계 탭 이름은 core.js가 들고 있고, 탭 이동은 서버에 저장하지 않는다 —
두 테이블을 읽거나 쓰는 곳이 남아 있지 않다. downgrade는 빈 테이블만 되살린다(단계 행은 다시 넣지 않는다).
"""
from typing import Sequence, Union

from alembic import op

revision: str = "0012_drop_account_steps"
down_revision: Union[str, Sequence[str], None] = "0011_outs_subtotal"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # account_progress가 account_steps를 복합 FK로 가리키므로 먼저 지운다.
    op.execute("DROP TABLE IF EXISTS account_progress")
    op.execute("DROP TABLE IF EXISTS account_steps")


def downgrade() -> None:
    op.execute(
        """
        CREATE TABLE account_steps (
            id serial PRIMARY KEY,
            account_id smallint NOT NULL REFERENCES accounts(id),
            step_order smallint NOT NULL,
            tag varchar(20) NOT NULL,
            title varchar(100) NOT NULL,
            created_at timestamptz DEFAULT now() NOT NULL,
            updated_at timestamptz DEFAULT now() NOT NULL,
            UNIQUE (account_id, step_order)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE account_progress (
            id serial PRIMARY KEY,
            account_id smallint NOT NULL UNIQUE REFERENCES accounts(id),
            current_step_order smallint DEFAULT 1 NOT NULL,
            updated_at timestamptz DEFAULT now() NOT NULL,
            created_at timestamptz DEFAULT now() NOT NULL,
            FOREIGN KEY (account_id, current_step_order) REFERENCES account_steps(account_id, step_order)
        )
        """
    )
    op.execute(
        "COMMENT ON TABLE account_steps IS "
        "'계정별 편성 프로세스 단계 정의. 계정마다 단계 수·이름이 달라서 고정 컬럼이 아니라 행으로 관리한다.'"
    )
    op.execute("COMMENT ON TABLE account_progress IS '계정별 현재 진행 단계 (마지막으로 머문 단계).'")
