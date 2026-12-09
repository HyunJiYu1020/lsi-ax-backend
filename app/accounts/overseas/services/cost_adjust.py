"""해외연구소 편성표의 원본 · 조정 · 최종.

편성표는 월(1~12월 · 1~4Q · 연간)마다 세 칸이다 — **최종 = 원본 + 조정**(줄이려면 조정에 음수).
  원본 — 연구소가 엑셀로 올린 값(cost_entry_details.amount, MONTH)
  조정 — 담당자가 시나리오 비용 표 [수정]에서 넣은 값(cost_entry_details.adjust, MONTH)
  최종 — 원본 + 조정. 집계 · 증감분석 · 챗봇은 이 값을 읽는다(entries.entry_months_bulk 기본값)

조정은 **시나리오(SV01 · SV02 …)의 전망 달에만** 넣는다(forecast_months — 실적이 들어온 달은 조정하지 않는다) — 원본(ORG)은 연구소가 올린 값 그대로라 조정이 없다(최종 = 원본). 조정을 넣으려면
시나리오를 만든다. 조정은 입력 계정(급여 · 상여 …)과 연구소가 추가한 행에만 넣는다. 소계는 아래 줄을 더한 값이고, 인력(명)과
비율(%)은 조정하지 않는다. 원본이 없는 달(디테일 행이 없음)에도 넣지 않는다 — 조정은 원본에 붙는 값이다.
조정은 시나리오(scenario_code)마다 따로다 — SV01 · SV02가 각자의 조정을 가진다.

계산은 전부 여기(서버)서 한다. 화면은 받은 조정 · 최종 17칸을 그리기만 한다.

보는 범위(pk)는 화면의 비용 표와 같다:
  - 연구소(파트) 한 곳("SARC:CPU", "DSRA") — 조정을 넣을 수 있는 유일한 범위
  - 연구소 코드("SARC") — 총계 탭. 합계 시트(SARC:TOTAL)가 올라와 있으면 원본은 그 시트, 아니면 파트 합.
    조정은 늘 파트들의 합이다(합계 시트에는 조정을 넣지 않는다)
  - "ALL" — 전체 연구소 합계(합산 대상 pk 전부, 합계 시트 제외 — 집계와 같은 판정)
"""

from types import SimpleNamespace

from fastapi import HTTPException
from sqlalchemy import delete, insert, select, update
from sqlalchemy.orm import Session

from app.accounts.overseas import cost_groups
from app.accounts.overseas.cost_groups import CATEGORY_LABELS, GROUP_CALC
from app.accounts.overseas.models import OverseasLab
from app.accounts.overseas.schemas import (
    CostAdjustBulkIn, CostAdjustBulkOut, CostAdjustLoadAllIn, CostAdjustLoadAllOut, CostAdjustLoadLab, CostAdjustRow,
    CostAdjustSaveIn, CostAdjustTable,
)
from app.accounts.overseas.services.aggregate import extra_row_months, pl_rows, to_17
from app.accounts.overseas.services.entries import entry_months_bulk, plan_entry_months_bulk
from app.shared.models.plan import ManagementPlanEntry
from app.accounts.overseas.services.extra_rows import check_version_type
from app.accounts.overseas.services.labs import ACCOUNT_KEY, lab_views, summable_pks
from app.accounts.overseas.services.scenario_lock import check_final_changeable, check_scenario_writable
from app.db.session import INCLUDE_SCENARIOS
from app.shared.core.periods import ym_month, ym_year
from app.shared.models.common import (
    SCENARIO_ORIGIN, SCENARIO_ORIGIN_NAME, CostAdjustment, CostEntry, CostEntryDetail, CostScenario, is_scenario_code,
)

ALL = "ALL"
TOTAL = "TOTAL"


def _any(stmt):
    """세션의 "원본만" 조건을 뗀다 — 시나리오(SV01 …)의 행도 읽고 쓴다. scenario_code는 호출부가 직접 건다."""
    return stmt.execution_options(**{INCLUDE_SCENARIOS: True})


def _check_code(code: str) -> str:
    """시나리오 코드 모양(ORG · SV01 ~ SV99)인가."""
    if not is_scenario_code(code):
        raise HTTPException(status_code=400, detail=f"시나리오 코드가 올바르지 않습니다: {code}")
    return code


def _check_adjust_code(code: str) -> str:
    """조정을 넣을 시나리오 코드 — 원본(ORG)이면 400. 원본에는 조정을 넣지 않는다(시나리오를 만들어 넣는다)."""
    if _check_code(code) == SCENARIO_ORIGIN:
        raise HTTPException(status_code=400, detail="원본에는 조정을 넣을 수 없습니다. 시나리오를 만들어 그 시나리오에 넣으세요.")
    return code


def _check_months(yyyymm: int, version_type: str, cells: dict, label: str = "조정") -> None:
    """실적 달에 값(None · 0이 아닌)이 있으면 400 — 조정은 전망 달에만 넣는다. cells: 행 키 → 12칸 또는 {월(0~11): 값}."""
    ok = set(forecast_months(yyyymm, version_type))
    for vals in cells.values():
        items = vals.items() if isinstance(vals, dict) else enumerate(vals)
        for m, v in items:
            if int(m) not in ok and v not in (None, 0):
                rng = f"{min(ok) + 1}~12월" if ok else "없음"
                raise HTTPException(
                    status_code=400,
                    detail=f"실적이 들어온 달({int(m) + 1}월)에는 {label}을 넣을 수 없습니다 — 전망 달({rng})에만 넣습니다.",
                )


def _adjustable(key: str) -> bool:
    """조정을 넣을 수 있는 고정 계정인가 — 입력 계정과 인력(소계 · 비율 제외: 둘은 다른 줄에서 계산된다)."""
    return key in CATEGORY_LABELS and key not in GROUP_CALC and key != "pct"


def _scope(db: Session, pk: str, yyyymm: int) -> tuple[list[str], list[str], bool]:
    """(원본을 읽을 pk들, 조정을 읽을 pk들, 조정을 넣을 수 있는 범위인가)."""
    if pk == ALL:
        pks = summable_pks(db, yyyymm)
        return pks, pks, False
    lab = db.scalar(select(OverseasLab).where(OverseasLab.pk == pk))
    if lab is not None:
        return [pk], [pk], (lab.part_code or "").upper() != TOTAL
    parts = [
        p for p, part in db.execute(select(OverseasLab.pk, OverseasLab.part_code).where(OverseasLab.lab_code == pk))
        if (part or "").upper() != TOTAL
    ]
    if not parts:
        raise HTTPException(status_code=400, detail=f"알 수 없는 연구소 코드: {pk}")
    return parts, parts, False


def _entries(db: Session, yyyymm: int, version_type: str, code: str, pks: list[str]) -> list[CostEntry]:
    if not pks:
        return []
    return list(
        db.scalars(
            _any(
                select(CostEntry).where(
                    CostEntry.account_key == ACCOUNT_KEY, CostEntry.yyyymm == yyyymm, CostEntry.version_type == version_type,
                    CostEntry.scenario_code == code, CostEntry.scope_code.in_(pks), CostEntry.is_derived.is_(False),
                ).order_by(CostEntry.id)
            )
        )
    )


def custom_labels(db: Session, yyyymm: int, version_type: str, code: str, pk: str) -> dict[str, str]:
    """그 범위 추가 행의 행 키(category_code) → 이름."""
    return {e.category_code: e.label for e in _entries(db, yyyymm, version_type, code, [pk]) if e.label is not None}


def _periods(db: Session, entries: list[CostEntry]) -> dict[int, list[float | None]]:
    """엔트리별 연구소가 파일에 적어 보낸 [1Q,2Q,3Q,4Q,연간](없는 칸 None) — 원본 분기 · 연간 칸."""
    out: dict[int, list[float | None]] = {}
    if not entries:
        return out
    year_by_id = {e.id: ym_year(e.yyyymm) for e in entries}
    for r in db.scalars(
        select(CostEntryDetail).where(
            CostEntryDetail.cost_entry_id.in_(list(year_by_id)),
            CostEntryDetail.period_type.in_(("QUARTER", "YEAR")),
            CostEntryDetail.col_name == "",
        )
    ):
        if r.year == year_by_id[r.cost_entry_id]:
            out.setdefault(r.cost_entry_id, [None] * 5)[r.period - 1 if r.period_type == "QUARTER" else 4] = float(r.amount)
    return out


NO_ANCHOR = "__none__"  # 추가 행 '합산 제외(표시만)' — 화면 OV_NO_ANCHOR와 같은 값


def _place_custom(rows: list[CostAdjustRow], anchors: dict[str, str | None]) -> list[CostAdjustRow]:
    """추가 행을 화면 비용 표와 같은 자리에 세운다(엑셀로 받기가 이 순서를 그대로 쓴다).

    자리 = 그 행의 anchor 계정 줄 바로 아래. anchor가 소계면 그 소계의 마지막 직속 하위 줄 아래, 들여쓰기는 한 단
    더. anchor가 없거나 붙일 수 없는 줄(인력 · 비율 · 개발비(B))이면 기타경비(misc) 아래. '합산 제외'는 개발비
    표의 끝(참고 계정 IT 관련 비용 · 외주용역비 앞)."""
    fixed = [r for r in rows if r.key.startswith("k:")]
    custom = [r for r in rows if not r.key.startswith("k:")]
    if not custom:
        return rows
    level = {r.key[2:]: r.level for r in fixed}
    order = [r.key[2:] for r in fixed]
    tree: set[str] = set()

    def walk(k: str) -> None:
        if k not in tree:
            tree.add(k)
            for c in GROUP_CALC.get(k, []):
                walk(c)

    walk("tot")
    memo_at = next((i for i, k in enumerate(order) if k not in tree and k != "hc"), len(order))
    after: dict[int, list[CostAdjustRow]] = {}
    for r in custom:
        a = anchors.get(r.key)
        if a == NO_ANCHOR:
            i, lv = memo_at - 1, 0
        else:
            if a not in level or a in ("hc", "pct", "B"):
                a = "misc"
            i = order.index(a) if a in order else len(order) - 1
            kids = [order.index(c) for c in GROUP_CALC.get(a, []) if c in order]
            if kids:
                i = max([i] + kids)
            lv = min(level.get(a, 0) + (1 if a in GROUP_CALC else 0), 3)
        r.level = lv
        after.setdefault(i, []).append(r)
    out: list[CostAdjustRow] = []
    for i, r in enumerate(fixed):
        out.append(r)
        out += after.get(i, [])
    return out


def _pad(a: list[float | None], n: int) -> list[float | None]:
    return list(a) + [None] * (n - len(a))


def _add(a: list[float | None], b: list[float | None]) -> list[float | None]:
    """미등록(None)을 지키며 더한다 — 둘 다 None이면 None. 길이가 다르면(다년치) 긴 쪽에 맞춘다."""
    n = max(len(a), len(b))
    return [None if x is None and y is None else (x or 0.0) + (y or 0.0) for x, y in zip(_pad(a, n), _pad(b, n))]


class _Rows:
    """한 범위의 고정 계정(cat → 월 값)과 추가 행(행 키 → 이름 · 자리 · 월 값)을 모은다. 월 값은 12의 배수 —
    다음 연도치까지 올라온 자료(24 · 36개월)는 그대로 길게 둔다(화면은 연도 토글로 한 해씩 본다)."""

    def __init__(self) -> None:
        self.cats: dict[str, list[float | None]] = {}
        self.custom: dict[str, dict] = {}

    def put(self, e, months: list[float | None], key_by_label: bool) -> None:
        m = list(months) if months else [None] * 12
        if e.label is None:
            self.cats[e.category_code] = _add(self.cats.get(e.category_code, []), m)
            return
        # 여러 연구소를 합친 표(총계 · 전체)는 추가 행을 **이름**으로 묶는다 — 화면 ovCustRowsAgg와 같은 기준.
        k = e.label if key_by_label else e.category_code
        row = self.custom.setdefault(k, {"label": e.label, "label_en": e.label_en or "", "anchor": e.anchor_key, "v": []})
        row["v"] = _add(row["v"], m)

    def width(self) -> int:
        n = max([len(v) for v in self.cats.values()] + [len(r["v"]) for r in self.custom.values()] + [12])
        return -(-n // 12) * 12


def _load(db: Session, entries: list, values: str, key_by_label: bool, plan: bool = False) -> _Rows:
    out = _Rows()
    if plan:
        months = plan_entry_months_bulk(db, [e.id for e in entries]) if values == "orig" else {}
    else:
        months = entry_months_bulk(db, entries, values)
    for e in entries:
        out.put(e, months.get(e.id) or [None] * 12, key_by_label)
    return out


def _table17(rows: _Rows, y: int) -> dict[str, list[float | None]]:
    """y년차 한 해의 행 키 → 17칸. 고정 계정은 집계와 같은 pl_rows(소계 · 인력 평균 · 비율), 추가 행은 to_17."""
    sl = lambda v: _pad(v, (y + 1) * 12)[y * 12:(y + 1) * 12]  # noqa: E731
    cats = {k: sl(v) for k, v in rows.cats.items()}
    extras = extra_row_months(
        [SimpleNamespace(lab_pk="V", anchor_key=r["anchor"], v=[x or 0.0 for x in sl(r["v"])]) for r in rows.custom.values()]
    )
    # 추가 행은 표에서 자기 줄로 따로 보이므로, 그 행이 붙은 **입력 계정 줄**(기타경비 등)에는 더하지 않는다 —
    # 더하면 그 줄의 원본 입력칸(연구소가 올린 값)과 최종이 조정 없이도 어긋난다. 소계 · 비율 줄은 추가 행을
    # 포함한다(집계와 같은 합).
    with_x = {r["key"]: r["values"] for r in pl_rows(["V"], {"V": cats}, extras, "usd", None)}
    bare = {r["key"]: r["values"] for r in pl_rows(["V"], {"V": cats}, {}, "usd", None)}
    out = {"k:" + k: (v if k in GROUP_CALC or k == "pct" else bare[k]) for k, v in with_x.items()}
    for k, r in rows.custom.items():
        out["x:" + k] = to_17(sl(r["v"]))
    return out


def _tableN(rows: _Rows, years: int) -> dict[str, list[float | None]]:
    """행 키 → 17 × 연도 칸(1년차 17칸, 2년차 17칸 …) — 화면은 고른 해의 17칸(연도 × 17 자리)을 읽는다."""
    out: dict[str, list[float | None]] = {}
    for y in range(years):
        for k, v in _table17(rows, y).items():
            out.setdefault(k, [None] * (17 * y)).extend(v)
    for k in out:
        out[k] = _pad(out[k], 17 * years)
    return out


def _plan_entries(db: Session, year: int, version_code: str, pks: list[str]) -> list:
    if not pks:
        return []
    return list(
        db.scalars(
            select(ManagementPlanEntry).where(
                ManagementPlanEntry.account_key == ACCOUNT_KEY, ManagementPlanEntry.year == year,
                ManagementPlanEntry.version_code == version_code, ManagementPlanEntry.scope_code.in_(pks),
            ).order_by(ManagementPlanEntry.id)
        )
    )


def _apply_pending(orig: _Rows, adj: _Rows, p_adj: dict, p_fin: dict, p_orig: dict | None = None) -> None:
    """아직 저장하지 않은 고침(미리보기)을 얹는다. 원본 고침은 다음 해 달(12~)까지, 조정 · 최종 고침은 1년차 월(0~11)만.
    순서: 원본 → 조정 → 최종.
    원본을 고친 칸은 원본을 그 값으로(최종 = 새 원본 + 조정), 조정을 고친 칸은 그 값 그대로, **최종을 고친 칸은
    조정을 역산한다(조정 = 최종 − 원본)** — 최종을 고쳐도 원본은 그대로다. 조정 값 None은 "조정 없음"."""
    for key, cells in (p_orig or {}).items():
        kind, k = key[:2], key[2:]
        if kind == "k:":
            # 소계 줄의 원본은 연구소가 그 줄에 적어 보낸 값이다 — 합계에는 쓰지 않고(소계는 하위 합) 불일치
            # 표시(mismatch)에만 쓴다. 비율 줄은 받지 않는다.
            if k == "pct":
                continue
            row = orig.cats.setdefault(k, [None] * 12)
        else:
            r = orig.custom.get(k)
            if r is None:
                continue
            row = r["v"]
        for m, v in cells.items():
            m = int(m)
            if m < 0:
                continue
            while len(row) < -(-(m + 1) // 12) * 12:
                row.append(None)
            row[m] = None if v is None else float(v)
        while len(row) < 12:
            row.append(None)

    def slot(key: str) -> tuple[list[float | None] | None, list[float | None] | None]:
        kind, k = key[:2], key[2:]
        if kind == "k:":
            o = orig.cats.get(k)
            if k not in adj.cats:
                adj.cats[k] = [None] * 12
            return o, adj.cats[k]
        r = orig.custom.get(k)
        if r is None:
            return None, None
        a = adj.custom.setdefault(k, {"label": r["label"], "anchor": r["anchor"], "v": [None] * 12})
        return r["v"], a["v"]

    for src, is_final in ((p_adj, False), (p_fin, True)):
        for key, cells in src.items():
            if key.startswith("k:") and not _adjustable(key[2:]):
                raise HTTPException(status_code=400, detail=f"조정할 수 없는 줄입니다(소계 · 비율): {key[2:]}")
            o, a = slot(key)
            if a is None:
                continue
            while len(a) < 12:
                a.append(None)
            for m, v in cells.items():
                m = int(m)
                if not 0 <= m < 12:
                    continue
                if is_final:
                    ov = (o[m] if o and m < len(o) else None) or 0.0
                    a[m] = None if v is None else (float(v) - ov) or None
                else:
                    a[m] = None if v in (None, 0) else float(v)


def adjust_table(
    db: Session, yyyymm: int, version_type: str, scenario_code: str, pk: str, version_code: str | None = None,
    pending_adjust: dict[str, dict[int, float | None]] | None = None,
    pending_final: dict[str, dict[int, float | None]] | None = None,
    pending_orig: dict[str, dict[int, float | None]] | None = None,
    pending_per: dict[str, dict[int, float | None]] | None = None,
) -> CostAdjustTable:
    """한 범위의 편성표 — 원본 · 조정 · 최종(17칸 × 연도)과 조정 칸이 쓰는 1년차 월 값(12칸).

    비용 표의 **모든 계산 칸**(소계 · 분기 · 연간 · 비율 · 2년차 이후 열)은 이 값을 그린다 — 화면은 더하지 않는다.
    경영계획(version_type="plan", version_code)도 같은 표를 준다(조정은 없어서 최종 = 원본).
    소계 줄은 연구소가 그 줄에 적어 보낸 값과 하위 합이 다르면 mismatch로 알려 준다(화면이 빨갛게 칠한다)."""
    plan = version_type == "plan"
    if plan:
        if not version_code:
            raise HTTPException(status_code=400, detail="경영계획은 version_code(차수 P00 …)가 필요합니다.")
        code = SCENARIO_ORIGIN
    else:
        check_version_type(version_type)
        code = _check_code(scenario_code)
    src_pks, adj_pks, editable = _scope(db, pk, yyyymm)
    editable = editable and not plan
    # 조정 칸을 고칠 수 있는가 — 시나리오만(원본은 조정이 없다). 원본 칸 고침(pending_orig)은 원본에서도 미리본다.
    adj_ok = editable and code != SCENARIO_ORIGIN
    multi = len(adj_pks) > 1 or pk == ALL
    load_e = (lambda pks: _plan_entries(db, ym_year(yyyymm), version_code, pks)) if plan else (
        lambda pks: _entries(db, yyyymm, version_type, code, pks)
    )
    # 총계 탭: 합계 시트가 올라와 있으면 원본은 그 시트다(화면 ovCostView의 totStored와 같은 규칙).
    if pk != ALL and not db.scalar(select(OverseasLab.id).where(OverseasLab.pk == pk)):
        tot_pk = f"{pk}:{TOTAL}"
        if load_e([tot_pk]):
            src_pks = [tot_pk]
    key_by_label = multi
    src_e = load_e(src_pks)
    adj_e = [] if plan else (src_e if adj_pks == src_pks else load_e(adj_pks))
    orig = _load(db, src_e, "orig", key_by_label, plan)
    adj = _load(db, adj_e, "adjust", key_by_label) if not plan else _Rows()
    if (pending_adjust or pending_final) and not adj_ok and editable:
        raise HTTPException(status_code=400, detail="원본에는 조정을 넣을 수 없습니다. 시나리오를 만들어 그 시나리오에 넣으세요.")
    if adj_ok:
        _check_months(yyyymm, version_type, pending_adjust or {})
        _check_months(yyyymm, version_type, pending_final or {}, "최종 고침")
    if (pending_adjust or pending_final or pending_orig) and editable:
        _apply_pending(orig, adj, pending_adjust or {}, pending_final or {}, pending_orig or {})

    # 최종 월 값 = 원본 + 조정(계정마다). 조정이 없는 칸은 원본 그대로, 원본이 없는 달에 조정만 있으면 0 + 조정. 합계 시트를 원본으로 쓰면 조정은 파트들의 합이다.
    fin = _Rows()
    for cat, m in orig.cats.items():
        fin.cats[cat] = _add(m, adj.cats.get(cat, []))
    for k, r in orig.custom.items():
        fin.custom[k] = {**r, "v": _add(r["v"], (adj.custom.get(k) or {}).get("v", []))}
    years = max(orig.width(), adj.width()) // 12
    oN, aN, fN = _tableN(orig, years), _tableN(adj, years), _tableN(fin, years)

    # 연구소 한 곳(또는 합계 시트)을 볼 때는 연구소가 파일에 적어 보낸 1Q~4Q · 연간이 원본 칸이다(1년차만 —
    # 저장된 분기 · 연간은 1년차 것뿐). 소계 줄은 덮지 않는다. 그 칸의 최종은 그 값 + 조정(분기 · 연간 합)이다.
    mismatch: dict[str, dict[int, float]] = {}
    per_by_key: dict[str, list | None] = {}
    if len(src_pks) == 1 and not plan:
        per = _periods(db, src_e)
        per_by_key = {
            (("k:" + e.category_code) if e.label is None else ("x:" + (e.label if key_by_label else e.category_code))): per.get(e.id)
            for e in src_e
        }
        # 저장하지 않은 파일 분기 · 연간 칸(방금 반영한 업로드 등) — 칸 자리(0~4) → 값(None = 파일 칸 없음, 월 합으로)
        if editable:
            for k, cells in (pending_per or {}).items():
                p = list(per_by_key.get(k) or [None] * 5)
                for q, v in cells.items():
                    if 0 <= int(q) < 5:
                        p[int(q)] = None if v is None else float(v)
                per_by_key[k] = p
        for k, p in per_by_key.items():
            if k not in fN:
                continue
            cat = k[2:]
            if k.startswith("k:") and (cat in GROUP_CALC or cat == "pct"):
                # 소계 줄: 연구소가 적어 보낸 17칸(월 · 분기 · 연간) vs 하위 합 — 0.5 미만 차이는 넘긴다(저장 단위
                # $라 K$ 양식에서 온 값은 반올림 꼬리가 남는다).
                rep = _pad(orig.cats.get(cat, []), 12)[:12] + (p or [None] * 5)
                bad = {
                    i: rep[i] for i in range(17)
                    if rep[i] is not None and oN[k][i] is not None and abs(rep[i] - oN[k][i]) >= 0.5
                }
                if bad:
                    mismatch[k] = bad
                continue
            # 평균 계정(인력 등)은 파일 값을 쓰지 않고 월 평균으로 둔다 — 파일 분기 칸에 월 합을 적어 보내는 연구소가 있다.
            if not p or (k.startswith("k:") and cat in cost_groups.PERIOD_AVG):
                continue
            for q in range(5):
                if p[q] is not None:
                    oN[k][12 + q] = p[q]
                    fN[k][12 + q] = p[q] + (aN[k][12 + q] or 0.0)

    # 줄 이름(영문) · 들여쓰기 — 엑셀로 받기가 쓴다. 고정 계정은 집계표(pl_rows)의 것, 추가 행은 그 행의 것.
    meta = {"k:" + r["key"]: (r["label_en"], r["level"]) for r in pl_rows(["V"], {"V": {}}, {}, "usd", None)}
    meta |= {"x:" + k: (r.get("label_en", ""), 2) for k, r in orig.custom.items()}
    orig12 = {("k:" + c): m for c, m in orig.cats.items()} | {("x:" + k): r["v"] for k, r in orig.custom.items()}
    adj12 = {("k:" + c): m for c, m in adj.cats.items()} | {("x:" + k): r["v"] for k, r in adj.custom.items()}
    blank = [None] * (17 * years)
    rows: list[CostAdjustRow] = []
    for k in list(oN) + [x for x in fN if x not in oN]:
        is_fixed = k.startswith("k:")
        cat = k[2:]
        no_adj = plan or (is_fixed and cat == "pct")
        rows.append(
            CostAdjustRow(
                key=k,
                label=CATEGORY_LABELS.get(cat, cat) if is_fixed else orig.custom[cat]["label"] if cat in orig.custom else cat,
                label_en=meta.get(k, ("", 0))[0], level=meta.get(k, ("", 0))[1],
                adjustable=adj_ok and ((is_fixed and _adjustable(cat)) or not is_fixed),
                orig=oN.get(k) or blank,
                # 비율 · 경영계획에는 조정이 없다 — 빈칸으로 보낸다(0이 아니다).
                adjust=blank if no_adj else (aN.get(k) or blank),
                final=fN.get(k) or blank,
                orig12=_pad(orig12.get(k) or [], 12 * years)[: 12 * years],
                adjust12=_pad(adj12.get(k) or [], 12)[:12],
                mismatch=mismatch.get(k, {}),
                per=list(per_by_key.get(k) or [None] * 5),
            )
        )
    rows = _place_custom(rows, {"x:" + k: r["anchor"] for k, r in orig.custom.items()})
    return CostAdjustTable(
        yyyymm=yyyymm, version_type=version_type, scenario_code=code, pk=pk, editable=editable, years=years,
        months=[m + 1 for m in forecast_months(yyyymm, version_type)] if adj_ok else [],
        n_adjusted=sum(1 for r in rows if r.adjustable for v in r.adjust12 if v),
        rows=rows,
    )


def _new_header(db: Session, yyyymm: int, version_type: str, code: str, pk: str, cat: str) -> CostEntry:
    """그 시나리오에 고정 계정 줄(헤더)을 만든다 — 원본 금액 없이(원본 0). 시나리오가 cost_scenarios에 있어야 한다(FK)."""
    if db.get(CostScenario, (ACCOUNT_KEY, yyyymm, version_type, code)) is None:
        raise HTTPException(status_code=400, detail=f"없는 시나리오입니다: {code}")
    e = CostEntry(account_key=ACCOUNT_KEY, scope_code=pk, yyyymm=yyyymm, version_type=version_type, scenario_code=code, category_code=cat)
    db.add(e)
    db.flush()
    return e


def _write_adjust(
    db: Session, yyyymm: int, version_type: str, code: str, pk: str, cells: dict[str, list[float | None]],
    skip_missing_custom: bool = False,
) -> int:
    """cells(행 키 → 12칸)로 그 연구소(파트)의 조정을 바꾼다 — 커밋은 부르는 쪽이 한다. 돌려주는 값은 그 시나리오에
    없는 추가 행이라 건너뛴 줄 수(skip_missing_custom일 때만 건너뛰고, 아니면 400)."""
    _check_months(yyyymm, version_type, cells)
    entries = {
        ("k:" + e.category_code if e.label is None else "x:" + e.category_code): e
        for e in _entries(db, yyyymm, version_type, code, [pk])
    }
    year = ym_year(yyyymm)
    cats: list[str] = []
    rows: list[dict] = []
    skipped = 0
    for key, vals in cells.items():
        if len(vals) != 12:
            raise HTTPException(status_code=400, detail=f"월 값은 12칸이어야 합니다: {key}")
        if key.startswith("k:") and not _adjustable(key[2:]):
            raise HTTPException(status_code=400, detail=f"조정할 수 없는 줄입니다(소계 · 비율): {key[2:]}")
        e = entries.get(key)
        if e is None:
            if all(v in (None, 0) for v in vals):
                continue
            if not key.startswith("k:"):
                if skip_missing_custom:
                    skipped += 1
                    continue
                raise HTTPException(status_code=400, detail=f"이 시나리오에 없는 추가 행입니다: {key[2:]}")
            e = _new_header(db, yyyymm, version_type, code, pk, key[2:])
        cats.append(e.category_code)
        rows += [
            {
                "account_key": ACCOUNT_KEY, "scope_code": pk, "category_code": e.category_code,
                "yyyymm": yyyymm, "version_type": version_type, "scenario_code": code,
                "year": year, "month": m, "amount": float(v),
            }
            for m, v in enumerate(vals, start=1)
            if v not in (None, 0)
        ]
    if cats:
        db.execute(
            delete(CostAdjustment).where(
                CostAdjustment.account_key == ACCOUNT_KEY, CostAdjustment.scope_code == pk,
                CostAdjustment.yyyymm == yyyymm, CostAdjustment.version_type == version_type,
                CostAdjustment.scenario_code == code, CostAdjustment.year == year,
                CostAdjustment.category_code.in_(cats),
            )
        )
    if rows:
        db.execute(insert(CostAdjustment), rows)
    return skipped


def save_adjust(db: Session, body: CostAdjustSaveIn) -> CostAdjustTable:
    """조정 저장 — cells(행 키 → 12칸)로 그 연구소(파트)의 조정을 바꾼다(cost_adjustments).

    보낸 행은 12칸 전체를 바꾼다(빈칸 · 0 = 조정 없음 → 행을 지운다). 안 보낸 행은 그대로 둔다. 원본이 없는
    달에도 넣을 수 있다(그 달 최종 = 0 + 조정). 그 시나리오에 줄(헤더)이 없는 고정 계정은 줄을 만들어 넣는다 —
    시나리오를 만든 뒤에 처음 올라온 연구소도 그 시나리오에서 원본 0 + 조정으로 값을 넣을 수 있어야 한다.
    추가 행(x:)은 이름이 있어야 하는 줄이라 그 시나리오에 없으면 넣지 않는다."""
    version_type = check_version_type(body.version_type)
    code = _check_adjust_code(body.scenario_code)
    check_scenario_writable(db, body.yyyymm, version_type, code)
    _, _, editable = _scope(db, body.pk, body.yyyymm)
    if not editable:
        raise HTTPException(status_code=400, detail="조정은 연구소(파트) 한 곳을 골랐을 때만 넣을 수 있습니다.")
    _write_adjust(db, body.yyyymm, version_type, code, body.pk, body.cells)
    db.commit()
    return adjust_table(db, body.yyyymm, version_type, code, body.pk)


def bulk_adjust(db: Session, body: CostAdjustBulkIn) -> CostAdjustBulkOut:
    """[값 일괄 수정] — 고른 계정 × 고른 월의 **최종이 value만큼 바뀌도록** 조정 칸을 다시 계산한다(저장 안 함).

    최종 = 원본 + 조정이라 조정에 d를 더한다. d는 mode=amt면 value($), pct면 그 칸 원본 × value%
    (원본이 없는 칸은 0이라 건너뛴다). 표에서 고쳐 놓고 저장 안 한 조정(adjust) 위에 얹는다. 하위 계정과 추가 행만 받는다 —
    소계 · 비율은 하위 합에서 나오는 값이고, 인력은 단위(명)가 금액과 달라 같은 값을 더할 수 없다."""
    if not body.keys or not body.months:
        raise HTTPException(status_code=400, detail="계정과 월을 하나 이상 골라 주세요.")
    if any(not 0 <= m < 12 for m in body.months):
        raise HTTPException(status_code=400, detail="월은 0~11(1~12월)이어야 합니다.")
    _check_adjust_code(body.scenario_code)
    check_scenario_writable(db, body.yyyymm, body.version_type, body.scenario_code)
    _check_months(body.yyyymm, body.version_type, {"월": {m: 1 for m in body.months}})
    t = adjust_table(db, body.yyyymm, body.version_type, body.scenario_code, body.pk, pending_adjust=body.adjust)
    if not t.editable:
        raise HTTPException(status_code=400, detail="조정은 연구소(파트) 한 곳을 골랐을 때만 넣을 수 있습니다.")
    rows = {r.key: r for r in t.rows}
    cells: dict[str, list[float | None]] = {}
    n = 0
    for key in dict.fromkeys(body.keys):
        r = rows.get(key)
        if r is None:
            raise HTTPException(status_code=400, detail=f"이 연구소에 없는 줄입니다: {key[2:]}")
        if key == "k:hc" or not r.adjustable:
            raise HTTPException(status_code=400, detail=f"일괄 수정할 수 없는 줄입니다(소계 · 비율 · 인력): {r.label}")
        a = list(r.adjust12)
        for m in sorted(set(body.months)):
            d = body.value if body.mode == "amt" else (r.orig12[m] or 0.0) * body.value / 100
            if not d:
                continue
            a[m] = round((a[m] or 0.0) + d, 6) or None
            n += 1
        cells[key] = a
    return CostAdjustBulkOut(cells=cells, n=n)


# ---------- 최종 시나리오(cost_scenarios.is_final) — 달(속보/실적)마다 하나 ----------
def final_month(db: Session, yyyymm: int, version_type: str, account_key: str = ACCOUNT_KEY) -> str:
    """그 달(속보/실적)의 최종 시나리오 코드. 그 달 시나리오 줄이 없으면(값이 아직 없음) 원본(ORG)."""
    return db.scalar(
        select(CostScenario.scenario_code).where(
            CostScenario.account_key == account_key, CostScenario.yyyymm == yyyymm,
            CostScenario.version_type == version_type, CostScenario.is_final.is_(True),
        )
    ) or SCENARIO_ORIGIN


def final_map(db: Session, yyyymm: int, version_type: str, account_key: str = ACCOUNT_KEY) -> dict[str, str]:
    """그 달 최종 시나리오에 행이 있는 연구소(범위) → 최종 시나리오 코드. 최종 시나리오에 행이 없는 연구소는 여기 없다
    (그 시나리오에서 값 0 — final_missing)."""
    code = final_month(db, yyyymm, version_type, account_key)
    return {
        scope: code
        for scope in db.scalars(
            _any(
                select(CostEntry.scope_code).where(
                    CostEntry.account_key == account_key, CostEntry.yyyymm == yyyymm,
                    CostEntry.version_type == version_type, CostEntry.scenario_code == code,
                ).distinct()
            )
        )
    }


def final_missing(db: Session, yyyymm: int, version_type: str, account_key: str = ACCOUNT_KEY) -> list[str]:
    """그 달에 값(행)은 있는데 최종 시나리오에는 행이 없는 연구소(범위) — 그 시나리오에서 0이다."""
    have = set(final_map(db, yyyymm, version_type, account_key))
    scopes = db.scalars(
        _any(select(CostEntry.scope_code).where(
            CostEntry.account_key == account_key, CostEntry.yyyymm == yyyymm, CostEntry.version_type == version_type,
        ).distinct())
    )
    return sorted(s for s in scopes if s not in have)


def final_code(db: Session, yyyymm: int, version_type: str, scope_code: str, account_key: str = ACCOUNT_KEY) -> str:
    """그 연구소(파트)가 최종 시나리오에 행이 있으면 그 코드, 없으면 원본(ORG)."""
    return final_map(db, yyyymm, version_type, account_key).get(scope_code, SCENARIO_ORIGIN)


def set_final(db: Session, yyyymm: int, version_type: str, scenario_code: str, account_key: str = ACCOUNT_KEY) -> str:
    """그 달(속보/실적)의 최종 시나리오를 scenario_code로 — cost_scenarios의 is_final만 바꾼다(그 달 **모든 연구소**의
    비용 · 증감분석 · 외주용역 행이 시나리오를 따라 같이 옮겨 간다). 원본(ORG)으로 되돌리는 것도 같은 길.

    그 시나리오에 행이 없는 연구소는 그 시나리오에서 값이 0이다 — 원본으로 대신 읽지 않는다. 그 연구소는 그 시나리오에서
    조정값을 넣는다(원본 0 + 조정, save_adjust가 줄을 만든다)."""
    check_version_type(version_type)
    code = _check_code(scenario_code)
    check_final_changeable(db, yyyymm, version_type)
    month = (CostScenario.account_key == account_key, CostScenario.yyyymm == yyyymm, CostScenario.version_type == version_type)
    if db.get(CostScenario, (account_key, yyyymm, version_type, code)) is None:
        raise HTTPException(status_code=400, detail=f"없는 시나리오입니다: {yyyymm} {code}")
    if not db.scalar(
        _any(select(CostEntry.id).where(
            CostEntry.account_key == account_key, CostEntry.yyyymm == yyyymm, CostEntry.version_type == version_type,
            CostEntry.scenario_code == code,
        ).limit(1))
    ):
        raise HTTPException(status_code=400, detail="이 시나리오에 값이 있는 연구소가 없습니다.")
    # 두 번에 나눈다 — 최종은 달마다 하나(uq_cost_scenarios_final)라 한 문장으로 바꾸면 중간에 둘이 될 수 있다.
    db.execute(update(CostScenario).where(*month, CostScenario.is_final.is_(True)).values(is_final=False))
    db.execute(update(CostScenario).where(*month, CostScenario.scenario_code == code).values(is_final=True))
    db.commit()
    return final_month(db, yyyymm, version_type, account_key)


# ---------- [조정 불러오기] ----------
def _source_of(yyyymm: int, version_type: str) -> tuple[int, str]:
    """불러올 곳의 기본값 — 속보 M은 실적 M-1, 실적 M은 속보 M(전실행과 같은 규칙). 화면에서 다른 버전을 고를 수 있다."""
    if version_type == "actual":
        return yyyymm, "forecast"
    y, m = ym_year(yyyymm), ym_month(yyyymm) - 1
    if m < 1:
        y, m = y - 1, 12
    return y * 100 + m, "actual"


def forecast_months(yyyymm: int, version_type: str) -> list[int]:
    """조정을 넣는 달(0~11) — 전망 달만. 속보 M은 1~M-1월이 실적이라 M~12월, 실적 M은 1~M월이 실적이라 M+1~12월
    (12월 실적이면 없음). 실적이 들어온 달은 조정하지 않는다 — 저장 · 미리보기 · 일괄 수정 · 불러오기가 다 이 달만 쓴다."""
    m = ym_month(yyyymm)
    return list(range(m - 1 if version_type == "forecast" else m, 12))


def _adjust_map(db: Session, yyyymm: int, version_type: str, code: str, pks: list[str] | None = None) -> dict[str, dict[str, list[float | None]]]:
    """저장된 조정 — pk → 행 키 → 1~12월(조정 없는 달 None)."""
    q = select(CostAdjustment).where(
        CostAdjustment.account_key == ACCOUNT_KEY, CostAdjustment.yyyymm == yyyymm,
        CostAdjustment.version_type == version_type, CostAdjustment.scenario_code == code,
        CostAdjustment.year == ym_year(yyyymm),
    )
    if pks is not None:
        q = q.where(CostAdjustment.scope_code.in_(pks))
    out: dict[str, dict[str, list[float | None]]] = {}
    for a in db.scalars(q):
        key = ("k:" if a.category_code in CATEGORY_LABELS else "x:") + a.category_code
        out.setdefault(a.scope_code, {}).setdefault(key, [None] * 12)[a.month - 1] = float(a.amount)
    return out


def _ver_label(ym: int, ver: str) -> str:
    return f"{ym // 100 % 100:02d}.{ym % 100:02d} {'실적' if ver == 'actual' else '속보'}"


def _src(yyyymm: int, version_type: str, src_yyyymm: int | None, src_version_type: str | None) -> tuple[int, str]:
    """불러올 버전 — 화면이 고른 것(src_yyyymm · src_version_type), 안 골랐으면 기본값(_source_of)."""
    if src_yyyymm and src_version_type:
        return src_yyyymm, check_version_type(src_version_type)
    return _source_of(yyyymm, version_type)


def _source_versions(db: Session) -> list[tuple[int, str]]:
    """불러올 곳으로 고를 수 있는 버전(기준연월 · 속보/실적) — 값이 올라온 버전 전부, 최근 것부터."""
    return [
        (ym, ver)
        for ym, ver in db.execute(
            _any(
                select(CostEntry.yyyymm, CostEntry.version_type).where(CostEntry.account_key == ACCOUNT_KEY)
                .distinct().order_by(CostEntry.yyyymm.desc(), CostEntry.version_type)
            )
        )
    ]


def load_sources(
    db: Session, yyyymm: int, version_type: str, pk: str | None = None,
    src_yyyymm: int | None = None, src_version_type: str | None = None, scenario_code: str | None = None,
) -> dict:
    """[조정값 불러오기] 창 — 고를 수 있는 버전(versions: 값이 올라온 버전, 최근 것부터)과 고른 버전(기본은 속보 M ← 실적
    M-1, 실적 M ← 속보 M)의 시나리오 목록 · 최종 시나리오 · 가져올 달(전망 달 — 자동, 고르지 않는다).
    목록 맨 앞은 원본(origin=True — 조정이 없어 고를 수 없다)이고, 시나리오마다 가져올 달의 조정 칸 수(n: 그 연구소,
    n_all: 모든 연구소), 조정이 있는 연구소 수(labs), 만든 날(created)을 준다. 지금 넣고 있는 시나리오 자신은 뺀다."""
    check_version_type(version_type)
    from app.accounts.overseas.services.scenarios import list_scenarios  # 순환 import 피함

    src_ym, src_ver = _src(yyyymm, version_type, src_yyyymm, src_version_type)
    d_ym, d_ver = _source_of(yyyymm, version_type)
    # 원본은 조정이 없어 불러올 게 없다 — 시나리오(SV01 …)만 띄운다. 없으면 빈 목록(화면이 버튼을 막는다).
    items: list[dict] = [{"scenario_code": SCENARIO_ORIGIN, "scenario_name": SCENARIO_ORIGIN_NAME, "origin": True}]
    # 같은 버전을 고르면 지금 넣고 있는 시나리오(scenario_code) 자신은 뺀다 — 자기에게서 불러올 것은 없다.
    me = scenario_code if (src_ym, src_ver) == (yyyymm, version_type) else None
    items += [
        {"scenario_code": s.scenario_code, "scenario_name": s.scenario_name, "created": s.created_at.strftime("%Y.%m.%d")}
        for s in list_scenarios(db, src_ym, src_ver) if s.scenario_code != me
    ]
    months = forecast_months(yyyymm, version_type)
    count = lambda rows: sum(1 for v in rows.values() for m in months if v[m])  # noqa: E731
    for it in items:
        amap = {} if it.get("origin") else _adjust_map(db, src_ym, src_ver, it["scenario_code"])
        it["n"] = count(amap.get(pk, {})) if pk else 0
        it["n_all"] = sum(count(rows) for rows in amap.values())
        it["labs"] = sum(1 for rows in amap.values() if count(rows))
    versions = [{"yyyymm": ym, "version_type": ver, "label": _ver_label(ym, ver)} for ym, ver in _source_versions(db)]
    return {
        "yyyymm": src_ym, "version_type": src_ver, "label": _ver_label(src_ym, src_ver),
        "versions": versions, "default": {"yyyymm": d_ym, "version_type": d_ver, "label": _ver_label(d_ym, d_ver)},
        "final_code": final_month(db, src_ym, src_ver), "items": items,
        # 불러오기가 바꾸는 달(1~12) — 전망 달만
        "months": [m + 1 for m in forecast_months(yyyymm, version_type)],
    }


def load_adjust(
    db: Session, yyyymm: int, version_type: str, src_code: str, pk: str,
    src_yyyymm: int | None = None, src_version_type: str | None = None,
) -> dict:
    """[불러오기](이 연구소) — 고른 버전 · 시나리오의 그 연구소(파트) 조정값 중 **전망 달만**(forecast_months). 버전을
    안 고르면 기본값(_source_of). cells: 행 키 → 12칸(전망 달 밖은 None), months: 바꿀 달(1~12) — 모달은 그 달만
    바꾸고 나머지 달은 그대로 둔다. 저장은 모달의 [확인]."""
    check_version_type(version_type)
    _check_adjust_code(src_code)
    src_ym, src_ver = _src(yyyymm, version_type, src_yyyymm, src_version_type)
    months = forecast_months(yyyymm, version_type)
    src = _adjust_map(db, src_ym, src_ver, src_code, [pk]).get(pk, {})
    cells = {k: [v[m] if m in months else None for m in range(12)] for k, v in src.items()}
    # src: 그 시나리오의 1~12월 조정 그대로 — 미리보기가 가져오지 않는 달(실적 달)의 값도 지운 줄로 보여 준다
    return {"months": [m + 1 for m in months], "cells": {k: v for k, v in cells.items() if any(v)}, "src": src}


def load_adjust_all(db: Session, body: CostAdjustLoadAllIn) -> CostAdjustLoadAllOut:
    """[모든 연구소에 불러오기] — 모든 연구소(파트)의 전망 달 조정을 고른 시나리오(불러올 곳)의 그 연구소 값으로 바꾼다.
    전망 달 밖(실적 달)은 그대로다. 불러올 곳에 조정이 없는 연구소의 전망 달 조정은 비워진다(그 시나리오 값 그대로
    가져오는 것이라서). 그 시나리오에 없는 추가 행은 건너뛴다. dry_run이면 바뀔 칸만 세어 돌려준다(저장 안 함)."""
    version_type = check_version_type(body.version_type)
    code = _check_adjust_code(body.scenario_code)
    check_scenario_writable(db, body.yyyymm, version_type, code)
    src_code = _check_adjust_code(body.src_code)
    src_ym, src_ver = _src(body.yyyymm, version_type, body.src_yyyymm, body.src_version_type)
    months = forecast_months(body.yyyymm, version_type)
    labs = {
        lab.pk: lab.name
        for lab in lab_views(db, body.yyyymm)
        if (lab.part_code or "").upper() != TOTAL and lab.is_active
    }
    src = _adjust_map(db, src_ym, src_ver, src_code)
    cur = _adjust_map(db, body.yyyymm, version_type, code)
    out: list[CostAdjustLoadLab] = []
    skipped = 0
    for pk, name in labs.items():
        s_rows, c_rows = src.get(pk, {}), cur.get(pk, {})
        cells: dict[str, list[float | None]] = {}
        n = 0
        for key in set(s_rows) | set(c_rows):
            old = c_rows.get(key, [None] * 12)
            new = [(s_rows.get(key, [None] * 12)[m] if m in months else old[m]) for m in range(12)]
            ch = sum(1 for m in months if (old[m] or 0) != (new[m] or 0))
            if ch:
                cells[key] = new
                n += ch
        if not cells:
            continue
        if not body.dry_run:
            skipped += _write_adjust(db, body.yyyymm, version_type, code, pk, cells, skip_missing_custom=True)
        out.append(CostAdjustLoadLab(pk=pk, name=name, n=n))
    if not body.dry_run:
        db.commit()
    return CostAdjustLoadAllOut(
        months=[m + 1 for m in months], src_label=_ver_label(src_ym, src_ver), labs=out, n=sum(x.n for x in out), skipped=skipped,
    )
