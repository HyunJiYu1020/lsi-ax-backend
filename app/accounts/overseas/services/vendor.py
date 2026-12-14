"""외주용역 상세 저장 — 연구소×버전 단위 전체 교체(전용 API와 `PUT /overseas/state`가 같이 쓴다).

upsert가 아니라 전체 교체다 — 연구소가 뺀 행이 남지 않게. 보내지 않은 연구소·버전은 건드리지 않는다.
"""

from fastapi import HTTPException
from sqlalchemy import delete, insert, select
from sqlalchemy.orm import Session

from app.shared.core.plan_lock import plan_year_closed
from app.shared.core.periods import yyyymm as to_yyyymm
from app.accounts.overseas.services.reason_rows import resolve_row_keys
from app.accounts.overseas.services.versions import fx_specs, resolve_bases
from app.accounts.overseas.models import OverseasVendorRow, OverseasVendorRowDetail
from app.db.session import FINAL_VIEW
from app.shared.core.periods import PERIOD_IX, ym_month, ym_year
from app.accounts.overseas.schemas import (
    VendorByProjectResult,
    VendorFxCell,
    VendorProjectRow,
    VendorRow,
    VendorVarianceItem,
    VendorVarianceLab,
    VendorVarianceResult,
)
from app.accounts.overseas.services.fxcalc import rate_arrays
from app.accounts.overseas.services.labs import is_summable, lab_views
from app.accounts.overseas.services.variance import fx_amounts


def replace_vendor_rows(
    db: Session, basis_year: int, rows: list[VendorRow], known_lab_codes: set[str],
    default_yyyymm: int = 0,
) -> int:
    """rows에 등장하는 (연구소, 속보/실적/경영계획, 기준월, 경영계획 차수) 조합을 통째로 바꿔 넣는다. 바뀐 조합 수를 돌려준다.

    default_yyyymm은 행에 기준월이 없을 때 채울 값이다 — 둘 다 없으면 400.
    commit은 호출부가 한다(다른 쓰기와 한 트랜잭션으로 묶는다).
    """
    unknown = {r.lab_code for r in rows if r.lab_code not in known_lab_codes}
    if unknown:
        raise HTTPException(status_code=400, detail=f"알 수 없는 연구소 코드(외주용역): {sorted(unknown)}")

    key_of = resolve_row_keys(db, rows, default_yyyymm, "외주용역")
    # 마감된 연도의 경영계획 자리는 막지 않고 건너뛴다 — 화면이 모든 자리를 같이 다시 보낸다.
    rows = [r for r in rows if not (r.version_type == "plan" and plan_year_closed(key_of[id(r)][0] // 100))]

    # 교체 단위는 (연구소, version_type, 기준월, 경영계획 차수)다 — version_type을 빼면 같은 달 속보 · 실적이
    # 서로를 지우고, 차수를 빼면 다른 차수 행까지 지운다.
    # 같은 자료가 cur·prev 두 자리로 올 수 있어 키가 겹치면 뒤엣것만 남긴다(유니크 키 충돌 방지).
    rows = list({(r.lab_code, r.version_type, *key_of[id(r)], r.row_no): r for r in rows}.values())
    units = {(r.lab_code, r.version_type, *key_of[id(r)]) for r in rows}
    for lab_code, version_type, ym, code in units:
        db.execute(
            delete(OverseasVendorRow).where(
                OverseasVendorRow.lab_code == lab_code,
                OverseasVendorRow.version_type == version_type,
                OverseasVendorRow.yyyymm == ym,
                OverseasVendorRow.version_code == code,
            )
        )
    if not rows:
        return 0

    new_ids = (
        db.execute(
            insert(OverseasVendorRow).returning(OverseasVendorRow.id, sort_by_parameter_order=True),
            [
                {
                    "lab_code": r.lab_code, "version_type": r.version_type,
                    "yyyymm": key_of[id(r)][0], "version_code": key_of[id(r)][1],
                    "row_no": r.row_no, "category": r.category,
                    "project": r.project, "company": r.company, "description": r.description,
                    "source_file": r.source_file, "extra": r.extra,
                }
                for r in rows
            ],
        )
        .scalars()
        .all()
    )
    # 경영계획 행의 월 금액은 그 계획 연도의 것이다(다른 해 화면에서 보내도 계획 연도로 담는다).
    details = [
        {
            "vendor_row_id": new_id, "year": key_of[id(r)][0] // 100 if key_of[id(r)][1] else basis_year,
            "month": month, "amount": float(amount),
        }
        for new_id, r in zip(new_ids, rows)
        for month, amount in enumerate(r.m[:12], start=1)
    ]
    if details:
        db.execute(insert(OverseasVendorRowDetail), details)
    return len(units)


# ---------- 외주용역비 과제별 집계 ----------
# cost_entries에는 과제 칸이 없어 과제 기준 분석은 외주용역비 범위에서만 가능하다.
def vendor_period_sums(
    db: Session, version_type: str, lab_code: str | None, ix: tuple[int, ...], yyyymm: int | None = None,
    version_code: str = "",
) -> dict[int, tuple[OverseasVendorRow, float]]:
    """그 버전의 외주용역 행별 (행, 조회 기간 합계).

    version_type은 저장값(forecast | actual)이지 화면 역할 이름(cur · prev)이 아니다.
    yyyymm을 반드시 건다 — 안 걸면 여러 달 업로드가 한 달 금액으로 더해진다.
    version_code는 경영계획 차수다(속보·실적은 '').
    """
    # 그 달 최종 시나리오(cost_scenarios.is_final)의 행을 읽는다.
    q = select(OverseasVendorRow).where(
        OverseasVendorRow.version_type == version_type, OverseasVendorRow.version_code == version_code
    ).execution_options(**{FINAL_VIEW: True})
    if yyyymm is not None:
        q = q.where(OverseasVendorRow.yyyymm == yyyymm)
    if lab_code:
        q = q.where(OverseasVendorRow.lab_code == lab_code)
    rows = list(db.scalars(q))
    if not rows:
        return {}
    months: dict[int, list[float]] = {}
    for d in db.scalars(
        select(OverseasVendorRowDetail).where(
            OverseasVendorRowDetail.vendor_row_id.in_([r.id for r in rows])
        )
    ):
        months.setdefault(d.vendor_row_id, [0.0] * 12)[d.month - 1] = float(d.amount)
    return {
        r.id: (r, sum(months.get(r.id, [0.0] * 12)[j] for j in ix))
        for r in rows
    }


def vendor_slot(db: Session, yyyymm: int, version_type: str, version: str, plan_version_code: str | None):
    """화면 역할(cur · prev · prior · plan) → 외주용역을 읽을 (편성연월, 저장 version_type, 경영계획 차수, 라벨).

    비용 쪽과 같은 해석기(resolve_bases)를 써야 두 시트가 같은 달을 본다.
    경영계획 자리는 (계획 연도*100+1, 'plan', 차수)다.
    """
    resolved = resolve_bases(db, yyyymm, version_type, plan_version_code)
    if version == "cur":
        y, m, vkind, label = ym_year(yyyymm), ym_month(yyyymm), version_type, resolved.basis_label
        code = (resolved.version_code or resolved.default_plan_version_code) if vkind == "plan" else ""
    else:
        basis = next((b for b in resolved.bases if b.key == version), None)
        if basis is None:
            raise HTTPException(400, "version/base_version은 cur | prev | prior | plan만 쓸 수 있다.")
        vkind, label, code = basis.version_type, basis.resolved_label, basis.version_code or ""
        y, m = (basis.year, 1) if vkind == "plan" else (ym_year(basis.yyyymm), ym_month(basis.yyyymm))
    if vkind == "plan":
        if not code:
            raise HTTPException(404, f"{label} — 그 해 경영계획 차수가 없어 외주용역을 읽을 수 없다.")
        return to_yyyymm(y, 1), vkind, code, label
    return to_yyyymm(y, m), vkind, "", label


def vendor_by_project(
    db: Session, version: str, base_version: str | None, lab_code: str | None,
    period: str, ix: tuple[int, ...], yyyymm: int, version_type: str = "forecast",
    plan_version_code: str | None = None,
) -> VendorByProjectResult:
    """과제별 외주용역 금액(+base_version을 주면 증감·상태까지).

    version · base_version은 화면 역할 이름이고, 저장값으로는 vendor_slot이 바꿔 준다.
    """
    cur_ym, cur_kind, cur_code, cur_label = vendor_slot(db, yyyymm, version_type, version, plan_version_code)
    cur = vendor_period_sums(db, cur_kind, lab_code, ix, cur_ym, cur_code)
    if not cur:
        where = f"{lab_code} 연구소의 " if lab_code else ""
        raise HTTPException(404, f"{where}{cur_label} 외주용역 데이터가 없다.")
    base = {}
    if base_version:
        base_ym, base_kind, base_code, _ = vendor_slot(db, yyyymm, version_type, base_version, plan_version_code)
        base = vendor_period_sums(db, base_kind, lab_code, ix, base_ym, base_code)
    compared = bool(base_version) and bool(base)

    # 과제명이 빈 행은 "(과제 미지정)"으로 묶는다 — 조용히 빼면 합계가 화면과 안 맞는다.
    def group(src: dict[int, tuple[OverseasVendorRow, float]]) -> dict[str, dict]:
        out: dict[str, dict] = {}
        for row, amount in src.values():
            key = (row.project or "").strip() or "(과제 미지정)"
            g = out.setdefault(key, {"amount": 0.0, "count": 0, "labs": set(), "companies": set()})
            g["amount"] += amount
            g["count"] += 1
            g["labs"].add(row.lab_code)
            if row.company:
                g["companies"].add(row.company)
        return out

    g_cur, g_base = group(cur), group(base)
    rows: list[VendorProjectRow] = []
    for key in sorted(set(g_cur) | set(g_base)):
        c = g_cur.get(key, {"amount": 0.0, "count": 0, "labs": set(), "companies": set()})
        b = g_base.get(key)
        diff = c["amount"] - (b["amount"] if b else 0.0)
        if not compared:
            status = None
        elif not b or not b["amount"]:
            status = "신규"
        elif not c["amount"]:
            status = "종료"
        elif abs(diff) < 0.005:
            status = "동일"
        else:
            status = "변동"
        rows.append(VendorProjectRow(
            project=key, amount=c["amount"], item_count=c["count"],
            labs=sorted(c["labs"]), company_count=len(c["companies"]),
            # 비교하지 못했으면 0이 아니라 비워서 내려보낸다 — 0은 "증감 없음"으로 읽힌다.
            base_amount=(b["amount"] if b else 0.0) if compared else None,
            diff=diff if compared else None, status=status,
        ))
    rows.sort(key=lambda r: -abs(r.diff or 0.0) if compared else -r.amount)

    total = sum(a for _, a in cur.values())
    base_total = sum(a for _, a in base.values())
    base_label = {"cur": "당월 속보", "prev": "전실행", "prior": "전년 실적", "plan": "경영계획"}
    note = ""
    if base_version and not base:
        note = (
            f"{base_label.get(base_version, base_version)} 외주용역 데이터가 저장돼 있지 않아 증감을 "
            f"구할 수 없다. 그래서 base_amount·diff·status를 0이 아니라 비워서(null) 돌려준다 — "
            f"'증감이 없다'가 아니라 '증감을 알 수 없다'는 뜻이다. 사용자에게는 "
            f"{base_label.get(version, version)} 과제별 금액만 답하고, 증감은 그 데이터가 올라와야 "
            f"볼 수 있다고 설명해라. 0을 증감으로 말하지 마라."
        )
    return VendorByProjectResult(
        version=version, base_version=base_version, period=period, lab_code=lab_code,
        total=total, base_total=base_total if compared else None,
        diff=(total - base_total) if compared else None, compared=compared, projects=rows, note=note,
    )


# ---------- 외주용역 증감: 환차 / 환차外 분해 ----------
# 분해 식은 비용 증감분석(variance.fx_amounts)과 같은 함수를 쓴다.
# CP 특례 환율은 없다 — CP도 일반 환율과 같은 배열을 쓴다.


def vendor_month_rows(
    db: Session, version_type: str, yyyymm: int, basis_year: int, lab_code: str | None = None,
    version_code: str = "",
) -> dict[str, list[tuple[OverseasVendorRow, list[float]]]]:
    """연구소 코드 → [(행, 월별 금액 12칸 $)]. 그 버전 · 그 편성월(경영계획은 그 차수)만 읽는다."""
    q = select(OverseasVendorRow).where(
        OverseasVendorRow.version_type == version_type, OverseasVendorRow.yyyymm == yyyymm,
        OverseasVendorRow.version_code == version_code,
    ).execution_options(**{FINAL_VIEW: True})
    if lab_code:
        q = q.where(OverseasVendorRow.lab_code == lab_code)
    rows = list(db.scalars(q.order_by(OverseasVendorRow.lab_code, OverseasVendorRow.row_no)))
    months: dict[int, list[float]] = {}
    if rows:
        for d in db.scalars(
            select(OverseasVendorRowDetail).where(
                OverseasVendorRowDetail.vendor_row_id.in_([r.id for r in rows]),
                OverseasVendorRowDetail.year == basis_year,
            )
        ):
            months.setdefault(d.vendor_row_id, [0.0] * 12)[d.month - 1] = float(d.amount)
    out: dict[str, list[tuple[OverseasVendorRow, list[float]]]] = {}
    for r in rows:
        out.setdefault(r.lab_code, []).append((r, months.get(r.id, [0.0] * 12)))
    return out


def _item_key(row: OverseasVendorRow) -> tuple[str, str, str]:
    """건을 짝지을 키 — 과제 · 업체 · 내용. 쪼개 보낸 줄도 같은 건으로 묶어 가짜 신규·종료를 막는다."""
    return ((row.project or "").strip(), (row.company or "").strip(), (row.description or "").strip())


def vendor_variance_periods() -> list[tuple[str, str, tuple[int, ...]]]:
    """기간 17칸(PERIOD_IX: y · q1~q4 · m1~m12). 서버는 전부 주고 고르는 건 화면이 한다."""
    label = {"y": "연간"} | {f"q{q}": f"{q}분기" for q in range(1, 5)} | {f"m{m}": f"{m}월" for m in range(1, 13)}
    return [(key, label[key], ix) for key, ix in PERIOD_IX.items()]


def vendor_variance(
    db: Session, yyyymm: int, version_type: str,
    version: str, base_version: str, lab_code: str | None, plan_version_code: str | None,
) -> VendorVarianceResult:
    """외주용역 증감을 환차 / 환차外로 나눈 표.

    짝이 없는 건은 한쪽이 0인 건(신규 · 종료)으로 둔다 — 빼면 연구소 합계와 안 맞는다.
    비교 버전에 그 연구소 상세가 없으면 labs_without_base에 담는다(전액 증가는 실제 증감이 아니다).
    """
    cur_ym, cur_kind, cur_code, cur_label = vendor_slot(db, yyyymm, version_type, version, plan_version_code)
    base_ym, base_kind, base_code, base_label = vendor_slot(db, yyyymm, version_type, base_version, plan_version_code)

    cur_rows = vendor_month_rows(db, cur_kind, cur_ym, ym_year(yyyymm), lab_code, cur_code)
    base_rows = vendor_month_rows(db, base_kind, base_ym, ym_year(yyyymm), lab_code, base_code)
    if not cur_rows and not base_rows:
        where = f"{lab_code} 연구소의 " if lab_code else ""
        raise HTTPException(404, f"{where}{cur_label} 외주용역 데이터가 없다.")

    # 기준정보는 보고 있는 버전 시점 값으로 읽는다 — 지금 값을 쓰면 지난 보고서의 환차가 소급해서 바뀐다.
    labs = {
        lab.lab_code: lab
        for lab in lab_views(db, yyyymm)
        if is_summable(lab)
    }
    periods = vendor_variance_periods()
    all_ix = tuple(range(12))
    # 환율은 12개월 전부 필요하다(연간 기간이 있다). 현지통화는 연구소 통화에서 모은다.
    currencies = {(lab.currency or "USD").upper() for lab in labs.values()} - {"USD", "KRW"}
    # 경영계획 쪽 환율은 비용 증감분석과 같은 규칙(versions.fx_specs)으로 고른다.
    cur_fx, base_fx = fx_specs(
        (ym_year(cur_ym), ym_month(cur_ym), cur_kind, cur_code), (ym_year(base_ym), ym_month(base_ym), base_kind, base_code)
    )
    rate_cur = rate_arrays(db, *cur_fx, currencies, all_ix)
    rate_base = rate_arrays(db, *base_fx, currencies, all_ix)

    def cells(uc: list[float], ub: list[float], lc: str | None) -> list[VendorFxCell]:
        out: list[VendorFxCell] = []
        for key, label, ix in periods:
            acc = {"cur": 0.0, "base": 0.0, "fx_local": 0.0, "fx_usd": 0.0, "fx_outside": 0.0}
            for j in ix:
                part = fx_amounts(uc[j], ub[j], lc, j, rate_cur, rate_base)
                for f in acc:
                    acc[f] += part[f]
            out.append(VendorFxCell(
                period=key, label=label, cur=acc["cur"], base=acc["base"],
                diff=acc["cur"] - acc["base"], fx=acc["fx_local"] + acc["fx_usd"],
                fx_local=acc["fx_local"], fx_usd=acc["fx_usd"], fx_outside=acc["fx_outside"],
                fx_outside_usd_basis=acc["fx_outside"] + acc["fx_local"],
            ))
        return out

    def status(sc: float, sb: float) -> str:
        if not sb and sc:
            return "신규"
        if sb and not sc:
            return "종료"
        # 0.05$ 미만 차이는 "동일"로 본다 — 센트 단위 반올림으로 '변동'이 붙으면 사유를 요구받는다.
        return "동일" if abs(sc - sb) < 0.05 else "변동"

    out_labs: list[VendorVarianceLab] = []
    without_base: list[str] = []
    for code in sorted(labs, key=lambda c: (labs[c].sort_order, c)):
        has_cur, has_base = code in cur_rows, code in base_rows
        if not has_cur and not has_base:
            continue
        if not has_base:
            without_base.append(labs[code].name)
        currency = (labs[code].currency or "USD").upper()
        lc = currency if currency in currencies else None
        paired: dict[tuple[str, str, str], dict] = {}
        for src, field in ((cur_rows.get(code, []), "cur"), (base_rows.get(code, []), "base")):
            for row, months in src:
                p = paired.setdefault(_item_key(row), {"category": "", "extra": {}, "cur": [0.0] * 12, "base": [0.0] * 12})
                # Category는 짝짓기 키가 아니라 두 버전이 다를 수 있어 당월 값을 쓴다.
                if field == "cur" or not p["category"]:
                    p["category"] = (row.category or "").strip()
                if field == "cur" or not p["extra"]:
                    p["extra"] = dict(row.extra or {}) or p["extra"]
                for j in range(12):
                    p[field][j] += months[j]
        items: list[VendorVarianceItem] = []
        tot_cur, tot_base = [0.0] * 12, [0.0] * 12
        for key in sorted(paired):
            p = paired[key]
            for j in range(12):
                tot_cur[j] += p["cur"][j]
                tot_base[j] += p["base"][j]
            items.append(VendorVarianceItem(
                project=key[0], company=key[1], description=key[2], category=p["category"], extra=p["extra"],
                status=status(sum(p["cur"]), sum(p["base"])),
                cells=cells(p["cur"], p["base"], lc),
            ))
        # 연간(y) 증감이 큰 건부터 — 기간 목록의 첫 칸이 y다(PERIOD_IX 순서).
        items.sort(key=lambda it: -abs(it.cells[0].diff))
        out_labs.append(VendorVarianceLab(
            lab_code=code, name=labs[code].name, currency=currency,
            has_cur=has_cur, has_base=has_base, cells=cells(tot_cur, tot_base, lc), items=items,
        ))

    total = [
        VendorFxCell(
            period=key, label=label,
            **{f: sum(getattr(lab.cells[i], f) for lab in out_labs)
               for f in ("cur", "base", "diff", "fx", "fx_local", "fx_usd", "fx_outside",
                         "fx_outside_usd_basis")},
        )
        for i, (key, label, _ix) in enumerate(periods)
    ]
    note = ""
    if without_base:
        note = (
            f"{base_label}에 외주용역 상세가 없는 연구소({', '.join(without_base)})는 증감 열이 "
            f"'당월 전액 증가'로 보인다 — 실제 증감이 아니라 비교할 자료가 없다는 뜻이다. "
            f"그 연구소 증감을 늘었다고 말하면 안 된다."
        )
    return VendorVarianceResult(
        yyyymm=yyyymm, version_type=version_type,
        version=version, base_version=base_version,
        version_label=cur_label, base_label=base_label,
        labs_without_base=without_base, total=total, labs=out_labs, note=note,
    )


def vendor_reconcile(db: Session, version_type: str, yyyymm: int, lab_codes: list[str]) -> list[dict]:
    """취합 › 외주용역비 내역의 대사 — 연구소마다 외주용역 상세 합계 vs 비용 시트 외주용역비(17칸), 차이.

    둘 다 원본(ORG)으로 본다 — 조정이 섞이면 파일끼리의 어긋남이 가려진다.
    비용 쪽은 outs 줄 + 그 줄에 붙은 추가 행, 파트가 있으면 파트(합계 시트 제외) 합. 분기 · 연간은 월 합."""
    from app.accounts.overseas.services.aggregate import extra_row_months, to_17
    from app.accounts.overseas.services.entries import entry_months_bulk
    from app.accounts.overseas.services.extra_rows import read_extra_rows
    from app.accounts.overseas.models import OverseasLab
    from app.accounts.overseas.services.labs import ACCOUNT_KEY
    from app.shared.models.common import CostEntry

    year = ym_year(yyyymm)
    out = []
    for lab in lab_codes:
        rows = list(db.scalars(
            select(OverseasVendorRow).where(
                OverseasVendorRow.version_type == version_type, OverseasVendorRow.yyyymm == yyyymm, OverseasVendorRow.lab_code == lab,
            )
        ))
        rows.sort(key=lambda r: r.row_no)
        detail = [0.0] * 12
        per_row: dict[int, list[float]] = {r.id: [0.0] * 12 for r in rows}
        if rows:
            for d in db.scalars(select(OverseasVendorRowDetail).where(
                OverseasVendorRowDetail.vendor_row_id.in_([r.id for r in rows]), OverseasVendorRowDetail.year == year,
            )):
                detail[d.month - 1] += float(d.amount)
                per_row[d.vendor_row_id][d.month - 1] += float(d.amount)
        pks = [p for p, part in db.execute(select(OverseasLab.pk, OverseasLab.part_code).where(OverseasLab.lab_code == lab))
               if (part or "").upper() != "TOTAL"] or [lab]
        cost = [0.0] * 12
        entries = list(db.scalars(select(CostEntry).where(
            CostEntry.account_key == ACCOUNT_KEY, CostEntry.version_type == version_type, CostEntry.yyyymm == yyyymm,
            CostEntry.scope_code.in_(pks), CostEntry.category_code == "outs", CostEntry.label.is_(None),
        )))
        for months in entry_months_bulk(db, entries, "orig").values():
            for j, v in enumerate(months[:12]):
                cost[j] += float(v or 0)
        for pk in pks:
            extra = extra_row_months(r for r in read_extra_rows(db, yyyymm, version_type, pk, values="orig") if not r.is_derived)
            for j, v in enumerate(extra.get(pk, {}).get("outs", [])[:12]):
                cost[j] += float(v or 0)
        d17, c17 = to_17(detail), to_17(cost)
        out.append({
            "lab_code": lab, "count": len(rows),
            # 건별 17칸(행 순서 = row_no) — 상세 표의 분기 · 연간 칸.
            "items": [to_17(per_row[r.id]) for r in rows],
            "detail": d17, "cost": c17, "diff": [(a or 0.0) - (b or 0.0) for a, b in zip(d17, c17)],
        })
    return out
