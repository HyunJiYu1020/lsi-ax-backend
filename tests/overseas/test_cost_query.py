"""비용 기간 조회(POST /overseas/cost-query · 챗봇 도구 get_cost_table) — 규칙은 QUERY.md.

조합은 무한이라 전부 시험할 수 없다. 대신 **같은 칸을 화면 표(cost_adjust.adjust_table)와 조회로 각각 읽어 같은지** 본다.

 1) 기준 버전의 해: 월 · 분기 · 연간, 원본 · 조정 · 최종 모든 줄이 화면 표와 같다.
 2) 앞선 해는 그 해 12월 실적에서 읽는다.
 3) 12월 실적이 없는 해는 빈칸이다 — 그 해의 다른 버전(11월 속보)이 있어도 채우지 않는다.
 4) 다음 해까지 올라온 버전은 2년차 칸을 기준 버전에서 읽고, 담지 않은 해는 빈칸이다.
 5) 범위(전체 합 · 파트마다 · 고른 연구소)가 화면의 그 범위 표와 같다.
 6) 시나리오: 고른 시나리오를 읽고, 안 고르면 그 달의 최종이다.
 7) 계정은 키 · 이름 어느 쪽으로 골라도 되고, 표에 없는 계정은 400이다.
 8) 버전마다 펼치기: 값이 있는 버전만 달 순서(같은 달은 속보 → 실적)로 17칸씩 잇고, 칸마다 그 버전의 제 해 칸이다.

실제 데이터는 건드리지 않는다: 아무도 안 쓰는 해(2041 ~ 2044)에 만들고 conftest의 db 픽스처가 롤백한다.
"""

import asyncio

import httpx
import pytest
from fastapi import HTTPException

from app import mcp_server
from app.accounts.overseas.schemas import CostAdjustSaveIn, CostQueryIn
from app.accounts.overseas.services import cost_adjust, cost_query, scenarios
from app.accounts.overseas.services.entries import bulk_upsert_cost_entries
from app.accounts.overseas.services.labs import is_summable, lab_views
from app.db.session import get_db
from app.main import app
from app.shared.endpoints.chat import _cost_table_hint, _inject_cost_table

YM = 204309  # 기준 버전 — 43.09 속보
PRIOR = 204212  # 앞선 해 — 42.12 실적
SLOTS = {"month": range(0, 12), "quarter": range(12, 16), "year": range(16, 17)}


@pytest.fixture
def labs(db):
    """합산 대상 파트 두 곳(a · b)에 43.09 속보와 42.12 실적을 넣는다. 41년에는 12월 실적 없이 11월 속보만 있다."""
    pks = [v.pk for v in lab_views(db, YM) if is_summable(v)]
    if len(pks) < 2:
        pytest.skip("합산 대상 연구소가 두 곳 이상 있어야 합니다")
    a, b = pks[0], pks[1]
    bulk_upsert_cost_entries(db, [
        (a, "forecast", "sal", YM, [1000.0] * 12), (a, "forecast", "bonus", YM, [100.0] * 11 + [None]),
        (a, "forecast", "hc", YM, [10.0] * 6 + [12.0] * 6), (b, "forecast", "sal", YM, [500.0] * 12),
        (a, "actual", "sal", PRIOR, [800.0] * 12), (a, "actual", "hc", PRIOR, [8.0] * 12),
        (a, "forecast", "sal", 204111, [700.0] * 12),
    ])
    db.flush()
    return a, b


def _q(db, **kw):
    return cost_query.run(db, CostQueryIn(**{"yyyymm": YM, "version_type": "forecast", **kw}))


def _one(out, key, scope=None):
    return next(s for s in out.series if s.key == key and (scope is None or s.scope == scope))


@pytest.mark.parametrize("grain", ["month", "quarter", "year"])
@pytest.mark.parametrize("value", ["final", "orig", "adjust"])
def test_anchor_year_equals_screen_table(db, labs, grain, value):
    """기준 버전의 해 — 조회한 모든 줄 · 모든 칸이 화면 표의 같은 줄 · 같은 칸이다."""
    a, _ = labs
    code = scenarios.create_scenario(db, YM, "forecast", "v1").scenario_code
    cost_adjust.save_adjust(db, CostAdjustSaveIn(
        yyyymm=YM, version_type="forecast", scenario_code=code, pk=a, cells={"k:sal": [None] * 9 + [-100.0, None, None]}))
    screen = {r.key: r for r in cost_adjust.adjust_table(db, YM, "forecast", code, a).rows}
    out = _q(db, scenario_code=code, labs=[a], grain=grain, value=value)
    assert {s.key for s in out.series} == set(screen)
    for s in out.series:
        assert s.values == [getattr(screen[s.key], value)[i] for i in SLOTS[grain]], s.key
    assert out.n_cells == len(out.series) * len(SLOTS[grain])
    # 눈으로 확인하는 칸 — 10월 급여: 원본 1000, 조정 −100, 최종 900
    if grain == "month":
        assert _one(out, "k:sal").values[9] == {"final": 900.0, "orig": 1000.0, "adjust": -100.0}[value]


def test_prior_year_reads_december_actual(db, labs):
    a, _ = labs
    out = _q(db, labs=[a], from_year=2042, to_year=2043, grain="year", categories=["sal", "hc"])
    assert [(s.year, s.label, s.has_data) for s in out.sources] == [(2042, "42.12 실적", True), (2043, "43.09 속보", True)]
    assert [p.key for p in out.periods] == ["2042", "2043"]
    assert _one(out, "k:sal").values == [9600.0, 12000.0]
    # 인력은 명이고 연간은 평균이다(더하지 않는다)
    hc = _one(out, "k:hc")
    assert hc.format == "hc" and hc.values == [8.0, 11.0]
    prior = {r.key: r for r in cost_adjust.adjust_table(db, PRIOR, "actual", "ORG", a).rows}
    assert _one(out, "k:sal").values[0] == prior["k:sal"].final[16]


def test_year_without_december_actual_is_blank(db, labs):
    """41년은 12월 실적이 없다. 11월 속보(급여 700)가 있어도 그 값으로 채우지 않는다."""
    a, _ = labs
    out = _q(db, labs=[a], from_year=2041, to_year=2043, grain="quarter", categories=["sal"])
    src = out.sources[0]
    assert (src.year, src.yyyymm, src.version_type, src.has_data) == (2041, 204112, "actual", False)
    assert src.note == "41.12 실적 데이터가 없습니다."
    sal = _one(out, "k:sal").values
    assert sal[:4] == [None] * 4 and sal[4:8] == [2400.0] * 4 and sal[8:] == [3000.0] * 4
    assert [p.key for p in out.periods][:5] == ["2041-Q1", "2041-Q2", "2041-Q3", "2041-Q4", "2042-Q1"]


def test_second_year_comes_from_anchor_version(db, labs):
    """다음 해까지 올라온 버전(24칸)은 2년차를 기준 버전에서 읽는다. 담지 않은 해는 빈칸 — 뒤의 버전을 끌어오지 않는다."""
    a, _ = labs
    bulk_upsert_cost_entries(db, [(a, "forecast", "sal", YM, [1000.0] * 12 + [1100.0] * 12)])
    db.flush()
    out = _q(db, labs=[a], from_year=2043, to_year=2045, grain="year", categories=["sal"])
    assert _one(out, "k:sal").values == [12000.0, 13200.0, None]
    assert [(s.yyyymm, s.has_data) for s in out.sources] == [(YM, True), (YM, True), (YM, False)]
    assert out.sources[2].note == "43.09 속보에 2045년 값이 없습니다."
    screen = {r.key: r for r in cost_adjust.adjust_table(db, YM, "forecast", "ORG", a).rows}
    assert _one(out, "k:sal").values[1] == screen["k:sal"].final[17 + 16]


def test_by_version_lays_versions_side_by_side(db, labs):
    """43년 속보 · 실적을 펼치면 43.09 속보 하나만 열이 있고(그 해 다른 버전은 값이 없다), 42년은 42.12 실적만 있다."""
    a, _ = labs
    out = _q(db, labs=[a], from_year=2042, to_year=2043, version_types=["forecast", "actual"])
    with_cols = [out.sources[i].label for i in dict.fromkeys(p.source for p in out.periods)]
    assert with_cols == ["42.12 실적", "43.09 속보"]
    # 43.09 속보까지만 펼친다 — 43.09 실적은 데이터 없음으로만 남고 그 뒤 달은 없다
    assert out.sources[-1].label == "43.09 실적" and not out.sources[-1].has_data
    assert len(out.periods) == 34 and [p.label for p in out.periods[:17]][-5:] == ["1Q", "2Q", "3Q", "4Q", "연간"]
    assert len({p.key for p in out.periods}) == 34
    sal = _one(out, "k:sal").values
    prior = {r.key: r for r in cost_adjust.adjust_table(db, PRIOR, "actual", "ORG", a).rows}["k:sal"].final[:17]
    anchor = {r.key: r for r in cost_adjust.adjust_table(db, YM, "forecast", "ORG", a).rows}["k:sal"].final[:17]
    assert sal == prior + anchor
    assert sal[16] == 9600.0 and sal[33] == 12000.0
    # 속보만 펼치면 42.12 실적은 빠진다
    only = _q(db, labs=[a], from_year=2042, to_year=2043, version_types=["forecast"])
    assert {only.sources[p.source].label for p in only.periods} == {"43.09 속보"}


def test_scopes_equal_screen_scopes(db, labs):
    a, b = labs
    # 전체 합 한 줄 묶음 = 화면의 [전체] 표
    total = _q(db, grain="year", categories=["sal", "labor"])
    assert {s.scope for s in total.series} == {"ALL"} and total.series[0].scope_label == "전체 연구소"
    screen = {r.key: r for r in cost_adjust.adjust_table(db, YM, "forecast", "ORG", "ALL").rows}
    assert _one(total, "k:sal").values == [screen["k:sal"].final[16]] == [18000.0]
    assert _one(total, "k:labor").values == [screen["k:labor"].final[16]]
    # 파트마다 — 각 줄이 그 파트 표와 같다
    parts = _q(db, split="part", grain="year", categories=["sal"])
    assert _one(parts, "k:sal", a).values == [12000.0] and _one(parts, "k:sal", b).values == [6000.0]
    # 값이 없는 파트는 줄이 없다(빈 표를 0으로 만들지 않는다)
    assert {s.scope for s in parts.series} == {a, b}
    # 고른 연구소만
    picked = _q(db, labs=[b, "ALL"], grain="year", categories=["sal"])
    assert [s.scope for s in picked.series] == [b, "ALL"]
    with pytest.raises(HTTPException) as e:
        _q(db, labs=["없는연구소"], grain="year")
    assert e.value.status_code == 400 and "알 수 없는 연구소" in e.value.detail


def test_scenario_defaults_to_final(db, labs):
    a, _ = labs
    code = scenarios.create_scenario(db, YM, "forecast", "v1").scenario_code
    cost_adjust.save_adjust(db, CostAdjustSaveIn(
        yyyymm=YM, version_type="forecast", scenario_code=code, pk=a, cells={"k:sal": [None] * 9 + [-100.0, None, None]}))
    ask = dict(labs=[a], grain="year", categories=["sal"])
    # 안 고르면 그 달의 최종(지금은 원본), 고르면 그 시나리오
    assert _q(db, **ask).scenario_code == "ORG" and _one(_q(db, **ask), "k:sal").values == [12000.0]
    assert _one(_q(db, scenario_code=code, **ask), "k:sal").values == [11900.0]
    cost_adjust.set_final(db, YM, "forecast", code)
    out = _q(db, **ask)
    assert out.scenario_code == code and _one(out, "k:sal").values == [11900.0]
    # 원본을 골라 보면 최종이 무엇이든 원본이다
    assert _one(_q(db, scenario_code="ORG", **ask), "k:sal").values == [12000.0]
    with pytest.raises(HTTPException) as e:
        _q(db, scenario_code="SV77", **ask)
    assert e.value.status_code == 400 and "시나리오 SV77가 없습니다" in e.value.detail


def test_categories_by_key_or_label(db, labs):
    a, _ = labs
    by_key = _q(db, labs=[a], grain="year", categories=["sal", "labor"])
    by_label = _q(db, labs=[a], grain="year", categories=["급여", "인건비"])
    assert [(s.key, s.values) for s in by_key.series] == [(s.key, s.values) for s in by_label.series]
    assert {s.key for s in by_key.series} == {"k:sal", "k:labor"}
    # 줄 순서는 화면 표 순서(소계가 하위 계정보다 위)
    order = [r.key for r in cost_adjust.adjust_table(db, YM, "forecast", "ORG", a).rows]
    assert [s.key for s in by_key.series] == [k for k in order if k in ("k:sal", "k:labor")]
    with pytest.raises(HTTPException) as e:
        _q(db, labs=[a], grain="year", categories=["sal", "없는계정"])
    assert e.value.status_code == 400 and "없는계정" in e.value.detail and "sal ·" not in e.value.detail.split(".")[0]


def test_limits(db, labs):
    with pytest.raises(HTTPException) as e:
        _q(db, from_year=2030, to_year=2043)
    assert e.value.status_code == 400 and "10년까지" in e.value.detail
    with pytest.raises(HTTPException):
        _q(db, from_year=2044, to_year=2043)
    with pytest.raises(HTTPException):
        cost_query.run(db, CostQueryIn(yyyymm=YM, version_type="plan"))


# ---------- API · 챗봇 도구 ----------
@pytest.fixture
def client(db, labs, monkeypatch):
    """도구의 HTTP 호출을 테스트 세션(롤백)을 쓰는 앱으로 보낸다 — 개발 DB에는 쓰지 않는다."""
    app.dependency_overrides[get_db] = lambda: db
    monkeypatch.setattr(mcp_server, "_client", httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://t/api/v1"))
    yield labs
    app.dependency_overrides.pop(get_db, None)


def test_tool_returns_values_by_period_key(client):
    a, _ = client
    out = asyncio.run(mcp_server.get_cost_table(
        yyyymm=YM, version_type="forecast", grain="year", from_year=2041, to_year=2043, labs=[a], categories=["sal"]))
    assert [s["label"] for s in out["sources"]] == ["41.12 실적", "42.12 실적", "43.09 속보"]
    assert out["sources"][0]["has_data"] is False
    (row,) = out["rows"]
    assert row["label"] == "급여" and row["format"] == "usd"
    assert row["values"] == {"2041": None, "2042": 9600.0, "2043": 12000.0}
    # 같은 조건으로 API를 다시 부를 수 있게 조건을 싣는다(결과 창이 쓴다)
    assert out["query"]["from_year"] == 2041 and out["query"]["categories"] == ["sal"]
    assert out["summary"].startswith("2041 ~ 2043년 · 연도별 · ") and out["summary"].endswith(" · 급여")


def test_tool_refuses_too_many_cells(client, monkeypatch):
    a, _ = client
    monkeypatch.setattr(mcp_server, "COST_TABLE_MAX_CELLS", 20)
    out = asyncio.run(mcp_server.get_cost_table(yyyymm=YM, version_type="forecast", grain="month", labs=[a]))
    assert out["too_large"] is True and "rows" not in out
    assert out["n_periods"] == 12 and out["n_rows"] > 2 and "categories" in out["message"]


def test_chat_fills_anchor_version_from_screen():
    """기준 버전은 화면 값이다 — 모델이 다른 달 · 다른 시나리오를 넣어도 화면이 보는 표를 읽는다."""
    ctx = {"key": "overseas", "step": "취합", "yyyymm_api": 202609, "version_type": "forecast", "scenario_code": ""}
    args = {"yyyymm": 202501, "version_type": "actual", "scenario_code": "SV09", "grain": "year", "from_year": 2024}
    got = _inject_cost_table("get_cost_table", args, ctx)
    assert (got["yyyymm"], got["version_type"], got["scenario_code"]) == (202609, "forecast", "ORG")
    assert got["from_year"] == 2024 and got["grain"] == "year"
    assert _inject_cost_table("get_cost_table", args, {**ctx, "scenario_code": "SV02"})["scenario_code"] == "SV02"
    assert _inject_cost_table("list_cost_entries", args, ctx) is args
    # 경영계획을 보는 중이면(속보/실적 값이 없다) 부르지 않는다
    plan = {"key": "overseas", "step": "취합", "version": "plan"}
    assert "경영계획" in _cost_table_hint("get_cost_table", plan)
    assert _cost_table_hint("get_cost_table", ctx) is None and _cost_table_hint("list_labs", plan) is None
