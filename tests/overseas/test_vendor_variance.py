"""외주용역 증감의 환차 / 환차外 분해 — 서버 계산.

비용 증감분석과 같은 함수(services/variance.fx_amounts)를 쓴다 — 외주용역만 브라우저가
계산하면 같은 화면의 두 표가 다른 규칙으로 환차를 가를 수 있다.

여기서 지키는 것은 두 가지다:
  ① 환차 계 + 환차外 = 전체 증감. 이 등식이 깨지면 표의 '계' 열이 하위 칸과 안 맞는다.
  ② 현지통화 연구소만 '현지→$' 칸이 선다($ 연구소는 그 단계가 없어 0이다). 그걸 잘못 섞으면
     현지통화 연구소의 환차가 전부 '$→원'으로 몰려서, 환율 탓인지 현지 금액 탓인지 못 가린다.
"""

import pytest

from app.accounts.overseas.models import OverseasVendorRow, OverseasVendorRowDetail
from app.accounts.overseas.services.vendor import vendor_variance

# 외주용역 데이터가 안 올라온 달을 고른다 — 개발 DB의 실제 업로드(202609에 11개 연구소 372행)와
# 섞이면 더하는 대상이 달라져 "합이 맞나"를 볼 수 없다. 4월을 고르면 자리는 이렇게 풀린다:
#   cur = 202604 속보 · prev = 202603 실적(전실행 = 전월 실적, services/vendor.vendor_slot)
# 전실행 자리에 데이터가 없어도 다른 달로 대신하지 않으므로, 비교 금액은 전실행 그 달(202603)에 넣는다.
BASIS_YEAR, BASIS_MONTH = 2026, 4
CUR_YM, BASE_YM = 202604, 202603
# SIRC는 ILS(현지통화), DSRA는 USD — 시드 기준(app/db/seed.py OVERSEAS_LABS).
LOCAL_LAB, USD_LAB = "SIRC", "DSRA"


_row_no = iter(range(9000, 9999))


# 금액을 넣는 달. 3월은 두 버전(4월 속보 · 3월 실적) 모두 실적 기간이라 같은 환율을 써서 환차가 0이
# 된다 — 환율이 갈리는 전망 기간(6월)에 넣어야 "$→원 환차가 선다"를 볼 수 있다.
def _add(db, lab: str, version_type: str, yyyymm: int, project: str, amount: float, month: int = 6) -> None:
    # row_no는 (연구소 · 편성월) 안에서 UNIQUE다 — 실제 업로드와 겹치지 않게 큰 번호를 쓴다.
    row = OverseasVendorRow(
        lab_code=lab, version_type=version_type, yyyymm=yyyymm, row_no=next(_row_no),
        category="테스트", project=project, company="업체", description="내용",
    )
    db.add(row)
    db.flush()
    db.add(OverseasVendorRowDetail(vendor_row_id=row.id, year=BASIS_YEAR, month=month, amount=amount))
    db.flush()


def _run(db, lab: str):
    return vendor_variance(
        db, BASIS_YEAR * 100 + BASIS_MONTH, "forecast", "cur", "prev", lab, None
    )


def test_the_split_adds_up_to_the_whole_change(db) -> None:
    """환차 계 + 환차外 = 전체 증감 (연구소 합계 · 건별 모두)."""
    _add(db, USD_LAB, "forecast", CUR_YM, "과제A", 500.0)
    _add(db, USD_LAB, "actual", BASE_YM, "과제A", 300.0)

    out = _run(db, USD_LAB)
    lab = out.labs[0]
    for cell in lab.cells + lab.items[0].cells:
        assert cell.fx == pytest.approx(cell.fx_local + cell.fx_usd), f"{cell.period}: fx 계가 하위 칸과 다르다"
        assert cell.fx + cell.fx_outside == pytest.approx(cell.diff), f"{cell.period}: 환차+환차外가 전체와 다르다"
        assert cell.diff == pytest.approx(cell.cur - cell.base)


def test_a_dollar_lab_has_no_local_currency_step(db) -> None:
    """$ 연구소는 '현지→$' 환차가 0이다 — 그 단계가 없다."""
    _add(db, USD_LAB, "forecast", CUR_YM, "과제A", 500.0)
    _add(db, USD_LAB, "actual", BASE_YM, "과제A", 300.0)

    year = next(c for c in _run(db, USD_LAB).labs[0].cells if c.period == "y")
    assert year.fx_local == 0.0
    assert year.fx_usd != 0.0, "환율이 달라지면 $→원 환차는 있어야 한다"


def test_a_local_currency_lab_splits_the_local_step_out(db) -> None:
    """현지통화 연구소는 '현지→$' 칸이 선다 — $ 연구소와 식이 다르다."""
    _add(db, LOCAL_LAB, "forecast", CUR_YM, "과제A", 500.0)
    _add(db, LOCAL_LAB, "actual", BASE_YM, "과제A", 300.0)

    year = next(c for c in _run(db, LOCAL_LAB).labs[0].cells if c.period == "y")
    assert year.fx_local != 0.0, "ILS 연구소인데 현지→$ 환차가 0이다 — 통화가 USD로 읽혔을 수 있다"
    assert year.fx + year.fx_outside == pytest.approx(year.diff)
    # 환차外($→원화 기준) = 증감 − $→원 — 연구소 합계 · 건별 · 전체 합계 모두
    out = _run(db, LOCAL_LAB)
    for cell in out.labs[0].cells + out.labs[0].items[0].cells + out.total:
        assert cell.fx_outside_usd_basis == pytest.approx(cell.diff - cell.fx_usd), cell.period


def test_an_item_only_in_the_current_version_is_marked_new(db) -> None:
    """비교 버전에 없던 건은 신규, 당월에 없는 건은 종료 — 짝이 없는 건을 빼면 합계가 안 맞는다."""
    _add(db, USD_LAB, "forecast", CUR_YM, "새 과제", 100.0)
    _add(db, USD_LAB, "actual", BASE_YM, "끝난 과제", 70.0)

    items = {it.project: it for it in _run(db, USD_LAB).labs[0].items}
    assert items["새 과제"].status == "신규"
    assert items["끝난 과제"].status == "종료"
    lab_year = next(c for c in _run(db, USD_LAB).labs[0].cells if c.period == "y")
    item_sum = sum(next(c for c in it.cells if c.period == "y").diff for it in items.values())
    assert lab_year.diff == pytest.approx(item_sum), "건별 증감 합이 연구소 합계와 다르다"
