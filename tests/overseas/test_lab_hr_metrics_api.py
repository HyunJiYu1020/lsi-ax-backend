"""연구소 기준정보 [임금인상률] · [인력] — 버전 단위 저장.

 1) 버전코드는 차수 V1, V2 … — 구분 · 연도마다 따로 세고, 해가 바뀌면 V1부터 다시.
 2) 저장은 버전 통째 교체다 — 빠진 연구소 행은 지워지고, 남은 행은 등록일시를 지킨다.
 3) 빈칸(None)은 0과 다르게 저장된다 — "전체" 줄에서 빠진다.
 5) "전체" 줄: 임금인상률은 연구소 평균, 인력은 합계.
 4) 구분은 공통코드에 있는 값만 받는다. 연구소명은 연구소 목록과 대조하지 않고(엑셀 그대로) 빈 이름 ·
    중복만 막는다. 행 순서는 붙여넣은 순서 그대로다.
"""

import pytest
from fastapi import HTTPException
from sqlalchemy import delete

from app.accounts.overseas.endpoints.lab_hr_metrics import (
    create_lab_hr_metric_version,
    delete_lab_hr_metric_version,
    list_lab_hr_metrics,
    save_lab_hr_metric_version,
)
from app.accounts.overseas.models import OverseasLabHrMetric
from app.accounts.overseas.schemas import LabHrMetricRow, LabHrMetricVersionIn

# 개발 DB에 실제로 쌓일 연월과 안 겹치는 가짜 연도.
YEAR = 2097


@pytest.fixture(autouse=True)
def _clean(db):
    db.execute(delete(OverseasLabHrMetric).where(OverseasLabHrMetric.year.in_([YEAR, YEAR + 1])))


@pytest.fixture
def labs() -> list[str]:
    # 연구소 목록에 없는 이름이어도 된다 — 그게 이 표의 규칙이다.
    return ["SARC+ACL", "연구소목록에없는곳"]


def _body(cat: str, rows: list[tuple], name: str = "1차", month: int = 11, year: int = YEAR) -> LabHrMetricVersionIn:
    """rows: (연구소, 당해년도) 또는 (연구소, 전년도, 경영계획, 당해년도)."""
    def row(t: tuple) -> LabHrMetricRow:
        if len(t) == 2:
            return LabHrMetricRow(lab_name=t[0], cur_year=t[1])
        return LabHrMetricRow(lab_name=t[0], prev_year=t[1], plan=t[2], cur_year=t[3])

    return LabHrMetricVersionIn(category=cat, year=year, month=month, version_name=name, rows=[row(t) for t in rows])


def test_code_numbering(db, labs):
    a = create_lab_hr_metric_version(_body("wage_rate", [(labs[0], 3.5)], month=3), db=db)
    b = create_lab_hr_metric_version(_body("wage_rate", [(labs[0], 4.0)], name="2차", month=7), db=db)
    h = create_lab_hr_metric_version(_body("headcount", [(labs[0], 12)]), db=db)
    n = create_lab_hr_metric_version(_body("wage_rate", [(labs[0], 5.0)], name="내년", month=1, year=YEAR + 1), db=db)
    assert (a.version_code, b.version_code) == ("V1", "V2")   # 같은 해에는 월이 달라도 차수가 오른다
    assert h.version_code == "V1"                             # 구분마다 따로 센다
    assert n.version_code == "V1"                             # 해가 바뀌면 다시 V1
    mine = [(v.year, v.version_code) for v in list_lab_hr_metrics("wage_rate", db=db) if v.year in (YEAR, YEAR + 1)]
    assert mine == [(YEAR + 1, "V1"), (YEAR, "V2"), (YEAR, "V1")]  # 최근 버전이 앞
    # 같은 V1이라도 연도 · 구분으로 갈린다 — 한쪽을 고쳐도 다른 쪽은 그대로.
    save_lab_hr_metric_version("wage_rate", YEAR + 1, "V1", _body("wage_rate", [(labs[0], 9.0)], name="내년", month=1, year=YEAR + 1), db=db)
    assert [v.rows[0].cur_year for v in list_lab_hr_metrics("wage_rate", db=db) if (v.year, v.version_code) == (YEAR, "V1")] == [3.5]


def test_seq_sorts_numerically_and_reuses_last(db, labs):
    for i in range(10):
        create_lab_hr_metric_version(_body("headcount", [(labs[0], i)], name=f"{i + 1}차"), db=db)
    codes = [v.version_code for v in list_lab_hr_metrics("headcount", db=db) if v.year == YEAR]
    assert codes[:2] == ["V10", "V9"]  # 글자 순이면 V9가 V10보다 앞에 온다
    delete_lab_hr_metric_version("headcount", YEAR, "V10", db=db)
    assert create_lab_hr_metric_version(_body("headcount", [(labs[0], 1)]), db=db).version_code == "V10"


def test_save_replaces_rows_and_keeps_created_at(db, labs):
    v = create_lab_hr_metric_version(_body("headcount", [(labs[0], 10), (labs[1], None)]), db=db)
    created = {r.lab_name: r.created_at for r in v.rows}
    assert [(r.lab_name, r.cur_year) for r in v.rows] == [(labs[0], 10.0), (labs[1], None)]

    out = save_lab_hr_metric_version("headcount", YEAR, v.version_code, _body("headcount", [(labs[0], 11)], name="수정"), db=db)
    assert out.version_name == "수정"
    assert [(r.lab_name, r.cur_year) for r in out.rows] == [(labs[0], 11.0)]
    assert out.rows[0].created_at == created[labs[0]]


def test_validation(db, labs):
    with pytest.raises(HTTPException):
        create_lab_hr_metric_version(_body("nope", [(labs[0], 1)]), db=db)
    with pytest.raises(HTTPException):
        create_lab_hr_metric_version(_body("wage_rate", [("  ", 1)]), db=db)
    with pytest.raises(HTTPException):  # 대소문자 · 앞뒤 공백만 다른 같은 이름
        create_lab_hr_metric_version(_body("wage_rate", [(labs[0], 1), (" " + labs[0].lower(), 2)]), db=db)
    with pytest.raises(HTTPException):
        create_lab_hr_metric_version(_body("wage_rate", [(labs[0], 1)], name="  "), db=db)
    v = create_lab_hr_metric_version(_body("wage_rate", [(labs[0], 1)]), db=db)
    with pytest.raises(HTTPException):  # 구분은 못 바꾼다
        save_lab_hr_metric_version("wage_rate", YEAR, v.version_code, _body("headcount", [(labs[0], 1)]), db=db)
    with pytest.raises(HTTPException):  # 연도도 못 바꾼다(차수를 매긴 기준)
        save_lab_hr_metric_version("wage_rate", YEAR, v.version_code, _body("wage_rate", [(labs[0], 1)], year=YEAR + 1), db=db)


def test_delete(db, labs):
    v = create_lab_hr_metric_version(_body("wage_rate", [(labs[0], 1)]), db=db)
    delete_lab_hr_metric_version("wage_rate", YEAR, v.version_code, db=db)
    assert not [x for x in list_lab_hr_metrics("wage_rate", db=db) if (x.year, x.version_code) == (YEAR, v.version_code)]
    with pytest.raises(HTTPException):
        delete_lab_hr_metric_version("wage_rate", YEAR, v.version_code, db=db)


def test_total_row(db, labs):
    w = create_lab_hr_metric_version(_body("wage_rate", [(labs[0], 3.0, 4.0, 5.0), (labs[1], 4.0, None, 0.0)]), db=db)
    assert w.total == {"prev_year": 3.5, "plan": 4.0, "cur_year": 2.5}  # 평균 — 빈칸은 빼고, 0은 넣는다
    h = create_lab_hr_metric_version(_body("headcount", [(labs[0], 10, 12, 15), (labs[1], 5, None, None)]), db=db)
    assert h.total == {"prev_year": 15.0, "plan": 12.0, "cur_year": 15.0}  # 합계
    e = create_lab_hr_metric_version(_body("headcount", [(labs[0], None, None, None)]), db=db)
    assert e.total == {"prev_year": None, "plan": None, "cur_year": None}


def test_row_order_is_paste_order(db):
    names = ["Z연구소", "A연구소", "M연구소"]
    v = create_lab_hr_metric_version(_body("headcount", [(n, 1) for n in names]), db=db)
    assert [r.lab_name for r in v.rows] == names
    # 순서를 바꾸고 한 곳을 빼고 새 곳을 넣는다 — 남은 행은 등록일시를 지킨다.
    out = save_lab_hr_metric_version("headcount", YEAR, v.version_code, _body("headcount", [("M연구소", 1), ("새곳", 2), ("Z연구소", 1)]), db=db)
    assert [r.lab_name for r in out.rows] == ["M연구소", "새곳", "Z연구소"]
    before = {r.lab_name: r.created_at for r in v.rows}
    assert {r.lab_name: r.created_at for r in out.rows if r.lab_name in before} == {k: before[k] for k in ("M연구소", "Z연구소")}
