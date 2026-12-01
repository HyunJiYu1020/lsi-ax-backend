"""해외연구소 기준정보(연구소 · 인력/임금인상률 · CP 계약)의 월별 이력과 "지금 편성 기준월만 수정" 규칙.

- 지금 편성 기준월에만 업로드 · 수정 · 삭제가 된다. 지난 달을 가리키면 400이고 아무것도 바뀌지 않는다.
- 같은 달에 여러 번 저장하면 마지막 값만 남는다.
- 년/월 필터(as_of)로 그 달에 저장돼 있던 값을 읽는다 — 다음 달에 바꿔도 지난 달 조회는 그대로다.

편성 기준월이 넘어가는 상황은 services/labs.current_basis_ym을 바꿔 흉내 낸다. 데이터는 가짜 연구소 ·
가짜 연도로 넣고 db 픽스처가 롤백한다.
"""

import pytest
from fastapi import HTTPException

from app.accounts.overseas.endpoints.collect import (
    delete_lab,
    get_cp_sheet,
    get_ref_month,
    list_labs,
    save_cp_sheet,
    upsert_lab,
)
from app.accounts.overseas.endpoints.lab_hr_metrics import (
    create_lab_hr_metric_version,
    delete_lab_hr_metric_version,
    list_lab_hr_metrics,
    save_lab_hr_metric_version,
)
from app.accounts.overseas.schemas import (
    CpSheetIn,
    CpSheetLine,
    CpSheetPoc,
    CpSheetRate,
    LabHrMetricRow,
    LabHrMetricVersionIn,
    LabIn,
)
from app.accounts.overseas.services import labs as labs_service

CODE = "ZZHIST"
CP_YEAR = "2093"


@pytest.fixture
def basis(monkeypatch):
    """편성 기준월을 정한다 — basis("2026-10")이면 그 뒤 저장은 2026-10에만 된다."""

    def set_month(ym: str) -> None:
        monkeypatch.setattr(labs_service, "current_basis_ym", lambda db: ym)

    return set_month


def _lab(db, as_of=None):
    return next((x for x in list_labs(as_of=as_of, db=db) if x.lab_code == CODE), None)


def _sheet(total_direct: float) -> CpSheetIn:
    return CpSheetIn(
        year=CP_YEAR, overhead_pct=10,
        rates=[CpSheetRate(cl="VP", labor_cost=1000, pm=1, labor=1000)],
        pocs=[
            CpSheetPoc(
                type="POC", proj="P", rows=[CpSheetLine(title="VP", a=1, c=1, d=1000)],
                cost_sum=1000, mm_sum=1, direct=total_direct, ovh=(1000 + total_direct) * 0.1,
                total=(1000 + total_direct) * 1.1,
            )
        ],
    )


def _hr(name: str, value: float) -> LabHrMetricVersionIn:
    return LabHrMetricVersionIn(
        category="headcount", year=2026, version_name=name, rows=[LabHrMetricRow(lab_name="테스트", cur_year=value)]
    )


# ---------- 연구소 목록 ----------
def test_lab_past_month_cannot_be_saved(db, basis):
    basis("2026-10")
    with pytest.raises(HTTPException) as e:
        upsert_lab(LabIn(lab_code=CODE, name="이력", currency="USD", effective_from="2026-09"), db=db)
    assert e.value.status_code == 400 and "조회 전용" in e.value.detail
    assert _lab(db) is None


def test_lab_values_are_kept_per_month(db, basis):
    basis("2026-09")
    upsert_lab(LabIn(lab_code=CODE, name="이력", currency="USD", memo="9월 1차"), db=db)
    upsert_lab(LabIn(lab_code=CODE, name="이력", currency="USD", memo="9월 최종"), db=db)  # 같은 달은 덮는다
    basis("2026-10")
    upsert_lab(LabIn(lab_code=CODE, name="이력", currency="ILS", memo="10월"), db=db)

    assert _lab(db, "2026-08") is None  # 만들기 전 달에는 없다
    assert (_lab(db, 202609).currency, _lab(db, 202609).memo) == ("USD", "9월 최종")
    assert (_lab(db, 202610).currency, _lab(db, 202610).memo) == ("ILS", "10월")


def test_deleted_lab_stays_in_past_months(db, basis):
    basis("2026-09")
    upsert_lab(LabIn(lab_code=CODE, name="이력", currency="USD"), db=db)
    basis("2026-10")
    delete_lab(lab_code=CODE, db=db)

    assert _lab(db) is None and _lab(db, 202610) is None
    assert _lab(db, 202609).name == "이력"  # 지운 달 전에는 그대로 보인다
    upsert_lab(LabIn(lab_code=CODE, name="되살림", currency="USD"), db=db)  # 같은 코드로 다시 만들 수 있다
    assert _lab(db).name == "되살림"


# ---------- 인력 / 임금인상률 ----------
def test_hr_version_is_editable_only_in_its_month(db, basis):
    basis("2026-09")
    v = create_lab_hr_metric_version(_hr("9월판", 10), db=db)
    assert v.yyyymm == 202609 and v.editable
    v = save_lab_hr_metric_version("headcount", 2026, v.version_code, _hr("9월판", 11), db=db)  # 같은 달 수정
    assert v.rows[0].cur_year == 11

    basis("2026-10")
    with pytest.raises(HTTPException):
        save_lab_hr_metric_version("headcount", 2026, v.version_code, _hr("9월판", 99), db=db)
    with pytest.raises(HTTPException):
        delete_lab_hr_metric_version("headcount", 2026, v.version_code, db=db)
    with pytest.raises(HTTPException):
        create_lab_hr_metric_version(_hr("지난달", 1).model_copy(update={"yyyymm": 202609}), db=db)

    listed = {x.version_code: x for x in list_lab_hr_metrics(category="headcount", as_of="202610", db=db)}
    assert listed[v.version_code].rows[0].cur_year == 11 and not listed[v.version_code].editable


def test_hr_as_of_hides_later_versions(db, basis):
    basis("2026-10")
    v = create_lab_hr_metric_version(_hr("10월판", 1), db=db)
    before = {x.version_code for x in list_lab_hr_metrics(category="headcount", as_of="202609", db=db)}
    after = {x.version_code for x in list_lab_hr_metrics(category="headcount", as_of="202610", db=db)}
    assert v.version_code not in before and v.version_code in after


# ---------- CP 계약 ----------
def test_cp_sheet_is_read_only_in_past_months(db, basis):
    basis("2026-09")
    save_cp_sheet(body=_sheet(100), db=db)
    save_cp_sheet(body=_sheet(200), db=db)  # 같은 달은 덮는다
    basis("2026-10")
    with pytest.raises(HTTPException):
        save_cp_sheet(body=_sheet(300).model_copy(update={"effective_from": 202609}), db=db)
    save_cp_sheet(body=_sheet(400), db=db)

    sep = get_cp_sheet(year=int(CP_YEAR), as_of="202609", db=db)
    oct_ = get_cp_sheet(year=int(CP_YEAR), as_of=None, db=db)
    assert (sep.pocs[0].direct, sep.read_only, sep.yyyymm) == (200, True, 202609)
    assert (oct_.pocs[0].direct, oct_.read_only, oct_.yyyymm) == (400, False, 202610)
    assert get_cp_sheet(year=int(CP_YEAR), as_of="202608", db=db).pocs == []


def test_ref_month_says_which_month_is_editable(db, basis):
    basis("2026-10")
    assert get_ref_month(as_of=None, db=db).editable
    m = get_ref_month(as_of="202609", db=db)
    assert (m.as_of, m.current_yyyymm, m.editable) == (202609, 202610, False)
