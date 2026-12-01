"""1단계 분류 조건 테이블 신설 · ERP 전표 양식의 남은 10열 추가.

close_account_criteria: "어떤 전표가 이 계정인가"를 담는다. close_dept_rules는 (부서코드 × 비용계정)
한 쌍밖에 못 담아서, "Cost Center가 19개 중 하나" · "적요에 'CP'가 없음" · "Assignment가 'CP-'로
시작" 같은 실제 요구를 적을 자리가 없었다. group_no가 같은 줄끼리 AND, 다른 group_no끼리 OR이다.

close_vouchers에 10열을 더하는 이유: 조건이 전표 열 21개 중 아무거나 가리킬 수 있는데 서버에는
11개만 있었다. 업로드 파서는 이미 그 10개를 읽고 있었고 서버로만 안 보냈다 — 그 상태로 두면
"User Name이 ~인 전표" 조건이 브라우저에서는 걸리고 서버에서는 조용히 안 걸린다.

기존 close_dept_rules 22행을 조건으로 **옮긴다**. 두 테이블이 같은 사실(1단계 분류)을 나눠 들면
한쪽만 고쳤을 때 어느 게 참인지 알 수 없다. 옛 테이블은 지우지 않고 남긴다 — is_shared(공용
부서코드)는 2단계가 쓰는 다른 사실이고, 되돌릴 때 기준이 되기도 한다.

Revision ID: c3a85f21d9b4
Revises: b7d41e9a2c56
Create Date: 2026-11-26
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "c3a85f21d9b4"
down_revision: Union[str, None] = "b7d41e9a2c56"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# ERP 전표 양식(v2)에서 서버에 없던 열. (컬럼, 타입, 설명)
VOUCHER_COLS = [
    ("samsung_doc_no", sa.String(40), "Samsung Document Number"),
    ("business", sa.String(20), "Business(GE01 등)"),
    ("doc_type", sa.String(10), "Document type(BN 등)"),
    ("job_category", sa.String(20), "Job Category(AAA 등)"),
    ("local_currency", sa.String(3), "Local Currency(보통 KRW)"),
    ("user_name", sa.String(60), "User Name(전표 입력자)"),
    ("functional_area", sa.String(10), "Functional Area(6000 등)"),
    ("customer", sa.String(100), "Customer(거래처와 별개 칸)"),
    ("ver", sa.String(10), "Ver"),
]


def upgrade() -> None:
    for name, typ, note in VOUCHER_COLS:
        op.add_column(
            "close_vouchers", sa.Column(name, typ, nullable=False, server_default="", comment=note)
        )
    op.add_column(
        "close_vouchers",
        sa.Column(
            "doc_date", sa.Date(), nullable=True, comment="Document Date. 전기일(posted_on)과 다를 수 있다"
        ),
    )

    op.create_table(
        "close_account_criteria",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("account_key", sa.String(32), nullable=False, comment="이 조건에 맞으면 가는 계정(accounts.key)"),
        sa.Column(
            "group_no", sa.SmallInteger(), nullable=False, server_default="0",
            comment="조건 번호. **같은 번호끼리 AND, 다른 번호끼리 OR**",
        ),
        sa.Column("seq", sa.SmallInteger(), nullable=False, server_default="0", comment="조건 안 줄 순서"),
        sa.Column(
            "voucher_field", sa.String(20), nullable=False,
            comment="맞댈 전표 열 — close_vouchers의 컬럼명(화면 약어가 아니다)",
        ),
        sa.Column(
            "match_op", sa.String(12), nullable=False, server_default="equals",
            comment="비교 방식: equals | contains | starts_with",
        ),
        sa.Column(
            "negate", sa.Boolean(), nullable=False, server_default=sa.false(),
            comment="True면 뜻이 뒤집힌다. 3종 × 이 플래그 = 화면 연산자 6종",
        ),
        sa.Column(
            "match_values", postgresql.JSONB(), nullable=False, server_default="[]",
            comment="맞댈 값 목록. 긍정은 하나라도 맞으면 참(OR), 부정은 전부 아니어야 참(드모르간)",
        ),
        sa.Column(
            "ref_table", sa.String(12), nullable=False, server_default="",
            comment="값을 골라온 기준정보 표(acct|dept|prod|osDrop). 빈 문자열이면 직접 입력. 매칭에는 안 쓰는 출처 기록",
        ),
        sa.Column("ref_filter_col", sa.String(20), nullable=False, server_default="", comment="기준정보에서 행을 거른 컬럼"),
        sa.Column("ref_filter_text", sa.String(100), nullable=False, server_default="", comment="거를 때 쓴 글자"),
        sa.Column("ref_filter_op", sa.String(12), nullable=False, server_default="", comment="거를 때 쓴 비교 방식"),
        sa.Column("ref_filter_negate", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("note", sa.String(200), nullable=False, server_default="", comment="조건 설명"),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["account_key"], ["accounts.key"], name="fk_close_account_criteria_account_key_accounts"),
        sa.UniqueConstraint("account_key", "group_no", "seq", name="uq_close_account_criteria_key"),
        sa.CheckConstraint("match_op IN ('equals', 'contains', 'starts_with')", name="ck_close_account_criteria_match_op"),
        sa.CheckConstraint(
            "ref_filter_op IN ('', 'equals', 'contains', 'starts_with')",
            name="ck_close_account_criteria_ref_filter_op",
        ),
        sa.CheckConstraint("group_no >= 0 AND seq >= 0", name="ck_close_account_criteria_order"),
        comment="1단계 전표 분류 조건. group_no가 같으면 AND, 다르면 OR. 부정은 값 목록 전체에 한 번 적용된다",
    )
    op.create_index("ix_close_account_criteria_account", "close_account_criteria", ["account_key", "group_no", "seq"])

    # 기존 close_dept_rules를 조건으로 옮긴다. 한 행 = 한 조건(OR)이고, 부서코드가 채워진 행은
    # (부서코드 AND 비용계정) 두 줄짜리 조건이 된다 — 옛 테이블의 뜻이 그것이었다.
    op.execute(
        """
        INSERT INTO close_account_criteria
            (account_key, group_no, seq, voucher_field, match_op, negate, match_values,
             ref_table, ref_filter_col, ref_filter_text, ref_filter_op, note)
        SELECT r.account_key,
               g.group_no,
               0,
               'account_code',
               'equals', false, to_jsonb(ARRAY[r.account_code]),
               'acct', '', '', '',
               COALESCE(NULLIF(r.note, ''), 'close_dept_rules에서 이사')
          FROM close_dept_rules r
          JOIN (SELECT account_key, row_number() OVER (PARTITION BY account_key ORDER BY id) - 1 AS group_no, id
                  FROM close_dept_rules) g
            ON g.id = r.id AND g.account_key = r.account_key
        """
    )
    op.execute(
        """
        INSERT INTO close_account_criteria
            (account_key, group_no, seq, voucher_field, match_op, negate, match_values,
             ref_table, ref_filter_col, ref_filter_text, ref_filter_op, note)
        SELECT r.account_key,
               g.group_no,
               1,
               'cost_center',
               'equals', false, to_jsonb(ARRAY[r.cost_center]),
               'dept', '', '', '',
               '부서코드 예외 (close_dept_rules에서 이사)'
          FROM close_dept_rules r
          JOIN (SELECT account_key, row_number() OVER (PARTITION BY account_key ORDER BY id) - 1 AS group_no, id
                  FROM close_dept_rules) g
            ON g.id = r.id AND g.account_key = r.account_key
         WHERE r.cost_center <> ''
        """
    )


def downgrade() -> None:
    op.drop_index("ix_close_account_criteria_account", table_name="close_account_criteria")
    op.drop_table("close_account_criteria")
    op.drop_column("close_vouchers", "doc_date")
    for name, _typ, _note in reversed(VOUCHER_COLS):
        op.drop_column("close_vouchers", name)
