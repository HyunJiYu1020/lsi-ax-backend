"""fx_applied_rates — 기준 연월을 yyyymm 하나로, basis_kind를 version으로, source를 뗀다

왜: 적용 환율 표만 다른 편성 테이블과 칼럼 모양이 달랐다.

* **basis_year · basis_month → yyyymm (INTEGER)** — cost_entries · extra_cols 등은 b3d8f1a05c92에서
  편성 기준연월을 `yyyymm` 정수 하나로 담기로 했다. 이 표가 가리키는 것도 같은 "버전의 기준 연월"
  (예: 202611 = 26.11 속보)이라 같은 칼럼·같은 CHECK(YYYYMM_CHECK)로 맞춘다.
* **basis_kind → version** — cost_entries 등에서 forecast(속보)|actual(실적)을 담는 칼럼 이름이
  `version`이다. 값도 같고 CHECK도 같은 규칙으로 건다(지금까지는 CHECK가 없었다).
* **source 삭제** — 그 칸이 실적인지 속보인지를 적던 칼럼인데, version · yyyymm · target_month로
  늘 정해지는 값이었다(속보면 target_month < 기준월, 실적이면 target_month ≤ 기준월이 실적 칸).
  게다가 'actual'만 적혀 있어 평균인지 말일인지는 알 수 없었다(그건 rule이 가진다). 읽는 곳도
  없었다 — 집계·결산·화면 어디서도 안 쓰고 GET /fx/applied 응답에 실려 나가기만 했다.

파생 테이블이라(원본은 mst_fx_rates) 값은 그대로 옮기기만 하고, 되돌릴 때 source는 위 규칙으로
다시 계산해 채운다.

Revision ID: c4e2a7d91f36
Revises: f6a1c3e9b204
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "c4e2a7d91f36"
down_revision: Union[str, None] = "f6a1c3e9b204"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_T = "fx_applied_rates"
_OLD_UQ = "uq_fx_applied_rates_basis_rule_month_currency"
_NEW_UQ = "uq_fx_applied_rates_yyyymm_version_rule_month_currency"
_YYYYMM_CHECK = "yyyymm / 100 BETWEEN 2000 AND 2999 AND yyyymm % 100 BETWEEN 1 AND 12"


def upgrade() -> None:
    op.add_column(_T, sa.Column("yyyymm", sa.Integer(), nullable=True,
                                comment="버전의 기준 연월 YYYYMM 6자리 정수 (예: 202611)"))
    op.execute(f"UPDATE {_T} SET yyyymm = basis_year * 100 + basis_month")
    op.alter_column(_T, "yyyymm", nullable=False)

    op.alter_column(_T, "basis_kind", new_column_name="version",
                    existing_type=sa.String(10), comment="forecast(속보) | actual(실적)")

    op.drop_constraint(_OLD_UQ, _T, type_="unique")
    op.drop_column(_T, "basis_year")
    op.drop_column(_T, "basis_month")
    op.drop_column(_T, "source")

    op.create_unique_constraint(_NEW_UQ, _T, ["yyyymm", "version", "rule", "target_month", "currency_code"])
    op.create_check_constraint("ck_fx_applied_rates_yyyymm_format", _T, _YYYYMM_CHECK)
    op.create_check_constraint("ck_fx_applied_rates_version", _T, "version IN ('forecast', 'actual')")
    op.execute(f"COMMENT ON TABLE {_T} IS '적용 환율(버전×대상월×통화) — 실적·속보 조합 계산 결과 스냅샷(파생 테이블)'")


def downgrade() -> None:
    op.drop_constraint("ck_fx_applied_rates_version", _T, type_="check")
    op.drop_constraint("ck_fx_applied_rates_yyyymm_format", _T, type_="check")
    op.drop_constraint(_NEW_UQ, _T, type_="unique")

    op.add_column(_T, sa.Column("basis_year", sa.SmallInteger(), nullable=True, comment="기준 연도"))
    op.add_column(_T, sa.Column("basis_month", sa.SmallInteger(), nullable=True, comment="기준 월(1~12)"))
    op.add_column(_T, sa.Column("source", sa.String(10), nullable=True, comment="이 값의 출처: forecast | actual"))
    op.execute(f"UPDATE {_T} SET basis_year = yyyymm / 100, basis_month = yyyymm % 100")
    # source는 버전 규칙으로 정해지던 값이라 다시 계산한다 — 실적 버전은 기준월까지, 속보 버전은
    # 기준월 전까지가 실적 칸이다(services/fx_rates.compute_applied_rows의 th와 같은 규칙).
    op.execute(
        f"UPDATE {_T} SET source = CASE WHEN target_month < "
        f"(CASE WHEN version = 'actual' THEN yyyymm % 100 + 1 ELSE yyyymm % 100 END) "
        f"THEN 'actual' ELSE 'forecast' END"
    )
    for col in ("basis_year", "basis_month", "source"):
        op.alter_column(_T, col, nullable=False)

    op.alter_column(_T, "version", new_column_name="basis_kind",
                    existing_type=sa.String(10), comment="forecast(속보) | actual(실적)")
    op.drop_column(_T, "yyyymm")
    op.create_unique_constraint(
        _OLD_UQ, _T, ["basis_year", "basis_month", "basis_kind", "rule", "target_month", "currency_code"]
    )
    op.execute(f"COMMENT ON TABLE {_T} IS '적용 환율(기준시점×대상월×통화) — 실적·속보·경영 조합 계산 결과 스냅샷(파생 테이블)'")
