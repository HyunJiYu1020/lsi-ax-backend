"""CP 계약 차수 — "6월에 2차를 올리면 1~5월은 1차, 6월부터 2차".

차수는 계산을 바꾸지 않는다. 집계는 전부터 "적용 시점이 보고 있는 버전 이하인 최신 세트"를 읽어서
그 동작이 이미 맞았다 — 없던 건 그 세트를 **부를 이름**이다. 그래서 여기서 못 박는 것은 번호가
붙는 규칙과, 그 번호가 가리키는 세트가 계산이 실제로 쓰는 세트와 같은가다.

 1) 차수는 올라온 순서로 붙는다. 같은 달에 다시 올리면 새 차수가 생기지 않고 그 달 차수를 덮는다.
 2) 차수 목록의 적용 범위가 계산과 일치한다 — 1차는 6월 전까지, 2차는 6월부터.
 3) 속보든 실적이든 같은 기준월이면 같은 차수로 계산된다(차수는 kind를 보지 않는다).
 4) 과거 차수는 조회만 — 지금 기준월이 보는 차수가 아니면 read_only다.
"""

import pytest

from app.accounts.overseas.endpoints.collect import get_cp_rows, get_cp_versions, save_cp_rows
from app.accounts.overseas.schemas import CpRow, CpRowsIn
from app.accounts.overseas.services.aggregate import cp_quarter_amounts
from app.accounts.overseas.services.cp import contract_at, cp_rows_at

# 여러 달에 걸쳐 저장하는 테스트 — 그 달이 편성 기준월이었던 것으로 흉내 낸다(tests/conftest.py).
pytestmark = pytest.mark.usefixtures("saves_at_requested_month")

# 개발 DB의 실제 계약과 안 겹치는 가짜 연도(test_cp_contract_amount.py와 같은 이유, 다른 연도).
YEAR = 2096
YS = str(YEAR)
M = 1_000_000
JAN, MAR, MAY, JUN, DEC = f"{YS}-01", f"{YS}-03", f"{YS}-05", f"{YS}-06", f"{YS}-12"


def _ym(text: str) -> int:
    return int(text.replace("-", ""))


def _row(proj: str, total: float, title: str) -> CpRow:
    """양식의 합계 관계(인건비 + Direct + Overhead = Total)를 맞춰 둔다 — 저장이 그걸 검사한다."""
    return CpRow(
        year=YS, poc_type="POC", poc_proj=proj, poc_desc="설명", title=title,
        dedicated=2.0, common=1.0, man_month=12.0, cost_year=total / 2,
        poc_cost_sum=total * 0.6, poc_mm_sum=24.0,
        poc_direct=total * 0.25, poc_ovh=total * 0.15, poc_total=total,
        source_file="cp.xlsx",
    )


def _save(db, effective_from: str, *pocs: tuple[str, float]) -> dict:
    rows = [_row(proj, total, title) for proj, total in pocs for title in ("VP", "CL4")]
    # confirm_shrink=True — 차수를 줄이는 교체도 여기서는 일부러 한다(그 가드는 다른 테스트가 본다).
    return save_cp_rows(body=CpRowsIn(rows=rows, effective_from=effective_from, confirm_shrink=True), db=db)


@pytest.fixture(autouse=True)
def _clean(db):
    """가짜 연도 행만 지운다 — 실제 계약 연도는 건드리지 않는다."""
    from app.accounts.overseas.models import OverseasCpRow
    from sqlalchemy import delete

    db.execute(delete(OverseasCpRow).where(OverseasCpRow.year == YS))
    db.commit()
    yield
    db.execute(delete(OverseasCpRow).where(OverseasCpRow.year == YS))
    db.commit()


def test_version_numbers_follow_upload_order(db):
    assert _save(db, JAN, ("P1", 4.0 * M))["version"] == 1
    assert _save(db, JUN, ("P1", 4.0 * M), ("P2", 1.0 * M))["version"] == 2


def test_same_month_reupload_overwrites_that_version(db):
    """오타를 고쳐 같은 달에 다시 올리는 건 새 차수가 아니다 — 그러면 "6월부터 2차"라는 말이
    어느 세트를 가리키는지 정해지지 않는다."""
    _save(db, JAN, ("P1", 4.0 * M))
    assert _save(db, JUN, ("P1", 5.0 * M))["version"] == 2
    assert _save(db, JUN, ("P1", 6.0 * M))["version"] == 2   # 3차가 생기지 않는다

    listing = get_cp_versions(year=YEAR, db=db)
    assert [v.version for v in listing.versions] == [1, 2]
    # 덮어쓴 금액이 2차에 들어가 있다
    assert contract_at(db, YEAR, JUN).year_total == pytest.approx(6.0 * M)


def test_applies_range_matches_what_the_calculation_reads(db):
    """목록이 말하는 적용 범위와, 집계가 실제로 읽는 세트가 같아야 한다 — 범위를 서버가 내려주는
    이유가 이것이다. 화면이 번호에서 범위를 되짚으면 규칙이 두 벌이 된다."""
    _save(db, JAN, ("P1", 4.0 * M))
    _save(db, JUN, ("P1", 8.0 * M))

    listing = get_cp_versions(year=YEAR, db=db)
    v1, v2 = listing.versions
    assert (v1.version, v1.yyyymm, v1.applies_until) == (1, _ym(JAN), _ym(MAY))
    assert (v2.version, v2.yyyymm, v2.applies_until) == (2, _ym(JUN), None)

    # 범위 안의 달은 그 차수로 계산된다
    assert contract_at(db, YEAR, MAY).version == 1
    assert contract_at(db, YEAR, MAY).year_total == pytest.approx(4.0 * M)
    assert contract_at(db, YEAR, JUN).version == 2
    assert contract_at(db, YEAR, JUN).year_total == pytest.approx(8.0 * M)
    assert contract_at(db, YEAR, DEC).version == 2   # 가장 나중 차수는 그 뒤 전부


def test_quarter_amount_follows_the_version_of_that_month(db):
    """분기 정산액(연 금액 ÷ 4)이 그 달이 보는 차수를 따라간다. 5월 편성은 2차를 올린 뒤에도
    1차 금액으로 계산돼야 한다 — 지난 버전이 소급해서 바뀌면 과거 보고서가 달라진다."""
    _save(db, JAN, ("P1", 4.0 * M))
    before_may, _ = cp_quarter_amounts(db, YEAR, MAY)
    _save(db, JUN, ("P1", 8.0 * M))

    assert cp_quarter_amounts(db, YEAR, MAY)[0] == pytest.approx(before_may)
    assert cp_quarter_amounts(db, YEAR, MAY)[0] == pytest.approx(4.0 * M / 4)
    assert cp_quarter_amounts(db, YEAR, JUN)[0] == pytest.approx(8.0 * M / 4)


def test_version_does_not_depend_on_forecast_or_actual(db):
    """차수는 기준연월만 본다 — 같은 6월이면 속보든 실적이든 같은 차수다. 호출부가 as_of에
    기준연월만 넘기기 때문인데(kind를 안 섞는다), 그게 깨지면 같은 달 두 버전이 다른 계약으로
    계산된다."""
    _save(db, JAN, ("P1", 4.0 * M))
    _save(db, JUN, ("P1", 8.0 * M))
    # 속보·실적 어느 쪽을 보든 호출부가 만드는 as_of는 "YYYY-06" 하나다.
    assert cp_rows_at(db, YEAR, JUN)[0].version == 2
    assert contract_at(db, YEAR, JUN).version == 2


def test_past_version_is_read_only(db):
    """과거 차수는 꺼내 볼 수만 있다. 덮어쓰면 이미 마감·보고한 달의 분기 정산액이 소급해서
    바뀌는데, 그건 숫자가 틀리는 게 아니라 과거 보고서가 달라지는 형태라 아무도 못 알아챈다.

    잠그는 기준은 "지금 기준월이 보는 차수인가"가 아니라 **가장 나중 차수인가**다 — 지금 편성
    기준월보다 뒤 시점으로 올려 둔 세트가 있으면(내년 계약을 미리 올려 두는 경우) 앞 기준으로는
    방금 올린 차수까지 잠겨서 고칠 길이 없어진다. 이 테스트의 가짜 연도가 바로 그 상황이다."""
    _save(db, JAN, ("P1", 4.0 * M))
    _save(db, JUN, ("P1", 8.0 * M))
    listing = get_cp_versions(year=YEAR, db=db)
    assert listing.latest_version == 2

    out_old = get_cp_rows(year=YEAR, version=1, db=db)
    assert out_old.read_only is True
    assert out_old.yyyymm == _ym(JAN)
    assert {r.version for r in out_old.rows} == {1}

    out_latest = get_cp_rows(year=YEAR, version=listing.latest_version, db=db)
    assert out_latest.read_only is False


def test_backfilled_past_month_keeps_its_upload_number(db):
    """뒤늦게 과거 달 세트를 끼워 넣어도 이미 붙은 번호는 흔들리지 않는다 — 번호를 다시 매기면
    사람이 "2차"라고 부르던 세트가 "3차"가 된다. 대신 목록은 적용 시점 순으로 나온다."""
    _save(db, JAN, ("P1", 4.0 * M))
    _save(db, JUN, ("P1", 8.0 * M))
    assert _save(db, MAR, ("P1", 6.0 * M))["version"] == 3   # 올라온 순서는 3번째

    listing = get_cp_versions(year=YEAR, db=db)
    # 목록은 적용 순서: 1월(1차) → 3월(3차) → 6월(2차)
    assert [(v.version, v.yyyymm) for v in listing.versions] == [(1, _ym(JAN)), (3, _ym(MAR)), (2, _ym(JUN))]
    assert contract_at(db, YEAR, MAY).version == 3   # 5월은 3월에 끼워 넣은 세트를 본다
