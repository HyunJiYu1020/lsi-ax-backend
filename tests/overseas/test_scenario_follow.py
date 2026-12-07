"""원본이 바뀌면 그 달 시나리오가 따라간다 — 비용은 새 원본 + 조정, 증감분석 · 외주용역은 안 고친 칸만 새 원본
(services/scenario_follow.py).

실제 데이터는 건드리지 않는다: 아무도 안 쓰는 달(2031-05)에 연구소 한 곳의 원본을 만들어 쓰고,
conftest의 db 픽스처가 끝나면 전부 롤백한다."""

import pytest
from sqlalchemy import select

from app.accounts.overseas.endpoints.collect import upsert_cost_entry
from app.accounts.overseas.schemas import (
    CostAdjustSaveIn, CostEntryIn, ReasonRow, ScenarioReasonCell, ScenarioReasonSaveIn,
    ScenarioVendorSaveIn, VendorRow,
)
from app.accounts.overseas.services import cost_adjust, scenario_follow, scenarios
from app.accounts.overseas.services.entries import bulk_upsert_cost_entries
from app.accounts.overseas.services.reason_rows import upsert_reason_rows
from app.accounts.overseas.services.vendor import replace_vendor_rows

YM = 203105


@pytest.fixture
def lab_pk(db):
    from app.accounts.overseas.models import OverseasLab

    pk = db.scalar(select(OverseasLab.pk).where(OverseasLab.part_code.is_(None)).order_by(OverseasLab.id).limit(1))
    if pk is None:
        pytest.skip("연구소 기준정보가 없습니다")
    bulk_upsert_cost_entries(db, [(pk, "forecast", "sal", YM, [1000.0] * 12), (pk, "forecast", "hc", YM, [10.0] * 12)])
    lab = pk.split(":")[0]
    upsert_reason_rows(
        db,
        [ReasonRow(lab_code=lab, yyyymm=YM, category_key="sal", block="y", plan_value=100, prev_value=200,
                   cur_value=300, diff_plan=200, diff_prev=100, remark_plan="plan why", remark_prev="prev why")],
        {lab},
    )
    replace_vendor_rows(db, YM // 100, [VendorRow(lab_code=lab, yyyymm=YM, row_no=1, company="ACME", m=[10.0] * 12)], {lab})
    db.flush()
    return pk


@pytest.fixture
def sc(db, lab_pk):
    """급여 5월에 조정 −100을 넣은 시나리오."""
    code = scenarios.create_scenario(db, YM, "forecast", "인건비 시나리오").scenario_code
    adj = [None] * 12
    adj[4] = -100.0
    cost_adjust.save_adjust(db, CostAdjustSaveIn(yyyymm=YM, version_type="forecast", scenario_code=code, pk=lab_pk, cells={"k:sal": adj}))
    return code


def _sal(db, code, pk):
    return next(r for r in scenarios.scenario_table(db, YM, "forecast", code, pk).rows if r.key == "sal")


def test_cost_follows_origin_and_adjust_stays(db, lab_pk, sc):
    upsert_cost_entry(CostEntryIn(lab_pk=lab_pk, version_type="forecast", category_key="sal", yyyymm=YM, month=1, amount=2000.0), db=db)
    upsert_cost_entry(CostEntryIn(lab_pk=lab_pk, version_type="forecast", category_key="sal", yyyymm=YM, month=3, amount=1200.0), db=db)
    upsert_cost_entry(CostEntryIn(lab_pk=lab_pk, version_type="forecast", category_key="sal", yyyymm=YM, month=5, amount=800.0), db=db)
    sal = _sal(db, sc, lab_pk)
    # 시나리오 비용 행은 새 원본 그대로
    assert sal.final[0] == 2000.0 and sal.final[2] == 1200.0 and sal.final[3] == 1000.0
    assert all(v is None for v in sal.override)
    # 조정은 그대로 남고, 최종 = 새 원본 + 조정
    t = cost_adjust.adjust_table(db, YM, "forecast", sc, lab_pk)
    k = next(r for r in t.rows if r.key == "k:sal")
    assert k.orig[4] == 800.0 and k.adjust[4] == -100.0 and k.final[4] == 700.0


def test_reason_and_vendor_follow_the_origin(db, lab_pk, sc):
    lab = lab_pk.split(":")[0]
    scenarios.save_reason_lab(db, ScenarioReasonSaveIn(yyyymm=YM, scenario_code=sc, lab_code=lab,
                                                      cells={"sal|y": ScenarioReasonCell(cur_value=500)}))
    m = [None] * 12
    m[0] = 99.0
    scenarios.save_vendor_lab(db, ScenarioVendorSaveIn(yyyymm=YM, scenario_code=sc, lab_code=lab, cells={"1": m}))

    # 원본을 그 자리에서 고친다 — 사유 · 당월 값 · 외주용역 2월
    scenarios.save_reason_lab(db, ScenarioReasonSaveIn(yyyymm=YM, scenario_code="ORG", lab_code=lab,
                                                      cells={"sal|y": ScenarioReasonCell(cur_value=350, remark_prev="new why")}))
    m = [None] * 12
    m[0], m[1] = 20.0, 30.0
    scenarios.save_vendor_lab(db, ScenarioVendorSaveIn(yyyymm=YM, scenario_code="ORG", lab_code=lab, cells={"1": m}))

    r = scenarios.reason_table(db, YM, "forecast", sc, lab).rows[0]
    assert r.final["cur_value"] == 500  # 시나리오에서 고친 칸
    assert r.final["remark_prev"] == "new why" and r.final["remark_plan"] == "plan why"  # 안 고친 칸은 새 원본
    v = scenarios.vendor_table(db, YM, "forecast", sc, lab).rows[0]
    assert v.final[0] == 99.0 and v.final[1] == 30.0 and v.final[2] == 10.0


def test_reupload_replaces_and_scenario_follows(db, lab_pk, sc):
    """업로드(전체 교체)도 같은 길이다 — 쓰기 전에 떠 두고, 쓴 뒤 따라간다."""
    snap = scenario_follow.snapshot(db)
    bulk_upsert_cost_entries(db, [(lab_pk, "forecast", "sal", YM, [3000.0] * 12)])
    assert scenario_follow.follow(db, snap) == 1  # 비용만 바뀌었다 — 증감분석 · 외주용역은 다시 만들지 않는다
    sal = _sal(db, sc, lab_pk)
    assert sal.final[0] == 3000.0 and sal.final[2] == 3000.0 and sal.final[11] == 3000.0
    k = next(r for r in cost_adjust.adjust_table(db, YM, "forecast", sc, lab_pk).rows if r.key == "k:sal")
    assert k.adjust[4] == -100.0 and k.final[4] == 2900.0  # 조정은 남고 최종은 새 원본 기준


def test_unchanged_origin_rebuilds_nothing(db, lab_pk, sc):
    snap = scenario_follow.snapshot(db)
    bulk_upsert_cost_entries(db, [(lab_pk, "forecast", "sal", YM, [1000.0] * 12)])
    assert scenario_follow.follow(db, snap) == 0
    assert _sal(db, sc, lab_pk).final[2] == 1000.0


def test_next_year_sheet_alone_makes_the_scenario_follow(db, lab_pk, sc):
    """다음 해 판(27년 파일)만 올려 1년차 12칸은 그대로여도 시나리오가 따라간다 — 시나리오의 다음 해 원본도 새 값이다."""
    snap = scenario_follow.snapshot(db)
    bulk_upsert_cost_entries(db, [(lab_pk, "forecast", "sal", YM, [1000.0] * 12 + [4000.0] * 12)])
    assert scenario_follow.follow(db, snap) == 1
    k = next(r for r in cost_adjust.adjust_table(db, YM, "forecast", sc, lab_pk).rows if r.key == "k:sal")
    assert k.orig[17] == 4000.0 and k.final[17] == 4000.0  # 2년차 1월(17칸 블록의 첫 칸)
    assert k.adjust[4] == -100.0 and k.final[4] == 900.0  # 1년차 조정은 그대로
