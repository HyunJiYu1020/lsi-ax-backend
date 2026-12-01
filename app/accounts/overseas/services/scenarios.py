"""해외연구소 취합의 시나리오 — 원본을 복사해 두고 일부 칸을 고쳐 본다.

시나리오 한 개 = cost_scenarios 한 줄(코드 · 이름 · 최종 여부). 시트 세 장(비용 · 증감분석 · 외주용역업체)의
행(cost_entries · overseas_reason_rows · overseas_vendor_rows)이 같은 scenario_code로 그 줄을 가리킨다(FK).

취합에서 [원본 저장]한 값(scenario_code='ORG')은 그대로 두고, [＋ 새 시나리오]로 그 달 원본을 통째로 복사한
시나리오(SV01 · SV02 …)를 만든다. 번호는 그 달에서 가장 큰 번호 + 1이고, 한 달에 SV99까지다.
시나리오의 [수정]은 **원본 + 수정표 = 최종본**이다 — 수정표에 적은 칸만 원본을 덮고, 비운 칸은 원본 그대로다.
저장되는 것은 최종본(시나리오 행의 월 값) 하나이고 수정표는 따로 저장하지 않는다: 다시 열면 "최종본이 원본과
다른 칸"이 곧 수정표다.

복사하는 것은 월 값(MONTH)뿐이다. 분기 · 연간(QUARTER · YEAR)은 연구소가 파일에 적어 보낸
칸이라 원본의 것이고(월을 고치면 그 칸은 낡는다), 시나리오 표는 분기 · 연간을 월에서 계산한다.
집계 전용 파생 행(is_derived)도 복사하지 않는다 — 값이 아니라 계산식이다.
시나리오를 지우면 cost_scenarios 줄만 지운다 — 그 시나리오의 행은 FK(ON DELETE CASCADE)로 같이 지워진다.

**읽는 쪽 주의:** 값 테이블을 읽는 ORM 쿼리는 세션이 기본으로 원본만 걸러 준다
(app/db/session.py). 이 파일의 쿼리는 시나리오 행을 봐야 하므로 전부 `_any()`로 그 조건을 뗀다.
"""

import re
from datetime import datetime, timezone
from types import SimpleNamespace

from fastapi import HTTPException
from sqlalchemy import delete, func, insert, select, tuple_
from sqlalchemy.orm import Session, aliased

from app.accounts.overseas.cost_groups import CATEGORY_LABELS, CATEGORY_LABELS_EN, GROUP_CALC, VARIANCE_ROWS
from app.accounts.overseas.models import OverseasLab, OverseasReasonRow, OverseasVendorRow, OverseasVendorRowDetail
from app.accounts.overseas.schemas import (
    CostScenarioOut,
    CostScenarioRow,
    CostScenarioSaveIn,
    CostScenarioTable,
    ScenarioReasonCell,
    ScenarioReasonRow,
    ScenarioReasonSaveIn,
    ScenarioReasonTable,
    ScenarioVendorRow,
    ScenarioVendorSaveIn,
    ScenarioVendorTable,
)
from app.accounts.overseas.services.aggregate import ANCHORABLE, NO_ANCHOR, extra_row_months, pl_rows, to_17
from app.accounts.overseas.services.entries import entry_months_bulk
from app.accounts.overseas.services.extra_rows import check_lab_pk, check_version
from app.accounts.overseas.services.labs import ACCOUNT_KEY, ALL_SCOPE
from app.accounts.overseas.services.scenario_lock import check_scenario_writable
from app.db.session import INCLUDE_SCENARIOS
from app.shared.core.periods import ym_year
from app.shared.models.common import SCENARIO_ORIGIN, SCENARIO_ORIGIN_NAME, CostEntry, CostEntryDetail, CostScenario

# 시나리오 코드 — SV01 ~ SV99. 원본(ORG)은 이 파일의 고치기 · 지우기 대상이 아니다.
_SV = re.compile(r"^SV(0[1-9]|[1-9][0-9])$")
_SV_MAX = 99
# 같다고 보는 차이. 저장이 Numeric(14,2)라 소수 둘째 자리 아래는 의미가 없다.
_EPS = 0.005


def _any(stmt):
    """세션의 "원본만" 조건을 뗀다 — 시뮬레이션 버전 행을 읽고 쓰는 문장에 붙인다."""
    return stmt.execution_options(**{INCLUDE_SCENARIOS: True})


def _seq(code: str) -> int:
    return int(code[2:]) if _SV.match(code or "") else 0


def _next_code(db: Session, yyyymm: int, version: str) -> str:
    """새 시나리오의 코드 — 그 달에서 가장 큰 번호 + 1(중간에 지운 번호는 다시 쓰지 않는다). SV99까지."""
    used = db.scalars(
        select(CostScenario.scenario_code).where(
            CostScenario.account_key == ACCOUNT_KEY, CostScenario.yyyymm == yyyymm, CostScenario.version == version,
        )
    )
    n = max((_seq(c) for c in used), default=0) + 1
    if n > _SV_MAX:
        raise HTTPException(status_code=400, detail=f"시나리오는 한 달에 SV{_SV_MAX:02d}까지 만들 수 있습니다.")
    return f"SV{n:02d}"


def _where(yyyymm: int, version: str, scenario_code: str):
    return (
        CostEntry.account_key == ACCOUNT_KEY,
        CostEntry.yyyymm == yyyymm,
        CostEntry.version == version,
        CostEntry.scenario_code == scenario_code,
    )


def _check_code(scenario_code: str) -> str:
    """시나리오 코드(SV01 …)인가 — 원본(ORG)은 이 파일의 고치기 · 지우기 대상이 아니다."""
    if not _SV.match(scenario_code or ""):
        raise HTTPException(status_code=400, detail=f"시나리오 코드가 올바르지 않습니다: {scenario_code}")
    return scenario_code


def list_scenarios(db: Session, yyyymm: int, version: str) -> list[CostScenarioOut]:
    """그 달의 시나리오 목록(원본 제외) — 번호 순서(SV01 · SV02 …)대로. 연구소 수는 그 시나리오에 행이 있는 연구소(pk) 수."""
    check_version(version)
    labs = dict(
        db.execute(
            _any(
                select(CostEntry.scenario_code, func.count(func.distinct(CostEntry.scope_code)))
                .where(CostEntry.account_key == ACCOUNT_KEY, CostEntry.yyyymm == yyyymm, CostEntry.version == version)
                .group_by(CostEntry.scenario_code)
            )
        ).all()
    )
    rows = db.scalars(
        select(CostScenario).where(
            CostScenario.account_key == ACCOUNT_KEY, CostScenario.yyyymm == yyyymm, CostScenario.version == version,
            CostScenario.scenario_code != SCENARIO_ORIGIN,
        )
    )
    from app.accounts.overseas.services.scenario_lock import scenario_cutoff  # 순환 import 피함

    cutoff = scenario_cutoff(db, yyyymm, version, ACCOUNT_KEY)
    out = [
        CostScenarioOut(
            yyyymm=yyyymm, version=version, scenario_code=x.scenario_code, scenario_name=x.scenario_name,
            is_final=x.is_final, created_at=x.created_at, updated_at=x.updated_at, lab_count=labs.get(x.scenario_code, 0),
            locked=cutoff is not None and x.created_at <= cutoff,
        )
        for x in rows
    ]
    out.sort(key=lambda s: _seq(s.scenario_code))
    return out


def _get(db: Session, yyyymm: int, version: str, scenario_code: str) -> CostScenarioOut:
    for s in list_scenarios(db, yyyymm, version):
        if s.scenario_code == scenario_code:
            return s
    raise HTTPException(status_code=404, detail=f"없는 시나리오입니다: {yyyymm} {scenario_code}")


def _copy_from_origin(db: Session, yyyymm: int, version: str, scenario_code: str, lab_pk: str | None = None) -> int:
    """원본 행(헤더 + 월 값)을 그 시나리오로 복사한다. lab_pk를 주면 그 연구소만. 복사한 헤더 수를 돌려준다."""
    src_where = [*_where(yyyymm, version, SCENARIO_ORIGIN), CostEntry.is_derived.is_(False), CostEntry.scope_code != ALL_SCOPE]
    if lab_pk:
        src_where.append(CostEntry.scope_code == lab_pk)
    copied = db.execute(
        _any(
            insert(CostEntry).from_select(
                [
                    "yyyymm", "account_key", "scope_code", "version", "category_code",
                    "label", "label_en", "anchor_key", "scenario_code",
                ],
                select(
                    CostEntry.yyyymm, CostEntry.account_key, CostEntry.scope_code, CostEntry.version,
                    CostEntry.category_code, CostEntry.label, CostEntry.label_en, CostEntry.anchor_key,
                    func.cast(scenario_code, CostEntry.scenario_code.type),
                ).where(*src_where),
            )
        )
    ).rowcount
    if not copied:
        return 0
    src, dst = aliased(CostEntry), aliased(CostEntry)
    pair_where = [
        src.account_key == ACCOUNT_KEY, src.yyyymm == yyyymm, src.version == version,
        src.scenario_code == SCENARIO_ORIGIN,
        dst.account_key == src.account_key, dst.yyyymm == src.yyyymm, dst.version == src.version,
        dst.scope_code == src.scope_code, dst.category_code == src.category_code,
        dst.scenario_code == scenario_code,
        CostEntryDetail.cost_entry_id == src.id, CostEntryDetail.period_type == "MONTH",
    ]
    if lab_pk:
        pair_where.append(src.scope_code == lab_pk)
    db.execute(
        _any(
            insert(CostEntryDetail).from_select(
                ["cost_entry_id", "year", "period_type", "period", "col_name", "amount"],
                select(
                    dst.id, CostEntryDetail.year, CostEntryDetail.period_type, CostEntryDetail.period,
                    CostEntryDetail.col_name, CostEntryDetail.amount,
                ).where(*pair_where),
            )
        )
    )
    return copied


def create_scenario(db: Session, yyyymm: int, version: str, scenario_name: str) -> CostScenarioOut:
    """[＋ 새 시나리오] — cost_scenarios에 줄을 만들고 그 달 원본을 통째로 복사한다. 코드(SV01 …)는 서버가 매긴다."""
    check_version(version)
    name = scenario_name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="시나리오 이름을 입력하세요.")
    if len(name) > 100:
        raise HTTPException(status_code=400, detail="시나리오 이름이 너무 깁니다(100자).")
    if name == SCENARIO_ORIGIN_NAME:
        raise HTTPException(status_code=400, detail="'원본'은 시나리오 이름으로 쓸 수 없습니다.")
    existing = list_scenarios(db, yyyymm, version)
    if any(s.scenario_name.casefold() == name.casefold() for s in existing):
        raise HTTPException(status_code=400, detail=f"같은 이름의 시나리오가 이미 있습니다: {name}")
    # 원본이 없으면 시나리오를 담을 행이 없다 — 만들기 전에 막는다(INSERT … SELECT의 rowcount는 드라이버가 -1로 줄 수 있어 믿지 않는다).
    if not db.scalar(
        _any(select(CostEntry.id).where(
            *_where(yyyymm, version, SCENARIO_ORIGIN), CostEntry.is_derived.is_(False), CostEntry.scope_code != ALL_SCOPE,
        ).limit(1))
    ):
        raise HTTPException(status_code=400, detail="저장된 원본이 없습니다. 먼저 파일을 올리고 [원본 저장]을 눌러 주세요.")
    code = _next_code(db, yyyymm, version)
    db.add(CostScenario(account_key=ACCOUNT_KEY, yyyymm=yyyymm, version=version, scenario_code=code, scenario_name=name))
    db.flush()
    _copy_from_origin(db, yyyymm, version, code)
    _copy_reason(db, yyyymm, version, code)
    _copy_vendor(db, yyyymm, version, code)
    db.commit()
    return _get(db, yyyymm, version, code)


def delete_scenario(db: Session, yyyymm: int, version: str, scenario_code: str) -> None:
    """시나리오를 지운다 — cost_scenarios 줄만 지우면 그 시나리오의 비용 · 조정 · 증감분석 · 외주용역 행이 FK
    (ON DELETE CASCADE)로 같이 지워진다. 최종 시나리오는 지울 수 없다."""
    check_version(version)
    _check_code(scenario_code)  # 원본(ORG)은 이 길로 못 지운다
    check_scenario_writable(db, yyyymm, version, scenario_code)
    sc = db.get(CostScenario, (ACCOUNT_KEY, yyyymm, version, scenario_code))
    if sc is None:
        raise HTTPException(status_code=404, detail=f"없는 시나리오입니다: {yyyymm} {scenario_code}")
    if sc.is_final:
        raise HTTPException(status_code=400, detail="최종 시나리오라 지울 수 없습니다. 최종을 먼저 다른 시나리오로 옮기세요.")
    db.delete(sc)
    db.commit()


# ---------- 연구소 한 곳의 표 ----------
def _load_lab(db: Session, yyyymm: int, version: str, scenario_code: str, lab_pk: str):
    """(고정 계정 -> 12개월, 추가 행 목록). 추가 행은 헤더(이름 · 자리)와 12개월을 같이 든다."""
    entries = list(
        db.scalars(
            _any(
                select(CostEntry)
                .where(*_where(yyyymm, version, scenario_code), CostEntry.scope_code == lab_pk, CostEntry.is_derived.is_(False))
                .order_by(CostEntry.id)
            )
        )
    )
    # 버전의 수정표는 원본 칸(amount)을 덮는 것이라 원본 값으로 비교한다. 조정(adjust)은 버전마다 따로
    # 있고 편성표의 조정 칸이 다룬다(services/cost_adjust.py).
    months = entry_months_bulk(db, entries, "orig")
    cats = {e.category_code: months[e.id][:12] for e in entries if e.label is None}
    custom = [(e, months[e.id][:12]) for e in entries if e.label is not None]
    return cats, custom


def _is_input(key: str, fmt: str) -> bool:
    """사람이 값을 넣는 줄인가 — 소계(하위 합) · 비율은 계산 줄이라 고칠 수 없다."""
    return fmt != "pct" and key not in GROUP_CALC


def _rows17(lab_pk: str, cats: dict, custom: list) -> list[dict]:
    """고정 계정 표(집계 ④와 같은 pl_rows) 사이사이에 추가 행을 끼운 17칸 표."""
    extras = extra_row_months(
        [SimpleNamespace(lab_pk=lab_pk, anchor_key=e.anchor_key, v=[m or 0.0 for m in ms]) for e, ms in custom]
    )
    base = pl_rows([lab_pk], {lab_pk: cats}, extras, "usd", None)
    out: list[dict] = []
    loose = []  # 합산 제외(NO_ANCHOR) — 표 맨 끝
    by_anchor: dict[str, list] = {}
    for e, ms in custom:
        if e.anchor_key == NO_ANCHOR:
            loose.append((e, ms))
        else:
            by_anchor.setdefault(e.anchor_key if e.anchor_key in ANCHORABLE else "misc", []).append((e, ms))

    def custom_row(e, ms, level, memo):
        return {
            "key": e.category_code, "label": e.label, "label_en": e.label_en or "", "level": level,
            "format": "usd", "memo": memo, "custom": True, "editable": True, "values": to_17(ms),
        }

    for r in base:
        r = {**r, "custom": False, "editable": _is_input(r["key"], r["format"])}
        out.append(r)
        for e, ms in by_anchor.pop(r["key"], []):
            out.append(custom_row(e, ms, r["level"] + 1, r["memo"]))
    # 자리(anchor)가 표에 없는 계정을 가리키는 행 · 합산 제외 행은 맨 끝에 둔다.
    for e, ms in [x for xs in by_anchor.values() for x in xs] + loose:
        out.append(custom_row(e, ms, 0, True))
    return out


def scenario_table(db: Session, yyyymm: int, version: str, scenario_code: str, lab_pk: str) -> CostScenarioTable:
    """연구소 한 곳의 원본 · 최종본 · 수정표. 금액은 저장 단위($) 그대로다(화면이 K$로 찍는다).

    수정표(override)는 저장된 값이 아니라 **최종본이 원본과 다른 칸**이다 — 같은 칸은 None(빈칸).
    그 버전에 아직 이 연구소 행이 없으면(버전을 만든 뒤에 원본이 올라온 연구소) 최종본 = 원본이다."""
    check_version(version)
    check_lab_pk(db, lab_pk)
    info = _get(db, yyyymm, version, _check_code(scenario_code))
    o_cats, o_custom = _load_lab(db, yyyymm, version, SCENARIO_ORIGIN, lab_pk)
    f_cats, f_custom = _load_lab(db, yyyymm, version, scenario_code, lab_pk)
    in_scenario = bool(f_cats or f_custom)
    if not in_scenario:
        f_cats, f_custom = o_cats, o_custom
    o_rows = {r["key"]: r for r in _rows17(lab_pk, o_cats, o_custom)}
    rows: list[CostScenarioRow] = []
    for r in _rows17(lab_pk, f_cats, f_custom):
        orig = o_rows.get(r["key"], {}).get("values") or [None] * 17
        final = r["values"]
        override = [None] * 12
        if r["editable"]:
            for j in range(12):
                if final[j] is not None and (orig[j] is None or abs(final[j] - orig[j]) >= _EPS):
                    override[j] = final[j]
        rows.append(
            CostScenarioRow(
                key=r["key"], label=r["label"], label_en=r["label_en"], level=r["level"], format=r["format"],
                memo=r["memo"], custom=r["custom"], editable=r["editable"],
                original=orig, final=final, override=override,
            )
        )
    return CostScenarioTable(
        yyyymm=yyyymm, version=version, scenario_code=scenario_code, scenario_name=info.scenario_name,
        lab_pk=lab_pk, has_origin=bool(o_cats or o_custom), rows=rows,
    )


def save_scenario_lab(db: Session, body: CostScenarioSaveIn) -> CostScenarioTable:
    """[수정] 저장 — 그 연구소의 버전 값을 **원본 + 수정표**로 다시 만든다.

    cells는 수정표 전체다(계정 -> 12칸, 빈칸은 None). 여기 없는 계정 · 빈칸은 원본 그대로다.
    그래서 지난번에 적었던 칸을 지워 보내면 그 칸은 원본으로 돌아간다."""
    version = check_version(body.version)
    code = _check_code(body.scenario_code)
    check_scenario_writable(db, body.yyyymm, version, code)
    lab_pk = check_lab_pk(db, body.lab_pk)
    info = _get(db, body.yyyymm, version, code)
    o_cats, o_custom = _load_lab(db, body.yyyymm, version, SCENARIO_ORIGIN, lab_pk)
    custom_keys = {e.category_code for e, _ in o_custom}
    cells: dict[str, list[float | None]] = {}
    for key, vals in body.cells.items():
        if len(vals) != 12:
            raise HTTPException(status_code=400, detail=f"월 값은 12칸이어야 합니다: {key}")
        if all(v is None for v in vals):
            continue
        if key not in custom_keys and not (key in CATEGORY_LABELS and _is_input(key, "pct" if key == "pct" else "")):
            raise HTTPException(status_code=400, detail=f"고칠 수 없는 줄입니다(소계 · 비율이거나 없는 계정): {key}")
        cells[key] = vals

    # 이 연구소의 버전 행을 비우고 원본에서 다시 복사한 뒤, 수정표의 칸만 덮는다. 버전의 조정은
    # cost_adjustments에 따로 있어서 행을 다시 만들어도 그대로다.
    db.execute(_any(delete(CostEntry).where(*_where(body.yyyymm, version, code), CostEntry.scope_code == lab_pk)))
    _copy_from_origin(db, body.yyyymm, version, code, lab_pk)
    if cells:
        ids = {
            cat: eid
            for cat, eid in db.execute(
                _any(
                    select(CostEntry.category_code, CostEntry.id).where(
                        *_where(body.yyyymm, version, code), CostEntry.scope_code == lab_pk
                    )
                )
            )
        }
        for key in cells:
            if key not in ids:  # 원본에 행이 없던 계정 — 버전에만 헤더를 만든다
                e = CostEntry(
                    yyyymm=body.yyyymm, account_key=ACCOUNT_KEY, scope_code=lab_pk, version=version,
                    category_code=key, scenario_code=code,
                )
                db.add(e)
                db.flush()
                ids[key] = e.id
        year = ym_year(body.yyyymm)
        db.execute(
            delete(CostEntryDetail).where(
                CostEntryDetail.period_type == "MONTH", CostEntryDetail.col_name == "", CostEntryDetail.year == year,
                tuple_(CostEntryDetail.cost_entry_id, CostEntryDetail.period).in_(
                    [(ids[k], j + 1) for k, vals in cells.items() for j, v in enumerate(vals) if v is not None]
                ),
            )
        )
        db.execute(
            insert(CostEntryDetail),
            [
                {"cost_entry_id": ids[k], "year": year, "period_type": "MONTH", "period": j + 1, "col_name": "", "amount": v}
                for k, vals in cells.items()
                for j, v in enumerate(vals)
                if v is not None
            ],
        )
        db.execute(
            _any(
                CostEntry.__table__.update()
                .where(CostEntry.id.in_([ids[k] for k in cells]))
                .values(updated_at=datetime.now(timezone.utc))
            )
        )
    db.commit()
    return scenario_table(db, body.yyyymm, version, code, lab_pk)


# ---------- 증감분석 · 외주용역업체 시트 ----------
# 두 시트는 연구소 단위(lab_code, 파트 없음)로 올라온다. 복사 · 다시 만들기 규칙은 비용과 같다:
# 버전에 그 연구소 행이 아직 없으면 최종본 = 원본, [수정] 저장은 원본에서 다시 복사한 뒤 수정표만 덮는다.
_REASON_COLS = (
    "lab_code", "version", "yyyymm", "category_key", "block", "mon_label", "plan_value", "prev_value",
    "cur_value", "diff_plan", "diff_prev", "remark_plan", "remark_prev", "prev_label", "cur_label", "source_file",
)
_REASON_VALS = ("plan_value", "prev_value", "cur_value", "diff_plan", "diff_prev", "remark_plan", "remark_prev")
_VENDOR_COLS = ("lab_code", "version", "yyyymm", "row_no", "category", "project", "company", "description", "source_file")


def _sheet_where(model, yyyymm: int, version: str, scenario_code: str):
    return (model.yyyymm == yyyymm, model.version == version, model.scenario_code == scenario_code)


def _check_lab_code(db: Session, lab_code: str) -> str:
    if not db.scalar(select(OverseasLab.id).where(OverseasLab.lab_code == lab_code).limit(1)):
        raise HTTPException(status_code=400, detail=f"알 수 없는 연구소 코드: {lab_code}")
    return lab_code


def _copy_reason(db: Session, yyyymm: int, version: str, code: str, lab_code: str | None = None) -> None:
    where = list(_sheet_where(OverseasReasonRow, yyyymm, version, SCENARIO_ORIGIN))
    if lab_code:
        where.append(OverseasReasonRow.lab_code == lab_code)
    db.execute(
        _any(
            insert(OverseasReasonRow).from_select(
                [*_REASON_COLS, "scenario_code"],
                select(
                    *(getattr(OverseasReasonRow, c) for c in _REASON_COLS),
                    func.cast(code, OverseasReasonRow.scenario_code.type),
                ).where(*where),
            )
        )
    )


def _copy_vendor(db: Session, yyyymm: int, version: str, code: str, lab_code: str | None = None) -> None:
    where = list(_sheet_where(OverseasVendorRow, yyyymm, version, SCENARIO_ORIGIN))
    if lab_code:
        where.append(OverseasVendorRow.lab_code == lab_code)
    db.execute(
        _any(
            insert(OverseasVendorRow).from_select(
                [*_VENDOR_COLS, "scenario_code"],
                select(
                    *(getattr(OverseasVendorRow, c) for c in _VENDOR_COLS),
                    func.cast(code, OverseasVendorRow.scenario_code.type),
                ).where(*where),
            )
        )
    )
    src, dst = aliased(OverseasVendorRow), aliased(OverseasVendorRow)
    pair = [
        src.yyyymm == yyyymm, src.version == version, src.scenario_code == SCENARIO_ORIGIN,
        dst.lab_code == src.lab_code, dst.yyyymm == src.yyyymm, dst.row_no == src.row_no,
        dst.scenario_code == code, OverseasVendorRowDetail.vendor_row_id == src.id,
    ]
    if lab_code:
        pair.append(src.lab_code == lab_code)
    db.execute(
        _any(
            insert(OverseasVendorRowDetail).from_select(
                ["vendor_row_id", "year", "month", "amount"],
                select(dst.id, OverseasVendorRowDetail.year, OverseasVendorRowDetail.month, OverseasVendorRowDetail.amount).where(*pair),
            )
        )
    )


def _reason_rows(db: Session, yyyymm: int, version: str, code: str, lab_code: str) -> dict[tuple[str, str], OverseasReasonRow]:
    rows = db.scalars(
        _any(select(OverseasReasonRow).where(*_sheet_where(OverseasReasonRow, yyyymm, version, code), OverseasReasonRow.lab_code == lab_code))
    )
    return {(r.category_key, r.block): r for r in rows}


def _reason_dict(r: OverseasReasonRow | None) -> dict:
    if r is None:
        return {c: (None if not c.startswith("remark") else "") for c in _REASON_VALS}
    return {c: (getattr(r, c) if c.startswith("remark") else float(getattr(r, c))) for c in _REASON_VALS}


def reason_table(db: Session, yyyymm: int, version: str, scenario_code: str, lab_code: str) -> ScenarioReasonTable:
    """연구소 한 곳의 증감분석 원본 · 최종본 · 수정표. 줄 순서는 비용 표(VARIANCE_ROWS)를 따르고, 각 항목은 연간 → 당월."""
    check_version(version)
    _check_lab_code(db, lab_code)
    info = _get(db, yyyymm, version, _check_code(scenario_code))
    orig = _reason_rows(db, yyyymm, version, SCENARIO_ORIGIN, lab_code)
    fin = _reason_rows(db, yyyymm, version, scenario_code, lab_code) or orig
    order = {k: (i, lv) for i, (k, lv, _) in enumerate(VARIANCE_ROWS)}
    keys = sorted(set(orig) | set(fin), key=lambda k: (order.get(k[0], (999, 0))[0], k[0], 0 if k[1] == "y" else 1))
    out: list[ScenarioReasonRow] = []
    for cat, block in keys:
        o, f = _reason_dict(orig.get((cat, block))), _reason_dict(fin.get((cat, block)))
        ov = ScenarioReasonCell(
            cur_value=f["cur_value"] if f["cur_value"] is not None and (o["cur_value"] is None or abs(f["cur_value"] - o["cur_value"]) >= _EPS) else None,
            remark_plan=f["remark_plan"] if f["remark_plan"] != o["remark_plan"] else None,
            remark_prev=f["remark_prev"] if f["remark_prev"] != o["remark_prev"] else None,
        )
        src = fin.get((cat, block)) or orig.get((cat, block))
        out.append(
            ScenarioReasonRow(
                category_key=cat, label=CATEGORY_LABELS.get(cat, cat), label_en=CATEGORY_LABELS_EN.get(cat, ""),
                level=order.get(cat, (0, 0))[1], format="hc" if cat == "hc" else "usd", block=block,
                mon_label=src.mon_label if src else "", original=o, final=f, override=ov,
            )
        )
    return ScenarioReasonTable(
        yyyymm=yyyymm, version=version, scenario_code=scenario_code, scenario_name=info.scenario_name,
        lab_code=lab_code, has_origin=bool(orig), rows=out,
    )


def save_reason_lab(db: Session, body: ScenarioReasonSaveIn) -> ScenarioReasonTable:
    """증감분석 [수정] 저장 — 원본에서 다시 복사한 뒤 수정표의 칸(당월 속보 값 · 사유 두 칸)만 덮는다.
    증감 두 칸은 덮은 값으로 서버가 다시 계산한다(당기 − 경영계획, 당기 − 전실행)."""
    version = check_version(body.version)
    code = _check_code(body.scenario_code)
    check_scenario_writable(db, body.yyyymm, version, code)
    lab_code = _check_lab_code(db, body.lab_code)
    info = _get(db, body.yyyymm, version, code)
    db.execute(
        _any(delete(OverseasReasonRow).where(*_sheet_where(OverseasReasonRow, body.yyyymm, version, code), OverseasReasonRow.lab_code == lab_code))
    )
    _copy_reason(db, body.yyyymm, version, code, lab_code)
    db.flush()
    rows = _reason_rows(db, body.yyyymm, version, code, lab_code)
    for key, cell in body.cells.items():
        cat, _, block = key.partition("|")
        r = rows.get((cat, block))
        if r is None:
            raise HTTPException(status_code=400, detail=f"원본에 없는 줄입니다: {key}")
        if cell.cur_value is not None:
            r.cur_value = cell.cur_value
            r.diff_plan = round(cell.cur_value - float(r.plan_value), 2)
            r.diff_prev = round(cell.cur_value - float(r.prev_value), 2)
        for c in ("remark_plan", "remark_prev"):
            v = getattr(cell, c)
            if v is not None and v.strip():
                if len(v) > 500:
                    raise HTTPException(status_code=400, detail="사유는 500자까지입니다.")
                setattr(r, c, v.strip())
    db.commit()
    return reason_table(db, body.yyyymm, version, code, lab_code)


def _vendor_rows(db: Session, yyyymm: int, version: str, code: str, lab_code: str):
    rows = list(
        db.scalars(
            _any(
                select(OverseasVendorRow)
                .where(*_sheet_where(OverseasVendorRow, yyyymm, version, code), OverseasVendorRow.lab_code == lab_code)
                .order_by(OverseasVendorRow.row_no)
            )
        )
    )
    months: dict[int, list[float | None]] = {r.id: [None] * 12 for r in rows}
    if rows:
        year = ym_year(yyyymm)
        for d in db.scalars(
            select(OverseasVendorRowDetail).where(
                OverseasVendorRowDetail.vendor_row_id.in_(list(months)), OverseasVendorRowDetail.year == year
            )
        ):
            months[d.vendor_row_id][d.month - 1] = float(d.amount)
    return {r.row_no: (r, months[r.id]) for r in rows}


def _sum12(rows: list[list[float | None]]) -> list[float | None]:
    out: list[float | None] = []
    for j in range(12):
        vals = [m[j] for m in rows if m[j] is not None]
        out.append(sum(vals) if vals else None)
    return out


def vendor_table(db: Session, yyyymm: int, version: str, scenario_code: str, lab_code: str) -> ScenarioVendorTable:
    """연구소 한 곳의 외주용역 원본 · 최종본 · 수정표(건별 17칸, 분기 · 연간 · 합계 줄은 서버가 더한다)."""
    check_version(version)
    _check_lab_code(db, lab_code)
    info = _get(db, yyyymm, version, _check_code(scenario_code))
    orig = _vendor_rows(db, yyyymm, version, SCENARIO_ORIGIN, lab_code)
    fin = _vendor_rows(db, yyyymm, version, scenario_code, lab_code) or orig
    out: list[ScenarioVendorRow] = []
    for no in sorted(set(orig) | set(fin)):
        r = (fin.get(no) or orig.get(no))[0]
        om = orig[no][1] if no in orig else [None] * 12
        fm = fin[no][1] if no in fin else [None] * 12
        ov = [f if f is not None and (o is None or abs(f - o) >= _EPS) else None for o, f in zip(om, fm)]
        out.append(
            ScenarioVendorRow(
                row_no=no, category=r.category, project=r.project, company=r.company, description=r.description,
                original=to_17(om), final=to_17(fm), override=ov,
            )
        )
    return ScenarioVendorTable(
        yyyymm=yyyymm, version=version, scenario_code=scenario_code, scenario_name=info.scenario_name,
        lab_code=lab_code, has_origin=bool(orig), rows=out,
        total_original=to_17(_sum12([m for _, m in orig.values()])),
        total_final=to_17(_sum12([m for _, m in fin.values()])),
    )


def save_vendor_lab(db: Session, body: ScenarioVendorSaveIn) -> ScenarioVendorTable:
    """외주용역 [수정] 저장 — 원본에서 다시 복사한 뒤 수정표의 월 칸만 덮는다."""
    version = check_version(body.version)
    code = _check_code(body.scenario_code)
    check_scenario_writable(db, body.yyyymm, version, code)
    lab_code = _check_lab_code(db, body.lab_code)
    info = _get(db, body.yyyymm, version, code)
    db.execute(
        _any(delete(OverseasVendorRow).where(*_sheet_where(OverseasVendorRow, body.yyyymm, version, code), OverseasVendorRow.lab_code == lab_code))
    )
    _copy_vendor(db, body.yyyymm, version, code, lab_code)
    db.flush()
    rows = _vendor_rows(db, body.yyyymm, version, code, lab_code)
    year = ym_year(body.yyyymm)
    vals = []
    for key, cells in body.cells.items():
        if len(cells) != 12:
            raise HTTPException(status_code=400, detail=f"월 값은 12칸이어야 합니다: {key}")
        try:
            row = rows[int(key)][0]
        except (KeyError, ValueError):
            raise HTTPException(status_code=400, detail=f"원본에 없는 행입니다: {key}") from None
        vals += [{"vendor_row_id": row.id, "year": year, "month": j + 1, "amount": v} for j, v in enumerate(cells) if v is not None]
    if vals:
        db.execute(
            delete(OverseasVendorRowDetail).where(
                tuple_(OverseasVendorRowDetail.vendor_row_id, OverseasVendorRowDetail.year, OverseasVendorRowDetail.month).in_(
                    [(v["vendor_row_id"], v["year"], v["month"]) for v in vals]
                )
            )
        )
        db.execute(insert(OverseasVendorRowDetail), vals)
    db.commit()
    return vendor_table(db, body.yyyymm, version, code, lab_code)
