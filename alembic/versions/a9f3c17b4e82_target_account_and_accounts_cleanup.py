"""기준정보 개편 ①: ERP 비용계정 마스터에 '대상계정' · accounts 컬럼 정리.

mst_cost_elements.account_key('대상계정')는 양식의 6번째 열이 들어갈 자리다. FK를 걸지 않는 이유는
빈 문자열이 "아직 미지정"을 뜻해야 하는데(오류가 아니라 담당자가 채울 자리) FK는 ''를 허용하지
않기 때문이다 — close_vouchers.account_key가 같은 이유로 같은 모양이다.

스냅샷에도 같이 넣는다: 계정 체계가 연중에 바뀔 수 있다고 확인됐고, 그러면 코드→계정 대응도 같이
바뀐다. 확정된 버전이 그때의 대응을 유지해야 지난달 보고 숫자가 소급해서 흔들리지 않는다.

accounts에서 color·data_type을 뺀다: 둘 다 참조 0건이다(color는 서버값이 로컬에 없는 계정을 새로
만들 때만 쓰여 19개는 무시됐고, data_type은 프론트·백엔드 어디서도 분기에 쓰이지 않았다).
data_type은 cost_entry_details.data_type('number'|'text')과 이름이 겹쳐 그 자체로 함정이었다.
대신 실제로 쓰이는 값을 넣는다 — 실적결산 2단계의 매핑 단위(close_scope_kind)와 그 표시 이름
(close_mapping_form). 지금은 화면 CLS_ACC에 하드코딩돼 있다.

되돌릴 때 주의: color·data_type의 **값은 복구되지 않는다**(컬럼만 되살린다). 쓰이지 않는 값이라
의도한 손실이다.

Revision ID: a9f3c17b4e82
Revises: e4b2c91a7f58
Create Date: 2026-11-26
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "a9f3c17b4e82"
down_revision: Union[str, None] = "e4b2c91a7f58"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# 화면 CLS_ACC에 하드코딩된 매핑 단위를 DB로 옮긴다. (계정 key, 단위, 표시 이름)
MAPPING_FORMS = [
    ("market", "ctr", "계약별 (부서 · 계약)"),
    ("cae", "ctr", "계약별 (CAE 계약)"),
    ("outsource", "ctr", "과제별 (과제 · 업체)"),
    ("consum", "dept", "부서별"),
    ("supplies", "dept", "부서별"),
    ("dep", "dept", "부서별 (자산 귀속 부서)"),
    ("overseas", "lab", "연구소별 (과제코드 → 연구소)"),
]


def upgrade() -> None:
    # ① ERP 비용계정 마스터 · 그 버전 사본에 '대상계정'
    for t in ("mst_cost_elements", "mst_cost_element_snapshots"):
        op.add_column(
            t,
            sa.Column(
                "account_key",
                sa.String(32),
                nullable=False,
                server_default="",
                comment="이 ERP 코드가 들어가는 편성 계정(accounts.key). 빈 문자열이면 미지정 — "
                "오류가 아니라 '기준정보에 아직 안 채운 코드'다. FK를 걸지 않는 이유가 그 빈 문자열이다",
            ),
        )
    op.create_index("ix_mst_cost_elements_account_key", "mst_cost_elements", ["account_key"])

    # ② accounts: 안 쓰이는 두 컬럼을 빼고, 실제로 쓰는 두 컬럼을 넣는다
    op.add_column(
        "accounts",
        sa.Column(
            "close_scope_kind",
            sa.String(10),
            nullable=False,
            server_default="",
            comment="실적결산 2단계 매핑 단위: ctr(계약·과제별) | dept(부서별) | lab(연구소별). "
            "빈 문자열이면 전표매핑을 하지 않는 계정",
        ),
    )
    op.add_column(
        "accounts",
        sa.Column(
            "close_mapping_form",
            sa.String(60),
            nullable=False,
            server_default="",
            comment='매핑 양식 표시 이름("연구소별 (과제코드 → 연구소)"). 1단계 계정별 요약 표의 한 열',
        ),
    )
    for key, kind, form in MAPPING_FORMS:
        op.execute(
            sa.text(
                "UPDATE accounts SET close_scope_kind = :kind, close_mapping_form = :form WHERE key = :key"
            ).bindparams(kind=kind, form=form, key=key)
        )
    op.drop_column("accounts", "color")
    op.drop_column("accounts", "data_type")


def downgrade() -> None:
    # color·data_type은 컬럼만 되살린다 — 값은 복구하지 않는다(쓰이지 않는 값이라 의도한 손실).
    op.add_column("accounts", sa.Column("data_type", sa.String(20), nullable=False, server_default=""))
    op.add_column("accounts", sa.Column("color", sa.String(16), nullable=True))
    op.drop_column("accounts", "close_mapping_form")
    op.drop_column("accounts", "close_scope_kind")

    op.drop_index("ix_mst_cost_elements_account_key", table_name="mst_cost_elements")
    for t in ("mst_cost_element_snapshots", "mst_cost_elements"):
        op.drop_column(t, "account_key")
