"""1단계 분류 조건(close_account_criteria) — 조회·저장과 그 조건으로 전표가 분류되는지.

여기서 꼭 지켜야 하는 건 둘이다:
- 조건 안의 줄은 AND, 조건끼리는 OR
- **부정은 값 목록 전체에 한 번만** 붙는다(드모르간). 값마다 뒤집으면 값이 둘 이상인 부정 조건이
  언제나 참이 되는데, 그러면 조건이 아무 역할을 안 하면서 화면에는 걸려 있는 것으로 보인다.
"""

import pytest

from app.accounts.overseas.endpoints import close as cl
from app.accounts.overseas.services.close_mapping import classify_by_criteria, criteria_rows
from app.shared.models.close import CloseVoucher
from app.shared.schemas.close import AccountCriteriaIn, CriteriaGroup, CriterionRule

OV = "overseas"
DEP = "dep"


def _rule(field, values, op="equals", negate=False, **kw):
    return CriterionRule(voucher_field=field, match_values=values, match_op=op, negate=negate, **kw)


def _save(db, account_key, groups):
    return cl.put_criteria(AccountCriteriaIn(account_key=account_key, groups=groups), db=db)


def _vou(**kw):
    base = dict(basis_year=2026, basis_month=9, voucher_no="9000001", line_no=1)
    return CloseVoucher(**(base | kw))


def _classify(db, voucher):
    return classify_by_criteria(voucher, criteria_rows(db))


@pytest.fixture
def clean(db):
    """이 계정들의 기존 조건을 비우고 시작한다(마이그레이션이 옮겨 둔 행이 있다)."""
    for key in (OV, DEP):
        for row in criteria_rows(db, key):
            db.delete(row)
    db.flush()
    return db


def test_roundtrip_keeps_groups_and_order(clean):
    out = _save(
        clean,
        OV,
        [
            CriteriaGroup(rules=[_rule("cost_center", ["C10I3810", "C10I3820"]), _rule("account_code", ["54390100"])]),
            CriteriaGroup(rules=[_rule("assignment", ["CP-"], op="contains")]),
        ],
    )
    assert [len(g.rules) for g in out.groups] == [2, 1]
    assert out.groups[0].rules[0].voucher_field == "cost_center"
    assert out.groups[0].rules[1].voucher_field == "account_code"
    assert out.groups[1].rules[0].match_op == "contains"
    # 다시 조회해도 같다
    again = cl.get_criteria(OV, db=clean)
    assert [len(g.rules) for g in again.groups] == [2, 1]


def test_rules_in_one_group_are_and(clean):
    _save(clean, OV, [CriteriaGroup(rules=[_rule("cost_center", ["C10I3810"]), _rule("account_code", ["54390100"])])])
    assert _classify(clean, _vou(cost_center="C10I3810", account_code="54390100"))[0] == OV
    assert _classify(clean, _vou(cost_center="C10I3810", account_code="99999999"))[0] == ""
    assert _classify(clean, _vou(cost_center="C10I9999", account_code="54390100"))[0] == ""


def test_groups_are_or(clean):
    _save(
        clean,
        OV,
        [
            CriteriaGroup(rules=[_rule("cost_center", ["C10I3810"])]),
            CriteriaGroup(rules=[_rule("assignment", ["CP-"], op="contains")]),
        ],
    )
    assert _classify(clean, _vou(cost_center="C10I3810"))[0] == OV
    assert _classify(clean, _vou(cost_center="C10I9999", assignment="CP-2026-01"))[0] == OV
    # 둘 다 안 맞으면 미분류
    assert _classify(clean, _vou(cost_center="C10I9999", assignment="X-99"))[0] == ""


def test_contains_also_catches_prefixed_values(clean):
    """연산자가 '포함' 하나라서 **앞에 글자가 붙은 값도 걸린다** — 의도한 선택이고, 그 대가다.

    'CP-'로 거는 조건은 'NON-CP-2026-01'도 집는다(starts_with를 두면 안 걸렸다). 그런 값을 빼야
    하면 같은 조건에 '포함하지 않음'을 AND로 더해 좁힌다 — 아래가 그 방법이다."""
    _save(clean, OV, [CriteriaGroup(rules=[_rule("assignment", ["CP-"], op="contains")])])
    assert _classify(clean, _vou(assignment="NON-CP-2026-01"))[0] == OV  # 걸린다

    _save(
        clean,
        OV,
        [
            CriteriaGroup(
                rules=[_rule("assignment", ["CP-"], op="contains"), _rule("assignment", ["NON-CP-"], op="contains", negate=True)]
            )
        ],
    )
    assert _classify(clean, _vou(assignment="CP-2026-01"))[0] == OV
    assert _classify(clean, _vou(assignment="NON-CP-2026-01"))[0] == ""


def test_values_in_one_rule_are_or(clean):
    _save(clean, OV, [CriteriaGroup(rules=[_rule("cost_center", ["C10I3810", "C10I3820", "C10I3850"])])])
    for cc in ("C10I3810", "C10I3820", "C10I3850"):
        assert _classify(clean, _vou(cost_center=cc))[0] == OV
    assert _classify(clean, _vou(cost_center="C10I3000"))[0] == ""


def test_negate_applies_to_the_whole_value_list(clean):
    """드모르간 — 미포함 두 값은 '둘 다 없어야' 참이다.

    값마다 뒤집는 구현이면 "해외법인 분담금"이 CP를 안 가졌다는 이유로 참이 되어 이 테스트가 깨진다.
    """
    _save(clean, OV, [CriteriaGroup(rules=[_rule("text", ["해외법인", "CP"], op="contains", negate=True)])])
    assert _classify(clean, _vou(text="9월 해외법인 분담금"))[0] == ""
    assert _classify(clean, _vou(text="CP 정산분"))[0] == ""
    assert _classify(clean, _vou(text="9월 본사 경비"))[0] == OV


def test_negate_is_not_in(clean):
    _save(clean, OV, [CriteriaGroup(rules=[_rule("cost_center", ["C10I3810", "C10I3820"], negate=True)])])
    assert _classify(clean, _vou(cost_center="C10I3810"))[0] == ""
    assert _classify(clean, _vou(cost_center="C10I3000"))[0] == OV


def test_specific_condition_beats_account_code_only(clean):
    """해외연구소 코스트센터에서 나온 전표는 계정코드가 감가 코드여도 해외연구소 몫이다."""
    _save(clean, DEP, [CriteriaGroup(rules=[_rule("account_code", ["53450100"])])])
    _save(clean, OV, [CriteriaGroup(rules=[_rule("cost_center", ["C10I3810"])])])
    key, by, _ = _classify(clean, _vou(cost_center="C10I3810", account_code="53450100"))
    assert (key, by) == (OV, "rule")
    # 코스트센터가 안 맞으면 계정코드 조건으로 간다(근거는 'account' — 부서 확인이 안 된 분류)
    key2, by2, _ = _classify(clean, _vou(cost_center="C10I9999", account_code="53450100"))
    assert (key2, by2) == (DEP, "account")


def test_new_erp_columns_are_usable(clean):
    """양식의 뒤쪽 열(User Name 등)로도 걸려야 한다 — 서버에 컬럼이 없으면 조용히 안 걸렸다."""
    _save(clean, OV, [CriteriaGroup(rules=[_rule("user_name", ["seoyoon"], op="contains")])])
    assert _classify(clean, _vou(user_name="seoyoon.han"))[0] == OV
    assert _classify(clean, _vou(user_name="minji.park"))[0] == ""


def test_empty_value_rows_are_dropped(clean):
    """값 없는 줄을 남기면 AND에 걸려 그 조건 전체가 아무것도 못 잡는다."""
    out = _save(
        clean,
        OV,
        [CriteriaGroup(rules=[_rule("cost_center", ["C10I3810"]), _rule("text", ["", "  "])])],
    )
    assert [len(g.rules) for g in out.groups] == [1]
    assert _classify(clean, _vou(cost_center="C10I3810"))[0] == OV


def test_unknown_field_is_rejected(clean):
    """전표에 없는 열을 받아 두면 getattr가 빈 값으로 비교되어 조용히 아무것도 안 걸린다."""
    with pytest.raises(Exception) as e:
        _save(clean, OV, [CriteriaGroup(rules=[_rule("not_a_column", ["x"])])])
    assert "전표에 없는 열" in str(e.value)


def test_unknown_account_is_rejected(clean):
    with pytest.raises(Exception) as e:
        _save(clean, "nope", [CriteriaGroup(rules=[_rule("cost_center", ["X"])])])
    assert "없는 계정" in str(e.value)


def test_unknown_op_is_rejected(clean):
    """연산자는 'contains' 하나다 — 부정은 negate가 뒤집는다."""
    with pytest.raises(Exception) as e:
        _save(clean, OV, [CriteriaGroup(rules=[_rule("text", ["x"], op="starts_with")])])
    assert "비교 방식" in str(e.value)
