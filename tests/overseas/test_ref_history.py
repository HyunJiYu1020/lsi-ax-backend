"""해외연구소 기준정보(연구소 · 인력/임금인상률 · CP 계약)의 월별 이력과 "지금 편성 기준월만 수정" 규칙.

- 지금 편성 기준월에만 업로드 · 수정 · 삭제가 된다. 지난 달을 가리키면 400이고 아무것도 바뀌지 않는다.
- 같은 달에 여러 번 저장하면 마지막 값만 남는다.
- 년/월 필터(as_of)로 그 달에 저장돼 있던 값을 읽는다 — 다음 달에 바꿔도 지난 달 조회는 그대로다.

편성 기준월이 넘어가는 상황은 conftest의 editing_month(services/labs.current_basis_yyyymm 바꿔치기)로 흉내 낸다. 데이터는 가짜 연구소 ·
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

CODE = "ZZHIST"
CP_YEAR = "2093"


@pytest.fixture
def basis(editing_month):
    """편성 기준월을 정한다 — basis(202610)이면 그 뒤 저장은 202610에만 된다."""
    return editing_month


def _lab(db, as_of):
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
def test_lab_values_are_kept_per_month(db, basis):
    basis(202609)
    upsert_lab(LabIn(lab_code=CODE, name="이력", currency="USD", memo="9월 1차"), db=db)
    upsert_lab(LabIn(lab_code=CODE, name="이력", currency="USD", memo="9월 최종"), db=db)  # 같은 달은 덮는다
    basis(202610)
    upsert_lab(LabIn(lab_code=CODE, name="이력", currency="ILS", memo="10월"), db=db)

    assert _lab(db, 202608) is None  # 만들기 전 달에는 없다
    assert (_lab(db, 202609).currency, _lab(db, 202609).memo) == ("USD", "9월 최종")
    assert (_lab(db, 202610).currency, _lab(db, 202610).memo) == ("ILS", "10월")


def test_deleted_lab_stays_in_past_months(db, basis):
    basis(202609)
    upsert_lab(LabIn(lab_code=CODE, name="이력", currency="USD"), db=db)
    basis(202610)
    delete_lab(lab_code=CODE, db=db)

    assert _lab(db, 202610) is None
    assert _lab(db, 202609).name == "이력"  # 지운 달 전에는 그대로 보인다
    upsert_lab(LabIn(lab_code=CODE, name="되살림", currency="USD"), db=db)  # 같은 코드로 다시 만들 수 있다
    assert _lab(db, 202610).name == "되살림"


# ---------- 인력 / 임금인상률: 연도만 탄다 ----------
def test_hr_versions_ignore_month(db, basis):
    basis(202609)
    a = create_lab_hr_metric_version(_hr("9월판", 10), db=db)
    basis(202611)
    b = create_lab_hr_metric_version(_hr("11월판", 20), db=db)
    # 11월에 등록한 버전도 그 해라면 같은 목록에 있다 — 월을 받지 않는다. 최근 등록이 앞.
    assert [x.version_code for x in list_lab_hr_metrics(category="headcount", year=2026, db=db)][:2] == [b.version_code, a.version_code]
    # 지난 달에 등록한 버전도 고치고 지울 수 있다.
    a = save_lab_hr_metric_version("headcount", 2026, a.version_code, _hr("9월판", 99), db=db)
    assert a.editable and a.rows[0].cur_year == 99 and a.yyyymm == 202609
    delete_lab_hr_metric_version("headcount", 2026, a.version_code, db=db)
    assert a.version_code not in {x.version_code for x in list_lab_hr_metrics(category="headcount", year=2026, db=db)}


# ---------- CP 계약 ----------
def test_cp_sheet_is_read_only_in_past_months(db, basis, monkeypatch):
    # 운영 모드 규칙이다 — 개발 모드(APP_MODE=dev)는 지난 달도 고칠 수 있다(test_cp_sheet의 dev 테스트).
    from app.shared.core.config import settings

    monkeypatch.setattr(settings, "app_mode", "prod")
    basis(202609)
    save_cp_sheet(body=_sheet(100), db=db)
    save_cp_sheet(body=_sheet(200), db=db)  # 같은 달은 덮는다
    basis(202610)
    save_cp_sheet(body=_sheet(400), db=db)

    sep = get_cp_sheet(year=int(CP_YEAR), as_of=202609, db=db)
    oct_ = get_cp_sheet(year=int(CP_YEAR), as_of=None, db=db)
    assert (sep.pocs[0].direct, sep.read_only, sep.yyyymm) == (200, True, 202609)
    assert (oct_.pocs[0].direct, oct_.read_only, oct_.yyyymm) == (400, False, 202610)
    assert get_cp_sheet(year=int(CP_YEAR), as_of=202608, db=db).pocs == []


def test_cp_next_year_contract_shows_in_january(db, basis):
    # 그 해 마지막으로 저장한 달(11월)에 다음 해 계약을 올려 두면, 다음 해 1월에 열어도 그 계약이 보인다.
    basis((int(CP_YEAR) - 1) * 100 + 11)  # 전년 11월
    save_cp_sheet(body=_sheet(300), db=db)
    jan = get_cp_sheet(year=int(CP_YEAR), as_of=int(CP_YEAR) * 100 + 1, db=db)
    assert (jan.pocs[0].direct, jan.yyyymm) == (300, (int(CP_YEAR) - 1) * 100 + 11)
    assert str(int(CP_YEAR) - 1) not in jan.years  # 해가 바뀌면 지난 해 계약 연도는 칩에서 빠진다


def test_ref_month_says_which_month_is_editable(db, basis):
    basis(202610)
    assert get_ref_month(as_of=None, db=db).editable
    m = get_ref_month(as_of=202609, db=db)
    assert (m.as_of, m.current_yyyymm, m.editable) == (202609, 202610, False)
