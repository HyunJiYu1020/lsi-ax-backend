from sqlalchemy import select

import pytest
from fastapi import HTTPException

from app.shared.schemas.fx import FxAppliedRow
from app.shared.services.fx_rates import (
    APPLIED_MISSING_PREFIX,
    FxRateCache,
    applied_rows,
    compute_applied_rows,
    materialize_applied_rates,
    write_applied_rows,
)
from app.shared.models.fx import FxAppliedRate, FxRate

# 실제 데이터와 안 겹치는 미래의 가짜 연도를 써서 테스트한다.
TEST_YEAR = 2099
# fx_applied_rates에서 TEST_YEAR 기준 행만 집는 조건 — 기준 연월이 yyyymm 정수 하나다.
IN_TEST_YEAR = FxAppliedRate.yyyymm.between(TEST_YEAR * 100 + 1, TEST_YEAR * 100 + 12)


def test_fx_rate_cache_scopes_to_basis_year_and_relevant_kinds(db):
    db.add_all(
        [
            FxRate(yyyymm=(TEST_YEAR - 2) * 100 + 1, currency_code="USD", kind="forecast", rate=1.0),  # 범위 밖(2년 전)
            FxRate(yyyymm=TEST_YEAR * 100 + 1, currency_code="USD", kind="forecast", rate=2.0),
            FxRate(yyyymm=TEST_YEAR * 100 + 1, currency_code="USD", kind="plan", rate=3.0),  # 이 계산에 안 쓰이는 kind
        ]
    )
    db.flush()

    cache = FxRateCache(db, TEST_YEAR)
    assert cache.rate_of(TEST_YEAR * 100 + 1, "USD", "forecast") == 2.0
    assert cache.rate_of(f"{TEST_YEAR - 2}-01", "USD", "forecast") == 0.0  # 연도 범위 밖이라 안 보임
    assert cache.rate_of(TEST_YEAR * 100 + 1, "USD", "plan") == 0.0  # plan은 애초에 로드하지 않음


def test_forecast_of_does_not_carry_previous_month(db):
    """그 달 속보가 없으면 이전 달 속보로 대신 채우지 않는다 — 대신 채우면 업로드가 빠진 걸 모른다."""
    db.add_all(
        [
            FxRate(yyyymm=TEST_YEAR * 100 + 1, currency_code="USD", kind="forecast", rate=10.0),
            FxRate(yyyymm=TEST_YEAR * 100 + 3, currency_code="USD", kind="forecast", rate=20.0),
        ]
    )
    db.flush()

    cache = FxRateCache(db, TEST_YEAR)
    assert cache.forecast_of(TEST_YEAR * 100 + 2) is None  # 2월 속보 없음 — 1월 걸 쓰지 않는다
    assert cache.forecast_of(TEST_YEAR * 100 + 3) == TEST_YEAR * 100 + 3


def test_compute_applied_rows_forecast_months_use_basis_month_sheet_only(db):
    """속보 구간은 전부 기준월 속보표 값이다 — 대상월에 그 뒤 속보가 있어도 섞지 않고,
    기준월 속보가 없으면 속보 구간 전체가 빈칸이다."""
    db.add_all(
        [
            FxRate(yyyymm=TEST_YEAR * 100 + 3, currency_code="USD", kind="forecast", rate=1300.0),
            FxRate(yyyymm=TEST_YEAR * 100 + 9, currency_code="USD", kind="forecast", rate=1400.0),
        ]
    )
    db.flush()

    cache = FxRateCache(db, TEST_YEAR)
    mar = {r.target_month: r.rate for r in compute_applied_rows(cache, TEST_YEAR * 100 + 3, "forecast", "avg") if r.currency_code == "USD"}
    assert all(mar[m] == 1300.0 for m in range(3, 13))  # 9~12월도 3월 속보(9월 속보 1400을 섞지 않음)
    apr = {r.target_month: r.rate for r in compute_applied_rows(cache, TEST_YEAR * 100 + 4, "forecast", "avg") if r.currency_code == "USD"}
    assert all(apr[m] is None for m in range(4, 13))  # 4월 속보 없음 — 3월 걸로 채우지 않는다


def test_compute_applied_rows_uses_forecast_for_future_months(db):
    db.add(FxRate(yyyymm=TEST_YEAR * 100 + 6, currency_code="USD", kind="forecast", rate=1300.0))
    db.flush()

    cache = FxRateCache(db, TEST_YEAR)
    rows = compute_applied_rows(cache, TEST_YEAR * 100 + 6, "forecast", "avg")
    row = next(r for r in rows if r.currency_code == "USD" and r.target_month == 6)
    assert row.rate == 1300.0


def test_compute_applied_rows_leaves_missing_month_as_none(db):
    """원본에 없는 달은 0이 아니라 None이다 — 0으로 내려보내면 받는 쪽이 '환율 0원'으로 읽어
    그 달 금액을 0으로 환산해 버린다."""
    db.add(FxRate(yyyymm=TEST_YEAR * 100 + 6, currency_code="USD", kind="forecast", rate=1300.0))
    db.flush()

    rows = compute_applied_rows(FxRateCache(db, TEST_YEAR), TEST_YEAR * 100 + 6, "forecast", "avg")
    by_month = {r.target_month: r.rate for r in rows if r.currency_code == "USD"}
    assert by_month[6] == 1300.0  # 속보가 올라온 달
    assert by_month[1] is None  # 6월 이전 = 실적 구간인데 실적 환율이 없다
    assert all(v is None for m, v in by_month.items() if m < 6)


def test_compute_applied_rows_last_rule_does_not_fall_back_to_avg(db):
    """말일 룰인데 그 달 말일 환율이 없으면 평균으로 대신 채우지 않고 None으로 둔다 — 대신 채우면
    말일 업로드가 빠진 달이 정상 값처럼 보여서 빠진 줄을 아무도 모른다."""
    db.add_all(
        [
            FxRate(yyyymm=TEST_YEAR * 100 + 1, currency_code="USD", kind="actual_avg", rate=1300.0),
            FxRate(yyyymm=TEST_YEAR * 100 + 1, currency_code="USD", kind="actual_eom", rate=1310.0),
            FxRate(yyyymm=TEST_YEAR * 100 + 2, currency_code="USD", kind="actual_avg", rate=1320.0),  # 2월 말일 없음
        ]
    )
    db.flush()

    cache = FxRateCache(db, TEST_YEAR)
    last = {r.target_month: r.rate for r in compute_applied_rows(cache, TEST_YEAR * 100 + 2, "actual", "last") if r.currency_code == "USD"}
    assert last[1] == 1310.0
    assert last[2] is None  # 평균(1320)으로 채우지 않는다
    avg = {r.target_month: r.rate for r in compute_applied_rows(cache, TEST_YEAR * 100 + 2, "actual", "avg") if r.currency_code == "USD"}
    assert avg[1] == 1300.0 and avg[2] == 1320.0


def test_write_applied_rows_keeps_none_as_null(db):
    write_applied_rows(
        db, TEST_YEAR * 100 + 1, "forecast", "avg",
        [
            FxAppliedRow(target_month=1, currency_code="USD", rate=None),
            FxAppliedRow(target_month=2, currency_code="USD", rate=1300.0),
        ],
    )
    db.flush()
    saved = {s.target_month: s.rate for s in db.scalars(select(FxAppliedRate).where(IN_TEST_YEAR))}
    assert saved[1] is None  # 0으로 눌러쓰지 않는다
    assert float(saved[2]) == 1300.0


def test_write_applied_rows_replaces_existing(db):
    write_applied_rows(
        db, TEST_YEAR * 100 + 1, "forecast", "avg", [FxAppliedRow(target_month=1, currency_code="USD", rate=100.0)]
    )
    db.flush()
    saved = db.scalars(select(FxAppliedRate).where(IN_TEST_YEAR)).all()
    assert len(saved) == 1
    assert float(saved[0].rate) == 100.0

    write_applied_rows(
        db,
        TEST_YEAR * 100 + 1,
        "forecast",
        "avg",
        [
            FxAppliedRow(target_month=1, currency_code="USD", rate=200.0),
            FxAppliedRow(target_month=2, currency_code="USD", rate=300.0),
        ],
    )
    db.flush()
    saved2 = db.scalars(select(FxAppliedRate).where(IN_TEST_YEAR)).all()
    assert {(s.target_month, float(s.rate)) for s in saved2} == {(1, 200.0), (2, 300.0)}


def test_write_applied_rows_empty_is_noop(db):
    write_applied_rows(db, TEST_YEAR * 100 + 1, "forecast", "avg", [])
    db.flush()
    saved = db.scalars(select(FxAppliedRate).where(IN_TEST_YEAR)).all()
    assert saved == []


def test_applied_rows_missing_combo_404_upload_guide(db):
    """원본도 표도 없는 연도 — 업로드 안내로 404."""
    with pytest.raises(HTTPException) as e:
        applied_rows(db, TEST_YEAR * 100 + 1, "forecast", "avg")
    assert e.value.status_code == 404
    assert e.value.detail.startswith(APPLIED_MISSING_PREFIX)
    assert "업로드" in e.value.detail


def test_applied_rows_missing_combo_404_save_guide(db):
    """원본은 있는데 표만 없는 경우(덤프 복원 등) — 업로드가 아니라 '저장 실행' 안내로 404.
    업로드하라고 하면 이미 올린 파일을 또 올리게 된다."""
    db.add(FxRate(yyyymm=TEST_YEAR * 100 + 6, currency_code="USD", kind="forecast", rate=1300.0))
    db.flush()
    with pytest.raises(HTTPException) as e:
        applied_rows(db, TEST_YEAR * 100 + 6, "forecast", "avg")
    assert e.value.status_code == 404
    assert e.value.detail.startswith(APPLIED_MISSING_PREFIX)
    assert "저장" in e.value.detail and "업로드해 주세요" not in e.value.detail


def test_materialize_builds_all_48_combos_then_applied_rows_reads(db):
    db.add(FxRate(yyyymm=TEST_YEAR * 100 + 6, currency_code="USD", kind="forecast", rate=1300.0))
    db.flush()
    materialize_applied_rates(db)
    db.flush()

    rows = applied_rows(db, TEST_YEAR * 100 + 6, "forecast", "avg")  # 더는 404가 아니다
    by_month = {r.target_month: r.rate for r in rows if r.currency_code == "USD"}
    assert by_month[6] == 1300.0
    assert by_month[1] is None  # 실적 구간인데 실적 환율이 없다 — 0이 아니라 None

    # 기준월 12 × 속보/실적 2 × 룰 2 = 48조합이 전부 생겼는지
    combos = db.execute(
        select(FxAppliedRate.yyyymm, FxAppliedRate.version_type, FxAppliedRate.rule)
        .where(IN_TEST_YEAR)
        .distinct()
    ).all()
    assert len(combos) == 48


def test_write_applied_rows_stores_yyyymm_and_version(db):
    """기준 연월은 yyyymm 정수 하나(cost_entries와 같은 규칙), 속보/실적은 version_type 칼럼이다."""
    write_applied_rows(db, TEST_YEAR * 100 + 11, "forecast", "last", [FxAppliedRow(target_month=11, currency_code="USD", rate=1400.0)])
    db.flush()
    (row,) = db.scalars(select(FxAppliedRate).where(IN_TEST_YEAR)).all()
    assert (row.yyyymm, row.version_type, row.rule) == (TEST_YEAR * 100 + 11, "forecast", "last")
    assert applied_rows(db, TEST_YEAR * 100 + 11, "forecast", "last")[0].rate == 1400.0


def test_completed_month_keeps_its_applied_rates(db):
    """완료(versions.status='done')된 달은 환율 원본을 고쳐도 적용 환율이 바뀌지 않는다 — 그 달 보고에 쓴 환율을 지킨다."""
    from app.shared.models.version import Version

    db.add(FxRate(yyyymm=TEST_YEAR * 100 + 6, currency_code="USD", kind="forecast", rate=1300.0))
    db.flush()
    materialize_applied_rates(db)
    db.add(Version(yyyymm=TEST_YEAR * 100 + 6, version_type="forecast", status="done"))
    db.flush()
    db.execute(FxRate.__table__.update().where(FxRate.yyyymm == TEST_YEAR * 100 + 6).values(rate=1400.0))
    materialize_applied_rates(db)
    db.flush()
    usd = lambda m, k: {r.target_month: r.rate for r in applied_rows(db, TEST_YEAR * 100 + m, k, "avg") if r.currency_code == "USD"}  # noqa: E731
    assert usd(6, "forecast")[6] == 1300.0  # 완료된 26.06 속보는 그대로
    assert usd(6, "actual")[7] == 1400.0  # 완료 안 된 기준은 새 환율


def test_completed_month_rate_cannot_be_changed(db):
    """완료된 달의 환율 원본은 바꿀 수 없다(409). 같은 값을 다시 올리거나 빈칸을 채우는 것은 된다."""
    from app.shared.models.version import Version
    from app.shared.services.fx_rates import check_not_locked, locked_changes

    db.add(FxRate(yyyymm=TEST_YEAR * 100 + 9, currency_code="USD", kind="actual_avg", rate=1300.0))
    db.add(Version(yyyymm=TEST_YEAR * 100 + 9, version_type="actual", status="done"))
    db.flush()
    ym = TEST_YEAR * 100 + 9
    assert locked_changes(db, [(ym, "USD", "actual_avg", 1300.0)]) == []  # 같은 값
    assert locked_changes(db, [(ym, "EUR", "actual_avg", 1.1)]) == []  # 빈칸 채우기
    assert locked_changes(db, [(ym, "USD", "forecast", 1.0)]) == []  # 9월 속보는 완료 아님
    with pytest.raises(HTTPException) as e:
        check_not_locked(db, [(ym, "USD", "actual_avg", 1400.0)])
    assert e.value.status_code == 409
