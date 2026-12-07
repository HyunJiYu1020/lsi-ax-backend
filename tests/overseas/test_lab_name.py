"""연구소명(lab_name)과 파트명(name)을 따로 둔다 — 파트가 나뉜 연구소(SARC)도 기준정보에서 연구소명을 바꿀 수 있다.

lab_code는 바뀌지 않는다 — cost_entries 등이 pk("SARC:CPU")로 연구소를 가리키는 열쇠라서다.
db 픽스처가 끝나면 롤백한다(tests/conftest.py).
"""

import pytest

from app.accounts.overseas.endpoints.collect import list_labs, upsert_lab
from app.accounts.overseas.schemas import LabIn
from app.accounts.overseas.services.labs import edit_month


@pytest.fixture
def sarc(db):
    ym = edit_month(db)
    parts = [x for x in list_labs(as_of=ym, db=db) if x.lab_code == "SARC"]
    if len(parts) < 2:
        pytest.skip("SARC 파트가 기준정보에 없습니다 — seed.py를 적재하세요.")
    return ym, parts


def test_parts_carry_lab_name_and_part_name(db, sarc):
    _, parts = sarc
    assert len({p.lab_name for p in parts}) == 1, "파트 전부 같은 연구소명이어야 한다"
    for p in parts:
        assert p.part_name and " · " not in p.part_name
        assert p.name == f"{p.lab_name} · {p.part_name}", "화면 이름은 연구소명 · 파트명"


def test_rename_lab_keeps_code_and_part_names(db, sarc):
    ym, parts = sarc
    first = parts[0]
    upsert_lab(LabIn(lab_code="SARC", name="SARC KIKIKI", currency=first.currency, is_active=first.is_active), db=db)

    after = {x.pk: x for x in list_labs(as_of=ym, db=db) if x.lab_code == "SARC"}
    assert set(after) == {p.pk for p in parts}, "pk · lab_code는 그대로다"
    for p in parts:
        assert after[p.pk].lab_name == "SARC KIKIKI"
        assert after[p.pk].part_name == p.part_name, "파트명은 바뀌지 않는다"


def test_single_lab_name_has_no_part(db, sarc):
    ym, _ = sarc
    single = next(x for x in list_labs(as_of=ym, db=db) if x.part_code is None)
    assert single.part_name is None
    assert single.name == single.lab_name
