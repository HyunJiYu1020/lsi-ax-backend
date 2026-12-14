"""[업로드 양식 관리] — PUT /overseas/categories · GET /overseas/categories/usage.

 1) 이름 · 영문명 · 순서 · 새 계정이 한 번에 저장되고, 서버 계정 정의(cost_groups)도 바로 따라온다.
 2) 기존 계정의 상위 변경은 편성 중인 달부터 적용되고, 그 앞 달 계층 · 소계는 그대로다.
 3) 막아야 하는 저장: 겹치는 코드 · 계산 행 코드 · 하위 없는 계정 밑에 추가 · 하위가 남은 소계 중지 · 겹치는 이름 ·
    자기 하위 밑으로 이동 · 빈 소계가 생기는 이동.
 4) 사용 현황은 원본에 0이 아닌 월 금액이 있는 계정만, 연구소는 파트를 묶어 센다.
 5) 시트명 저장 · 검사.

db 픽스처가 끝나면 롤백한다. 계정 트리 캐시는 conftest가 테스트마다 되돌린다.
"""

import pytest
from fastapi import HTTPException

from sqlalchemy import select

from app.accounts.overseas import cost_groups
from app.accounts.overseas.endpoints.categories import (
    category_usage,
    list_categories,
    save_categories,
    save_sheet_names,
)
from app.accounts.overseas.models import OverseasCategoryRevision
from app.accounts.overseas.schemas import CategoryEditIn, SheetNameIn
from app.shared.models.common import CostEntry, CostEntryDetail

ED = 202611  # 편성 중인 달(editing_month로 고정)


@pytest.fixture(autouse=True)
def _month(editing_month):
    editing_month(ED)


def _rows(db, ym: int = ED):
    return {r.code: r for r in list_categories(as_of=ym, db=db)}


def _edit(r, **kw) -> CategoryEditIn:
    base = dict(code=r.code, name=r.name, description=r.description, parent_code=r.parent_code,
                sort_order=r.sort_order, is_active=r.is_active)
    base.update(kw)
    return CategoryEditIn(**base)


def _fail(db, body) -> list[str]:
    with pytest.raises(HTTPException) as ei:
        save_categories(body, db=db)
    assert ei.value.status_code == 400
    return ei.value.detail


def test_edit_add_and_reload(db):
    R = _rows(db)
    tel = R["tel"]
    body = [
        _edit(R["edu"], description="Education & Training Exp"),
        _edit(tel, name="통신비(유무선)", sort_order=tel.sort_order + 1),
        CategoryEditIn(code="zzcloud", name="클라우드 이용료", description="Cloud Fee",
                       parent_code="gen", sort_order=tel.sort_order + 2, is_new=True),
    ]
    out = {r.code: r for r in save_categories(body, db=db)}
    assert out["edu"].description == "Education & Training Exp"
    assert out["tel"].name == "통신비(유무선)"
    assert out["zzcloud"].parent_code == "gen" and out["zzcloud"].is_active
    # 서버 계정 정의가 재기동 없이 따라온다 — 집계 · 증감분석이 새 계정을 일반운영비에 더한다.
    assert cost_groups.CATEGORY_LABELS["zzcloud"] == "클라우드 이용료"
    assert "zzcloud" in cost_groups.GROUP_CALC["gen"]


def _revs(db, code):
    return {r.yyyymm: r.parent_code for r in db.scalars(
        select(OverseasCategoryRevision).where(OverseasCategoryRevision.code == code))}


def test_move_applies_from_edit_month(db):
    R = _rows(db)
    assert R["travel"].parent_code == "hr"
    out = {r.code: r for r in save_categories([_edit(R["travel"], parent_code="asset")], db=db)}
    assert out["travel"].parent_code == "asset"
    # 앞 달은 그대로 — 화면 · 소계 모두 옛 계층이다.
    assert _rows(db, ED - 1)["travel"].parent_code == "hr"
    assert "travel" in cost_groups.tree_at(db, ED - 1).group_calc["hr"]
    assert "travel" in cost_groups.tree_at(db, ED).group_calc["asset"]
    assert "travel" not in cost_groups.tree_at(db, ED).group_calc["hr"]
    # 보는 달을 정하면 모듈 이름들도 그 달 계층을 쓴다.
    cost_groups.use_month(ED - 1, db)
    assert "travel" in cost_groups.resolve_leaves("hr")
    cost_groups.use_month(ED, db)
    assert "travel" in cost_groups.resolve_leaves("asset")
    # 줄 순서는 새 상위 밑이다.
    keys = [k for k, *_ in cost_groups.tree_at(db, ED).aggregate_rows]
    assert keys.index("asset") < keys.index("travel") < keys.index("direct")
    assert [m for m in cost_groups.moves_between(db, ED - 1, ED) if m[0] == "travel"] == [("travel", "hr", "asset")]


def test_move_back_same_month_leaves_no_history(db):
    R = _rows(db)
    save_categories([_edit(R["travel"], parent_code="asset")], db=db)
    assert ED in _revs(db, "travel")
    save_categories([_edit(_rows(db)["travel"], parent_code="hr")], db=db)
    assert ED not in _revs(db, "travel")


def test_move_rejects(db):
    R = _rows(db)
    # 금액을 받는 계정(급여) 밑으로는 못 옮긴다.
    assert any("소계" in e for e in _fail(db, [_edit(R["travel"], parent_code="sal")]))
    # 자기 하위(인건비) 밑으로 인원성경비를 넣으면 고리가 생긴다.
    assert any("자기 하위" in e for e in _fail(db, [_edit(R["hr"], parent_code="labor")]))
    # 인건비의 하위를 전부 내보내면 인건비가 빈 소계가 된다.
    body = [_edit(R[c], parent_code="asset") for c in ("sal", "bonus", "welf")]
    assert any("하나도 남지 않습니다" in e for e in _fail(db, body))


def test_sheet_names(db):
    out = {r.code: r.description for r in save_sheet_names([SheetNameIn(code="cost", sheet_name="Format 2027")], db=db)}
    assert out["cost"] == "Format 2027"
    assert any("31자" in e for e in _fail_sheet(db, [SheetNameIn(code="cost", sheet_name="x" * 32)]))
    assert any("쓸 수 없습니다" in e for e in _fail_sheet(db, [SheetNameIn(code="cost", sheet_name="a/b")]))
    assert any("비어" in e for e in _fail_sheet(db, [SheetNameIn(code="cost", sheet_name=" ")]))
    assert any("겹칩니다" in e for e in _fail_sheet(db, [SheetNameIn(code="cost", sheet_name="analysis")]))


def test_sheet_off_keeps_uploaded_and_blocks_cost(db):
    out = {r.code: r for r in save_sheet_names([SheetNameIn(code="vendor", sheet_name="Vendor List", is_active=False)], db=db)}
    assert out["vendor"].is_active is False and out["vendor"].description == "Vendor List"
    # 사용 안 함인 시트와는 이름이 겹쳐도 된다 — 다시 켜는 순간 겹치면 막는다.
    save_sheet_names([SheetNameIn(code="variance", sheet_name="Vendor List")], db=db)
    assert any("겹칩니다" in e for e in _fail_sheet(db, [SheetNameIn(code="vendor", sheet_name="Vendor List", is_active=True)]))
    assert any("비용 시트" in e for e in _fail_sheet(db, [SheetNameIn(code="cost", sheet_name="Format", is_active=False)]))
    out = {r.code: r for r in save_sheet_names([SheetNameIn(code="variance", sheet_name="Analysis"),
                                                SheetNameIn(code="vendor", sheet_name="Vendor List", is_active=True)], db=db)}
    assert out["vendor"].is_active is True


def _fail_sheet(db, body) -> list[str]:
    with pytest.raises(HTTPException) as ei:
        save_sheet_names(body, db=db)
    return ei.value.detail


def test_rejects(db):
    R = _rows(db)
    new = lambda code, parent="gen", name="새 계정", desc="New Probe": CategoryEditIn(
        code=code, name=name, description=desc, parent_code=parent, is_new=True)
    assert any("이미 있는" in e for e in _fail(db, [new("tel")]))
    assert any("계산 행" in e for e in _fail(db, [new("pct")]))
    assert any("Cost Element" in e for e in _fail(db, [new("zznoen", desc="")]))
    assert any("영문자로 시작" in e for e in _fail(db, [new("1abc")]))
    # 급여(sal)는 금액을 받는 계정이라 그 밑에 붙이면 급여가 소계로 바뀐다.
    assert any("소계" in e for e in _fail(db, [new("zzsub", parent="sal")]))
    # 일반운영비(gen) 밑에 사용 중인 계정이 남아 있다.
    assert any("하위 계정" in e for e in _fail(db, [_edit(R["gen"], is_active=False)]))
    assert any("겹칩니다" in e for e in _fail(db, [new("zzdup", name=R["tel"].name)]))
    assert any("한글명" in e for e in _fail(db, [_edit(R["tel"], name="  ")]))


def test_deactivate_leaf(db):
    R = _rows(db)
    out = {r.code: r for r in save_categories([_edit(R["car"], is_active=False)], db=db)}
    assert not out["car"].is_active
    assert "car" not in cost_groups.CATEGORY_LABELS


def test_usage_counts_labs_not_parts(db):
    for scope, amt in (("ZZCAT:CPU", 5), ("ZZCAT:GPU", 7), ("ZZCAT2", 0)):
        e = CostEntry(yyyymm=209912, account_key="overseas", scope_code=scope, version_type="forecast",
                      category_code="zzonly")
        db.add(e)
        db.flush()
        db.add(CostEntryDetail(cost_entry_id=e.id, year=2099, period_type="MONTH", period=3, amount=amt))
    db.flush()
    got = {u.code: u for u in category_usage(db=db)}
    assert got["zzonly"].labs == 1          # ZZCAT의 두 파트 = 연구소 하나, 0원인 ZZCAT2는 안 센다
    assert got["zzonly"].months == [209912]


# ---------- 분기 · 연간 방식 · 행 삭제 ----------


def test_period_agg_is_saved_and_used(db):
    """계정마다 고른 분기 · 연간 방식(합 | 평균)이 저장되고, 서버 계산(cost_groups.PERIOD_AVG)이 바로 따라온다."""
    R = _rows(db)
    assert R["hc"].period_agg == "avg" and R["sal"].period_agg == "sum"
    out = {r.code: r for r in save_categories([_edit(R["sal"], period_agg="avg")], db=db)}
    assert out["sal"].period_agg == "avg"
    assert "sal" in cost_groups.PERIOD_AVG and cost_groups.period_how("sal") == "avg"
    # 모든 달 공통이다 — 앞 달 목록에도 같은 값
    assert _rows(db, ED - 1)["sal"].period_agg == "avg"
    save_categories([_edit(_rows(db)["sal"], period_agg="sum")], db=db)
    assert "sal" not in cost_groups.PERIOD_AVG


def test_new_account_without_code_gets_an_abbreviation(db):
    """코드를 비워 보내면 Cost Element로 약자를 만든다 — 기존 코드와 겹치면 숫자를 붙인다."""
    R = _rows(db)
    new = lambda name, desc: CategoryEditIn(code="", name=name, description=desc, parent_code="gen",
                                            sort_order=R["tel"].sort_order + 1, is_new=True)
    out = save_categories([new("클라우드 이용료", "Cloud Fee"), new("IT 지원", "IT Support Expense"),
                           new("통신 장비", "Telecommunication Exp"), new("통신 장비2", "Telecommunication Gear"),
                           new("클라우드 요금", "Cloud Fees"), new("교육 장비", "Education")], db=db)
    by = {r.name: r.code for r in out}
    assert by["클라우드 이용료"] == "cf"
    assert by["IT 지원"] == "is"
    assert by["통신 장비"] == "telec"
    assert by["통신 장비2"] == "tg"
    assert by["클라우드 요금"] == "cf2"  # 같은 저장에 들어온 cf와 겹친다
    assert by["교육 장비"] == "educa"


def test_new_account_takes_its_period_agg(db):
    R = _rows(db)
    body = [CategoryEditIn(code="cloudx", name="클라우드 사용료", description="Cloud Fee X", parent_code="itx",
                           sort_order=R["itx"].sort_order + 5, is_new=True, period_agg="avg")]
    out = {r.code: r for r in save_categories(body, db=db)}
    assert out["cloudx"].period_agg == "avg" and "cloudx" in cost_groups.PERIOD_AVG


def test_remove_applies_from_edit_month_and_can_come_back(db):
    """[행 삭제]는 편성 중인 달부터 계정을 뺀다 — 앞 달은 그대로, 다시 넣을 수 있다."""
    R = _rows(db)
    save_categories([_edit(R["car"], removed=True)], db=db)
    assert "car" not in _rows(db)
    assert "car" in _rows(db, ED - 1)  # 지난달은 그대로
    assert "car" not in cost_groups.tree_at(db, ED).labels
    assert "car" in cost_groups.tree_at(db, ED - 1).labels
    gone = {r.code: r for r in list_categories(as_of=ED, include_removed=True, db=db)}["car"]
    assert gone.removed and not gone.is_active
    # 다시 넣기 — 뺀 계정을 removed=False로 보낸다(상위는 살아 있는 소계여야 한다)
    save_categories([_edit(gone, removed=False, is_active=True)], db=db)
    assert "car" in _rows(db) and not _rows(db)["car"].removed


def test_remove_rejects(db):
    R = _rows(db)
    # 사용 중인 하위가 있는 소계는 뺄 수 없다
    assert any("삭제할 수 없습니다" in e for e in _fail(db, [_edit(R["hr"], removed=True)]))


def test_remove_group_lifts_kids_to_grandparent(db):
    """2레벨(인원성경비)을 지우고 3레벨을 1레벨(개발비) 밑으로 올려 같이 보내면 저장된다. 인력도 지울 수 있다."""
    R = _rows(db)
    kids = [r for r in R.values() if r.parent_code == "hr"]
    assert kids and R["hr"].parent_code == "A"
    body = [_edit(R["hr"], removed=True), _edit(R["hc"], removed=True)] + [_edit(k, parent_code="A") for k in kids]
    save_categories(body, db=db)
    after = {r.code: r for r in list_categories(as_of=ED, include_removed=True, db=db)}
    assert after["hr"].removed and after["hc"].removed
    assert all(after[k.code].parent_code == "A" and not after[k.code].removed for k in kids)


def test_remove_last_kid_keeps_parent(db):
    """소계의 하위를 전부 지우면 소계는 금액 행으로 남는다(옮겨서 비운 것과 달리 막지 않는다)."""
    R = _rows(db)
    kids = [r for r in R.values() if r.parent_code == "labor"]
    save_categories([_edit(k, removed=True) for k in kids], db=db)
    after = {r.code: r for r in list_categories(as_of=ED, include_removed=True, db=db)}
    assert not after["labor"].removed and all(after[k.code].removed for k in kids)


def test_skeleton_rows_editable(db):
    """인건비 · 개발비도 하위와 같이 지울 수 있고, 인력 · 개발비도 상위 계정을 바꿀 수 있다."""
    R = _rows(db)
    kids = [_edit(r, removed=True) for r in R.values() if r.parent_code == "labor"]
    save_categories(kids + [_edit(R["labor"], removed=True)], db=db)
    assert "labor" not in _rows(db)
    R = _rows(db)
    hc_parent = next(c for c, r in R.items() if c != "hc" and r.parent_code and any(k.parent_code == c for k in R.values()))
    save_categories([_edit(R["hc"], parent_code=hc_parent)], db=db)
    assert _rows(db)["hc"].parent_code == hc_parent
