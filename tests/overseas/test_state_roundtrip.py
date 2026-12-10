"""GET · PUT /overseas/state 왕복 스냅샷 — 지금 동작을 고정해 이후 리팩토링의 회귀 기준으로 쓴다.

이 엔드포인트는 화면 전체 상태를 한 번에 주고받는 가장 큰 접합부라, "무엇이 바뀌면 안 되는가"를
못 박아 둔다.

핵심 성질은 **왕복 동일성**이다: GET한 상태를 그대로 PUT하고 다시 GET하면 똑같아야 한다.
이 성질은 DB에 어떤 데이터가 들어 있든 성립해야 하므로(로컬 DB 내용에 의존하지 않는다) 금액을
하드코딩한 골든 스냅샷보다 회귀 기준으로 튼튼하다. 금액이 아니라 "구조와 규칙"을 고정한다.
"""

import pytest

from app.accounts.overseas.cost_groups import GROUP_CALC
from fastapi import BackgroundTasks, HTTPException
from sqlalchemy import select

from app.accounts.overseas.endpoints.collect import get_overseas_state, save_overseas_state as _save_overseas_state
from app.shared.core.periods import yyyymm
from app.accounts.overseas.services.entries import filled_cost_yyyymm
from app.shared.models.common import CostEntry, CostEntryDetail


# 이 엔드포인트들은 BackgroundTasks를 받는다 — 증감사유 번역을 응답 뒤로 미루기 때문이다
# (services/reason_rows.prewarm_in_background). 테스트는 BackgroundTasks를 만들어 넘기고 그 안에
# 쌓인 작업은 실행하지 않는다 — 저장 로직만 검증하고 LLM을 타지 않는다(번역은 test_reason_prewarm).
def save_overseas_state(*a, **kw):
    kw.setdefault("background", BackgroundTasks())
    return _save_overseas_state(*a, **kw)

BASIS_YEAR = 2026
VERSIONS = ("cur", "prev", "prior", "plan")


@pytest.fixture
def state(db):
    # 저장은 소계 줄을 하위 합으로 다시 쓴다(services/subtotals.py) — 연구소가 적어 보낸 소계가 남아 있는 DB면 첫 저장이
    # 그 값을 바꾼다. 한 번 저장해 맞춘 상태에서 시작해야 "같은 상태를 다시 저장하면 그대로"를 볼 수 있다.
    save_overseas_state(state=get_overseas_state(db=db), db=db)
    return get_overseas_state(db=db)


def dump(s):
    """비교용 상태. state_token은 뺀다 — 저장을 하면 타임스탬프가 바뀌어 토큰도 당연히 바뀐다
    (그게 동시 편집 보호의 작동 원리다). 토큰 자체의 동작은 test_state_token_* 가 따로 본다."""
    d = s.model_dump()
    d.pop("state_token", None)
    return d


# ---------- 왕복 동일성 ----------


def test_get_put_get_is_identical(db, state):
    """GET → PUT(그대로) → GET이 완전히 같은 상태를 돌려주는지.

    이후 모든 단계의 검증 기준이다. 저장 경로가 읽기 경로와 어긋나면(예: 분기·연간 재계산을
    한쪽에만 넣으면) 여기서 바로 깨진다 — "같은 데이터, 두 가지 쓰기 규칙"이 실제로 생겼는지
    보는 자리다."""
    before = dump(state)

    assert save_overseas_state(state=state, db=db)["status"] == "ok"
    after = dump(get_overseas_state(db=db))

    assert after == before, "같은 상태를 저장했는데 다시 읽은 값이 달라졌다"


def test_put_twice_changes_nothing_more(db, state):
    """두 번 저장해도 결과가 같은지(멱등). 재시도·중복 저장이 데이터를 늘리지 않아야 한다 —
    vendor·cp는 '단위 교체'(delete+insert)라 특히 중복 누적이 생기기 쉬운 자리다."""
    save_overseas_state(state=state, db=db)
    once = dump(get_overseas_state(db=db))

    save_overseas_state(state=get_overseas_state(db=db), db=db)
    twice = dump(get_overseas_state(db=db))

    assert twice == once
    # 행 수가 늘지 않았는지도 따로 본다(값이 같아도 중복 행이 생기면 다음 단계에서 터진다).
    assert len(twice["vendor"]) == len(once["vendor"])
    assert len(twice["cp"]) == len(once["cp"])
    assert len(twice["reason"]) == len(once["reason"])


# ---------- 응답 모양 (화면·챗봇이 의존하는 계약) ----------


def test_state_shape_is_frozen(db, state):
    """응답 구조. 프런트와 MCP 도구가 이 모양을 그대로 집어 쓰므로 바뀌면 둘 다 깨진다."""
    assert set(state.V) == set(VERSIONS)
    assert 0 <= state.yyyymm % 100 <= 12
    assert state.yyyymm // 100 == BASIS_YEAR

    # 실적 스냅샷은 cur에만 쓰인다(app/accounts/overseas/schemas.py OverseasState.actualV).
    assert set(state.actualV) <= {"cur"}
    for snap in state.actualV.values():
        assert 1 <= snap.thru_month <= 12

    for version in VERSIONS:
        vd = state.V[version]
        for pk, cats in vd.d.items():
            for key, months in cats.items():
                # 12의 배수 — 기간을 다음 연도까지 늘려 받는 확장 지점(_entry_months_bulk).
                assert len(months) % 12 == 0 and len(months) >= 12, f"{version}/{pk}/{key}"

    for row in state.vendor:
        assert len(row.m) == 12
        assert row.row_no >= 1


def test_row_lists_have_a_defined_order(db, state):
    """증감사유 · 외주용역 · CP 목록이 정해진 순서로 내려오는지.

    정렬이 없으면 같은 요청이 매번 다른 순서를 돌려준다(upsert가 행을 건드리면 물리 순서가
    바뀐다 — 실제로 증감사유 1,936행이 저장 한 번에 섞였고, 그래서 위의 왕복 동일성 테스트가
    깨졌다). 순서가 흔들리면 화면의 증감사유 표가 새로 고칠 때마다 섞이고, 챗봇이 "위에서 세
    번째 줄"처럼 위치로 말할 때도 어긋난다.

    실제 순서값을 파이썬의 sorted()와 비교하지는 않는다 — DB 정렬은 Postgres 콜레이션을 따르므로
    ('A', 'amort', 'asset', 'B' 순) 파이썬의 코드포인트 정렬과 다르다. 중요한 건 "어떤 순서인가"가
    아니라 "매번 같은 순서인가"이고, 그건 ORDER BY 키가 행마다 유일할 때 보장된다.
    """
    # ① 정렬 키가 유일한지 — 같은 키가 둘 이상이면 그 사이 순서는 ORDER BY로도 정해지지 않는다.
    for name, rows, key in (
        ("증감사유", state.reason, lambda r: (r.lab_code, r.version_type, r.category_key, r.block)),
        ("외주용역", state.vendor, lambda r: (r.lab_code, r.version_type, r.row_no)),
        ("CP", state.cp, lambda r: (r.year, r.poc_type, r.poc_proj, r.title)),
    ):
        keys = [key(r) for r in rows]
        assert len(keys) == len(set(keys)), f"{name} 정렬 키에 중복이 있어 순서가 정해지지 않는다"

    # ② 저장을 한 번 끼워도 순서가 그대로인지(upsert가 물리 순서를 바꿔도 영향받지 않아야 한다).
    save_overseas_state(state=state, db=db)
    after = get_overseas_state(db=db)
    assert [dump(r) for r in after.reason] == [dump(r) for r in state.reason]
    assert [dump(r) for r in after.cp] == [dump(r) for r in state.cp]
    assert [dump(r) for r in after.vendor] == [dump(r) for r in state.vendor]


def test_cp_only_contains_basis_year(db, state):
    """CP 계약은 기준연도 것만 내려준다 — 화면이 그 연도만 그리므로(core.js가 r.year로 거른다).

    전 연도를 내려주면 PUT이 받은 연도를 전체 교체하므로 되돌아가기 쉬워서 여기서 고정해 둔다."""
    for row in state.cp:
        assert row.year == f"{BASIS_YEAR:04d}", f"기준연도가 아닌 CP가 섞였다: {row.year}"


def test_prev_follows_the_version_order_like_the_server_does(db):
    """전실행(prev)은 **버전 순서상 바로 앞 버전**이다 — 속보 M → 실적 M-1, 실적 M → 속보 M.

    "그 해 actual 중 yyyymm 최댓값"으로 따로 고르면 실적 버전이 여럿일 때 /overseas/state가 주는
    전실행과 집계·증감분석이 쓰는 전실행이 다른 달이 된다(26.09 속보를 열어도 전실행이 26.10 실적).
    그래서 resolve_bases 하나로 푼다. PUT은 prev·prior를 쓰지 않으므로 읽기 규칙만 고정한다."""
    cost = {
        (e.version_type, e.yyyymm)
        for e in db.scalars(
            select(CostEntry).where(CostEntry.account_key == "overseas")
        )
    }
    if ("forecast", f"{BASIS_YEAR}09") not in cost or ("actual", f"{BASIS_YEAR}08") not in cost:
        pytest.skip("26.09 속보 · 26.08 실적이 없어 버전 순서를 확인할 수 없다")

    # 속보 9월의 전실행 = 실적 8월
    sok = get_overseas_state(yyyymm=BASIS_YEAR * 100 + 9, version_type="forecast", db=db)
    aug = get_overseas_state(yyyymm=BASIS_YEAR * 100 + 8, version_type="actual", db=db)
    assert sok.V["prev"].d == aug.V["cur"].d

    # 실적 9월의 전실행 = 속보 9월 (같은 달 속보다 — "그 해 최신 실적"이 아니다)
    if ("actual", f"{BASIS_YEAR}09") in cost:
        act = get_overseas_state(yyyymm=BASIS_YEAR * 100 + 9, version_type="actual", db=db)
        assert act.V["prev"].d == sok.V["cur"].d


# ---------- 빈칸(미등록) 처리 ----------


def test_unregistered_months_survive_the_round_trip(db):
    """미등록(None)과 "0으로 올라옴"(0.0)의 구분이 왕복에서 살아남는지.

    공통 RULE(빈칸 처리): None은 빈칸, 0.0은 "0원으로 보고됨"이고 둘은 다른 뜻이다. 저장할 때
    None을 0으로 적으면 다시 읽을 때 구분이 사라진다(_bulk_upsert_cost_entries가 None인 달을
    건너뛰는 이유).

    미등록 칸을 테스트가 직접 만든다 — 시드 데이터는 12개월을 다 채우기 때문에 DB에 있는 걸
    그대로 쓰면 None 쪽은 한 번도 확인되지 않는다.
    detail 행을 지우는 게 "아직 안 올라온 달"의 실제 모양이다."""
    state = get_overseas_state(db=db)
    if not state.yyyymm % 100:
        pytest.skip("기준월이 없어 당월 속보를 읽을 수 없다")

    # 화면에 실제로 내려가는 칸에서 고른다 — 연구소가 추가한 행(label 있는 cost_entries)은 GET이
    # d[pk]에서 빼고 extra-rows로 따로 내려주므로, DB에서 아무 detail이나 집으면 상태에 없는
    # 키가 걸린다(파생 행 asset_cost_per_head_sarc_cpu가 그렇게 걸렸다).
    target = next(
        (
            (pk, cat, j)
            for pk, cats in state.V["cur"].d.items()
            for cat, months in cats.items()
            for j, v in enumerate(months[:12])
            if v is not None
        ),
        None,
    )
    if target is None:
        pytest.skip("당월 속보에 저장된 값이 없다")
    pk, cat, j = target

    detail = db.scalars(
        select(CostEntryDetail)
        .join(CostEntry, CostEntry.id == CostEntryDetail.cost_entry_id)
        .where(
            CostEntry.account_key == "overseas",
            CostEntry.version_type == "forecast",
            CostEntry.yyyymm == yyyymm(BASIS_YEAR, state.yyyymm % 100),
            CostEntry.scope_code == pk,
            CostEntry.category_code == cat,
            CostEntryDetail.period_type == "MONTH",
            CostEntryDetail.period == j + 1,
        )
    ).first()
    assert detail is not None, f"{pk}/{cat}[{j}]에 값이 있는데 detail 행을 못 찾았다"

    db.delete(detail)
    db.flush()

    state = get_overseas_state(db=db)
    assert state.V["cur"].d[pk][cat][j] is None, "detail을 지웠는데 미등록으로 읽히지 않는다"

    # "0으로 올라옴"도 직접 만든다 — 데이터에 0.0 칸이 있으리라는 보장이 없다. 합계 시트(…:TOTAL)는
    # 파트 합으로 다시 만들어지고 MARK UP %(pct)는 계산하는 줄이라, 둘 다 저장되는 칸이 아니어서 고르지 않는다.
    zero = next(
        (
            (p, k, i)
            for p, cats in state.V["cur"].d.items() if not p.endswith(":TOTAL")
            for k, months in cats.items() if k != "pct"
            for i, v in enumerate(months[:12])
            if v not in (None, 0.0) and (p, k, i) != (pk, cat, j)
        ),
        None,
    )
    assert zero is not None, "0으로 바꿔 볼 칸이 없다"
    state.V["cur"].d[zero[0]][zero[1]][zero[2]] = 0.0
    zeros = [
        (p, k, i)
        for p, cats in state.V["cur"].d.items() if not p.endswith(":TOTAL")
        for k, months in cats.items() if k != "pct"
        for i, v in enumerate(months)
        if v == 0.0
    ]

    save_overseas_state(state=state, db=db)
    after = get_overseas_state(db=db)

    assert after.V["cur"].d[pk][cat][j] is None, f"미등록 칸이 값으로 바뀌었다: {pk}/{cat}[{j}]"
    for p, k, i in zeros:
        assert after.V["cur"].d[p][k][i] == 0.0, f"0으로 올라온 칸이 빈칸이 됐다: {p}/{k}[{i}]"


def test_put_clears_a_month_back_to_blank(db, state):
    """PUT으로 None을 보내면 그 달은 **미등록으로 되돌아간다**(저장된 행을 지운다).

    None인 달을 건너뛰기만 하면 한 번 들어간 값을 빈칸으로 되돌릴 방법이 없다. 업로드 양식에서
    연구소가 칸을 비워 다시 보내면 그게 "미제출"이라는 보고인데, 지난달 숫자가 그대로 남으면
    화면이 거짓으로 채워진다(0으로 덮어쓰는 것도 답이 아니다 — 그건 "0으로 보고"가 된다).

    0.0은 지워지지 않는다 — 그건 "0으로 올라온 달"이라는 보고다(test_unregistered_months_survive_the_round_trip)."""
    target = next(
        (
            (pk, key, j)
            for pk, cats in state.V["cur"].d.items()
            if not pk.endswith(":TOTAL")  # 총계 시트는 파트 합으로 다시 써진다(services/total_sheet.py)
            for key, months in cats.items()
            if key not in GROUP_CALC  # 소계 줄은 저장 때 하위 합으로 다시 써진다 — 리프만 고친다
            for j, v in enumerate(months)
            if v is not None
        ),
        None,
    )
    if target is None:
        pytest.skip("당월 속보에 저장된 값이 없다")
    pk, key, j = target
    kept = state.V["cur"].d[pk][key][j]

    state.V["cur"].d[pk][key][j] = None
    save_overseas_state(state=state, db=db)

    after = get_overseas_state(db=db)
    assert after.V["cur"].d[pk][key][j] is None, (
        f"None을 보냈는데 {kept}가 그대로 남았다 — 연구소가 비워 보낸 칸을 미제출로 되돌릴 수 없다"
    )

    # 다시 숫자를 넣으면 돌아온다(지우기가 한쪽 방향으로만 가는 문이 아닌지 확인).
    # 저장을 한 번 했으므로 토큰이 바뀌었다 — 다시 읽어서(동시 편집 보호) 값을 넣는다.
    again = get_overseas_state(db=db)
    again.V["cur"].d[pk][key][j] = kept
    save_overseas_state(state=again, db=db)
    assert get_overseas_state(db=db).V["cur"].d[pk][key][j] == kept


# ---------- 값 수정이 실제로 저장되는지 ----------


def test_edited_month_is_saved(db, state):
    """월 값을 하나 고쳐 PUT하면 그 값만 바뀌어 읽히는지. 왕복 동일성 테스트가 "아무것도 저장하지
    않아도" 통과할 수 있으므로(둘 다 빈 결과면 같다), 저장이 실제로 일어나는지 따로 확인한다."""
    target = next(
        (
            (pk, key, j)
            for pk, cats in state.V["cur"].d.items()
            if not pk.endswith(":TOTAL")  # 총계 시트는 파트 합으로 다시 써진다(services/total_sheet.py)
            for key, months in cats.items()
            if key not in GROUP_CALC  # 소계 줄은 저장 때 하위 합으로 다시 써진다 — 리프만 고친다
            for j, v in enumerate(months)
            if v is not None
        ),
        None,
    )
    if target is None:
        pytest.skip("당월 속보에 저장된 값이 없다")
    pk, key, j = target
    before = dump(state)
    new_value = (state.V["cur"].d[pk][key][j] or 0.0) + 1234.5

    state.V["cur"].d[pk][key][j] = new_value
    save_overseas_state(state=state, db=db)
    after = dump(get_overseas_state(db=db))

    assert after["V"]["cur"]["d"][pk][key][j] == pytest.approx(new_value)
    # 고친 칸과, 그 칸을 품은 소계 줄들의 같은 달(하위 합으로 다시 쓴다) 말고는 그대로여야 한다.
    before["V"]["cur"]["d"][pk][key][j] = pytest.approx(new_value)
    from app.accounts.overseas.services.aggregate import group_tree

    for g in GROUP_CALC:
        if key != g and key in group_tree(g) and g in before["V"]["cur"]["d"][pk]:
            old = before["V"]["cur"]["d"][pk][g][j]
            before["V"]["cur"]["d"][pk][g][j] = pytest.approx((old or 0.0) + 1234.5)
    # per(분기·연간)는 **연구소가 파일에 적어 보낸 칸**이라 월을 고쳐도 서버가 따라 바꾸지 않는다
    # (test_quarter_year_resync 머리 주석). 월 합과 어긋나게 되면
    # 업로드 미리보기가 색으로 알리고, 값은 사람이 다시 올려서 고친다.
    assert after["V"]["cur"] == before["V"]["cur"]


# ---------- 거부해야 하는 입력 ----------


def test_put_rejects_unknown_lab_pk(db, state):
    """모르는 연구소 코드는 400으로 막는다 — 오타 하나로 유령 연구소 데이터가 생기면 집계가
    조용히 틀어진다(overseas.py:767-775)."""
    state.V["cur"].d["NOPE:XX"] = {"sal": [1.0] * 12}

    with pytest.raises(HTTPException) as e:
        save_overseas_state(state=state, db=db)
    assert e.value.status_code == 400
    assert "NOPE:XX" in str(e.value.detail)


def test_put_rejects_unknown_lab_code_in_reason(db, state):
    """증감사유·외주용역의 연구소 코드도 같이 검증한다(overseas.py:838-847). 이쪽은 파트 없는
    연구소 코드(lab_code)라 V의 pk와 검증 대상이 다르다."""
    from app.accounts.overseas.schemas import ReasonRow

    state.reason.append(ReasonRow(lab_code="NOPE", version_type="forecast", category_key="sal", block="y"))

    with pytest.raises(HTTPException) as e:
        save_overseas_state(state=state, db=db)
    assert e.value.status_code == 400
    assert "NOPE" in str(e.value.detail)


def test_rejected_put_saves_nothing(db, state):
    """거부된 저장은 아무것도 남기지 않는다 — 검증이 쓰기보다 앞에 있어야 한다.

    저장은 commit 1회로 원자성을 보장한다. 부분 저장이 생기면 화면은 400을 받았는데 DB에는
    절반만 들어가 있는 상태가 된다."""
    before = dump(state)
    pk, key = next(
        ((pk, key) for pk, cats in state.V["cur"].d.items() for key in cats),
        (None, None),
    )
    if pk is None:
        pytest.skip("당월 속보에 저장된 값이 없다")

    # 유효한 수정 + 잘못된 연구소를 한 번에 보낸다.
    state.V["cur"].d[pk][key][0] = (state.V["cur"].d[pk][key][0] or 0.0) + 999.0
    state.V["cur"].d["NOPE:XX"] = {"sal": [1.0] * 12}

    with pytest.raises(HTTPException):
        save_overseas_state(state=state, db=db)

    after = dump(get_overseas_state(db=db))
    assert after == before, "거부된 저장이 일부 반영됐다"


# ---------- 동시 편집 보호 ----------


def test_state_token_is_issued_and_stable(db, state):
    """GET이 토큰을 내려주고, 아무것도 바뀌지 않았으면 같은 토큰이 나온다."""
    assert state.state_token, "GET이 state_token을 안 내려준다"
    again = get_overseas_state(db=db)
    assert again.state_token == state.state_token


def test_state_token_changes_after_a_save(db, state):
    """저장하면 토큰이 바뀐다 — 그래야 그 사이 저장이 있었는지 알 수 있다.
    그리고 PUT이 새 토큰을 돌려줘야 화면이 이어서 저장할 수 있다."""
    before = state.state_token
    res = save_overseas_state(state=state, db=db)

    assert res["state_token"] and res["state_token"] != before, "PUT이 새 토큰을 안 준다"
    assert get_overseas_state(db=db).state_token == res["state_token"]


def test_stale_token_is_rejected_with_409(db, state):
    """다른 세션이 먼저 저장한 뒤에 옛 토큰으로 저장하면 막는다 — 조용히 덮어쓰면 먼저 저장한
    사람의 수정이 사라지고, 그 사실을 아무도 모른다."""
    stale = state.state_token

    # 다른 세션이 먼저 저장했다고 가정
    other = get_overseas_state(db=db)
    save_overseas_state(state=other, db=db)

    state.state_token = stale
    with pytest.raises(HTTPException) as e:
        save_overseas_state(state=state, db=db)
    assert e.value.status_code == 409
    # 문구는 "무엇을 눌러 어떻게 되돌리는지"까지 적어야 한다 — 충돌만 알려 주면 담당자가 다음에
    # 뭘 할지 모른다.
    assert "[다시 불러오기]" in str(e.value.detail)


def test_conflict_saves_nothing(db, state):
    """409로 막힌 저장은 아무것도 남기지 않는다 — 검증이 쓰기보다 앞에 있어야 한다."""
    stale = state.state_token
    other = get_overseas_state(db=db)
    save_overseas_state(state=other, db=db)
    after_other = dump(get_overseas_state(db=db))

    # 값을 고쳐서 옛 토큰으로 보낸다
    pk, cat = next(((p, c) for p, cats in state.V["cur"].d.items() for c in cats), (None, None))
    if pk is None:
        pytest.skip("당월 속보에 저장된 값이 없다")
    state.V["cur"].d[pk][cat][0] = (state.V["cur"].d[pk][cat][0] or 0.0) + 777.0
    state.state_token = stale

    with pytest.raises(HTTPException):
        save_overseas_state(state=state, db=db)

    assert dump(get_overseas_state(db=db)) == after_other, "충돌인데 일부가 저장됐다"


def test_empty_token_skips_the_check(db, state):
    """토큰을 안 보내면 검사하지 않는다."""
    other = get_overseas_state(db=db)
    save_overseas_state(state=other, db=db)  # 토큰이 낡게 만든다

    state.state_token = ""
    assert save_overseas_state(state=state, db=db)["status"] == "ok"


# ---------- 경영계획 차수 ----------
# 읽기는 적용 차수(★ → 확정 최신 → 최신), 쓰기는 "최종(★)으로 확정된 차수"만 빼고 대상으로 한다(core/plan_lock).
def test_state_tells_which_plan_revision_it_is(db, state):
    """GET이 V["plan"]의 차수를 같이 준다 — 화면이 "P02 기준"이라고 밝힐 수 있어야 한다.
    차수가 없으면 빈 문자열이고, 그건 "경영계획 0원"이 아니라 "데이터 없음"이다."""
    from app.accounts.overseas.services.entries import applied_plan_version_code

    assert state.plan_version_code == applied_plan_version_code(db, BASIS_YEAR)
    if not state.plan_version_code:
        assert not state.V["plan"].d


def test_save_does_not_overwrite_a_confirmed_plan_revision(db, state):
    """최종(★)으로 확정된 차수는 화면 저장이 덮지 않는다 — 덮으면 이미 보고한 경영계획
    대비 숫자가 소급해서 바뀐다. 막지 않고 건너뛰되 응답(plan_skipped)에 밝혀야 한다 —
    조용히 버리면 경영계획이 안 들어간 걸 아무도 모른다."""
    from app.accounts.overseas.services.entries import plan_version_rows
    from app.shared.models.plan import ManagementPlanEntryDetail

    rows = plan_version_rows(db, BASIS_YEAR)
    if not rows:
        pytest.skip("그 해 경영계획 차수가 없어 확정 상태를 만들 수 없다")
    star = next((r for r in rows if r.is_final), rows[0])
    for r in rows:
        r.is_final = r is star
    db.flush()
    star.is_confirmed = True
    db.flush()
    state.plan_version_code = star.version_code

    # 경영계획 값을 하나 넣어 보낸다(화면이 들고 있는 비교용 값과 같은 모양).
    pk = next(iter(state.V["cur"].d), None)
    if pk is None:
        pytest.skip("저장할 연구소 값이 없다")
    state.V["plan"].d = {pk: {"hc": [9.0] * 12}}
    before = db.scalar(select(ManagementPlanEntryDetail.amount).where(ManagementPlanEntryDetail.amount == 9.0))

    out = save_overseas_state(state, db=db)

    assert out["status"] == "ok", "경영계획 때문에 저장 전체를 세우지는 않는다"
    assert "plan_skipped" in out and "확정" in out["plan_skipped"]
    assert db.scalar(select(ManagementPlanEntryDetail.amount).where(ManagementPlanEntryDetail.amount == 9.0)) == before


def test_save_opens_the_first_revision_when_the_year_has_none(db, state):
    """그 해 차수가 아예 없으면 첫 차수(P00)를 만들어 저장한다.
    차수가 하나라도 있으면 그때부터 "최종(★)으로 확정되지 않은 차수"만 대상이다(위 테스트)."""
    from app.shared.models.plan import ManagementPlanVersion
    from app.accounts.overseas.services.entries import FIRST_PLAN_VERSION_CODE

    year = 2097  # 실제 데이터와 안 겹치는 미래 연도
    assert not db.scalars(select(ManagementPlanVersion).where(ManagementPlanVersion.year == year)).all()
    pk = next(iter(state.V["cur"].d), None)
    if pk is None:
        pytest.skip("저장할 연구소 값이 없다")
    state.yyyymm = year * 100 + state.yyyymm % 100
    # 그 해(2097) 경영계획 차수는 아직 없다 — 지금 상태가 들고 있는 차수(올해 ★ 차수)를 그대로
    # 두면 "다른 해의 차수에 저장"이 되어 이 테스트가 보려는 분기(첫 차수 열기)를 안 지난다.
    state.plan_version_code = ""
    state.V["plan"].d = {pk: {"hc": [3.0] * 12}}

    out = save_overseas_state(state, db=db)

    assert "plan_skipped" not in out
    opened = db.scalar(
        select(ManagementPlanVersion).where(
            ManagementPlanVersion.year == year, ManagementPlanVersion.version_code == FIRST_PLAN_VERSION_CODE
        )
    )
    assert opened is not None and opened.is_confirmed is False


# ---------- 기준월은 호출하는 쪽이 정한다 ----------


def test_month_with_no_rows_comes_back_empty_not_substituted(db):
    """아직 아무것도 안 올린 달을 열면 cur가 **비어서** 와야 한다 — 다른 달로 대체하지 않는다.

    화면이 속보 2026년 11월을 열었는데 `select * from cost_entries where yyyymm='202611'`이
    0행이면, 업로드 현황은 전 연구소 "미"가 맞다. build_state가 기준월을
    DB의 최신 속보 연월로 **짐작**하면 직전 달 데이터를 cur로 내려주고,
    화면은 그걸 11월 버킷에 써넣어 ✓가 켜진다. 짐작하지 않는 것을 고정한다."""
    empty_month = 11
    rows = db.scalars(
        select(CostEntry).where(
            CostEntry.account_key == "overseas",
            CostEntry.version_type == "forecast",
            CostEntry.yyyymm == yyyymm(BASIS_YEAR, empty_month),
        )
    ).all()
    if rows:
        pytest.skip(f"{BASIS_YEAR}-{empty_month:02d} 속보 행이 이미 있어 '빈 달'로 쓸 수 없다")

    s = get_overseas_state(yyyymm=BASIS_YEAR * 100 + empty_month, db=db)

    assert s.yyyymm % 100 == empty_month, "보낸 달을 그대로 돌려줘야 화면이 그 달 버킷에 써넣는다"
    assert s.V["cur"].d == {}, "그 달에 행이 없는데 다른 달 데이터가 cur로 들어왔다"


def test_month_with_rows_still_comes_back_filled(db):
    """반대쪽 — 행이 있는 달을 열면 그 달 값이 그대로 온다(빈 응답을 돌려주는 버그가 아니다).

    "행이 있는 달"은 **합산 대상 연구소 행이 있는 달**이다(filled_cost_yyyymm). max(yyyymm)으로
    고르면 안 된다 — 합산에서 빠지는 행(합계 시트 등) 한 줄만 들어간 달이 집히고, 그 달의 cur는
    당연히 비어 있어서 이 테스트가 "빈 응답 버그"라고 잘못 외친다.
    기준월을 정하는 코드도 같은 판정을 쓴다."""
    latest = filled_cost_yyyymm(db, "forecast")
    if not latest:
        pytest.skip("속보 행이 없다")

    s = get_overseas_state(yyyymm=latest, db=db)

    assert s.yyyymm % 100 == latest % 100
    assert s.V["cur"].d, "행이 있는 달인데 cur가 비어서 왔다"


def test_omitting_the_month_falls_back_to_the_latest(db):
    """연월을 안 보내는 호출은 DB의 최신 속보 연월로 짐작한다."""
    from app.accounts.overseas.services.entries import current_basis_yyyymm

    s = get_overseas_state(db=db)

    assert s.yyyymm == current_basis_yyyymm(db)
