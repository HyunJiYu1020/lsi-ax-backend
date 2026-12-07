"""해외연구소 취합의 시나리오 — 원본을 복사해 두고 일부 칸을 고쳐 본다.

시나리오 한 개 = cost_scenarios 한 줄(코드 · 이름 · 최종 여부). 시트 세 장(비용 · 증감분석 · 외주용역비 내역)의
행(cost_entries · overseas_reason_rows · overseas_vendor_rows)이 같은 scenario_code로 그 줄을 가리킨다(FK).

취합에서 [원본 저장]한 값(scenario_code='ORG')은 그대로 두고, [＋ 새 시나리오]로 그 달 원본을 통째로 복사한
시나리오(SV01 · SV02 …)를 만든다. 번호는 그 달에서 가장 큰 번호 + 1이고, 한 달에 SV99까지다.
비용 시트: 시나리오 행은 늘 원본과 같다 — 원본 칸은 시나리오에서 고치지 않고, 바꿀 값은 조정(cost_adjustments)에
넣는다(최종 = 원본 + 조정, services/cost_adjust.py). 원본이 바뀌면 시나리오 행을 새 원본으로 다시 복사하고 조정은
그대로 두므로 최종이 새 원본 기준으로 다시 계산된다(services/scenario_follow.py).
증감분석 · 외주용역 시트: 시나리오의 [수정]은 **원본 + 수정표 = 최종본**이다 — 수정표에 적은 칸만 원본을 덮고,
비운 칸은 원본 그대로다. 저장되는 것은 최종본 하나이고 수정표는 따로 저장하지 않는다: 다시 열면 "최종본이 원본과
다른 칸"이 곧 수정표다. 원본이 바뀌면 안 고친 칸은 새 원본, 수정표는 그대로다.

복사하는 것은 월 값(MONTH)뿐이다. 분기 · 연간(QUARTER · YEAR)은 연구소가 파일에 적어 보낸
칸이라 원본의 것이고(월을 고치면 그 칸은 낡는다), 시나리오 표는 분기 · 연간을 월에서 계산한다.
집계 전용 파생 행(is_derived)도 복사하지 않는다 — 값이 아니라 계산식이다.
시나리오를 지우면 cost_scenarios 줄만 지운다 — 그 시나리오의 행은 FK(ON DELETE CASCADE)로 같이 지워진다.
증감분석 · 외주용역 표의 조회 · 저장은 원본(ORG)도 받는다 — 원본 [수정]이 이 표로 고친다(그 행을 그 자리에서).
비용 원본의 [수정]은 취합 저장(PUT /overseas/state)으로 간다.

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
from app.accounts.overseas.services.extra_rows import check_lab_pk, check_version_type
from app.accounts.overseas.services.labs import ACCOUNT_KEY, ALL_SCOPE
from app.accounts.overseas.services.scenario_lock import check_scenario_writable
from app.accounts.overseas.services.total_sheet import check_not_total, sync_for_pk
from app.db.session import INCLUDE_SCENARIOS
from app.shared.core.periods import ym_year
from app.shared.models.common import SCENARIO_ORIGIN, SCENARIO_ORIGIN_NAME, CostEntry, CostEntryDetail, CostScenario

# 시나리오 코드 — SV01 ~ SV99. 원본(ORG)은 지우지 않고, 증감분석 · 외주용역 표에서만 고친다(_check_code origin_ok).
_SV = re.compile(r"^SV(0[1-9]|[1-9][0-9])$")
_SV_MAX = 99
# 같다고 보는 차이. 저장이 Numeric(14,2)라 소수 둘째 자리 아래는 의미가 없다.
_EPS = 0.005


def _any(stmt):
    """세션의 "원본만" 조건을 뗀다 — 시뮬레이션 버전 행을 읽고 쓰는 문장에 붙인다."""
    return stmt.execution_options(**{INCLUDE_SCENARIOS: True})


def _seq(code: str) -> int:
    return int(code[2:]) if _SV.match(code or "") else 0


def _next_code(db: Session, yyyymm: int, version_type: str) -> str:
    """새 시나리오의 코드 — 그 달에서 가장 큰 번호 + 1(중간에 지운 번호는 다시 쓰지 않는다). SV99까지."""
    used = db.scalars(
        select(CostScenario.scenario_code).where(
            CostScenario.account_key == ACCOUNT_KEY, CostScenario.yyyymm == yyyymm, CostScenario.version_type == version_type,
        )
    )
    n = max((_seq(c) for c in used), default=0) + 1
    if n > _SV_MAX:
        raise HTTPException(status_code=400, detail=f"시나리오는 한 달에 SV{_SV_MAX:02d}까지 만들 수 있습니다.")
    return f"SV{n:02d}"


def _where(yyyymm: int, version_type: str, scenario_code: str):
    return (
        CostEntry.account_key == ACCOUNT_KEY,
        CostEntry.yyyymm == yyyymm,
        CostEntry.version_type == version_type,
        CostEntry.scenario_code == scenario_code,
    )


def _check_code(scenario_code: str, origin_ok: bool = False) -> str:
    """시나리오 코드(SV01 …)인가. origin_ok면 원본(ORG)도 받는다 — 증감분석 · 외주용역 표의 조회 · 저장만 원본을 다룬다."""
    if origin_ok and scenario_code == SCENARIO_ORIGIN:
        return scenario_code
    if not _SV.match(scenario_code or ""):
        raise HTTPException(status_code=400, detail=f"시나리오 코드가 올바르지 않습니다: {scenario_code}")
    return scenario_code


def list_scenarios(db: Session, yyyymm: int, version_type: str) -> list[CostScenarioOut]:
    """그 달의 시나리오 목록(원본 제외) — 번호 순서(SV01 · SV02 …)대로. 연구소 수는 그 시나리오에 행이 있는 연구소(pk) 수."""
    check_version_type(version_type)
    labs = dict(
        db.execute(
            _any(
                select(CostEntry.scenario_code, func.count(func.distinct(CostEntry.scope_code)))
                .where(CostEntry.account_key == ACCOUNT_KEY, CostEntry.yyyymm == yyyymm, CostEntry.version_type == version_type)
                .group_by(CostEntry.scenario_code)
            )
        ).all()
    )
    rows = db.scalars(
        select(CostScenario).where(
            CostScenario.account_key == ACCOUNT_KEY, CostScenario.yyyymm == yyyymm, CostScenario.version_type == version_type,
            CostScenario.scenario_code != SCENARIO_ORIGIN,
        )
    )
    from app.accounts.overseas.services.scenario_lock import scenario_cutoff  # 순환 import 피함

    cutoff = scenario_cutoff(db, yyyymm, version_type, ACCOUNT_KEY)
    out = [
        CostScenarioOut(
            yyyymm=yyyymm, version_type=version_type, scenario_code=x.scenario_code, scenario_name=x.scenario_name,
            is_final=x.is_final, created_at=x.created_at, updated_at=x.updated_at, lab_count=labs.get(x.scenario_code, 0),
            locked=cutoff is not None and x.created_at <= cutoff,
        )
        for x in rows
    ]
    out.sort(key=lambda s: _seq(s.scenario_code))
    return out


def _name(db: Session, yyyymm: int, version_type: str, scenario_code: str) -> str:
    if scenario_code == SCENARIO_ORIGIN:
        return SCENARIO_ORIGIN_NAME
    return _get(db, yyyymm, version_type, scenario_code).scenario_name


def _get(db: Session, yyyymm: int, version_type: str, scenario_code: str) -> CostScenarioOut:
    for s in list_scenarios(db, yyyymm, version_type):
        if s.scenario_code == scenario_code:
            return s
    raise HTTPException(status_code=404, detail=f"없는 시나리오입니다: {yyyymm} {scenario_code}")


def _copy_from_origin(db: Session, yyyymm: int, version_type: str, scenario_code: str, lab_pk: str | None = None) -> int:
    """원본 행(헤더 + 월 값)을 그 시나리오로 복사한다. lab_pk를 주면 그 연구소만. 복사한 헤더 수를 돌려준다."""
    src_where = [*_where(yyyymm, version_type, SCENARIO_ORIGIN), CostEntry.is_derived.is_(False), CostEntry.scope_code != ALL_SCOPE]
    if lab_pk:
        src_where.append(CostEntry.scope_code == lab_pk)
    copied = db.execute(
        _any(
            insert(CostEntry).from_select(
                [
                    "yyyymm", "account_key", "scope_code", "version_type", "category_code",
                    "label", "label_en", "anchor_key", "scenario_code",
                ],
                select(
                    CostEntry.yyyymm, CostEntry.account_key, CostEntry.scope_code, CostEntry.version_type,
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
        src.account_key == ACCOUNT_KEY, src.yyyymm == yyyymm, src.version_type == version_type,
        src.scenario_code == SCENARIO_ORIGIN,
        dst.account_key == src.account_key, dst.yyyymm == src.yyyymm, dst.version_type == src.version_type,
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


def create_scenario(db: Session, yyyymm: int, version_type: str, scenario_name: str) -> CostScenarioOut:
    """[＋ 새 시나리오] — cost_scenarios에 줄을 만들고 그 달 원본을 통째로 복사한다. 코드(SV01 …)는 서버가 매긴다."""
    check_version_type(version_type)
    name = scenario_name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="시나리오 이름을 입력하세요.")
    if len(name) > 100:
        raise HTTPException(status_code=400, detail="시나리오 이름이 너무 깁니다(100자).")
    if name == SCENARIO_ORIGIN_NAME:
        raise HTTPException(status_code=400, detail="'원본'은 시나리오 이름으로 쓸 수 없습니다.")
    existing = list_scenarios(db, yyyymm, version_type)
    if any(s.scenario_name.casefold() == name.casefold() for s in existing):
        raise HTTPException(status_code=400, detail=f"같은 이름의 시나리오가 이미 있습니다: {name}")
    # 원본이 없으면 시나리오를 담을 행이 없다 — 만들기 전에 막는다(INSERT … SELECT의 rowcount는 드라이버가 -1로 줄 수 있어 믿지 않는다).
    if not db.scalar(
        _any(select(CostEntry.id).where(
            *_where(yyyymm, version_type, SCENARIO_ORIGIN), CostEntry.is_derived.is_(False), CostEntry.scope_code != ALL_SCOPE,
        ).limit(1))
    ):
        raise HTTPException(status_code=400, detail="저장된 원본이 없습니다. 먼저 파일을 올리고 [원본 저장]을 눌러 주세요.")
    code = _next_code(db, yyyymm, version_type)
    db.add(CostScenario(account_key=ACCOUNT_KEY, yyyymm=yyyymm, version_type=version_type, scenario_code=code, scenario_name=name))
    db.flush()
    _copy_from_origin(db, yyyymm, version_type, code)
    _copy_reason(db, yyyymm, version_type, code)
    _copy_vendor(db, yyyymm, version_type, code)
    db.commit()
    return _get(db, yyyymm, version_type, code)


def delete_scenario(db: Session, yyyymm: int, version_type: str, scenario_code: str) -> None:
    """시나리오를 지운다 — cost_scenarios 줄만 지우면 그 시나리오의 비용 · 조정 · 증감분석 · 외주용역 행이 FK
    (ON DELETE CASCADE)로 같이 지워진다. 최종 시나리오는 지울 수 없다."""
    check_version_type(version_type)
    _check_code(scenario_code)  # 원본(ORG)은 이 길로 못 지운다
    check_scenario_writable(db, yyyymm, version_type, scenario_code)
    sc = db.get(CostScenario, (ACCOUNT_KEY, yyyymm, version_type, scenario_code))
    if sc is None:
        raise HTTPException(status_code=404, detail=f"없는 시나리오입니다: {yyyymm} {scenario_code}")
    if sc.is_final:
        raise HTTPException(status_code=400, detail="최종 시나리오라 지울 수 없습니다. 최종을 먼저 다른 시나리오로 옮기세요.")
    db.delete(sc)
    db.commit()


# ---------- 연구소 한 곳의 표 ----------
def _load_lab(db: Session, yyyymm: int, version_type: str, scenario_code: str, lab_pk: str):
    """(고정 계정 -> 12개월, 추가 행 목록). 추가 행은 헤더(이름 · 자리)와 12개월을 같이 든다."""
    entries = list(
        db.scalars(
            _any(
                select(CostEntry)
                .where(*_where(yyyymm, version_type, scenario_code), CostEntry.scope_code == lab_pk, CostEntry.is_derived.is_(False))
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


def _shared_rows(db: Session, yyyymm: int, version_type: str, scenario_code: str, lab_pk: str, mine: set[str]) -> list:
    """다른 연구소에만 있는 추가 행 — 이 연구소 표에도 같은 줄로 세운다(값은 빈칸).

    추가 행은 연구소마다 저장되지만 표는 연구소를 가로질러 같은 줄이어야 한다 — 그래야 연구소를 넘겨 가며
    같은 자리를 보고, 집계 · 증감분석에서 그 줄을 연구소별로 맞대 볼 수 있다(원본 표는 화면이
    ovCustGhosts로 같은 일을 한다). 같은 줄인지는 **이름(label)**으로 본다 — row_key는 연구소마다 다르다.
    mine: 이 연구소가 이미 가진 줄 이름. 원본 · 이 시나리오 어느 쪽에 있든 그 연구소 줄로 본다.
    키는 그 줄을 처음 만든 연구소의 row_key를 그대로 쓴다(이 연구소의 다른 줄과 겹치면 ux_ + 이름)."""
    rows = db.scalars(
        _any(
            select(CostEntry)
            .where(
                CostEntry.account_key == ACCOUNT_KEY, CostEntry.yyyymm == yyyymm, CostEntry.version_type == version_type,
                CostEntry.scenario_code.in_([SCENARIO_ORIGIN, scenario_code]),
                CostEntry.label.is_not(None), CostEntry.is_derived.is_(False),
                CostEntry.scope_code != lab_pk, CostEntry.scope_code != ALL_SCOPE,
                func.right(CostEntry.scope_code, 6) != ":TOTAL",
            )
            .order_by(CostEntry.id)
        )
    )
    seen = set(mine)
    out = []
    for e in rows:
        name = (e.label or "").strip()
        if not name or name in seen:
            continue
        seen.add(name)
        out.append(SimpleNamespace(category_code=e.category_code, label=name, label_en=e.label_en or "", anchor_key=e.anchor_key))
    return out


def _with_shared(db: Session, yyyymm: int, version_type: str, scenario_code: str, lab_pk: str, o_custom: list, f_custom: list) -> list:
    """시나리오 표에 세울 추가 행 전체 — 시나리오에 있는 줄 + 원본에만 있는 줄(시나리오를 만든 뒤 원본에 생긴 줄:
    최종 = 원본) + 다른 연구소에만 있는 줄(빈칸)."""
    have = {(e.label or "").strip() for e, _ in f_custom}
    late = [(e, ms) for e, ms in o_custom if (e.label or "").strip() not in have]
    mine = have | {(e.label or "").strip() for e, _ in o_custom}
    keys = {e.category_code for e, _ in f_custom + o_custom}
    shared = []
    for g in _shared_rows(db, yyyymm, version_type, scenario_code, lab_pk, mine):
        if g.category_code in keys:
            g.category_code = ("ux_" + g.label)[:40]
        keys.add(g.category_code)
        shared.append((g, [None] * 12))
    return f_custom + late + shared


def scenario_table(db: Session, yyyymm: int, version_type: str, scenario_code: str, lab_pk: str) -> CostScenarioTable:
    """연구소 한 곳의 원본 · 최종본 · 수정표. 금액은 저장 단위($) 그대로다(화면이 K$로 찍는다).

    수정표(override)는 저장된 값이 아니라 **최종본이 원본과 다른 칸**이다 — 같은 칸은 None(빈칸).
    그 버전에 아직 이 연구소 행이 없으면(버전을 만든 뒤에 원본이 올라온 연구소) 최종본 = 원본이다."""
    check_version_type(version_type)
    check_lab_pk(db, lab_pk)
    info = _get(db, yyyymm, version_type, _check_code(scenario_code))
    o_cats, o_custom = _load_lab(db, yyyymm, version_type, SCENARIO_ORIGIN, lab_pk)
    f_cats, f_custom = _load_lab(db, yyyymm, version_type, scenario_code, lab_pk)
    in_scenario = bool(f_cats or f_custom)
    if not in_scenario:
        f_cats, f_custom = o_cats, o_custom
    f_custom = _with_shared(db, yyyymm, version_type, scenario_code, lab_pk, o_custom, f_custom)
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
        yyyymm=yyyymm, version_type=version_type, scenario_code=scenario_code, scenario_name=info.scenario_name,
        lab_pk=lab_pk, has_origin=bool(o_cats or o_custom), rows=rows,
    )


def rebuild_lab(
    db: Session, yyyymm: int, version_type: str, code: str, lab_pk: str,
    cells: dict[str, list[float | None]], heads: dict[str, SimpleNamespace],
) -> None:
    """시나리오의 연구소(파트) 한 곳을 **원본 + 수정표**로 다시 만든다(커밋하지 않는다).

    이 연구소의 시나리오 행을 비우고 원본에서 다시 복사한 뒤, 수정표(cells)의 칸만 덮는다. 원본에 없는 줄은
    heads(이름 · 자리)로 시나리오에만 헤더를 만든다. 조정은 cost_adjustments에 따로 있어서 행을 다시 만들어도 그대로다."""
    db.execute(_any(delete(CostEntry).where(*_where(yyyymm, version_type, code), CostEntry.scope_code == lab_pk)))
    _copy_from_origin(db, yyyymm, version_type, code, lab_pk)
    if cells:
        ids = {
            cat: eid
            for cat, eid in db.execute(
                _any(
                    select(CostEntry.category_code, CostEntry.id).where(
                        *_where(yyyymm, version_type, code), CostEntry.scope_code == lab_pk
                    )
                )
            )
        }
        for key in cells:
            if key not in ids:  # 원본에 행이 없던 계정 · 추가 행 — 시나리오에만 헤더를 만든다
                h = heads.get(key)
                e = CostEntry(
                    yyyymm=yyyymm, account_key=ACCOUNT_KEY, scope_code=lab_pk, version_type=version_type,
                    category_code=key, scenario_code=code,
                    label=h.label if h else None, label_en=(h.label_en or "") if h else None,
                    anchor_key=h.anchor_key if h else None,
                )
                db.add(e)
                db.flush()
                ids[key] = e.id
        year = ym_year(yyyymm)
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


def save_scenario_lab(db: Session, body: CostScenarioSaveIn) -> CostScenarioTable:
    """그 연구소의 시나리오 비용 행을 원본에서 다시 복사한다.

    시나리오 비용의 원본 칸은 고치지 않는다 — 값이 든 cells는 400이다. 바꿀 값은 조정(PUT /overseas/cost-adjust)에
    넣는다. 시나리오 행이 원본과 달라지면 원본이 바뀔 때 어느 쪽을 따를지 정할 수 없다."""
    version_type = check_version_type(body.version_type)
    code = _check_code(body.scenario_code)
    check_scenario_writable(db, body.yyyymm, version_type, code)
    lab_pk = check_lab_pk(db, body.lab_pk)
    check_not_total(db, lab_pk)  # 총계 시트는 파트 합으로만 만든다(services/total_sheet.py)
    info = _get(db, body.yyyymm, version_type, code)
    o_cats, o_custom = _load_lab(db, body.yyyymm, version_type, SCENARIO_ORIGIN, lab_pk)
    _, f_custom = _load_lab(db, body.yyyymm, version_type, code, lab_pk)
    # 표에 선 추가 행(scenario_table과 같은 목록) — 원본에 없는 줄은 저장할 때 시나리오에 헤더(이름 · 자리)를 만든다.
    # 값만 떼어 둔다 — 아래에서 이 연구소의 시나리오 행을 지우므로 ORM 객체를 그대로 들고 있으면 안 된다.
    heads = {
        e.category_code: SimpleNamespace(label=e.label, label_en=e.label_en, anchor_key=e.anchor_key)
        for e, _ in _with_shared(db, body.yyyymm, version_type, code, lab_pk, o_custom, f_custom)
    }
    for key, vals in body.cells.items():
        if any(v is not None for v in vals):
            raise HTTPException(
                status_code=400,
                detail=f"시나리오의 원본 칸은 고칠 수 없습니다({key}) — 원본을 따라갑니다. 바꿀 값은 조정 칸에 넣으세요.",
            )

    rebuild_lab(db, body.yyyymm, version_type, code, lab_pk, {}, heads)
    # 파트를 고쳤다 — 그 시나리오의 총계 시트를 파트 합으로 다시 만든다.
    sync_for_pk(db, lab_pk, body.yyyymm, version_type, code)
    db.commit()
    return scenario_table(db, body.yyyymm, version_type, code, lab_pk)


# ---------- 증감분석 · 외주용역비 내역 시트 ----------
# 두 시트는 연구소 단위(lab_code, 파트 없음)로 올라온다. 복사 · 다시 만들기 규칙은 비용과 같다:
# 버전에 그 연구소 행이 아직 없으면 최종본 = 원본, [수정] 저장은 원본에서 다시 복사한 뒤 수정표만 덮는다.
_REASON_COLS = (
    "lab_code", "version_type", "yyyymm", "category_key", "block", "mon_label", "plan_value", "prev_value",
    "cur_value", "diff_plan", "diff_prev", "remark_plan", "remark_prev", "prev_label", "cur_label", "source_file",
)
_REASON_VALS = ("plan_value", "prev_value", "cur_value", "diff_plan", "diff_prev", "remark_plan", "remark_prev")
_VENDOR_COLS = ("lab_code", "version_type", "yyyymm", "row_no", "category", "project", "company", "description", "source_file")


def _sheet_where(model, yyyymm: int, version_type: str, scenario_code: str):
    return (model.yyyymm == yyyymm, model.version_type == version_type, model.scenario_code == scenario_code)


def _check_lab_code(db: Session, lab_code: str) -> str:
    if not db.scalar(select(OverseasLab.id).where(OverseasLab.lab_code == lab_code).limit(1)):
        raise HTTPException(status_code=400, detail=f"알 수 없는 연구소 코드: {lab_code}")
    return lab_code


def _copy_reason(db: Session, yyyymm: int, version_type: str, code: str, lab_code: str | None = None) -> None:
    where = list(_sheet_where(OverseasReasonRow, yyyymm, version_type, SCENARIO_ORIGIN))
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


def _copy_vendor(db: Session, yyyymm: int, version_type: str, code: str, lab_code: str | None = None) -> None:
    where = list(_sheet_where(OverseasVendorRow, yyyymm, version_type, SCENARIO_ORIGIN))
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
        src.yyyymm == yyyymm, src.version_type == version_type, src.scenario_code == SCENARIO_ORIGIN,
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


def _reason_rows(db: Session, yyyymm: int, version_type: str, code: str, lab_code: str) -> dict[tuple[str, str], OverseasReasonRow]:
    rows = db.scalars(
        _any(select(OverseasReasonRow).where(*_sheet_where(OverseasReasonRow, yyyymm, version_type, code), OverseasReasonRow.lab_code == lab_code))
    )
    return {(r.category_key, r.block): r for r in rows}


def _reason_dict(r: OverseasReasonRow | None) -> dict:
    if r is None:
        return {c: (None if not c.startswith("remark") else "") for c in _REASON_VALS}
    return {c: (getattr(r, c) if c.startswith("remark") else float(getattr(r, c))) for c in _REASON_VALS}


def reason_table(db: Session, yyyymm: int, version_type: str, scenario_code: str, lab_code: str) -> ScenarioReasonTable:
    """연구소 한 곳의 증감분석 원본 · 최종본 · 수정표. 줄 순서는 비용 표(VARIANCE_ROWS)를 따르고, 각 항목은 연간 → 당월."""
    check_version_type(version_type)
    _check_lab_code(db, lab_code)
    name = _name(db, yyyymm, version_type, _check_code(scenario_code, origin_ok=True))
    orig = _reason_rows(db, yyyymm, version_type, SCENARIO_ORIGIN, lab_code)
    fin = _reason_rows(db, yyyymm, version_type, scenario_code, lab_code) or orig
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
        yyyymm=yyyymm, version_type=version_type, scenario_code=scenario_code, scenario_name=name,
        lab_code=lab_code, has_origin=bool(orig), rows=out,
    )


def save_reason_lab(db: Session, body: ScenarioReasonSaveIn) -> ScenarioReasonTable:
    """증감분석 [수정] 저장 — 원본에서 다시 복사한 뒤 수정표의 칸(당월 속보 값 · 사유 두 칸)만 덮는다.
    증감 두 칸은 덮은 값으로 서버가 다시 계산한다(당기 − 경영계획, 당기 − 전실행).
    원본(ORG)은 복사할 곳이 없으니 그 행을 그 자리에서 고친다 — 적은 칸만 바뀌고, 사유를 빈 글자로 보내면 지운다."""
    version_type = check_version_type(body.version_type)
    code = _check_code(body.scenario_code, origin_ok=True)
    check_scenario_writable(db, body.yyyymm, version_type, code)
    lab_code = _check_lab_code(db, body.lab_code)
    if code == SCENARIO_ORIGIN:
        return _save_reason_origin(db, body, version_type, lab_code)
    _get(db, body.yyyymm, version_type, code)
    rebuild_reason(db, body.yyyymm, version_type, code, lab_code, body.cells)
    db.commit()
    return reason_table(db, body.yyyymm, version_type, code, lab_code)


def rebuild_reason(
    db: Session, yyyymm: int, version_type: str, code: str, lab_code: str,
    cells: dict[str, ScenarioReasonCell], strict: bool = True,
) -> None:
    """시나리오의 증감분석 한 연구소를 **원본 + 수정표**로 다시 만든다(커밋하지 않는다).
    strict가 아니면 원본에 없어진 줄의 수정표는 버린다(원본을 따라갈 때 — 원본에서 지운 줄)."""
    db.execute(
        _any(delete(OverseasReasonRow).where(*_sheet_where(OverseasReasonRow, yyyymm, version_type, code), OverseasReasonRow.lab_code == lab_code))
    )
    _copy_reason(db, yyyymm, version_type, code, lab_code)
    db.flush()
    rows = _reason_rows(db, yyyymm, version_type, code, lab_code)
    for key, cell in cells.items():
        cat, _, block = key.partition("|")
        r = rows.get((cat, block))
        if r is None:
            if not strict:
                continue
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


def _save_reason_origin(db: Session, body: ScenarioReasonSaveIn, version_type: str, lab_code: str) -> ScenarioReasonTable:
    from app.accounts.overseas.services import scenario_follow  # 그 모듈이 이 파일을 읽는다

    follow_snap = scenario_follow.snapshot(db, [(body.yyyymm, version_type)])
    rows = _reason_rows(db, body.yyyymm, version_type, SCENARIO_ORIGIN, lab_code)
    # uploaded_at을 같이 갱신한다 — 취합 화면 지문(state.state_token)이 이 고침을 알아채야 옛 화면의 저장이 덮어쓰지 않는다.
    now = datetime.now(timezone.utc)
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
            if v is not None:
                if len(v) > 500:
                    raise HTTPException(status_code=400, detail="사유는 500자까지입니다.")
                setattr(r, c, v.strip())
        r.uploaded_at = now
    scenario_follow.follow(db, follow_snap)
    db.commit()
    return reason_table(db, body.yyyymm, version_type, SCENARIO_ORIGIN, lab_code)


def _vendor_rows(db: Session, yyyymm: int, version_type: str, code: str, lab_code: str):
    rows = list(
        db.scalars(
            _any(
                select(OverseasVendorRow)
                .where(*_sheet_where(OverseasVendorRow, yyyymm, version_type, code), OverseasVendorRow.lab_code == lab_code)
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


def vendor_table(db: Session, yyyymm: int, version_type: str, scenario_code: str, lab_code: str) -> ScenarioVendorTable:
    """연구소 한 곳의 외주용역 원본 · 최종본 · 수정표(건별 17칸, 분기 · 연간 · 합계 줄은 서버가 더한다)."""
    check_version_type(version_type)
    _check_lab_code(db, lab_code)
    name = _name(db, yyyymm, version_type, _check_code(scenario_code, origin_ok=True))
    orig = _vendor_rows(db, yyyymm, version_type, SCENARIO_ORIGIN, lab_code)
    fin = _vendor_rows(db, yyyymm, version_type, scenario_code, lab_code) or orig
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
        yyyymm=yyyymm, version_type=version_type, scenario_code=scenario_code, scenario_name=name,
        lab_code=lab_code, has_origin=bool(orig), rows=out,
        total_original=to_17(_sum12([m for _, m in orig.values()])),
        total_final=to_17(_sum12([m for _, m in fin.values()])),
    )


def save_vendor_lab(db: Session, body: ScenarioVendorSaveIn) -> ScenarioVendorTable:
    """외주용역 [수정] 저장 — 원본에서 다시 복사한 뒤 수정표의 월 칸만 덮는다.
    원본(ORG)은 그 행을 그 자리에서 고친다 — 적은 칸만 바뀐다."""
    version_type = check_version_type(body.version_type)
    code = _check_code(body.scenario_code, origin_ok=True)
    check_scenario_writable(db, body.yyyymm, version_type, code)
    lab_code = _check_lab_code(db, body.lab_code)
    follow_snap = None
    if code != SCENARIO_ORIGIN:
        _get(db, body.yyyymm, version_type, code)
    else:
        from app.accounts.overseas.services import scenario_follow  # 그 모듈이 이 파일을 읽는다

        follow_snap = scenario_follow.snapshot(db, [(body.yyyymm, version_type)])
    rebuild_vendor(db, body.yyyymm, version_type, code, lab_code, body.cells)
    if follow_snap is not None:
        scenario_follow.follow(db, follow_snap)
    db.commit()
    return vendor_table(db, body.yyyymm, version_type, code, lab_code)


def rebuild_vendor(
    db: Session, yyyymm: int, version_type: str, code: str, lab_code: str,
    cells: dict[str, list[float | None]], strict: bool = True,
) -> None:
    """외주용역 한 연구소에 수정표의 월 칸을 덮는다(커밋하지 않는다). 시나리오면 먼저 원본에서 다시 복사하고,
    원본(ORG)이면 그 행을 그 자리에서 고친다. strict가 아니면 원본에 없어진 행의 수정표는 버린다."""
    if code != SCENARIO_ORIGIN:
        db.execute(
            _any(delete(OverseasVendorRow).where(*_sheet_where(OverseasVendorRow, yyyymm, version_type, code), OverseasVendorRow.lab_code == lab_code))
        )
        _copy_vendor(db, yyyymm, version_type, code, lab_code)
        db.flush()
    rows = _vendor_rows(db, yyyymm, version_type, code, lab_code)
    year = ym_year(yyyymm)
    vals = []
    for key, months in cells.items():
        if len(months) != 12:
            raise HTTPException(status_code=400, detail=f"월 값은 12칸이어야 합니다: {key}")
        try:
            row = rows[int(key)][0]
        except (KeyError, ValueError):
            if not strict:
                continue
            raise HTTPException(status_code=400, detail=f"원본에 없는 행입니다: {key}") from None
        vals += [{"vendor_row_id": row.id, "year": year, "month": j + 1, "amount": v} for j, v in enumerate(months) if v is not None]
        if code == SCENARIO_ORIGIN:  # 취합 화면 지문이 월 값 고침을 알아채게(_save_reason_origin과 같은 이유)
            row.uploaded_at = datetime.now(timezone.utc)
    if vals:
        db.execute(
            delete(OverseasVendorRowDetail).where(
                tuple_(OverseasVendorRowDetail.vendor_row_id, OverseasVendorRowDetail.year, OverseasVendorRowDetail.month).in_(
                    [(v["vendor_row_id"], v["year"], v["month"]) for v in vals]
                )
            )
        )
        db.execute(insert(OverseasVendorRowDetail), vals)
