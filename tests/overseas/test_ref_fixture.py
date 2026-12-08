"""하네스 기준정보 픽스처(ref_fixture.mjs)가 시드와 같은지.

왜 필요한가: core.js는 연구소 목록과 비용계정 정의를 하드코딩하지 않고 서버에서 받는다.
그런데 서버 없이 core.js를 돌리는 vm
하네스(업로드 파싱 · 수식 대조)는 그 값이 없으면 빈 결과만 내므로, "서버가 줬을 값"을
ref_fixture.mjs에 떠 놓고 꽂는다(tests/overseas/ref_inject.mjs).

그 사본이 시드와 어긋나면 하네스는 **조용히 옛 기준정보로** 파싱한다 — 숫자가 틀리는 게 아니라
계정 하나가 "목록에 없는 행"으로 떨어지는 형태라 대조 테스트 메시지만 봐서는 원인을 못 찾는다.
그래서 어긋나는 순간 여기서 깨뜨린다. 고치는 법은 ref_fixture.mjs 머리주석에 적어 둔 대로
app/db/seed.py를 원본으로 다시 생성하는 것이다(손으로 고치지 않는다).
"""

import json
from pathlib import Path

from app.db.seed import OVERSEAS_CATEGORY_CODES, OVERSEAS_LABS

FIXTURE = Path(__file__).parent / "ref_fixture.mjs"


def _array(name: str) -> list[dict]:
    """ref_fixture.mjs의 `export const <name> = [...]` 를 읽는다 — 값이 JSON 리터럴이라 그대로 파싱된다."""
    src = FIXTURE.read_text()
    head = f"export const {name} = "
    body = src[src.index(head) + len(head) :]
    return json.loads(body[: body.index("];") + 1])


def test_lab_fixture_matches_the_seed() -> None:
    want = []
    for pk, code, part, name, order, currency in OVERSEAS_LABS:
        # /overseas/labs 응답 모양 — 연구소명 · 파트명은 시드 이름("SARC+ACL · CPU")을 나눈 것이다(seed.py와 같은 규칙).
        lab_name, _, part_name = name.partition(" · ") if part else (name, "", "")
        want.append({"pk": pk, "lab_code": code, "part_code": part, "name": name, "lab_name": lab_name,
                     "part_name": part_name or None, "sort_order": order, "currency": currency, "is_active": True})
    assert _array("LABS") == want, "ref_fixture.mjs의 LABS가 seed.OVERSEAS_LABS와 다르다 — seed에서 다시 생성할 것"


def test_category_fixture_matches_the_seed() -> None:
    want = [
        {"group_code": "OVERSEAS_CATEGORY", "code": code, "name": name, "description": en,
         "parent_code": parent, "sort_order": order, "is_active": True}
        for code, name, en, parent, order in OVERSEAS_CATEGORY_CODES
    ]
    assert _array("CATS") == want, "ref_fixture.mjs의 CATS가 seed.OVERSEAS_CATEGORY_CODES와 다르다 — seed에서 다시 생성할 것"


def test_sheet_type_fixture_matches_the_seed() -> None:
    from app.db.seed import OVERSEAS_SHEET_TYPE_CODES

    want = [
        {"group_code": "OVERSEAS_SHEET_TYPE", "code": code.value, "name": name,
         "description": None, "parent_code": None, "sort_order": order, "is_active": True}
        for code, name, order in OVERSEAS_SHEET_TYPE_CODES
    ]
    assert _array("SHEETS") == want, "ref_fixture.mjs의 SHEETS가 seed와 다르다 — seed에서 다시 생성할 것"


def test_lab_sheet_fixture_matches_the_seed() -> None:
    from app.db.seed import OVERSEAS_LAB_SHEETS, OVERSEAS_SHEET_TYPE_CODES

    names = {code.value: name for code, name, _order in OVERSEAS_SHEET_TYPE_CODES}
    want = [
        {"lab_code": lab, "sheet_key": sheet.value, "name": names[sheet.value], "sheet_order": order}
        for lab, sheet, order in OVERSEAS_LAB_SHEETS
    ]
    assert _array("LAB_SHEETS") == want, "ref_fixture.mjs의 LAB_SHEETS가 seed와 다르다 — seed에서 다시 생성할 것"
