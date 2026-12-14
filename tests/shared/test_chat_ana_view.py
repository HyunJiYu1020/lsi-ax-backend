"""증감분석 화면의 비교 기준 · 표시 통화 — 챗봇은 화면에서 고른 값을 기본으로, 사용자가 말한 값은 그대로."""

from app.shared.endpoints.chat import _inject_ana_view

ANA = {"key": "overseas", "ana": 1, "ana_base": "plan", "ana_cur": "usd"}


def test_fills_basis_and_currency_from_the_screen():
    out = _inject_ana_view("get_variance", {"period": "y"}, ANA)
    assert out["base_version"] == "plan"
    assert out["cm"] == "usd"


def test_keeps_what_the_user_asked_for():
    """'전년 대비로는?' · '원화로 보면?' — 모델이 넣은 값은 화면 값으로 덮지 않는다."""
    out = _inject_ana_view("get_variance", {"base_version": "prior", "cm": "krw"}, ANA)
    assert out["base_version"] == "prior"
    assert out["cm"] == "krw"


def test_currency_only_goes_to_tools_that_take_it():
    out = _inject_ana_view("get_labor_split", {}, ANA)
    assert out["base_version"] == "plan"
    assert "cm" not in out


def test_other_screens_are_untouched():
    ctx = {**ANA, "ana": 0, "step": "집계"}
    assert _inject_ana_view("get_variance", {}, ctx) == {}


def test_other_tools_are_untouched():
    assert _inject_ana_view("list_cost_entries", {}, ANA) == {}
