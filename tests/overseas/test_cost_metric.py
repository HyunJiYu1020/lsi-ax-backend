"""표준 계산식(POST /overseas/cost-metric · 챗봇 도구 get_cost_metric) — 규칙은 QUERY.md 11절.

 1) 식: 평균(월 · 연) · 인당 값(평균 인원 · 연말 인원) · 비중(연구소 · 개발비) · 증감률(전년 · 전월)이 손으로 낸 값과 같다.
 2) 빈칸은 0이 아니다 — 평균에서는 빼고, 비교할 값이 없으면 계산하지 않고 이유를 적는다.
 3) 기준은 사용자가 고른다 — 고를 것이 여럿인데 기준이 없으면 도구가 계산하지 않고 보기를 돌려주고,
    모델이 기준을 골라 넣어도 사용자가 말했거나 물음에 답한 적이 없으면 서버가 돌려보낸다.
 4) 가공 코드에는 서버가 계산한 값이 metric.csv로 간다.

실제 데이터는 건드리지 않는다: 아무도 안 쓰는 해(2042 ~ 2043)에 만들고 conftest의 db 픽스처가 롤백한다.
"""

import asyncio
import csv
import io

import httpx
import pytest
from fastapi import HTTPException

from app import mcp_server
from app.accounts.overseas.schemas import CostMetricIn, CostQueryIn
from app.accounts.overseas.services import cost_metric, cost_query
from app.accounts.overseas.services.entries import bulk_upsert_cost_entries
from app.accounts.overseas.services.labs import is_summable, lab_views
from app.db.session import get_db
from app.main import app
from app.shared.core import llm_client, sandbox
from app.shared.endpoints.chat import _cost_average_hint, _cost_metric_basis_hint, _inject_cost_table

YM = 204309  # 기준 버전 — 43.09 속보
PRIOR = 204212  # 앞선 해 — 42.12 실적


@pytest.fixture
def labs(db):
    """파트 a: 43년 급여 1000 × 11달(12월 빈칸) · 인원 10 → 12, 42년 급여 800 × 12달. 파트 b: 43년 급여 500 × 12달."""
    pks = [v.pk for v in lab_views(db, YM) if is_summable(v)]
    if len(pks) < 2:
        pytest.skip("합산 대상 연구소가 두 곳 이상 있어야 합니다")
    a, b = pks[0], pks[1]
    bulk_upsert_cost_entries(db, [
        (a, "forecast", "sal", YM, [1000.0] * 11 + [None]), (a, "forecast", "hc", YM, [10.0] * 6 + [12.0] * 5 + [None]),
        (b, "forecast", "sal", YM, [500.0] * 12),
        (a, "actual", "sal", PRIOR, [800.0] * 12), (a, "actual", "hc", PRIOR, [8.0] * 12),
    ])
    db.flush()
    return a, b


def _m(db, **kw):
    return cost_metric.run(db, CostMetricIn(**{"yyyymm": YM, "version_type": "forecast", "categories": ["sal"], **kw}))


def _cell(out, i=0):
    (row,) = out.rows
    return row.cells[i]


def test_average_skips_blank_months_and_says_so(db, labs):
    a, _ = labs
    c = _cell(_m(db, metric="average", basis="month", labs=[a]))
    assert c.value == 1000.0 and c.inputs == {"합계": 11000.0, "달 수": 11}
    assert "값이 없는 달 1개" in c.note and "43.12" in c.note
    # 여러 해를 하나로 — 42년 12달 + 43년 11달
    c = _cell(_m(db, metric="average", basis="month", labs=[a], from_year=2042, to_year=2043))
    assert c.period == "2042~2043" and c.inputs == {"합계": 20600.0, "달 수": 23}
    assert c.value == round(20600 / 23, 2)
    # 연평균은 연간 합계의 평균이다
    c = _cell(_m(db, metric="average", basis="year", labs=[a], from_year=2042, to_year=2043))
    assert c.inputs == {"합계": 20600.0, "해 수": 2} and c.value == 10300.0
    # 해마다 따로
    out = _m(db, metric="average", basis="month", labs=[a], from_year=2042, to_year=2043, by_year=True)
    assert [(x.period, x.value) for x in out.rows[0].cells] == [("2042", 800.0), ("2043", 1000.0)]


def test_year_without_data_gives_no_rows_and_says_why(db, labs):
    a, _ = labs
    out = _m(db, metric="average", basis="month", labs=[a], from_year=2041, to_year=2041)
    assert out.rows == [] and out.sources[0].has_data is False and "41.12 실적" in out.sources[0].note


def test_per_head_uses_the_chosen_headcount(db, labs):
    a, _ = labs
    year_hc = next(
        s for s in cost_query.run(db, CostQueryIn(yyyymm=YM, version_type="forecast", grain="year", labs=[a], categories=["hc"])).series
    ).values[0]
    c = _cell(_m(db, metric="per_head", basis="avg_hc", labs=[a]))
    assert c.inputs == {"금액": 11000.0, "인원": round(year_hc, 2)} and c.value == round(11000 / year_hc, 2)
    # 연말 인원 = 값이 있는 마지막 달(11월)의 인원
    c = _cell(_m(db, metric="per_head", basis="last_hc", labs=[a]))
    assert c.inputs == {"금액": 11000.0, "인원": 12.0, "인원 기준 달": "43.11"} and c.value == round(11000 / 12, 2)
    # 인원이 없는 범위는 계산하지 않는다
    _, b = labs
    c = _cell(_m(db, metric="per_head", basis="avg_hc", labs=[b]))
    assert c.value is None and "인원" in c.note


def test_share_of_labs_and_of_cost(db, labs):
    a, b = labs
    out = _m(db, metric="share", basis="labs", labs=[a, b], sort="desc")
    whole = out.rows[0].cells[0].inputs[cost_query.ALL_LABEL]
    assert [r.scope for r in out.rows] == [a, b]
    assert out.rows[0].cells[0].value == round(11000 / whole * 100, 2)
    assert out.rows[1].cells[0].value == round(6000 / whole * 100, 2)
    c = _cell(_m(db, metric="share", basis="A", labs=[a]))
    assert c.inputs["값"] == 11000.0 and c.value == round(11000 / c.inputs["개발비"] * 100, 2)
    # 전체 합계 한 줄만 보면 연구소 비중을 고를 수 없다
    with pytest.raises(HTTPException) as e:
        _m(db, metric="share", basis="labs")
    assert e.value.status_code == 400


def test_change_needs_the_value_to_compare_with(db, labs):
    a, _ = labs
    c = _cell(_m(db, metric="change", basis="prev_year", labs=[a]))
    assert c.inputs == {"전년": 9600.0, "값": 11000.0, "증감": 1400.0} and c.value == round(1400 / 9600 * 100, 2)
    # 41년은 12월 실적이 없다 — 다른 버전으로 채우지 않고 계산하지 않는다
    c = _cell(_m(db, metric="change", basis="prev_year", labs=[a], from_year=2042, to_year=2042))
    assert c.value is None and "전년 값이 없어" in c.note
    cells = _m(db, metric="change", basis="prev_month", labs=[a]).rows[0].cells
    assert len(cells) == 12
    # 43.01의 전월은 42.12 실적의 12월
    assert cells[0].inputs == {"전월": 800.0, "값": 1000.0, "증감": 200.0} and cells[0].value == 25.0
    assert cells[1].value == 0.0 and cells[11].value is None and "값이 없어" in cells[11].note


def test_categories_are_required(db, labs):
    with pytest.raises(HTTPException) as e:
        cost_metric.run(db, CostMetricIn(yyyymm=YM, version_type="forecast", metric="average", basis="month"))
    assert e.value.status_code == 400


@pytest.fixture
def client(db, labs, monkeypatch):
    """도구의 HTTP 호출을 테스트 세션(롤백)을 쓰는 앱으로 보낸다 — 개발 DB에는 쓰지 않는다."""
    app.dependency_overrides[get_db] = lambda: db
    monkeypatch.setattr(mcp_server, "_client", httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://t/api/v1"))
    yield labs
    app.dependency_overrides.pop(get_db, None)


def _tool(**kw):
    return asyncio.run(mcp_server.get_cost_metric(**{"yyyymm": YM, "version_type": "forecast", "categories": ["sal"], **kw}))


def test_tool_asks_instead_of_choosing(client):
    a, _ = client
    out = _tool(metric="average", labs=[a], from_year=2042, to_year=2043)
    assert set(out) == {"ask_user"}
    assert "[basis-ask:average]" in out["ask_user"] and "월평균" in out["ask_user"] and "연평균" in out["ask_user"]
    # 이 조건에서 못 쓰는 기준을 넣어도 계산하지 않는다
    assert "ask_user" in _tool(metric="per_head", basis="month", labs=[a])
    # 고른 기준으로는 계산한다
    out = _tool(metric="average", basis="year", labs=[a], from_year=2042, to_year=2043)
    assert out["basis_label"] == "연평균" and out["rows"][0]["cells"][0]["value"] == 10300.0
    assert out["explain"].startswith("계산 기준: 연평균 = ") and "2042년 42.12 실적 · 2043년 43.09 속보" in out["explain"]
    assert "note" not in out["rows"][0]["cells"][0]
    # 고를 것이 하나뿐이면(한 해의 평균 = 월평균) 묻지 않는다
    out = _tool(metric="average", labs=[a])
    assert out["basis"] == "month" and out["rows"][0]["cells"][0]["value"] == 1000.0


def _user(text):
    return {"role": "user", "content": text}


def test_chat_sends_back_a_basis_or_scope_the_user_did_not_choose():
    args = {"metric": "average", "basis": "month", "from_year": 2042, "to_year": 2043, "categories": ["sal"]}
    asked = [_user("42~43년 급여 평균 알려줘")]
    hint = _cost_metric_basis_hint("get_cost_metric", args, asked)
    # 기준도 범위도 말하지 않았다 — 둘 다 한 번에 묻게 한다. 영문 이름은 보이지 말라고 한다
    assert "[basis-ask:average]" in hint and "1) 월평균" in hint and "2) 연평균" in hint and "연구소별로 볼까요" in hint
    assert "1번 = 'month'" in hint and "보이지 마라" in hint
    # 기준만 말했으면 범위만 묻는다
    hint = _cost_metric_basis_hint("get_cost_metric", args, [_user("42~43년 급여 월평균 알려줘")])
    assert "연구소별로 볼까요" in hint and "월평균 —" not in hint
    # 범위만 말했으면 기준만 묻는다(연구소 이름 · 연구소별 · 전체 어느 것이든)
    for said in ("SARC 42~43년 급여 평균", "연구소별 42~43년 급여 평균", "42~43년 전체 급여 평균"):
        hint = _cost_metric_basis_hint("get_cost_metric", args, [_user(said)])
        assert "1) 월평균" in hint and "연구소별로 볼까요" not in hint, said
    # 둘 다 말했으면 그대로 계산한다
    assert _cost_metric_basis_hint("get_cost_metric", args, [_user("42~43년 전체 급여 월평균 알려줘")]) is None
    # 서버의 물음에 답한 뒤면 계산한다 — 그 뒤 새 질문에서는 다시 묻는다
    hint = _cost_metric_basis_hint("get_cost_metric", args, asked)
    answered = asked + [llm_client.tool_result_message("c1", hint, True), {"role": "model", "content": [{"text": "어느 것?"}]},
                        _user("1번, 전체로")]
    assert _cost_metric_basis_hint("get_cost_metric", args, answered) is None
    assert _cost_metric_basis_hint("get_cost_metric", args, answered + [_user("이번엔 44년까지 평균")]) is not None
    # 같은 기준 · 범위로 이미 계산했으면 이어지는 요청('이거 엑셀로 줘')에서는 묻지 않는다
    done = [_user("42~43년 전체 급여 월평균"), {"role": "model", "content": [{"function_call": {"name": "get_cost_metric", "args": args}}]},
            llm_client.tool_result_message("get_cost_metric", '{"basis": "month"}', False),
            {"role": "model", "content": [{"text": "…"}]}, _user("이거 엑셀로 줘")]
    assert _cost_metric_basis_hint("run_cost_analysis", {**args, "code": "pass"}, done) is None
    assert _cost_metric_basis_hint("run_cost_analysis", {**args, "basis": "year", "code": "pass"}, done) is not None
    # 서버가 물음만 돌려준 호출은 계산한 것으로 치지 않는다(그 뒤 다른 질문을 하면 다시 묻는다)
    asked_only = done[:2] + [llm_client.tool_result_message("get_cost_metric", "[basis-ask:average] …", True)] + done[3:]
    assert _cost_metric_basis_hint("run_cost_analysis", {**args, "code": "pass"}, asked_only + [
        {"role": "model", "content": [{"text": "…"}]}, _user("이거 엑셀로 줘")]) is not None
    # 고를 기준이 하나뿐이면(한 해의 평균) 범위만 본다
    one_year = {**args, "from_year": 2043}
    assert _cost_metric_basis_hint("get_cost_metric", one_year, [_user("SARC 43년 급여 평균")]) is None
    # 가공 도구에도 같은 판정이 걸린다 · 다른 도구는 보지 않는다
    assert _cost_metric_basis_hint("run_cost_analysis", {**args, "code": "pass"}, asked) is not None
    assert _cost_metric_basis_hint("get_cost_table", args, asked) is None


def test_chat_routes_average_to_the_standard_formula_and_fills_the_version():
    hint = _cost_average_hint("get_cost_table", {"grain": "year", "categories": ["sal"]}, [_user("급여 평균 알려줘")])
    assert hint and "get_cost_metric" in hint
    ctx = {"key": "overseas", "step": "취합", "yyyymm_api": 202609, "version_type": "forecast", "scenario_code": ""}
    got = _inject_cost_table("get_cost_metric", {"metric": "average", "yyyymm": 202501, "version_type": "actual"}, ctx)
    assert (got["yyyymm"], got["version_type"], got["scenario_code"]) == (202609, "forecast", "ORG")


@pytest.mark.skipif(not sandbox.available(), reason="가공(코드 실행)이 꺼져 있다")
def test_analysis_code_gets_the_server_calculated_values(client):
    a, _ = client
    code = "print(open('../in/metric.csv', encoding='utf-8').read())"
    out = asyncio.run(mcp_server.run_cost_analysis(
        code=code, yyyymm=YM, version_type="forecast", labs=[a], categories=["sal"], from_year=2042, to_year=2043,
        metric="average", basis="year"))
    assert out["ok"], out.get("error")
    (row,) = list(csv.DictReader(io.StringIO(out["output"])))
    assert row["period"] == "2042~2043" and float(row["value"]) == 10300.0 and row["해 수"] == "2"
    # sort를 주면 metric.csv가 그 순서로 온다
    a, b = client
    out = asyncio.run(mcp_server.run_cost_analysis(
        code=code, yyyymm=YM, version_type="forecast", labs=[b, a], categories=["sal"], metric="average", basis="month",
        sort="desc"))
    assert [r["scope"] for r in csv.DictReader(io.StringIO(out["output"]))] == [a, b]
    # 기준 없이 부르면 실행하지 않고 물을 보기를 돌려준다
    out = asyncio.run(mcp_server.run_cost_analysis(
        code=code, yyyymm=YM, version_type="forecast", labs=[a], categories=["sal"], from_year=2042, to_year=2043,
        metric="average"))
    assert "[basis-ask:average]" in out["error"]
