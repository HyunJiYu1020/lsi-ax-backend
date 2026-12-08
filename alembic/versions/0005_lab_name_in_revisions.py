"""연구소명(lab_name)을 파트명(name)과 따로 둔다.

Revision ID: 0005_lab_name_in_revisions
Revises: 0004_lab_attrs_in_revisions
Create Date: 2026-12-02

파트가 나뉜 연구소(SARC)는 이름 한 칸에 "SARC+ACL · CPU"처럼 연구소명과 파트명을 이어 적고, 읽는 쪽이 " · "로
잘라 연구소명을 얻었다. 그래서 기준정보에서 연구소명을 바꿀 길이 없었다(파트마다 이름이 달라 한 이름으로 덮을 수 없다).

- overseas_lab_revisions에 lab_name을 더한다.
- 파트가 여럿인 연구소: " · " 앞 = lab_name, 뒤 = name. " · "가 없으면 lab_name = name.
- 파트가 하나인 연구소: lab_name = name.
"""
from pathlib import Path
from typing import Sequence, Union

from alembic import op

revision: str = "0005_lab_name_in_revisions"
down_revision: Union[str, Sequence[str], None] = "0004_lab_attrs_in_revisions"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

COMMENTS_SQL = Path(__file__).with_suffix(".sql")


def upgrade() -> None:
    op.execute("ALTER TABLE overseas_lab_revisions ADD COLUMN lab_name VARCHAR(50)")
    op.execute(
        "UPDATE overseas_lab_revisions r SET "
        "lab_name = split_part(r.name, ' · ', 1), "
        "name = substr(r.name, length(split_part(r.name, ' · ', 1)) + 4) "
        "FROM overseas_labs l "
        "WHERE l.pk = r.lab_pk AND position(' · ' in r.name) > 0 "
        "AND (SELECT count(*) FROM overseas_labs x WHERE x.lab_code = l.lab_code) > 1"
    )
    op.execute("UPDATE overseas_lab_revisions SET lab_name = name WHERE lab_name IS NULL")
    op.execute("ALTER TABLE overseas_lab_revisions ALTER COLUMN lab_name SET NOT NULL")

    raw = op.get_bind().connection.driver_connection
    raw.execute(COMMENTS_SQL.read_text(encoding="utf-8"))


def downgrade() -> None:
    op.execute(
        "UPDATE overseas_lab_revisions r SET name = r.lab_name || ' · ' || r.name "
        "FROM overseas_labs l WHERE l.pk = r.lab_pk AND l.part_code IS NOT NULL AND r.lab_name <> r.name"
    )
    op.execute("ALTER TABLE overseas_lab_revisions DROP COLUMN lab_name")
