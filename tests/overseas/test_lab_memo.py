"""연구소 목록의 메모 — 저장 · 조회, 그리고 메모를 모르는 호출부가 메모를 지우지 않는지.

 1) 화면 저장(PUT /overseas/labs)과 조회(GET)가 메모를 그대로 주고받는다.
 2) memo를 안 보내는(None) 저장 — 챗봇의 upsert_lab 등 — 은 적어 둔 메모를 지우지 않는다. ""는 지운다.
 3) 메모도 월별 이력이 있다 — 지난 달(as_of)로 보면 그때 메모가 보인다.
"""

import pytest

from app.accounts.overseas.endpoints.collect import list_labs, save_labs, upsert_lab
from app.accounts.overseas.schemas import LabIn

# 여러 달에 걸쳐 저장하는 테스트 — 그 달이 편성 기준월이었던 것으로 흉내 낸다(tests/conftest.py).
pytestmark = pytest.mark.usefixtures("saves_at_requested_month")

CODE = "ZZMEMO"  # 실제 연구소와 안 겹치는 코드. db 픽스처가 끝나면 롤백한다.


def _memo(db, as_of=None) -> str | None:
    return next((x.memo for x in list_labs(as_of=as_of, db=db) if x.lab_code == CODE), None)


def test_save_and_read(db):
    upsert_lab(LabIn(lab_code=CODE, name="메모연구소", currency="USD", memo="처음 메모", effective_from="2026-01"), db=db)
    assert _memo(db) == "처음 메모"

    # 화면 저장은 전체 목록을 보낸다 — 지금 목록에 메모만 바꿔서 보낸다.
    # 화면처럼 lab_code 하나에 한 줄(SARC의 CPU · GPU 파트도 한 줄) — 빠진 lab_code는 save_labs가 지운다.
    first = {}
    for x in list_labs(as_of=None, db=db):
        first.setdefault(x.lab_code, x)
    rows = [
        LabIn(lab_code=x.lab_code, name=x.name, currency=x.currency, is_active=x.is_active,
              memo=("고친 메모" if x.lab_code == CODE else None))
        for x in first.values()
    ]
    before = {x.lab_code for x in list_labs(as_of=None, db=db)}
    save_labs(rows, db=db)
    assert _memo(db) == "고친 메모"
    assert {x.lab_code for x in list_labs(as_of=None, db=db)} == before  # 다른 연구소는 그대로


def test_none_keeps_and_empty_clears(db):
    upsert_lab(LabIn(lab_code=CODE, name="메모연구소", currency="USD", memo="남아야 함", effective_from="2026-01"), db=db)
    upsert_lab(LabIn(lab_code=CODE, name="메모연구소", currency="ILS", effective_from="2026-01"), db=db)  # memo 없음
    assert _memo(db) == "남아야 함"
    upsert_lab(LabIn(lab_code=CODE, name="메모연구소", currency="ILS", memo="", effective_from="2026-01"), db=db)
    assert _memo(db) == ""


def test_memo_has_monthly_history(db):
    upsert_lab(LabIn(lab_code=CODE, name="메모연구소", currency="USD", memo="옛 메모", effective_from="2026-01"), db=db)
    upsert_lab(LabIn(lab_code=CODE, name="메모연구소", currency="USD", memo="새 메모", effective_from="2026-09"), db=db)
    assert _memo(db, as_of="2026-03") == "옛 메모"
    assert _memo(db, as_of=202609) == "새 메모"
