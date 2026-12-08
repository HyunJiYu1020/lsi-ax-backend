"""연구소 목록 [수정]의 파트 — 파트가 나뉜 연구소(SARC)의 파트 추가 · 파트명 수정 · 파트별 사용 여부.

 1) 새 파트의 코드는 서버가 번호(P1 · P2 …)로 만들고, 파트명은 받은 이름이다. 연구소 단위 값(연구소명 · 통화 · 메모)을 같이 받는다.
 2) 파트명은 고칠 수 있고 코드는 그대로다. 파트명은 업로드 양식 시트명이라 시트명 규칙 · 중복을 막는다.
 3) 파트를 끄면 그 파트만 꺼지고 합계(TOTAL)에서도 빠진다. 켜진 연구소에 켜진 파트가 없으면 막는다.
 4) 새 연구소 코드는 이름과 상관없는 번호(LAB21)다.
"""

import pytest
from fastapi import HTTPException

from app.accounts.overseas.endpoints.collect import list_labs, upsert_lab
from app.accounts.overseas.models import OverseasLab
from app.accounts.overseas.schemas import LabIn, NewPartIn
from app.accounts.overseas.services.labs import save_lab_revision

CODE = "ZZPT"  # 실제 연구소와 안 겹치는 코드. db 픽스처가 끝나면 롤백한다.
YM = 202601


def _split_lab(db) -> None:
    """파트 CPU · GPU로 나뉜 연구소를 하나 만든다(SARC와 같은 모양)."""
    for part, name in (("CPU", "CPU"), ("GPU", "GPU (ACL)")):
        db.add(OverseasLab(pk=f"{CODE}:{part}", lab_code=CODE, part_code=part))
        db.flush()
        save_lab_revision(
            db, f"{CODE}:{part}",
            {"lab_name": "파트연구소", "name": name, "currency": "USD", "is_active": True,
             "sort_order": 990, "memo": "", "is_deleted": False},
            YM,
        )


def _lab(**kw) -> LabIn:
    return LabIn(lab_code=CODE, name="파트연구소", currency="USD", **kw)


def _parts(db) -> dict[str, object]:
    return {x.part_code: x for x in list_labs(as_of=YM, db=db) if x.lab_code == CODE}


def test_add_part_gets_number_code(db, editing_month):
    editing_month(YM)
    _split_lab(db)
    upsert_lab(LabIn(lab_code=CODE, name="파트연구소", currency="ILS", memo="m", new_parts=[NewPartIn(name="NPU 팀")]), db=db)
    got = _parts(db)
    assert set(got) == {"CPU", "GPU", "P1"}
    p1 = got["P1"]
    assert (p1.pk, p1.part_name, p1.lab_name, p1.currency, p1.memo) == (f"{CODE}:P1", "NPU 팀", "파트연구소", "ILS", "m")
    upsert_lab(_lab(new_parts=[NewPartIn(name="AI")]), db=db)
    assert _parts(db)["P2"].part_name == "AI"


def test_rename_part_keeps_code(db, editing_month):
    editing_month(YM)
    _split_lab(db)
    assert _parts(db)["GPU"].part_name == "GPU (ACL)"
    upsert_lab(_lab(part_names={"GPU": "GPU 2팀"}), db=db)
    got = _parts(db)
    assert (got["GPU"].pk, got["GPU"].part_name, got["CPU"].part_name) == (f"{CODE}:GPU", "GPU 2팀", "CPU")
    # 파트명을 모르는 저장(챗봇)은 지금 이름을 둔다
    upsert_lab(_lab(), db=db)
    assert _parts(db)["GPU"].part_name == "GPU 2팀"


@pytest.mark.parametrize("bad", ["", "CPU", "cpu", "GPU", "Format", "TOTAL", "a/b", "x" * 32])
def test_bad_part_name_blocked(db, editing_month, bad):
    editing_month(YM)
    _split_lab(db)
    with pytest.raises(HTTPException) as e:
        upsert_lab(_lab(new_parts=[NewPartIn(name=bad)]), db=db)
    assert e.value.status_code == 400


def test_lab_without_parts_blocked(db, editing_month):
    editing_month(YM)
    upsert_lab(LabIn(lab_code="ZZNOP", name="파트없음", currency="USD"), db=db)
    with pytest.raises(HTTPException) as e:
        upsert_lab(LabIn(lab_code="ZZNOP", name="파트없음", currency="USD", new_parts=[NewPartIn(name="CPU")]), db=db)
    assert e.value.status_code == 400


def test_part_off_and_lab_off(db, editing_month):
    editing_month(YM)
    _split_lab(db)
    upsert_lab(_lab(part_active={"CPU": True, "GPU": False}), db=db)
    got = _parts(db)
    assert (got["CPU"].is_active, got["GPU"].is_active) == (True, False)
    # 파트를 모르는 저장(챗봇)은 파트마다 지금 값을 둔다
    upsert_lab(_lab(), db=db)
    assert _parts(db)["GPU"].is_active is False
    # 연구소를 끄면 전부 꺼지고, 다시 켰는데 파트가 전부 꺼져 있으면 전부 켠다
    upsert_lab(_lab(is_active=False), db=db)
    assert not any(x.is_active for x in _parts(db).values())
    upsert_lab(_lab(is_active=True), db=db)
    assert all(x.is_active for x in _parts(db).values())


def test_all_parts_off_blocked(db, editing_month):
    editing_month(YM)
    _split_lab(db)
    with pytest.raises(HTTPException) as e:
        upsert_lab(_lab(part_active={"CPU": False, "GPU": False}), db=db)
    assert e.value.status_code == 400


def test_total_sums_only_active_parts(db, editing_month):
    from app.accounts.overseas.services.total_sheet import part_pks

    editing_month(YM)
    _split_lab(db)
    upsert_lab(_lab(part_active={"CPU": True, "GPU": False}), db=db)
    assert part_pks(db, CODE) == [f"{CODE}:CPU"]


def test_new_lab_code_is_not_from_name(db, editing_month):
    editing_month(YM)
    out = upsert_lab(LabIn(name="tast", currency="USD"), db=db)
    assert out.lab_code.startswith("LAB") and out.lab_code[3:].isdigit()
    out2 = upsert_lab(LabIn(lab_code=out.lab_code, name="test", currency="USD"), db=db)
    assert (out2.lab_code, out2.lab_name) == (out.lab_code, "test")
