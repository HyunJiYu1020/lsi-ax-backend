"""연구소 속성을 이력 테이블(overseas_lab_revisions)에만 둔다.

Revision ID: 0004_lab_attrs_in_revisions
Revises: 0003_plan_in_reasons_vendor
Create Date: 2026-12-02

overseas_labs에는 식별 정보(pk · lab_code · part_code)만 남기고, 이름 · 국가 · 통화 · 사용 여부 · 순서 · 메모 ·
삭제 여부는 overseas_lab_revisions에만 둔다. 어떤 달이든 "그 달 이하 가장 최근 이력"으로 읽고, 그런 이력이
없으면 그 달에는 없던 연구소다.

- 이력의 키를 lab_code에서 lab_pk(overseas_labs.pk — 파트까지)로 바꾼다. 파트가 나뉜 연구소(SARC)는 파트마다
  이름이 달라서 파트별 행이 필요하다. 기존 lab_code 행은 그 연구소의 파트마다 한 줄씩 펼친다 — 이름은 파트가
  여럿이면 overseas_labs의 파트 이름, 하나면 이력의 이름이다(지금까지 읽던 규칙 그대로). 국가가 빈 이력은
  overseas_labs의 국가로 채운다(이것도 읽던 규칙 그대로).
- 이력이 한 줄도 없던 연구소는 overseas_labs의 지금 값을 0(처음부터)으로 넣는다.
- 그다음 overseas_labs의 속성 칸을 지운다.
"""
from pathlib import Path
from typing import Sequence, Union

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0004_lab_attrs_in_revisions"
down_revision: Union[str, Sequence[str], None] = "0003_plan_in_reasons_vendor"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

COMMENTS_SQL = Path(__file__).with_suffix(".sql")

ATTRS = "name, country, currency, is_active, sort_order, memo, is_deleted"


def upgrade() -> None:
    op.execute("ALTER TABLE overseas_lab_revisions ADD COLUMN lab_pk VARCHAR(20)")
    # 옛 키(lab_code, yyyymm)는 파트별로 펼치는 순간 겹치므로 먼저 푼다.
    op.execute("ALTER TABLE overseas_lab_revisions DROP CONSTRAINT uq_overseas_lab_revisions_key")

    # lab_code 행 → 파트별 행
    op.execute(
        "INSERT INTO overseas_lab_revisions "
        f"(lab_code, lab_pk, yyyymm, {ATTRS}, created_at, updated_at) "
        "SELECT r.lab_code, l.pk, r.yyyymm, "
        "CASE WHEN n.parts > 1 THEN l.name ELSE r.name END, "
        "COALESCE(NULLIF(r.country, ''), l.country, ''), "
        "r.currency, r.is_active, r.sort_order, COALESCE(r.memo, ''), r.is_deleted, r.created_at, r.updated_at "
        "FROM overseas_lab_revisions r "
        "JOIN overseas_labs l ON l.lab_code = r.lab_code "
        "JOIN (SELECT lab_code, count(*) AS parts FROM overseas_labs GROUP BY lab_code) n ON n.lab_code = r.lab_code "
        "WHERE r.lab_pk IS NULL"
    )
    op.execute("DELETE FROM overseas_lab_revisions WHERE lab_pk IS NULL")

    # 이력이 없던 연구소 → 지금 값을 처음부터(0)로
    op.execute(
        "INSERT INTO overseas_lab_revisions "
        f"(lab_code, lab_pk, yyyymm, {ATTRS}) "
        "SELECT l.lab_code, l.pk, 0, l.name, COALESCE(l.country, ''), l.currency, l.is_active, l.sort_order, "
        "COALESCE(l.memo, ''), l.is_deleted "
        "FROM overseas_labs l "
        "WHERE NOT EXISTS (SELECT 1 FROM overseas_lab_revisions r WHERE r.lab_pk = l.pk)"
    )

    op.execute("ALTER TABLE overseas_lab_revisions DROP COLUMN lab_code")
    op.execute("ALTER TABLE overseas_lab_revisions ALTER COLUMN lab_pk SET NOT NULL")
    op.execute("ALTER TABLE overseas_lab_revisions ADD CONSTRAINT uq_overseas_lab_revisions_key UNIQUE (lab_pk, yyyymm)")
    op.execute(
        "ALTER TABLE overseas_lab_revisions ADD CONSTRAINT overseas_lab_revisions_lab_pk_fkey "
        "FOREIGN KEY (lab_pk) REFERENCES overseas_labs (pk) ON DELETE CASCADE"
    )

    for col in ("name", "country", "sort_order", "currency", "is_active", "memo", "is_deleted"):
        op.execute(f"ALTER TABLE overseas_labs DROP COLUMN {col}")

    # 코멘트 — 드라이버 연결에 파라미터 없이 넘긴다(코멘트 속 '%'를 자리표시자로 읽지 않게).
    raw = op.get_bind().connection.driver_connection
    raw.execute(COMMENTS_SQL.read_text(encoding="utf-8"))


def downgrade() -> None:
    raise NotImplementedError("연구소 속성 칸은 되돌리지 않는다 — _backup/2026-12-02-before-lab-rev의 덤프로 복원")
