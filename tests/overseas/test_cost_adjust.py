"""편성표 원본 · 조정 · 최종 — 최종 = 원본 + 조정, 조정은 시나리오(B · C …)에만 넣는다, 집계 쪽은 최종을 읽는다(services/cost_adjust.py).

실제 데이터는 건드리지 않는다: 아무도 안 쓰는 달(2031-01)에 연구소 한 곳의 원본을 만들어 쓰고,
conftest의 db 픽스처가 끝나면 전부 롤백한다."""

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.accounts.overseas.schemas import CostAdjustBulkIn, CostAdjustSaveIn, CostScenarioSaveIn
from app.accounts.overseas.services import cost_adjust, scenarios
from app.accounts.overseas.services.entries import bulk_upsert_cost_entries, entry_months_bulk
from app.accounts.overseas.services.versions import load_cost_version
from app.shared.models.common import CostEntry

YM = 203101  # 1월 속보 — 12개월이 다 전망 달이라 어느 달에나 조정을 넣을 수 있다


@pytest.fixture
def lab_pk(db):
    from app.accounts.overseas.models import OverseasLab

    pk = db.scalar(select(OverseasLab.pk).where(OverseasLab.part_code.is_(None)).order_by(OverseasLab.id).limit(1))
    if pk is None:
        pytest.skip("연구소 기준정보가 없습니다")
    sal = [1000.0] * 11 + [None]  # 12월은 원본이 없다
    bulk_upsert_cost_entries(db, [(pk, "forecast", "sal", YM, sal), (pk, "forecast", "hc", YM, [10.0] * 12)])
    db.flush()
    return pk


@pytest.fixture
def sc(db, lab_pk):
    """조정은 시나리오에만 — 원본(lab_pk의 급여 · 인력)을 복사한 시나리오 하나."""
    return scenarios.create_scenario(db, YM, "forecast", "v1").scenario_code


def _save(db, pk, cells, code):
    return cost_adjust.save_adjust(db, CostAdjustSaveIn(yyyymm=YM, version_type="forecast", scenario_code=code, pk=pk, cells=cells))


def _row(t, key):
    return next(r for r in t.rows if r.key == key)


def test_final_is_orig_plus_adjust_and_readers_get_final(db, lab_pk, sc):
    from app.accounts.overseas.services.cost_adjust import set_final

    t = _save(db, lab_pk, {"k:sal": [-100.0, None] + [None] * 10}, sc)
    sal = _row(t, "k:sal")
    assert sal.orig[0] == 1000.0 and sal.adjust[0] == -100.0 and sal.final[0] == 900.0
    assert sal.final[1] == 1000.0 and sal.adjust[1] is None
    # 분기 · 연간도 서버가 — 1Q 원본 3000, 조정 −100, 최종 2900
    assert (sal.orig[12], sal.adjust[12], sal.final[12]) == (3000.0, -100.0, 2900.0)
    # 소계(인건비 등)는 조정할 수 없지만 최종은 아래 줄을 따라 내려간다
    labor = _row(t, "k:labor")
    assert not labor.adjustable and labor.final[0] == labor.orig[0] - 100.0
    assert _row(t, "k:hc").adjustable is True and _row(t, "k:hc").adjust[0] is None
    assert t.n_adjusted == 1
    # 집계 · 증감분석이 읽는 값은 최종 시나리오의 최종, 취합 화면 원본 칸은 원본
    set_final(db, YM, "forecast", sc)
    assert load_cost_version(db, "forecast", YM, {lab_pk})[lab_pk]["sal"][0] == 900.0
    e = db.scalar(select(CostEntry).where(CostEntry.yyyymm == YM, CostEntry.category_code == "sal"))
    assert entry_months_bulk(db, [e], "orig")[e.id][0] == 1000.0


def test_origin_takes_no_adjust(db, lab_pk):
    """원본(ORG)에는 조정을 넣지 않는다 — 표의 줄이 전부 조정 불가, 저장 · 미리보기 · 일괄 수정은 400."""
    t = cost_adjust.adjust_table(db, YM, "forecast", "ORG", lab_pk)
    assert t.editable and not any(r.adjustable for r in t.rows)
    with pytest.raises(HTTPException):
        _save(db, lab_pk, {"k:sal": [-1.0] + [None] * 11}, "ORG")
    with pytest.raises(HTTPException):
        cost_adjust.adjust_table(db, YM, "forecast", "ORG", lab_pk, pending_adjust={"k:sal": {0: -1.0}})
    with pytest.raises(HTTPException):
        _bulk(db, lab_pk, "ORG", keys=["k:sal"], months=[0], value=-1.0)
    # 원본 칸 고침 미리보기는 된다
    t = cost_adjust.adjust_table(db, YM, "forecast", "ORG", lab_pk, pending_orig={"k:sal": {0: 2000.0}})
    assert _row(t, "k:sal").final[0] == 2000.0


def test_blank_clears_adjust(db, lab_pk, sc):
    _save(db, lab_pk, {"k:sal": [-100.0] + [None] * 11}, sc)
    sal = _row(_save(db, lab_pk, {"k:sal": [None] * 12}, sc), "k:sal")
    assert sal.adjust[0] is None and sal.final[0] == 1000.0


def test_month_without_orig_and_subtotals(db, lab_pk, sc):
    # 원본이 없는 달(12월)에도 조정을 넣을 수 있다 — 최종 = 0 + 조정
    sal = _row(_save(db, lab_pk, {"k:sal": [None] * 11 + [5.0]}, sc), "k:sal")
    assert sal.orig[11] is None and sal.adjust[11] == 5.0 and sal.final[11] == 5.0
    with pytest.raises(HTTPException):
        _save(db, lab_pk, {"k:labor": [5.0] + [None] * 11}, sc)


def test_headcount_can_be_adjusted(db, lab_pk, sc):
    from app.accounts.overseas.services.cost_adjust import set_final

    # 인력(명)도 조정할 수 있다 — 최종 = 원본 + 조정, 분기 · 연간은 평균(금액처럼 더하지 않는다)
    hc = _row(_save(db, lab_pk, {"k:hc": [-1.0, -1.0, -1.0] + [None] * 9}, sc), "k:hc")
    assert (hc.orig[0], hc.adjust[0], hc.final[0]) == (10.0, -1.0, 9.0)
    assert hc.final[12] == 9.0 and hc.final[3] == 10.0
    set_final(db, YM, "forecast", sc)
    assert load_cost_version(db, "forecast", YM, {lab_pk})[lab_pk]["hc"][0] == 9.0
    with pytest.raises(HTTPException):
        _save(db, lab_pk, {"k:pct": [1.0] + [None] * 11}, sc)


def test_each_scenario_has_its_own_adjust(db, lab_pk, sc):
    s2 = scenarios.create_scenario(db, YM, "forecast", "v2").scenario_code
    _save(db, lab_pk, {"k:sal": [-300.0] + [None] * 11}, sc)
    _save(db, lab_pk, {"k:sal": [-100.0] + [None] * 11}, s2)
    # 시나리오 비용 행을 원본에서 다시 복사해도 그 시나리오의 조정은 남는다
    scenarios.save_scenario_lab(
        db, CostScenarioSaveIn(yyyymm=YM, version_type="forecast", scenario_code=sc, lab_pk=lab_pk, cells={})
    )
    v = _row(cost_adjust.adjust_table(db, YM, "forecast", sc, lab_pk), "k:sal")
    assert v.adjust[0] == -300.0 and v.final[0] == 700.0 and v.orig[1] == 1000.0
    assert _row(cost_adjust.adjust_table(db, YM, "forecast", s2, lab_pk), "k:sal").adjust[0] == -100.0


def test_finalize_switches_what_reports_read(db, lab_pk, sc):
    """최종 시나리오(is_final)를 바꾸면 보고 · 분석(load_cost_version)이 읽는 값이 그 시나리오의 최종으로 바뀐다."""
    from app.accounts.overseas.services.cost_adjust import final_code, load_adjust, load_sources, set_final

    _save(db, lab_pk, {"k:sal": [-300.0] + [None] * 11}, sc)
    assert final_code(db, YM, "forecast", lab_pk) == "ORG"
    assert load_cost_version(db, "forecast", YM, {lab_pk})[lab_pk]["sal"][0] == 1000.0
    assert set_final(db, YM, "forecast", sc) == sc
    assert final_code(db, YM, "forecast", lab_pk) == sc
    assert load_cost_version(db, "forecast", YM, {lab_pk})[lab_pk]["sal"][0] == 700.0
    # 최종 시나리오는 못 지우고, 그 사이 원본에 새로 들어온 행은 최종이 아니다(트리거)
    with pytest.raises(HTTPException):
        scenarios.delete_scenario(db, YM, "forecast", sc)
    bulk_upsert_cost_entries(db, [(lab_pk, "forecast", "bonus", YM, [50.0] * 12)])
    db.flush()
    assert "bonus" not in load_cost_version(db, "forecast", YM, {lab_pk})[lab_pk]
    # 원본으로 되돌리면 원본 값(조정 없음)
    set_final(db, YM, "forecast", "ORG")
    d = load_cost_version(db, "forecast", YM, {lab_pk})[lab_pk]
    assert d["sal"][0] == 1000.0 and d["bonus"][0] == 50.0
    # 불러오기 — 실적 M은 속보 M의 시나리오 목록. 맨 앞 원본은 조정이 없어 고를 수 없는 줄(origin)
    src = load_sources(db, YM, "actual")
    assert (src["yyyymm"], src["version_type"]) == (YM, "forecast")
    assert [(i["scenario_code"], i.get("origin", False)) for i in src["items"]] == [("ORG", True), (sc, False)]
    # 실적 1월에 불러오면 속보 1월에서 전망 달(2~12월)만 — 1월 조정(−300)은 실적 달이라 안 온다
    ld = load_adjust(db, YM, "actual", sc, lab_pk)
    assert ld["months"] == list(range(2, 13)) and "k:sal" not in ld["cells"]
    with pytest.raises(HTTPException):
        load_adjust(db, YM, "actual", "ORG", lab_pk)


def test_actual_month_has_versions_and_finalize_too(db, lab_pk):
    """실적 달에도 버전을 만들고 조정 · 최종 확정을 한다 — 속보와 따로다."""
    from app.accounts.overseas.services.cost_adjust import final_code, set_final

    bulk_upsert_cost_entries(db, [(lab_pk, "actual", "sal", YM, [800.0] * 12)])
    db.flush()
    s = scenarios.create_scenario(db, YM, "actual", "실적 v1")
    assert s.scenario_code == "SV01"
    # 실적 1월 — 1월은 실적이 들어온 달이라 조정할 수 없고, 2~12월(전망)에 넣는다
    with pytest.raises(HTTPException):
        cost_adjust.save_adjust(db, CostAdjustSaveIn(yyyymm=YM, version_type="actual", scenario_code="SV01", pk=lab_pk,
                                                     cells={"k:sal": [-50.0] + [None] * 11}))
    t = cost_adjust.save_adjust(db, CostAdjustSaveIn(yyyymm=YM, version_type="actual", scenario_code="SV01", pk=lab_pk,
                                                     cells={"k:sal": [None, -50.0] + [None] * 10}))
    assert t.months == list(range(2, 13))
    set_final(db, YM, "actual", "SV01")
    assert final_code(db, YM, "actual", lab_pk) == "SV01" and final_code(db, YM, "forecast", lab_pk) == "ORG"
    assert load_cost_version(db, "actual", YM, {lab_pk})[lab_pk]["sal"][1] == 750.0
    assert load_cost_version(db, "forecast", YM, {lab_pk})[lab_pk]["sal"][1] == 1000.0
    # 일괄 수정 · 미리보기도 실적 달은 막는다
    with pytest.raises(HTTPException):
        cost_adjust.bulk_adjust(db, CostAdjustBulkIn(yyyymm=YM, version_type="actual", scenario_code="SV01", pk=lab_pk,
                                                     keys=["k:sal"], months=[0], value=1.0))
    with pytest.raises(HTTPException):
        cost_adjust.adjust_table(db, YM, "actual", "SV01", lab_pk, pending_adjust={"k:sal": {0: 1.0}})
    # 원본 표는 조정할 달이 없다
    assert cost_adjust.adjust_table(db, YM, "actual", "ORG", lab_pk).months == []


def test_server_gives_every_computed_cell(db, lab_pk):
    """비용 표의 계산 칸은 전부 서버 몫 — 2년차 열 · 소계 불일치(빨간 칸) · 경영계획 표."""
    # 24개월치(다음 연도까지) — 2년차 1월 원본이 17칸 뒤에 온다
    bulk_upsert_cost_entries(db, [(lab_pk, "forecast", "bonus", YM, [10.0] * 12 + [20.0] * 12)])
    # 소계(인건비)에 연구소가 적어 보낸 값이 하위 합과 다르다
    bulk_upsert_cost_entries(db, [(lab_pk, "forecast", "labor", YM, [9999.0] * 12)])
    db.flush()
    t = cost_adjust.adjust_table(db, YM, "forecast", "ORG", lab_pk)
    assert t.years == 2
    bonus = _row(t, "k:bonus")
    assert len(bonus.orig) == 34 and bonus.orig[0] == 10.0 and bonus.orig[17] == 20.0 and bonus.orig[33] == 240.0
    labor = _row(t, "k:labor")
    assert labor.mismatch and labor.mismatch[0] == 9999.0 and labor.orig[0] != 9999.0
    # 경영계획 — 조정 없이 원본 표
    p = db.scalar(select(__import__("app.shared.models.plan", fromlist=["ManagementPlanEntry"]).ManagementPlanEntry.version_code).limit(1))
    if p:
        from app.shared.models.plan import ManagementPlanEntry

        e = db.scalars(select(ManagementPlanEntry).limit(1)).first()
        pt = cost_adjust.adjust_table(db, e.year * 100 + 1, "plan", "ORG", e.scope_code, e.version_code)
        assert not pt.editable and all(v is None for r in pt.rows for v in r.adjust)


def test_final_is_one_per_month(db, lab_pk):
    """최종은 달(속보/실적) 전체에 하나 — 버전을 최종으로 하면 모든 연구소가 그 버전을 읽는다. 버전을 만든 뒤에
    처음 올라온 연구소는 그 버전에서 값이 0이고(원본으로 대신 읽지 않는다), 그 버전에 조정을 넣으면 원본 0 + 조정."""
    from app.accounts.overseas.models import OverseasLab
    from app.accounts.overseas.services.cost_adjust import final_map, final_month, set_final

    others = list(db.scalars(select(OverseasLab.pk).where(OverseasLab.pk != lab_pk, OverseasLab.part_code.is_(None)).limit(2)))
    if len(others) < 2:
        pytest.skip("연구소가 셋보다 적습니다")
    other, late = others
    bulk_upsert_cost_entries(db, [(other, "forecast", "sal", YM, [500.0] * 12)])
    db.flush()
    s = scenarios.create_scenario(db, YM, "forecast", "v1")
    _save(db, lab_pk, {"k:sal": [-300.0] + [None] * 11}, code=s.scenario_code)
    _save(db, other, {"k:sal": [-100.0] + [None] * 11}, code=s.scenario_code)
    # 버전을 만든 뒤에 처음 올라온 연구소 — 버전에 행이 없다
    bulk_upsert_cost_entries(db, [(late, "forecast", "sal", YM, [40.0] * 12)])
    db.flush()
    assert final_month(db, YM, "forecast") == "ORG"
    assert set_final(db, YM, "forecast", s.scenario_code) == s.scenario_code
    fm = final_map(db, YM, "forecast")
    assert fm[lab_pk] == fm[other] == s.scenario_code and late not in fm
    assert late in cost_adjust.final_missing(db, YM, "forecast")
    d = load_cost_version(db, "forecast", YM, {lab_pk, other, late})
    assert d[lab_pk]["sal"][0] == 700.0 and d[other]["sal"][0] == 400.0 and not d.get(late)
    # 그 연구소는 최종 버전에서 원본 0 + 조정으로 넣는다 — 줄이 없으면 저장이 만든다
    t = _save(db, late, {"k:sal": [60.0] + [None] * 11}, code=s.scenario_code)
    assert (_row(t, "k:sal").orig[0], _row(t, "k:sal").final[0]) == (None, 60.0)
    assert load_cost_version(db, "forecast", YM, {late})[late]["sal"][0] == 60.0
    # 버전이 최종인 달에 원본으로 새로 올라온 행은 최종이 아니다(트리거)
    bulk_upsert_cost_entries(db, [(late, "forecast", "bonus", YM, [9.0] * 12)])
    db.flush()
    assert "bonus" not in load_cost_version(db, "forecast", YM, {late})[late]
    # 최종 버전은 못 지운다
    with pytest.raises(HTTPException):
        scenarios.delete_scenario(db, YM, "forecast", s.scenario_code)
    # 원본으로 되돌리면 모든 연구소가 원본
    assert set_final(db, YM, "forecast", "ORG") == "ORG"
    assert set(final_map(db, YM, "forecast").values()) == {"ORG"}
    assert load_cost_version(db, "forecast", YM, {late})[late]["sal"][0] == 40.0


def test_preview_back_calculates_adjust_from_final(db, lab_pk, sc):
    """수정 모드 미리보기 — 최종을 고치면 조정을 역산(조정 = 최종 − 원본), 조정을 고치면 최종이 다시 계산된다.
    저장하지 않는다."""
    t = cost_adjust.adjust_table(db, YM, "forecast", sc, lab_pk, pending_final={"k:sal": {0: 950.0}}, pending_adjust={"k:sal": {1: -30.0}})
    sal = _row(t, "k:sal")
    assert sal.adjust[0] == -50.0 and sal.final[0] == 950.0 and sal.orig[0] == 1000.0
    assert sal.adjust[1] == -30.0 and sal.final[1] == 970.0
    assert sal.adjust12[:2] == [-50.0, -30.0]
    assert _row(t, "k:labor").final[0] == _row(t, "k:labor").orig[0] - 50.0
    # 저장은 안 됐다
    assert _row(cost_adjust.adjust_table(db, YM, "forecast", sc, lab_pk), "k:sal").adjust[0] is None
    # 소계는 고칠 수 없다
    with pytest.raises(HTTPException):
        cost_adjust.adjust_table(db, YM, "forecast", sc, lab_pk, pending_final={"k:labor": {0: 1.0}})


def test_final_moves_reason_and_vendor_sheets_too(db, lab_pk):
    """연구소의 최종을 버전으로 옮기면 그 연구소의 증감분석 · 외주용역업체 시트 행도 그 버전이 확정이 된다 —
    분석 · 챗봇 읽기(FINAL_VIEW)가 그 행을 읽는다."""
    from app.accounts.overseas.models import OverseasReasonRow, OverseasVendorRow
    from app.accounts.overseas.schemas import ReasonRow, VendorRow
    from app.accounts.overseas.services.cost_adjust import set_final
    from app.accounts.overseas.services.reason_rows import upsert_reason_rows
    from app.accounts.overseas.services.vendor import replace_vendor_rows
    from app.db.session import FINAL_VIEW

    lab = lab_pk.split(":")[0]
    upsert_reason_rows(db, [ReasonRow(lab_code=lab, yyyymm=YM, category_key="sal", block="y", cur_value=1)], {lab})
    replace_vendor_rows(db, YM // 100, [VendorRow(lab_code=lab, yyyymm=YM, row_no=1, company="X", m=[1.0] * 12)], {lab})
    db.flush()
    s = scenarios.create_scenario(db, YM, "forecast", "v1")
    fin = lambda m: set(db.scalars(select(m.scenario_code).where(m.yyyymm == YM, m.lab_code == lab).execution_options(**{FINAL_VIEW: True})))  # noqa: E731
    assert fin(OverseasReasonRow) == {"ORG"} and fin(OverseasVendorRow) == {"ORG"}
    set_final(db, YM, "forecast", s.scenario_code)
    assert fin(OverseasReasonRow) == {s.scenario_code} and fin(OverseasVendorRow) == {s.scenario_code}


def test_preview_with_unsaved_orig(db, lab_pk, sc):
    """원본 고침도 미리보기에 — 원본을 고치면 최종 = 새 원본 + 조정, 최종에서 역산하는 조정도 새 원본 기준."""
    _save(db, lab_pk, {"k:sal": [-100.0] + [None] * 11}, sc)
    t = cost_adjust.adjust_table(db, YM, "forecast", sc, lab_pk, pending_orig={"k:sal": {0: 2000.0, 1: 1500.0}},
                                 pending_final={"k:sal": {1: 1400.0}})
    sal = _row(t, "k:sal")
    assert (sal.orig[0], sal.adjust[0], sal.final[0]) == (2000.0, -100.0, 1900.0)
    assert (sal.orig[1], sal.adjust[1], sal.final[1]) == (1500.0, -100.0, 1400.0)
    assert _row(t, "k:labor").orig[0] == _row(cost_adjust.adjust_table(db, YM, "forecast", sc, lab_pk), "k:labor").orig[0] + 1000.0


def _bulk(db, pk, code, **kw):
    return cost_adjust.bulk_adjust(db, CostAdjustBulkIn(yyyymm=YM, version_type="forecast", scenario_code=code, pk=pk, **kw))


def test_bulk_moves_final_by_value(db, lab_pk, sc):
    # 금액: 조정에 value를 더한다(최종 = 원본 + 조정이라 최종도 value만큼). 저장은 안 한다.
    out = _bulk(db, lab_pk, sc, keys=["k:sal"], months=[0, 1], mode="amt", value=-10.0)
    assert out.n == 2 and out.cells["k:sal"][:3] == [-10.0, -10.0, None]
    assert _row(cost_adjust.adjust_table(db, YM, "forecast", sc, lab_pk), "k:sal").adjust[0] is None
    # 저장 안 한 그리드 조정 위에 얹고, 0이 되면 조정 없음(None)
    out = _bulk(db, lab_pk, sc, keys=["k:sal"], months=[0], value=10.0, adjust={"k:sal": {0: -10.0}})
    assert out.cells["k:sal"][0] is None


def test_bulk_pct_uses_orig_and_skips_empty_months(db, lab_pk, sc):
    # 비중: 칸마다 원본의 value% — 원본 없는 12월은 건너뛴다
    out = _bulk(db, lab_pk, sc, keys=["k:sal"], months=[0, 11], mode="pct", value=-5.0)
    assert out.n == 1 and out.cells["k:sal"][0] == -50.0 and out.cells["k:sal"][11] is None


def test_bulk_rejects_subtotal_and_headcount(db, lab_pk, sc):
    for k in ("k:labor", "k:pct", "k:hc"):
        with pytest.raises(HTTPException):
            _bulk(db, lab_pk, sc, keys=[k], months=[0], value=1.0)


def test_forecast_months():
    # 속보 11월: 1~10월은 실적, 11~12월이 전망 / 실적 11월: 12월만 / 실적 12월: 없음
    assert cost_adjust.forecast_months(202611, "forecast") == [10, 11]
    assert cost_adjust.forecast_months(202611, "actual") == [11]
    assert cost_adjust.forecast_months(202612, "actual") == []


def test_load_all_labs_replaces_forecast_months_only(db, lab_pk, sc):
    """[모든 연구소에 불러오기] — 실적 YM(불러올 곳 = 속보 YM)의 시나리오 조정을 연구소마다 전망 달(2~12월)에만 넣는다.
    불러올 곳의 1월 조정은 실적 달이라 안 오고, 불러올 곳에 없는 전망 달 조정은 비워진다. dry_run은 세기만 한다."""
    from app.accounts.overseas.schemas import CostAdjustLoadAllIn

    bulk_upsert_cost_entries(db, [(lab_pk, "actual", "sal", YM, [800.0] * 12)])
    db.flush()
    tgt = scenarios.create_scenario(db, YM, "actual", "실적 v1").scenario_code
    # 불러올 곳: 속보 YM 시나리오의 조정 — 1월 · 5월
    _save(db, lab_pk, {"k:sal": [-1.0, None, None, None, -5.0] + [None] * 7}, sc)
    # 대상: 실적 YM 시나리오 — 6월에 이미 조정이 있다
    cost_adjust.save_adjust(db, CostAdjustSaveIn(yyyymm=YM, version_type="actual", scenario_code=tgt, pk=lab_pk,
                                                  cells={"k:sal": [None] * 5 + [-6.0] + [None] * 6}))
    body = dict(yyyymm=YM, version_type="actual", scenario_code=tgt, src_code=sc)
    # 목록이 시나리오마다 가져올 달(2~12월)의 조정 칸 수를 센다 — 1월(실적 달)은 안 센다
    it = cost_adjust.load_sources(db, YM, "actual", lab_pk)["items"][1]
    assert (it["scenario_code"], it["n"], it["n_all"], it["labs"]) == (sc, 1, 1, 1)
    dry = cost_adjust.load_adjust_all(db, CostAdjustLoadAllIn(**body))
    assert dry.months == list(range(2, 13)) and dry.n == 2 and [x.pk for x in dry.labs] == [lab_pk]
    sal = _row(cost_adjust.adjust_table(db, YM, "actual", tgt, lab_pk), "k:sal")
    assert sal.adjust12[:6] == [None] * 5 + [-6.0]  # dry_run은 안 바꾼다
    cost_adjust.load_adjust_all(db, CostAdjustLoadAllIn(**body, dry_run=False))
    sal = _row(cost_adjust.adjust_table(db, YM, "actual", tgt, lab_pk), "k:sal")
    assert sal.adjust12[:6] == [None, None, None, None, -5.0, None]
    # 원본에는 불러 넣지 않는다
    with pytest.raises(HTTPException):
        cost_adjust.load_adjust_all(db, CostAdjustLoadAllIn(**dict(body, scenario_code="ORG")))


def test_load_from_chosen_version(db, lab_pk, sc):
    """불러올 버전은 고를 수 있다 — 같은 달 속보의 다른 시나리오에서도 가져온다. 목록은 시나리오가 있는 버전만."""
    s2 = scenarios.create_scenario(db, YM, "forecast", "v2").scenario_code
    _save(db, lab_pk, {"k:sal": [None, -7.0] + [None] * 10}, sc)
    src = cost_adjust.load_sources(db, YM, "forecast", lab_pk, src_yyyymm=YM, src_version_type="forecast")
    assert {"yyyymm": YM, "version_type": "forecast", "label": "31.01 속보"} in src["versions"]
    assert [i["scenario_code"] for i in src["items"]] == ["ORG", sc, s2] and src["items"][1]["n"] == 1
    # 지금 넣고 있는 시나리오 자신은 목록에서 빠진다
    me = cost_adjust.load_sources(db, YM, "forecast", lab_pk, src_yyyymm=YM, src_version_type="forecast", scenario_code=s2)
    assert [i["scenario_code"] for i in me["items"]] == ["ORG", sc]
    # 기본값은 여전히 실적 M-1
    assert (src["default"]["yyyymm"], src["default"]["version_type"]) == (203012, "actual")
    ld = cost_adjust.load_adjust(db, YM, "forecast", sc, lab_pk, src_yyyymm=YM, src_version_type="forecast")
    assert ld["cells"]["k:sal"][1] == -7.0


def test_scenario_pick_reads_that_scenario_for_that_month_only(db, lab_pk, sc):
    """집계의 시나리오 셀렉트 — 세션에 (달 · 속보/실적 · 시나리오)를 걸면 그 달만 최종 대신 그 시나리오를 읽고,
    다른 달(비교용 실적 등)은 그대로 최종을 읽는다."""
    from app.db.session import SCENARIO_PICK

    bulk_upsert_cost_entries(db, [(lab_pk, "actual", "sal", YM, [800.0] * 12)])
    db.flush()
    _save(db, lab_pk, {"k:sal": [-100.0] + [None] * 11}, sc)
    assert load_cost_version(db, "forecast", YM, {lab_pk})[lab_pk]["sal"][0] == 1000.0  # 최종은 원본
    db.info[SCENARIO_PICK] = [("overseas", YM, "forecast", sc)]
    try:
        assert load_cost_version(db, "forecast", YM, {lab_pk})[lab_pk]["sal"][0] == 900.0
        assert load_cost_version(db, "actual", YM, {lab_pk})[lab_pk]["sal"][0] == 800.0
    finally:
        db.info.pop(SCENARIO_PICK, None)
    assert load_cost_version(db, "forecast", YM, {lab_pk})[lab_pk]["sal"][0] == 1000.0


def test_prev_scenario_pick_reads_chosen_prev_scenario(db, lab_pk):
    """증감분석 '전실행 시나리오' — 31년 2월 속보의 전실행(31년 1월 실적)만 고른 시나리오로 읽는다."""
    from app.accounts.overseas.endpoints.scenario_pick import prev_scenario_pick
    from app.db.session import SCENARIO_PICK

    bulk_upsert_cost_entries(db, [(lab_pk, "actual", "sal", YM, [800.0] * 12), (lab_pk, "forecast", "sal", YM + 1, [900.0] * 12)])
    db.flush()
    a1 = scenarios.create_scenario(db, YM, "actual", "실적 v1").scenario_code
    cost_adjust.save_adjust(db, CostAdjustSaveIn(yyyymm=YM, version_type="actual", scenario_code=a1, pk=lab_pk,
                                                  cells={"k:sal": [None, -50.0] + [None] * 10}))
    try:
        prev_scenario_pick(yyyymm=203102, version_type="forecast", base_version="prev", prev_sc=a1, db=db)
        assert db.info[SCENARIO_PICK] == [("overseas", YM, "actual", a1)]
        assert load_cost_version(db, "actual", YM, {lab_pk})[lab_pk]["sal"][1] == 750.0
        assert load_cost_version(db, "forecast", YM + 1, {lab_pk})[lab_pk]["sal"][1] == 900.0  # 기준은 최종 그대로
    finally:
        db.info.pop(SCENARIO_PICK, None)
    # 비교 기준이 전실행이 아니면 아무것도 걸지 않는다
    prev_scenario_pick(yyyymm=203102, version_type="forecast", base_version="prior", prev_sc=a1, db=db)
    assert SCENARIO_PICK not in db.info



def test_sim_reads_each_side_scenario(db, lab_pk):
    """시뮬레이션 A · B 시나리오 — 쪽마다 따로 읽어서 같은 버전의 원본과 시나리오도 맞댈 수 있다."""
    from app.accounts.overseas.services.variance_sim import _read_side
    from app.db.session import SCENARIO_PICK

    bulk_upsert_cost_entries(db, [(lab_pk, "forecast", "sal", YM + 1, [900.0] * 12)])
    db.flush()
    f1 = scenarios.create_scenario(db, YM + 1, "forecast", "속보 v1").scenario_code
    cost_adjust.save_adjust(db, CostAdjustSaveIn(yyyymm=YM + 1, version_type="forecast", scenario_code=f1, pk=lab_pk,
                                                  cells={"k:sal": [None, 30.0] + [None] * 10}))
    load = (2031, 2, "forecast", "")
    org, _ = _read_side(db, load, "ORG", {lab_pk}, YM + 1)
    sv, _ = _read_side(db, load, f1, {lab_pk}, YM + 1)
    fin, _ = _read_side(db, load, None, {lab_pk}, YM + 1)
    assert org[lab_pk]["sal"][1] == 900.0
    assert sv[lab_pk]["sal"][1] == 930.0
    assert fin[lab_pk]["sal"][1] == 900.0  # 최종은 원본
    assert SCENARIO_PICK not in db.info


def test_vendor_variance_follows_the_prev_scenario_pick(db, lab_pk):
    """증감분석 외주용역비 탭도 '전실행 시나리오'를 따른다 — 개발비 표와 같은 전실행과 비교해야 두 탭 숫자가 맞는다."""
    from sqlalchemy import update

    from app.accounts.overseas.endpoints.scenario_pick import prev_scenario_pick
    from app.accounts.overseas.models import OverseasLab, OverseasVendorRow, OverseasVendorRowDetail
    from app.accounts.overseas.schemas import VendorRow
    from app.accounts.overseas.services.vendor import replace_vendor_rows, vendor_month_rows
    from app.db.session import SCENARIO_PICK

    from app.accounts.overseas.endpoints.collect import router

    route = next(r for r in router.routes if getattr(r, "path", "").endswith("/overseas/vendor-variance"))
    assert any(d.call is prev_scenario_pick for d in route.dependant.dependencies)

    code = db.scalar(select(OverseasLab.lab_code).where(OverseasLab.pk == lab_pk))
    bulk_upsert_cost_entries(db, [(lab_pk, "actual", "sal", YM, [800.0] * 12)])
    replace_vendor_rows(db, 2031, [VendorRow(lab_code=code, version_type="actual", yyyymm=YM, row_no=1,
                                             project="P", m=[100.0] * 12)], {code})
    db.flush()
    a1 = scenarios.create_scenario(db, YM, "actual", "실적 v1").scenario_code
    # 테이블 열로 고른다 — ORM 엔티티로 고르면 세션 규칙(원본만)이 붙어 시나리오 줄이 안 잡힌다.
    vt = OverseasVendorRow.__table__.c
    sv_ids = select(vt.id).where(vt.scenario_code == a1, vt.yyyymm == YM)
    db.execute(update(OverseasVendorRowDetail).where(OverseasVendorRowDetail.vendor_row_id.in_(sv_ids)).values(amount=40))
    db.flush()

    def jan():
        return vendor_month_rows(db, "actual", YM, 2031, code)[code][0][1][0]

    assert jan() == 100.0  # 최종(원본)
    try:
        prev_scenario_pick(yyyymm=YM + 1, version_type="forecast", base_version="prev", prev_sc=a1, db=db)
        assert jan() == 40.0  # 고른 전실행 시나리오
    finally:
        db.info.pop(SCENARIO_PICK, None)
