"""총계 시트(SARC:TOTAL)는 파트(CPU · GPU) 원본의 합으로만 만든다 — services/total_sheet.py.

테스트 DB 세션은 conftest.db(바깥 트랜잭션 롤백)라 개발 DB에 남지 않는다. 다른 데이터와 섞이지 않게
아무도 쓰지 않는 달(2099년 1월)에 넣는다.
"""

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.accounts.overseas.services.entries import bulk_upsert_cost_entries, entry_months_bulk
from app.accounts.overseas.services.labs import ACCOUNT_KEY
from app.accounts.overseas.services.total_sheet import check_not_total, check_upload, part_pks, sync_total, total_pks
from app.shared.models.common import CostEntry, CostEntryDetail

YM = 209901


@pytest.fixture
def sarc(db):
    tots = total_pks(db)
    if "SARC" not in tots:
        pytest.skip("SARC:TOTAL이 기준정보에 없습니다 — seed.py를 적재하세요.")
    parts = part_pks(db, "SARC")
    assert len(parts) >= 2
    return tots["SARC"], parts


def _months(db, pk: str) -> dict[str, list]:
    es = list(db.scalars(select(CostEntry).where(
        CostEntry.account_key == ACCOUNT_KEY, CostEntry.scope_code == pk, CostEntry.yyyymm == YM,
        CostEntry.version_type == "forecast",
    )))
    m = entry_months_bulk(db, es, "orig")
    return {e.category_code: m[e.id] for e in es}


def test_sync_total_is_sum_of_parts(db, sarc):
    tot, (cpu, gpu, *_) = sarc
    sal_cpu = [100.0] * 6 + [None] * 6
    sal_gpu = [10.0] * 3 + [None] * 9
    bulk_upsert_cost_entries(db, [
        (cpu, "forecast", "sal", YM, sal_cpu),
        (gpu, "forecast", "sal", YM, sal_gpu),
        (gpu, "forecast", "hc", YM, [2.0] * 12),
        # 파일 총계 — 파트 합과 다르고, 소계 줄 · 분기 칸까지 들고 있다. 다시 만들면 전부 사라져야 한다.
        (tot, "forecast", "sal", YM, [999.0] * 12),
        (tot, "forecast", "lab", YM, [999.0] * 12),
    ], periods={(tot, "forecast", "sal", YM): [1.0, 2.0, 3.0, 4.0, 10.0]})

    sync_total(db, YM, "forecast", "ORG", "SARC")
    got = _months(db, tot)

    assert got["sal"][:12] == [110.0] * 3 + [100.0] * 3 + [None] * 6, "월은 파트 합, 모두 빈칸인 달은 빈칸"
    assert got["hc"][:12] == [2.0] * 12
    assert all(v is None for v in got.get("lab", [None])), "소계 줄은 저장하지 않는다"
    sal_id = db.scalar(select(CostEntry.id).where(
        CostEntry.scope_code == tot, CostEntry.yyyymm == YM, CostEntry.category_code == "sal"))
    assert not list(db.scalars(select(CostEntryDetail).where(
        CostEntryDetail.cost_entry_id == sal_id, CostEntryDetail.period_type.in_(("QUARTER", "YEAR"))))), \
        "파일 총계의 분기 · 연간 칸은 지운다 — 월에서 계산된다"


def test_sync_total_copies_custom_rows_and_drops_stale(db, sarc):
    tot, (cpu, gpu, *_) = sarc
    for pk, v in ((cpu, 5.0), (gpu, 7.0)):
        db.add(CostEntry(account_key=ACCOUNT_KEY, scope_code=pk, yyyymm=YM, version_type="forecast",
                         category_code="ux_cloud", label="Cloud", anchor_key="misc"))
    db.add(CostEntry(account_key=ACCOUNT_KEY, scope_code=tot, yyyymm=YM, version_type="forecast",
                     category_code="ux_only_in_total", label="Only Total"))
    db.flush()
    for pk, v in ((cpu, 5.0), (gpu, 7.0)):
        eid = db.scalar(select(CostEntry.id).where(CostEntry.scope_code == pk, CostEntry.yyyymm == YM,
                                                   CostEntry.category_code == "ux_cloud"))
        db.add(CostEntryDetail(cost_entry_id=eid, year=2099, period_type="MONTH", period=1, col_name="", amount=v))
    db.flush()

    sync_total(db, YM, "forecast", "ORG", "SARC")
    got = _months(db, tot)

    assert got["ux_cloud"][0] == 12.0
    row = db.scalar(select(CostEntry).where(CostEntry.scope_code == tot, CostEntry.yyyymm == YM,
                                            CostEntry.category_code == "ux_cloud"))
    assert (row.label, row.anchor_key) == ("Cloud", "misc")
    assert "ux_only_in_total" not in got, "파트에 없는 추가 행은 총계에서 지운다"


def test_check_upload_reports_mismatch(db, sarc):
    tot, (cpu, gpu, *_) = sarc
    file_total = {"sal": [30.0] + [None] * 11}
    parts = {cpu: {"sal": [10.0] + [None] * 11}, gpu: {"sal": [15.0] + [None] * 11}}
    calc, diffs, from_db = check_upload(db, tot, YM, "forecast", file_total, parts)

    assert calc["sal"][0] == 25.0
    assert ("sal", 1, 30.0, 25.0) in diffs
    assert from_db == [p for p in part_pks(db, "SARC") if p not in parts]


def test_check_upload_skips_non_total(db, sarc):
    _, (cpu, *_) = sarc
    assert check_upload(db, cpu, YM, "forecast", {}, None) is None


def test_direct_write_to_total_is_blocked(db, sarc):
    tot, (cpu, *_) = sarc
    with pytest.raises(HTTPException) as e:
        check_not_total(db, tot)
    assert e.value.status_code == 400
    check_not_total(db, cpu)  # 파트는 막지 않는다
