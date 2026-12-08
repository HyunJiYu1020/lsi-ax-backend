"""한 편성(예: 26.11 속보)에 26년 한 판 · 27년 한 판을 따로 올려 저장한다 — 두 판이 서로 덮지 않는다.

화면은 27년 파일을 반영할 때 그 연구소 월 배열의 12~23칸(2027년 1~12월)만 바꾸고 0~11칸(2026년)은
그대로 둔 24칸을 PUT /overseas/state로 보낸다(core.js ovYearMerge). 서버가 24칸을 그대로 저장하고
다시 읽어 주는지, 두 번째 판을 올릴 때 첫 판이 남는지를 본다. 테스트 DB 변경은 끝나면 롤백된다(conftest db).
"""

import pytest
from fastapi import BackgroundTasks

from app.accounts.overseas.endpoints.collect import get_overseas_state, save_overseas_state


def _save(state, db):
    return save_overseas_state(state=state, db=db, background=BackgroundTasks())


def _target(state):
    """값이 있는 입력 계정 줄 하나(연구소 · 계정)."""
    for pk, cats in state.V["cur"].d.items():
        for key, months in cats.items():
            if key in ("sal", "bonus", "welf") and any(v is not None for v in months[:12]):
                return pk, key
    return None


def test_next_year_sheet_is_saved_beside_this_year(db):
    state = get_overseas_state(db=db)
    t = _target(state)
    if t is None:
        pytest.skip("당월 속보에 저장된 값이 없다")
    pk, key = t
    y26 = [1000.0 + i for i in range(12)]
    y27 = [2000.0 + i for i in range(12)]

    # 1) 26년 판
    state.V["cur"].d[pk][key] = list(y26)
    _save(state, db)
    got = get_overseas_state(db=db).V["cur"].d[pk][key]
    assert got[:12] == pytest.approx(y26)

    # 2) 27년 판 — 26년 칸은 그대로 두고 12~23칸만 채운다
    state = get_overseas_state(db=db)
    state.V["cur"].d[pk][key] = list(state.V["cur"].d[pk][key][:12]) + y27
    _save(state, db)
    got = get_overseas_state(db=db).V["cur"].d[pk][key]
    assert len(got) == 24
    assert got[:12] == pytest.approx(y26)
    assert got[12:24] == pytest.approx(y27)

    # 3) 26년 판을 다시 올려도 27년 판이 남는다
    state = get_overseas_state(db=db)
    y26b = [3000.0 + i for i in range(12)]
    state.V["cur"].d[pk][key] = y26b + list(state.V["cur"].d[pk][key][12:24])
    _save(state, db)
    got = get_overseas_state(db=db).V["cur"].d[pk][key]
    assert got[:12] == pytest.approx(y26b)
    assert got[12:24] == pytest.approx(y27)


def test_year_after_next_lands_in_its_own_slot(db):
    """28년 파일(두 해 뒤)은 24~35칸에 들어간다. 27년을 안 올렸으면 그 사이 12~23칸은 빈칸으로 남는다."""
    state = get_overseas_state(db=db)
    t = _target(state)
    if t is None:
        pytest.skip("당월 속보에 저장된 값이 없다")
    pk, key = t
    y26 = list(state.V["cur"].d[pk][key][:12])
    y28 = [4000.0 + i for i in range(12)]
    state.V["cur"].d[pk][key] = y26 + [None] * 12 + y28
    _save(state, db)
    got = get_overseas_state(db=db).V["cur"].d[pk][key]
    assert len(got) == 36
    assert got[:12] == pytest.approx(y26)
    assert got[12:24] == [None] * 12
    assert got[24:36] == pytest.approx(y28)
