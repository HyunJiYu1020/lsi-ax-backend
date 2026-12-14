"""비용 기간 조회 → 가공용 코드 실행(services/cost_sandbox.py · QUERY.md 9절).

코드가 받는 것은 조회 결과 파일뿐이다 — 파일의 값이 조회 결과와 같고, 코드가 낸 합이 서버가 낸 연간 값과 맞는지 본다.
실제 데이터는 건드리지 않는다: 아무도 안 쓰는 해(2043)에 만들고 conftest의 db 픽스처가 롤백한다.
"""

import csv
import io
import json
import sys
from pathlib import Path

import pytest

import asyncio

import httpx

from app import mcp_server
from app.accounts.overseas.schemas import CostQueryIn
from app.accounts.overseas.services import analysis_files, cost_query, cost_sandbox
from app.db.session import get_db
from app.main import app
from app.shared.endpoints.chat import (
    _cost_average_hint,
    _cost_table_hint,
    _inject_cost_table,
    _is_write_tool,
    _switched_off,
)
from app.accounts.overseas.services.entries import bulk_upsert_cost_entries
from app.accounts.overseas.services.labs import is_summable, lab_views
from app.shared.core import sandbox
from app.shared.core.config import settings

YM = 204309


@pytest.fixture
def body(db):
    pks = [v.pk for v in lab_views(db, YM) if is_summable(v)]
    if not pks:
        pytest.skip("합산 대상 연구소가 있어야 합니다")
    bulk_upsert_cost_entries(db, [
        (pks[0], "forecast", "sal", YM, [1000.0] * 12), (pks[0], "forecast", "bonus", YM, [100.0] * 11 + [None]),
    ])
    db.flush()
    return CostQueryIn(yyyymm=YM, version_type="forecast", grain="month", labs=[pks[0]], categories=["sal", "bonus"])


def test_dataset_is_the_query_result(db, body):
    out = cost_query.run(db, body)
    files = cost_sandbox.dataset(out)
    rows = list(csv.DictReader(io.StringIO(files["data.csv"].decode())))
    assert len(rows) == len(out.series) * len(out.periods) == 24
    sal = [r for r in rows if r["key"] == "k:sal"]
    assert [float(r["value"]) for r in sal] == [1000.0] * 12 and sal[0]["period"] == out.periods[0].key
    # 빈칸은 0이 아니라 빈칸으로 간다
    assert [r["value"] for r in rows if r["key"] == "k:bonus"][-1] == ""
    full = json.loads(files["data.json"])
    assert [s["label"] for s in full["sources"]] == [s.label for s in out.sources] and len(full["series"]) == 2


def test_off_means_no_run(db, body, monkeypatch):
    monkeypatch.setattr(settings, "sandbox_backend", "off")
    with pytest.raises(sandbox.SandboxUnavailable):
        cost_sandbox.run(db, body, "print(1)")


@pytest.mark.skipif(sys.platform != "darwin" or not Path("/usr/bin/sandbox-exec").exists(), reason="macOS sandbox-exec가 있어야 한다")
def test_code_reads_only_the_dataset(db, body, monkeypatch):
    monkeypatch.setattr(settings, "sandbox_backend", "seatbelt")
    monkeypatch.setattr(settings, "sandbox_python", "")
    code = (
        "import csv, collections\n"
        "tot = collections.defaultdict(float)\n"
        "for r in csv.DictReader(open('../in/data.csv', encoding='utf-8')):\n"
        "    if r['value']:\n"
        "        tot[r['label']] += float(r['value'])\n"
        "with open('연간.csv', 'w', encoding='utf-8') as f:\n"
        "    for k, v in tot.items():\n"
        "        f.write(f'{k},{v}\\n')\n"
        "print(dict(tot))\n"
    )
    r = cost_sandbox.run(db, body, code)
    assert r.ok, r.stderr
    # 코드가 더한 값 = 서버가 낸 연간 값
    year = {s.label: s.values[0] for s in cost_query.run(db, body.model_copy(update={"grain": "year"})).series}
    assert year == {"급여": 12000.0, "상여": 1100.0}
    assert r.files["연간.csv"].decode() == "급여,12000.0\n상여,1100.0\n"


# ---------- API · 챗봇 도구 ----------
mac = pytest.mark.skipif(sys.platform != "darwin" or not Path("/usr/bin/sandbox-exec").exists(), reason="macOS sandbox-exec가 있어야 한다")
CTX = {"key": "overseas", "step": "취합", "yyyymm_api": YM, "version_type": "forecast", "scenario_code": ""}


@pytest.fixture
def client(db, body, monkeypatch, tmp_path):
    """도구의 HTTP 호출을 테스트 세션(롤백)을 쓰는 앱으로 보낸다. 결과 파일은 시험용 임시 폴더에 둔다."""
    app.dependency_overrides[get_db] = lambda: db
    http = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t/api/v1")
    monkeypatch.setattr(mcp_server, "_client", http)
    monkeypatch.setattr(analysis_files, "_base", lambda: tmp_path)
    monkeypatch.setattr(settings, "sandbox_backend", "seatbelt")
    monkeypatch.setattr(settings, "sandbox_python", "")
    yield body, http
    app.dependency_overrides.pop(get_db, None)


def _analyze(body, code):
    return asyncio.run(mcp_server.run_cost_analysis(
        code=code, yyyymm=YM, version_type="forecast", grain="year", labs=body.labs, categories=["sal", "bonus"]))


@mac
def test_tool_runs_code_and_serves_files(client):
    body, http = client
    code = (
        "import csv\n"
        "rows = list(csv.DictReader(open('../in/data.csv', encoding='utf-8')))\n"
        "open('합계.csv', 'w', encoding='utf-8').write(''.join(f\"{r['label']},{r['value']}\\n\" for r in rows))\n"
        "print(sum(float(r['value']) for r in rows))\n"
    )
    out = _analyze(body, code)
    assert out["ok"] is True and out["output"].strip() == "13100.0" and "error" not in out
    assert out["sources"][0]["label"] == "43.09 속보" and out["summary"].endswith("급여 · 상여")
    (f,) = out["files"]
    assert f["name"] == "합계.csv" and f["size"] > 0
    # 받기 버튼이 부르는 주소 — 토큰이 맞아야 하고, 폴더 밖은 못 읽는다
    got = asyncio.run(http.get(f"/overseas/cost-analysis/files/{f['token']}/합계.csv"))
    assert got.status_code == 200 and got.content.decode() == "급여,12000.0\n상여,1100.0\n"
    assert "attachment" in got.headers["content-disposition"]
    for bad in (f"{f['token']}/없는파일.csv", "AAAAAAAAAAAAAAAAAAAAAAAA/합계.csv", f"{f['token']}/..%2F..%2Fetc%2Fpasswd", "../x/합계.csv"):
        assert asyncio.run(http.get(f"/overseas/cost-analysis/files/{bad}")).status_code == 404, bad


@mac
def test_tool_reports_code_errors_for_retry(client):
    body, _ = client
    out = _analyze(body, "import csv\nprint(1 / 0)\n")
    assert out["ok"] is False and "ZeroDivisionError" in out["error"] and out["files"] == []


def test_api_is_503_when_off(client, monkeypatch):
    body, http = client
    monkeypatch.setattr(settings, "sandbox_backend", "off")
    r = asyncio.run(http.post("/overseas/cost-analysis", json={"query": body.model_dump(mode="json"), "code": "print(1)"}))
    assert r.status_code == 503


def test_chat_offers_the_tool_only_when_on(monkeypatch):
    """꺼진 서버에서는 도구를 주지도, 불려도 돌리지도 않는다. 켜져 있으면 승인 없이 돌고 기준 버전은 화면 값이다."""
    monkeypatch.setattr(settings, "sandbox_backend", "off")
    assert "run_cost_analysis" in _switched_off()
    assert "꺼져 있다" in _cost_table_hint("run_cost_analysis", CTX)
    assert _cost_table_hint("get_cost_table", CTX) is None
    monkeypatch.setattr(sandbox, "available", lambda: True)
    assert _switched_off() == frozenset() and _cost_table_hint("run_cost_analysis", CTX) is None
    assert "경영계획" in _cost_table_hint("run_cost_analysis", {"key": "overseas", "step": "취합", "version": "plan"})
    assert _is_write_tool("run_cost_analysis", {}) is False
    got = _inject_cost_table("run_cost_analysis", {"code": "print(1)", "yyyymm": 202501, "version_type": "actual"}, CTX)
    assert (got["yyyymm"], got["version_type"], got["scenario_code"], got["code"]) == (YM, "forecast", "ORG", "print(1)")


def test_chat_sends_average_questions_to_standard_formula():
    """평균을 물었는데 조회 도구를 부르면 표준 계산식 도구로 돌려보낸다 — 조회 결과의 연간 금액은 합계라 평균이 없다.
    가공(코드 실행)이 꺼진 서버에서도 같다(표준 계산식은 코드를 돌리지 않는다)."""
    u = lambda t: {"role": "user", "content": t}  # noqa: E731
    asked = [u("2026년 인건비 보여줘"), {"role": "model", "content": [{"text": "…"}]}, u("1월부터 12월까지 2026년 평균 다 보여줘야지")]
    hint = _cost_average_hint("get_cost_table", {"grain": "year"}, asked)
    assert "get_cost_metric" in hint and "average" in hint
    assert "get_cost_metric" in _cost_average_hint("get_cost_table", {"grain": "month", "categories": ["labor", "hc"]}, asked)
    # 인력의 연 · 분기 값은 이미 평균이다
    assert _cost_average_hint("get_cost_table", {"grain": "year", "categories": ["hc"]}, asked) is None
    # 마지막 말만 본다 — 앞에서 평균을 물었어도 지금 질문이 아니면 그대로 조회한다
    assert _cost_average_hint("get_cost_table", {"grain": "year"}, asked + [u("그럼 연간 합계는?")]) is None
    assert _cost_average_hint("run_cost_analysis", {"grain": "month"}, asked) is None


# ---------- 스킬 — 양식 · 코드 파일을 조회 결과와 같이 넘긴다 ----------
VENV_PY = Path(__file__).resolve().parents[2] / ".sandbox-venv" / "bin" / "python"
FILL = (
    "import sys\n"
    "sys.path.insert(0, '../in')\n"
    "import pandas as pd\n"
    "from hwpx import HwpxDocument\n"
    "from hwpx_fill import fill\n"
    "df = pd.read_csv('../in/data.csv')\n"
    "rows = [{'연구소': r.label, '금액': None if pd.isna(r.value) else f'{r.value:,.0f}'} for r in df.itertuples()]\n"
    "fill('../in/연구소별_금액_양식.hwpx', '보고.hwpx', {VALUES}, rows)\n"
    "doc = HwpxDocument.open('보고.hwpx')\n"
    "t = doc.tables[0]\n"
    "print([p.text for p in doc.paragraphs if p.text])\n"
    "print([[t.cell(r, c).text for c in range(t.column_count)] for r in range(t.row_count)])\n"
    "print(len(doc.validate().issues))\n"
)
VALUES = "{'제목': '급여 · 상여', '조건': '2043년 연간', '읽은버전': '43.09 속보', '단위': '$'}"


@mac
def test_skill_fills_the_hwpx_form(client, monkeypatch):
    """스킬 이름을 넘기면 양식과 채우는 코드가 입력 폴더에 놓이고, 양식의 자리가 조회 값으로 바뀐 문서가 나온다."""
    if not VENV_PY.exists():
        pytest.skip(".sandbox-venv가 없다")
    body, _ = client
    monkeypatch.setattr(settings, "sandbox_python", str(VENV_PY))
    run = lambda code, **kw: asyncio.run(mcp_server.run_cost_analysis(  # noqa: E731
        code=code, yyyymm=YM, version_type="forecast", grain="year", labs=body.labs, categories=["sal", "bonus"], **kw))
    out = run(FILL.replace("{VALUES}", VALUES), skill="hwpx-form")
    assert out["ok"] is True, out.get("error")
    paragraphs, table, issues = out["output"].strip().split("\n")
    assert "급여 · 상여" in paragraphs and "조회 조건: 2043년 연간" in paragraphs and "{{" not in paragraphs
    # 늘어나는 줄 하나가 조회한 줄 수(2)만큼 늘었다
    assert table == "[['연구소', '금액'], ['급여', '12,000'], ['상여', '1,100']]" and issues == "0"
    assert [f["name"] for f in out["files"]] == ["보고.hwpx"]
    # 자리에 넣을 값을 빠뜨리면 자리 표시가 남은 문서를 내지 않고 실패한다
    out = run(FILL.replace("{VALUES}", "{'제목': '급여'}"), skill="hwpx-form")
    assert out["ok"] is False and "양식의 자리에 넣을 값이 없다" in out["error"] and out["files"] == []
    # 스킬 이름을 넘기지 않으면 양식은 보이지 않는다
    out = run(FILL.replace("{VALUES}", VALUES))
    assert out["ok"] is False and "hwpx_fill" in out["error"]


def test_unknown_skill_is_404(client):
    body, http = client
    r = asyncio.run(http.post("/overseas/cost-analysis", json={"query": body.model_dump(mode="json"), "code": "print(1)", "skill": "none"}))
    assert r.status_code == 404
