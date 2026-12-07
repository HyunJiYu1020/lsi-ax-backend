"""외주용역 과제별 조회가 **그 버전 · 그 편성월**만 본다.

지키는 것 두 가지:
  ① 버전 어휘를 섞지 않는다 — 화면 역할 이름(cur · prev · prior · plan)을 저장값
     (overseas_vendor_rows.version_type = forecast | actual) 자리에 그대로 넣어 조회하면, 행이
     들어 있는데도 **항상** 404("데이터가 없다")가 난다.
  ② 편성 연월(yyyymm)을 거른다 — 안 거르면 그 버전에 올라온 모든 달의 업로드가 한 덩어리로
     더해진다.

두 번째가 더 위험하다: 404는 "안 나온다"라서 금방 눈에 띄지만, 두 달치가 합산된 금액은 그냥
큰 숫자로 보이고 아무 신호도 남지 않는다. 그래서 "달이 섞이지 않는다"를 금액으로 못 박는다.
"""

import pytest
from fastapi import HTTPException

from app.accounts.overseas.endpoints.collect import get_vendor_by_project
from app.accounts.overseas.models import OverseasVendorRow, OverseasVendorRowDetail

BASIS_YEAR = 2026
# 실제 데이터와 섞이지 않게 쓰는 연구소 코드 — 기준정보에 없어도 조회는 lab_code로만 거른다.
LAB = "SIRC"


def _add(db, yyyymm: int, project: str, amount: float, month: int = 3) -> None:
    row = OverseasVendorRow(
        lab_code=LAB, version_type="forecast", yyyymm=yyyymm, row_no=1,
        category="테스트", project=project, company="업체", description="",
    )
    db.add(row)
    db.flush()
    db.add(OverseasVendorRowDetail(vendor_row_id=row.id, year=BASIS_YEAR, month=month, amount=amount))
    db.flush()


def _call(db, **kw):
    return get_vendor_by_project(lab_code=LAB, period="y", db=db, **kw)


def test_two_basis_yyyymms_do_not_leak_into_each_other(db) -> None:
    """같은 연구소에 두 편성월 업로드가 있으면 고른 달만 더한다."""
    _add(db, 202604, "4월에 올린 과제", 100.0)
    _add(db, 202605, "5월에 올린 과제", 7.0)

    apr = _call(db, yyyymm=BASIS_YEAR * 100 + 4, version="cur")
    assert apr.total == 100.0, "4월을 골랐는데 5월 업로드가 섞였다"
    assert [r.project for r in apr.projects] == ["4월에 올린 과제"]

    may = _call(db, yyyymm=BASIS_YEAR * 100 + 5, version="cur")
    assert may.total == 7.0, "5월을 골랐는데 4월 업로드가 섞였다"


def test_the_role_name_is_translated_to_the_stored_version(db) -> None:
    """cur(화면 역할)로 불러도 저장값 forecast 행이 잡힌다 — version='cur'로 조회하면 늘 404다."""
    _add(db, 202604, "과제", 50.0)
    out = _call(db, yyyymm=BASIS_YEAR * 100 + 4, version="cur")
    assert out.total == 50.0
    assert out.version == "cur"


def test_a_month_with_no_upload_says_so_instead_of_answering_zero(db) -> None:
    """올라온 게 없는 달은 0이 아니라 404다 — 0으로 답하면 "외주용역이 없는 달"로 읽힌다."""
    _add(db, 202604, "과제", 50.0)
    with pytest.raises(HTTPException) as e:
        _call(db, yyyymm=BASIS_YEAR * 100 + 6, version="cur")
    assert e.value.status_code == 404
    assert "외주용역 데이터가 없다" in e.value.detail
