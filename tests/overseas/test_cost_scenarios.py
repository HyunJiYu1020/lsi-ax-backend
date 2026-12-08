"""시나리오(cost_scenarios 한 줄 · 값 테이블의 scenario_code) — 원본 복사 · 비용은 원본 그대로 · 원본만 읽기.

실제 데이터는 건드리지 않는다: 아무도 안 쓰는 달(2031-03)에 연구소 한 곳의 원본을 만들어 쓰고,
conftest의 db 픽스처가 끝나면 전부 롤백한다."""

import pytest
from sqlalchemy import select

from app.accounts.overseas.schemas import CostScenarioSaveIn
from app.accounts.overseas.services import scenarios
from app.accounts.overseas.services.entries import bulk_upsert_cost_entries
from app.accounts.overseas.services.versions import load_cost_version
from app.shared.models.common import CostEntry, CostScenario

YM = 203103


@pytest.fixture
def lab_pk(db):
    from app.accounts.overseas.models import OverseasLab

    pk = db.scalar(select(OverseasLab.pk).where(OverseasLab.part_code.is_(None)).order_by(OverseasLab.id).limit(1))
    if pk is None:
        pytest.skip("연구소 기준정보가 없습니다")
    sal = [1000.0] * 12
    bulk_upsert_cost_entries(db, [(pk, "forecast", "sal", YM, sal), (pk, "forecast", "hc", YM, [10.0] * 12)])
    db.flush()
    return pk


def test_create_copies_origin_and_reads_stay_origin_only(db, lab_pk):
    s = scenarios.create_scenario(db, YM, "forecast", "인건비 10% 시나리오")
    # 원본은 ORG, 첫 시나리오는 SV01 — cost_scenarios에 한 줄씩, 처음 최종은 원본
    assert s.scenario_code == "SV01" and s.lab_count == 1 and not s.is_final
    rows = {(x.scenario_code, x.scenario_name, x.is_final) for x in db.scalars(select(CostScenario).where(CostScenario.yyyymm == YM))}
    assert rows == {("ORG", "원본", True), ("SV01", "인건비 10% 시나리오", False)}
    assert set(db.scalars(select(CostEntry.scenario_code).where(CostEntry.yyyymm == YM))) == {"ORG"}
    # 기본 읽기(집계 · 증감분석이 쓰는 함수)는 원본 한 벌만 본다 — 버전 행이 섞이면 두 번 세어진다.
    d = load_cost_version(db, "forecast", YM, {lab_pk})
    assert d[lab_pk]["sal"][0] == 1000.0
    n_default = len(db.scalars(select(CostEntry).where(CostEntry.yyyymm == YM)).all())
    n_all = len(
        db.scalars(scenarios._any(select(CostEntry).where(CostEntry.yyyymm == YM))).all()
    )
    assert n_all == n_default * 2


def test_scenario_cost_cells_cannot_be_edited(db, lab_pk):
    """시나리오 비용의 원본 칸은 고치지 않는다 — 값이 든 cells는 400, 바꿀 값은 조정으로 넣는다."""
    from fastapi import HTTPException

    s = scenarios.create_scenario(db, YM, "forecast", "v1")
    cells = {"sal": [None] * 12}
    cells["sal"][2] = 1500.0
    with pytest.raises(HTTPException) as e:
        scenarios.save_scenario_lab(
            db, CostScenarioSaveIn(yyyymm=YM, version_type="forecast", scenario_code=s.scenario_code, lab_pk=lab_pk, cells=cells)
        )
    assert e.value.status_code == 400 and "조정" in e.value.detail
    # 빈 cells는 원본에서 다시 복사만 한다 — 시나리오 값 = 원본
    t = scenarios.save_scenario_lab(
        db, CostScenarioSaveIn(yyyymm=YM, version_type="forecast", scenario_code=s.scenario_code, lab_pk=lab_pk, cells={})
    )
    sal = next(r for r in t.rows if r.key == "sal")
    assert sal.final[2] == 1000.0 and sal.override[2] is None and sal.final[16] == 12000.0


def test_rejects_subtotal_and_duplicate_name(db, lab_pk):
    from fastapi import HTTPException

    s = scenarios.create_scenario(db, YM, "forecast", "v1")
    with pytest.raises(HTTPException):
        scenarios.create_scenario(db, YM, "forecast", "V1")
    with pytest.raises(HTTPException):
        scenarios.save_scenario_lab(
            db, CostScenarioSaveIn(yyyymm=YM, scenario_code=s.scenario_code, lab_pk=lab_pk, cells={"labor": [1.0] * 12})
        )
    scenarios.delete_scenario(db, YM, "forecast", s.scenario_code)
    assert scenarios.list_scenarios(db, YM, "forecast") == []


def test_create_without_origin_fails(db):
    from fastapi import HTTPException

    with pytest.raises(HTTPException):
        scenarios.create_scenario(db, 203104, "forecast", "x")


# ---------- 증감분석 · 외주용역업체 시트도 버전에 같이 들어간다 ----------
@pytest.fixture
def sheets(db, lab_pk):
    from app.accounts.overseas.schemas import ReasonRow, VendorRow
    from app.accounts.overseas.services.reason_rows import upsert_reason_rows
    from app.accounts.overseas.services.vendor import replace_vendor_rows

    lab = lab_pk.split(":")[0]
    upsert_reason_rows(
        db,
        [ReasonRow(lab_code=lab, yyyymm=YM, category_key="sal", block="y", plan_value=100, prev_value=200,
                   cur_value=300, diff_plan=200, diff_prev=100, remark_plan="plan why", remark_prev="prev why")],
        {lab},
    )
    replace_vendor_rows(
        db, YM // 100,
        [VendorRow(lab_code=lab, yyyymm=YM, row_no=1, company="ACME", m=[10.0] * 12)],
        {lab},
    )
    db.flush()
    return lab


def test_reason_and_vendor_are_copied_and_edited_separately(db, lab_pk, sheets):
    from app.accounts.overseas.schemas import ScenarioReasonCell, ScenarioReasonSaveIn, ScenarioVendorSaveIn

    s = scenarios.create_scenario(db, YM, "forecast", "v1")
    t = scenarios.save_reason_lab(
        db, ScenarioReasonSaveIn(yyyymm=YM, scenario_code=s.scenario_code, lab_code=sheets,
                                 cells={"sal|y": ScenarioReasonCell(cur_value=500, remark_plan="sim")})
    )
    r = t.rows[0]
    assert r.final["cur_value"] == 500 and r.final["diff_plan"] == 400 and r.final["diff_prev"] == 300
    assert r.final["remark_plan"] == "sim" and r.final["remark_prev"] == "prev why"
    assert r.override.cur_value == 500 and r.override.remark_prev is None
    assert r.original["cur_value"] == 300

    cells = [None] * 12
    cells[0] = 99.0
    v = scenarios.save_vendor_lab(
        db, ScenarioVendorSaveIn(yyyymm=YM, scenario_code=s.scenario_code, lab_code=sheets, cells={"1": cells})
    )
    assert v.rows[0].final[0] == 99.0 and v.rows[0].final[1] == 10.0 and v.rows[0].original[0] == 10.0
    assert v.total_final[16] == 99.0 + 110.0

    # 기본 읽기는 원본만 — 증감사유 · 외주용역 행도 한 벌씩이다.
    from app.accounts.overseas.models import OverseasReasonRow, OverseasVendorRow

    assert len(db.scalars(select(OverseasReasonRow).where(OverseasReasonRow.yyyymm == YM)).all()) == 1
    assert len(db.scalars(select(OverseasVendorRow).where(OverseasVendorRow.yyyymm == YM)).all()) == 1

    scenarios.delete_scenario(db, YM, "forecast", s.scenario_code)
    n = db.scalars(scenarios._any(select(OverseasVendorRow).where(OverseasVendorRow.yyyymm == YM))).all()
    assert len(n) == 1


def test_codes_are_sv_numbers(db, lab_pk):
    """시나리오 코드는 SV01 · SV02 … — 그 달에서 가장 큰 번호 + 1이라 지운 번호(가장 큰 번호가 아니면)를 되쓰지 않는다.
    원본(ORG)은 이 길로 못 지운다."""
    from fastapi import HTTPException

    a = scenarios.create_scenario(db, YM, "forecast", "v-a")
    b = scenarios.create_scenario(db, YM, "forecast", "v-b")
    assert (a.scenario_code, b.scenario_code) == ("SV01", "SV02")
    scenarios.delete_scenario(db, YM, "forecast", "SV01")
    c = scenarios.create_scenario(db, YM, "forecast", "v-c")
    assert c.scenario_code == "SV03"
    with pytest.raises(HTTPException):
        scenarios.delete_scenario(db, YM, "forecast", "ORG")


def test_origin_scenario_row_is_made_by_db(db, lab_pk):
    """원본 줄은 그 달 값이 처음 들어올 때 DB 트리거가 만든다 — 그 달에 최종이 없으면 원본이 최종."""
    bulk_upsert_cost_entries(db, [(lab_pk, "actual", "sal", YM, [1.0] * 12)])
    db.flush()
    got = {(x.version_type, x.scenario_code, x.is_final) for x in db.scalars(select(CostScenario).where(CostScenario.yyyymm == YM))}
    assert got == {("forecast", "ORG", True), ("actual", "ORG", True)}


def test_rows_must_point_to_a_scenario_and_one_final_per_month(db, lab_pk):
    """값 행은 cost_scenarios에 있는 시나리오만 가리킬 수 있고(FK), 최종은 달마다 하나다(부분 유니크)."""
    from sqlalchemy import update
    from sqlalchemy.exc import IntegrityError

    s = scenarios.create_scenario(db, YM, "forecast", "v1")
    sp = db.begin_nested()
    with pytest.raises(IntegrityError):
        db.add(CostEntry(account_key="overseas", scope_code=lab_pk, yyyymm=YM, version_type="forecast", category_code="bonus", scenario_code="SV09"))
        db.flush()
    sp.rollback()
    sp = db.begin_nested()
    with pytest.raises(IntegrityError):
        db.execute(update(CostScenario).where(CostScenario.yyyymm == YM, CostScenario.scenario_code == s.scenario_code).values(is_final=True))
    sp.rollback()


def test_reason_and_vendor_rows_follow_the_scenario(db, lab_pk, sheets):
    """증감분석 · 외주용역업체 행도 시나리오를 만들면 복사되고(같은 코드), 시나리오를 지우면 같이 지워진다(CASCADE)."""
    from app.accounts.overseas.models import OverseasReasonRow, OverseasVendorRow

    s = scenarios.create_scenario(db, YM, "forecast", "v1")
    for model in (CostEntry, OverseasReasonRow, OverseasVendorRow):
        got = set(db.scalars(scenarios._any(select(model.scenario_code).where(model.yyyymm == YM))))
        assert got == {"ORG", s.scenario_code}, model.__tablename__
    scenarios.delete_scenario(db, YM, "forecast", s.scenario_code)
    db.expire_all()
    for model in (CostEntry, OverseasReasonRow, OverseasVendorRow):
        got = set(db.scalars(scenarios._any(select(model.scenario_code).where(model.yyyymm == YM))))
        assert got == {"ORG"}, model.__tablename__


# ---------- 추가 행은 시나리오에서도 모든 연구소에 같은 줄 ----------
def _two_labs(db):
    from app.accounts.overseas.models import OverseasLab

    pks = db.scalars(select(OverseasLab.pk).where(OverseasLab.part_code.is_(None)).order_by(OverseasLab.id).limit(2)).all()
    if len(pks) < 2:
        pytest.skip("연구소 기준정보가 둘 이상 필요합니다")
    for pk in pks:
        bulk_upsert_cost_entries(db, [(pk, "forecast", "sal", YM, [1000.0] * 12)])
    db.flush()
    return pks


def _extra_row(db, pk, key, label, jan):
    from app.shared.models.common import CostEntryDetail

    e = CostEntry(
        yyyymm=YM, account_key="overseas", scope_code=pk, version_type="forecast", category_code=key,
        label=label, label_en="", anchor_key="misc",
    )
    db.add(e)
    db.flush()
    db.add(CostEntryDetail(cost_entry_id=e.id, year=YM // 100, period_type="MONTH", period=1, col_name="", amount=jan))
    db.flush()


def _row(t, label):
    got = [r for r in t.rows if r.custom and r.label == label]
    return got[0] if got else None


def test_other_labs_extra_row_stands_blank_in_the_scenario(db):
    a, b = _two_labs(db)
    _extra_row(db, a, "cloud_a", "클라우드 사용료", 7000.0)
    s = scenarios.create_scenario(db, YM, "forecast", "v1")

    ra = _row(scenarios.scenario_table(db, YM, "forecast", s.scenario_code, a), "클라우드 사용료")
    rb = _row(scenarios.scenario_table(db, YM, "forecast", s.scenario_code, b), "클라우드 사용료")
    assert ra and ra.final[0] == 7000.0
    # 값이 없는 연구소에도 같은 줄이 선다 — 빈칸이지 0이 아니다(미제출과 구분)
    assert rb and rb.editable and rb.final[:12] == [None] * 12 and rb.original[:12] == [None] * 12


def test_typing_into_the_shared_row_is_rejected(db):
    """다른 연구소에만 있는 추가 행도 시나리오에서 값을 적을 수 없다 — 원본 칸이라서."""
    from fastapi import HTTPException

    a, b = _two_labs(db)
    _extra_row(db, a, "cloud_a", "클라우드 사용료", 7000.0)
    s = scenarios.create_scenario(db, YM, "forecast", "v1")
    key = _row(scenarios.scenario_table(db, YM, "forecast", s.scenario_code, b), "클라우드 사용료").key
    with pytest.raises(HTTPException):
        scenarios.save_scenario_lab(
            db, CostScenarioSaveIn(yyyymm=YM, version_type="forecast", scenario_code=s.scenario_code, lab_pk=b,
                                   cells={key: [500.0] + [None] * 11})
        )
    assert not db.scalars(select(CostEntry).where(CostEntry.scope_code == b, CostEntry.label.is_not(None),
                                                  CostEntry.yyyymm == YM)).all()


def test_row_added_to_origin_after_the_scenario_shows_the_origin_value(db):
    a, _ = _two_labs(db)
    s = scenarios.create_scenario(db, YM, "forecast", "v1")
    _extra_row(db, a, "cloud_a", "클라우드 사용료", 7000.0)

    ra = _row(scenarios.scenario_table(db, YM, "forecast", s.scenario_code, a), "클라우드 사용료")
    assert ra.original[0] == 7000.0 and ra.final[0] == 7000.0 and ra.override[0] is None


def test_origin_reason_and_vendor_are_edited_in_place(db, lab_pk, sheets):
    """원본 [수정] — 증감분석 · 외주용역 원본 행을 그 자리에서 고친다(적은 칸만). 사유를 빈 글자로 보내면 지운다."""
    from app.accounts.overseas.models import OverseasReasonRow, OverseasVendorRow
    from app.accounts.overseas.schemas import ScenarioReasonCell, ScenarioReasonSaveIn, ScenarioVendorSaveIn

    t = scenarios.reason_table(db, YM, "forecast", "ORG", sheets)
    assert t.scenario_name == "원본" and t.rows[0].final["cur_value"] == 300
    t = scenarios.save_reason_lab(
        db, ScenarioReasonSaveIn(yyyymm=YM, scenario_code="ORG", lab_code=sheets,
                                 cells={"sal|y": ScenarioReasonCell(cur_value=350, remark_plan="")})
    )
    r = t.rows[0]
    assert r.original["cur_value"] == 350 and r.original["diff_plan"] == 250 and r.original["diff_prev"] == 150
    assert r.original["remark_plan"] == "" and r.original["remark_prev"] == "prev why"

    cells = [None] * 12
    cells[2] = 0.0
    v = scenarios.save_vendor_lab(
        db, ScenarioVendorSaveIn(yyyymm=YM, scenario_code="ORG", lab_code=sheets, cells={"1": cells})
    )
    assert v.rows[0].original[:4] == [10.0, 10.0, 0.0, 10.0]
    # 행을 다시 만들지 않는다 — 한 벌 그대로.
    assert len(db.scalars(select(OverseasReasonRow).where(OverseasReasonRow.yyyymm == YM)).all()) == 1
    assert len(db.scalars(select(OverseasVendorRow).where(OverseasVendorRow.yyyymm == YM)).all()) == 1


def test_origin_cost_table_is_still_not_a_scenario(db, lab_pk):
    """비용 원본은 이 길(시나리오 표)로 고치지 않는다 — 취합 저장(PUT /overseas/state)으로 간다."""
    with pytest.raises(Exception):
        scenarios.save_scenario_lab(db, CostScenarioSaveIn(yyyymm=YM, scenario_code="ORG", lab_pk=lab_pk, cells={}))
