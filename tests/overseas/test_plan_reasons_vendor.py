"""경영계획 버전의 증감사유 · 외주용역 · 연구소 증감사유 회신 저장.

경영계획 행의 자리는 (yyyymm = 계획 연도*100+1, version_code = 차수)다. 같은 연도의 P00 · P02가 서로 덮지 않고,
그해 1월 속보 행(같은 yyyymm, version_code '')과도 섞이지 않아야 한다. 연도는 실제 데이터와 겹치지 않는 2095년을 쓴다.
"""

import pytest
from fastapi import BackgroundTasks, HTTPException

from app.accounts.overseas.endpoints.collect import (
    get_overseas_state,
    get_vendor_by_project,
    list_vendor_rows,
    save_overseas_state as _save_overseas_state,
    save_reason_rows as _save_reason_rows,
    save_vendor_rows,
)
from app.accounts.overseas.endpoints.variance import list_variance_reasons, upsert_variance_reason
from app.accounts.overseas.schemas import (
    OverseasState,
    ReasonRow,
    ReasonRowsIn,
    VarianceReasonIn,
    VendorRow,
    VendorRowsIn,
)
from app.accounts.overseas.services.labs import all_labs
from app.shared.endpoints.reason import list_reasons, put_reasons
from app.shared.models.plan import ManagementPlanVersion
from app.shared.schemas.reason import ReasonRow as SharedReasonRow
from app.shared.schemas.reason import ReasonsIn

Y = 2095
PLAN_YM = Y * 100 + 1


def save_overseas_state(*a, **kw):
    kw.setdefault("background", BackgroundTasks())
    return _save_overseas_state(*a, **kw)


def save_reason_rows(*a, **kw):
    kw.setdefault("background", BackgroundTasks())
    return _save_reason_rows(*a, **kw)


@pytest.fixture
def lab_code(db) -> str:
    codes = sorted({lab.lab_code for lab in all_labs(db)})
    if not codes:
        pytest.skip("연구소가 없다")
    return codes[0]


@pytest.fixture
def plan_versions(db):
    """2095년 경영계획 P00(★) · P02 — 차수가 있어야 그 차수로 저장할 수 있다."""
    db.add_all([
        ManagementPlanVersion(year=Y, version_code="P00", is_final=True),
        ManagementPlanVersion(year=Y, version_code="P02"),
    ])
    db.flush()


def _vendor(lab: str, vt: str, code: str, company: str, amount: float, ym: int = PLAN_YM) -> VendorRow:
    return VendorRow(
        lab_code=lab, version_type=vt, version_code=code, yyyymm=ym, row_no=1,
        project=f"{company} 과제", company=company, m=[amount] * 12,
    )


def _reason(lab: str, vt: str, code: str, remark: str, ym: int = PLAN_YM) -> ReasonRow:
    return ReasonRow(
        lab_code=lab, version_type=vt, version_code=code, yyyymm=ym, category_key="sal", block="y",
        cur_value=1, remark_plan=remark,
    )


# ---------- (a) 증감사유(variance_reasons) ----------
def test_plan_variance_reasons_split_by_version_code(db, lab_code, plan_versions):
    """2095년 P00에 쓴 사유와 P02에 쓴 사유가 따로 저장되고, 경영계획 화면이 차수별로 읽어 간다.
    yyyymm은 연도만 읽는다 — 209507로 보내도 계획 연도 자리(209501)에 들어간다."""
    key = dict(version_type="plan", base_version="prev", period="y", lab_scope=lab_code, category_key="tot")
    upsert_variance_reason(
        VarianceReasonIn(yyyymm=209507, version_code="P00", reason_text="P00 사유", current_diff=1.0, **key), db
    )
    upsert_variance_reason(
        VarianceReasonIn(yyyymm=PLAN_YM, version_code="P02", reason_text="P02 사유", current_diff=2.0, **key), db
    )

    def read(code: str) -> dict[str, str]:
        rows = list_variance_reasons(
            base_version="prev", yyyymm=PLAN_YM, version_type="plan", plan_version_code=code, all_labs=True, db=db
        )
        return {r.lab_scope: (r.reason_text, r.yyyymm, r.version_code) for r in rows}

    assert read("P00")[lab_code] == ("P00 사유", PLAN_YM, "P00")
    assert read("P02")[lab_code] == ("P02 사유", PLAN_YM, "P02")
    # 화면(ovRsnSrvKey)은 version_code로 보낸다 — plan_version_code와 같은 차수를 가리킨다.
    rows = list_variance_reasons(
        base_version="prev", yyyymm=PLAN_YM, version_type="plan", version_code="P02", all_labs=True, db=db
    )
    assert [r.reason_text for r in rows if r.lab_scope == lab_code] == ["P02 사유"]
    # 같은 yyyymm의 1월 속보 자리에는 아무것도 없다.
    fc = list_variance_reasons(base_version="prev", yyyymm=PLAN_YM, version_type="forecast", all_labs=True, db=db)
    assert not [r for r in fc if r.lab_scope == lab_code]


def test_plan_variance_reason_rules(db, lab_code, plan_versions):
    key = dict(base_version="prev", period="y", lab_scope=lab_code, category_key="tot", reason_text="x", current_diff=0.0)
    with pytest.raises(HTTPException) as e:  # 그 해에 없는 차수
        upsert_variance_reason(VarianceReasonIn(yyyymm=PLAN_YM, version_type="plan", version_code="P09", **key), db)
    assert e.value.status_code == 400
    with pytest.raises(HTTPException) as e:  # 속보에 차수를 붙이면 막는다
        upsert_variance_reason(VarianceReasonIn(yyyymm=PLAN_YM, version_type="forecast", version_code="P00", **key), db)
    assert e.value.status_code == 400


def test_shared_variance_reasons_plan(db, plan_versions):
    """전 계정 공용 경로도 경영계획 차수를 따로 담는다."""
    base = dict(account_key="dep", yyyymm=PLAN_YM, version_type="plan", base_version="prev", period="y", scope="ALL")
    put_reasons(ReasonsIn(**base, version_code="P00", rows=[SharedReasonRow(category_key="up", reason_text="P00 증가")]), db)
    put_reasons(ReasonsIn(**base, version_code="P02", rows=[SharedReasonRow(category_key="up", reason_text="P02 증가")]), db)
    got = {
        code: [r.reason_text for r in list_reasons(**base, version_code=code, db=db).rows]
        for code in ("P00", "P02")
    }
    assert got == {"P00": ["P00 증가"], "P02": ["P02 증가"]}
    with pytest.raises(HTTPException):  # 경영계획은 차수가 필요하다
        put_reasons(ReasonsIn(**base, rows=[SharedReasonRow(category_key="up", reason_text="?")]), db)


# ---------- (b) 외주용역(overseas_vendor_rows) ----------
def test_plan_vendor_rows_returned_for_plan_slot(db, lab_code, plan_versions):
    """경영계획 화면에서 올린 외주용역(P00 · P02)과 2095년 1월 속보 외주용역이 같은 yyyymm(209501)에 있어도
    서로 지우지 않고, 각자의 자리로 내려간다."""
    # 1월 속보 — 일괄 저장(PUT /overseas/state) 경로
    save_overseas_state(
        state=OverseasState(yyyymm=PLAN_YM, V={}, vendor=[_vendor(lab_code, "forecast", "", "속보업체", 1.0)]),
        db=db,
    )
    # 경영계획 P00 · P02 — 전용 저장(PUT /overseas/vendor-rows) 경로. 월 자리는 01로 맞춰진다(209507 → 209501).
    save_vendor_rows(VendorRowsIn(yyyymm=209507, rows=[_vendor(lab_code, "plan", "P00", "P00업체", 3.0, 209507)]), db=db)
    save_vendor_rows(VendorRowsIn(yyyymm=PLAN_YM, rows=[_vendor(lab_code, "plan", "P02", "P02업체", 5.0)]), db=db)
    # P00을 다시 올려도 P02 · 속보 행은 그대로다(교체 단위 = 연구소 · 기준월 · 차수).
    save_vendor_rows(VendorRowsIn(yyyymm=PLAN_YM, rows=[_vendor(lab_code, "plan", "P00", "P00업체2", 4.0)]), db=db)

    def by_slot(st) -> dict[str, list[tuple[str, float]]]:
        out: dict[str, list[tuple[str, float]]] = {}
        for r in st.vendor:
            if r.lab_code == lab_code:
                out.setdefault(r.slot, []).append((r.company, r.m[0]))
        return out

    plan_view = get_overseas_state(yyyymm=PLAN_YM, version_type="plan", plan_version_code="P02", db=db)
    assert plan_view.slots["cur"] == f"{Y}|P02"
    assert by_slot(plan_view)["cur"] == [("P02업체", 5.0)]
    # 경영계획 화면의 전실행 자리(plan) = 같은 해 이전 차수(P00)
    assert by_slot(plan_view).get("plan") == [("P00업체2", 4.0)]

    fc_view = get_overseas_state(yyyymm=PLAN_YM, version_type="forecast", plan_version_code="P02", db=db)
    got = by_slot(fc_view)
    assert got["cur"] == [("속보업체", 1.0)]
    assert got["plan"] == [("P02업체", 5.0)]

    # 과제별 집계도 경영계획 버전(그 차수)의 외주용역을 읽는다.
    res = get_vendor_by_project(yyyymm=PLAN_YM, version_type="plan", plan_version_code="P02", lab_code=lab_code, db=db)
    assert res.total == pytest.approx(60.0)
    # 챗봇 조회는 차수를 밝혀 준다.
    rows = list_vendor_rows(lab_code=lab_code, version_type="plan", version_code="P02", db=db)
    assert [(r.company, r.yyyymm, r.version_code) for r in rows] == [("P02업체", PLAN_YM, "P02")]


def test_plan_vendor_rows_need_known_version_code(db, lab_code, plan_versions):
    with pytest.raises(HTTPException) as e:
        save_vendor_rows(VendorRowsIn(yyyymm=PLAN_YM, rows=[_vendor(lab_code, "plan", "", "x", 1.0)]), db=db)
    assert e.value.status_code == 400


# ---------- (c) 연구소 증감사유 회신(overseas_reason_rows) ----------
def test_plan_reason_rows_returned_for_plan_slot(db, lab_code, plan_versions):
    save_reason_rows(body=ReasonRowsIn(yyyymm=PLAN_YM, rows=[_reason(lab_code, "forecast", "", "속보 회신")]), db=db)
    save_reason_rows(body=ReasonRowsIn(yyyymm=PLAN_YM, rows=[_reason(lab_code, "plan", "P00", "P00 회신")]), db=db)
    save_overseas_state(
        state=OverseasState(yyyymm=PLAN_YM, V={}, reason=[_reason(lab_code, "plan", "P02", "P02 회신")]), db=db
    )

    def by_slot(st) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {}
        for r in st.reason:
            if r.lab_code == lab_code:
                out.setdefault(r.slot, []).append(r.remark_plan)
        return out

    plan_view = get_overseas_state(yyyymm=PLAN_YM, version_type="plan", plan_version_code="P02", db=db)
    assert by_slot(plan_view)["cur"] == ["P02 회신"]
    assert by_slot(plan_view)["plan"] == ["P00 회신"]
    fc_view = get_overseas_state(yyyymm=PLAN_YM, version_type="forecast", plan_version_code="P00", db=db)
    assert by_slot(fc_view)["cur"] == ["속보 회신"]
    assert by_slot(fc_view)["plan"] == ["P00 회신"]
