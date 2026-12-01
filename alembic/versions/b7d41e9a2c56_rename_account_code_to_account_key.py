"""기준정보 개편 ②: account_code → account_key 리네임 (우리 19계정 key를 담는 4곳).

왜 가르나: `account_code`가 두 뜻으로 쓰였다. ERP 전표 양식의 "Account"(= `53840100`)를 담는
close_vouchers·close_dept_rules와, 우리 19계정 key(= `"overseas"`)를 담는 cost_entries·
version_account_status·management_plan_* 가 같은 이름이었다. ERP 코드를 본격적으로 다루기 전에
가르지 않으면 둘을 바꿔 넣는 버그가 나는데, 그 버그는 조용히 틀린 숫자를 만든다.

리네임 방향을 이쪽으로 잡은 이유: ERP 양식이 그 열을 실제로 "Account"라고 부르므로 ERP 쪽 이름이
원본에 충실하다. 우리 쪽은 key이지 code가 아니다.

'대상계정' 추가(a9f3c17b4e82)와 **별도 리비전으로 둔 이유**: 이 리네임은 코드 호출 지점이 25개
파일·90여 곳이고 그중 일부가 원시 SQL 문자열이라(services/state.py의 "account_code = :acct")
파싱 검사로는 안 걸린다. 되돌릴 일이 생겨도 '대상계정' 작업은 살아남아야 한다.

FK 이름도 같이 바꾼다 — 안 바꾸면 fk_..._account_code_accounts가 account_key 컬럼에 붙어 남아서
덤프·장애 분석 때 수수께끼가 된다(mst_ 리네임에서 같은 이유로 제약 이름을 함께 바꿨다).

Revision ID: b7d41e9a2c56
Revises: a9f3c17b4e82
Create Date: 2026-11-26
"""

from typing import Sequence, Union

from alembic import op

revision: str = "b7d41e9a2c56"
down_revision: Union[str, None] = "a9f3c17b4e82"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# accounts.key를 담으면서 account_code로 불렸던 컬럼들
RENAME_TABLES = [
    "cost_entries",
    "version_account_status",
    "management_plan_entries",
    "management_plan_account_status",
]
RENAME_FKS = [
    ("cost_entries", "fk_cost_entries_account_code_accounts", "fk_cost_entries_account_key_accounts"),
    (
        "management_plan_entries",
        "fk_management_plan_entries_account_code_accounts",
        "fk_management_plan_entries_account_key_accounts",
    ),
]


def upgrade() -> None:
    for t in RENAME_TABLES:
        op.alter_column(t, "account_code", new_column_name="account_key")
    for table, old, new in RENAME_FKS:
        op.execute(f'ALTER TABLE {table} RENAME CONSTRAINT "{old}" TO "{new}"')


def downgrade() -> None:
    for table, old, new in RENAME_FKS:
        op.execute(f'ALTER TABLE {table} RENAME CONSTRAINT "{new}" TO "{old}"')
    for t in RENAME_TABLES:
        op.alter_column(t, "account_key", new_column_name="account_code")
