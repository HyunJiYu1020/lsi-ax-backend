"""외주용역 상세 저장 — 연구소×버전 단위 전체 교체.

전용 저장 API와 `PUT /overseas/state`가 **같은 함수를 부른다** — 쓰기 규칙이 두 벌이 되면
"같은 데이터, 두 가지 쓰기 규칙"이 된다.

왜 upsert가 아니라 전체 교체인가: 업로드마다 행 수가 달라진다. upsert만 하면 지워진 행이 남아서
"연구소가 뺀 항목"이 화면에 계속 보인다. 보내지 않은 연구소·버전은 건드리지 않는다 — 한 연구소
시트를 올렸을 때 다른 연구소 자료가 사라지면 안 되기 때문이다.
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
    """rows에 등장하는 (연구소, 기준월, 경영계획 차수) 조합을 통째로 바꿔 넣는다. 바뀐 조합 수를 돌려준다.

    기준월까지 조합에 넣는 이유: 넣지 않으면 11월 회신을 저장할 때 9월 회신이 같은 (연구소, 버전)
    이라는 이유로 **지워진다**. 월이 다르면 다른 자료다.

    default_yyyymm은 행에 기준월이 없을 때 채울 값이다 — 둘 다 없으면 400.

    commit은 하지 않는다 — 호출부가 다른 쓰기와 한 트랜잭션으로 묶을 수 있어야 한다
    (`PUT /overseas/state`는 commit 1회로 원자성을 보장한다).
    """
    unknown = {r.lab_code for r in rows if r.lab_code not in known_lab_codes}
    if unknown:
        raise HTTPException(status_code=400, detail=f"알 수 없는 연구소 코드(외주용역): {sorted(unknown)}")

    key_of = resolve_row_keys(db, rows, default_yyyymm, "외주용역")
    # 마감된 연도(core/plan_lock)의 경영계획 자리는 건너뛴다 — 화면이 받아 둔 모든 자리를 같이 다시 보내므로 막지 않는다.
    rows = [r for r in rows if not (r.version_type == "plan" and plan_year_closed(key_of[id(r)][0] // 100))]

    # 교체 단위는 (연구소, 기준월, 경영계획 차수)다 — version_type은 키가 아니다(모델 주석 참고).
    # 차수(version_code)가 들어가는 이유: 경영계획 행은 yyyymm이 계획 연도*100+1이라, 차수를 빼면 P00을 다시
    # 올릴 때 P02 행과 그해 1월 속보 행까지 지운다.
    # 같은 자료가 두 자리(cur·prev)로 내려올 수 있어(보는 달에 따라) 키가 겹치면 뒤엣것만 남긴다 —
    # 안 그러면 한 INSERT 안에 같은 키가 두 번 들어가 유니크 키 충돌로 저장 전체가 깨진다.
    rows = list({(r.lab_code, *key_of[id(r)], r.row_no): r for r in rows}.values())
    units = {(r.lab_code, *key_of[id(r)]) for r in rows}
    for lab_code, ym, code in units:
        db.execute(
            delete(OverseasVendorRow).where(
                OverseasVendorRow.lab_code == lab_code,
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
                    "source_file": r.source_file,
                }
                for r in rows
            ],
        )
        .scalars()
        .all()
    )
    # 경영계획 행의 월 금액은 그 계획 연도의 것이다 — 2027년 계획을 2026년 화면에서 다시 보내도 2027년으로 담는다.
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
# "과제 기준으로 분석해줘"는 비용 본체로는 할 수 없다 — cost_entries의 키는 연월·계정과목·연구소·
# 버전·계정이고 과제 칸이 없다. 과제명이 붙어 있는 건 외주용역 시트(overseas_vendor_rows.project)와
# CP 계약뿐이라, 과제 기준 분석은 외주용역비 범위에서만 가능하다.
def vendor_period_sums(
    db: Session, version_type: str, lab_code: str | None, ix: tuple[int, ...], yyyymm: int | None = None,
    version_code: str = "",
) -> dict[int, tuple[OverseasVendorRow, float]]:
    """그 버전의 외주용역 행별 (행, 조회 기간 합계).

    version_type은 **저장값**(forecast | actual)이다 — 화면 역할 이름(cur · prev · prior)이 아니다.
    두 어휘를 섞으면 cur를 그대로 넣어 조회하게 되고, 행이 있는데도 늘 "데이터가 없다"로 404가
    난다. 역할 → (연월, 저장값) 변환은 부르는 쪽
    (vendor_by_project)이 비용 쪽과 **같은 해석기**로 한다.

    yyyymm(편성 기준 연월)을 반드시 걸러야 한다. 안 걸면 그 버전에 올라온 **모든 달**의 업로드가
    한 덩어리로 더해져서, 두 달치 외주용역이 한 달 금액으로 보고된다.

    version_code는 경영계획 차수다(속보·실적은 '') — 같은 연도의 P00 · P02가 갈린다.
    """
    # 분석 · 챗봇이 읽는 값 — 그 달 최종 시나리오(cost_scenarios.is_final)의 행.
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

    비용 쪽(versions.table_inputs)과 **같은 해석기**(resolve_bases)를 쓴다 — 갈리면 같은 화면의
    비용 시트와 외주용역 시트가 서로 다른 달을 본다.

    경영계획 자리는 (계획 연도*100+1, 'plan', 차수)다 — 경영계획 버전에 올린 외주용역이 그 자리에 저장된다
    (models.OverseasVendorRow). 속보·실적 자리의 차수는 ''.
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

    version · base_version은 화면 역할 이름이고, 저장값(forecast | actual)과 편성 연월로는
    vendor_slot이 바꿔 준다 — 역할 이름을 저장값 자리에 그대로 넣으면 늘 404가 난다.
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
# 왜 서버가 하나: 같은 식이 비용 증감분석(variance.fx_amounts)에도 있다. 화면과 서버에 두 벌을
# 두면 한쪽만 고쳐질 수 있고, 그러면 "같은 화면의 두 표가 다른 규칙"이 된다.
#
# CP 특례는 넣지 않는다 — 화면은 CP에 'cp 환율'을 쓰는 것처럼 생겼지만(ovFxSplit의 cp 분기)
# 그 자리에 들어가는 값이 std와 **같은 배열**이다(core.js ovCache: {std:ovRateOV(ver), cp:ovRateOV(ver)}).
# 즉 지금은 아무 효과가 없는 분기다. 효과 없는 분기를 서버에 베껴 적으면 "CP는 다른 환율을 쓴다"는
# 잘못된 사실이 코드에 하나 더 생긴다.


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
    """건을 짝지을 키 — 과제 · 업체 · 내용(화면 ovOKey와 같다). 업체가 같은 과제를 두 줄로 보내도
    같은 건으로 묶인다: 연구소가 줄을 쪼개 보내는 일이 흔하고, 쪼개진 줄을 따로 두면 신규·종료가
    짝마다 생겨서 "신규 1건 · 종료 1건"으로 보고된다(실제로는 같은 건이 한 줄 늘어난 것)."""
    return ((row.project or "").strip(), (row.company or "").strip(), (row.description or "").strip())


def vendor_variance_periods() -> list[tuple[str, str, tuple[int, ...]]]:
    """기간 17칸 — 다른 엔드포인트와 **같은 어휘**(PERIOD_IX: y · q1~q4 · m1~m12)다.

    화면이 쓰는 묶음(연간 · 당월 · 이후 월 요약 / 건별 상세의 17칸)이 표마다 다르므로, 서버는
    전부 주고 고르는 건 화면이 한다 — 기간 목록을 화면 사정에 맞춰 자르면 같은 응답을 다른 표가
    못 쓰고 엔드포인트가 표마다 하나씩 생긴다."""
    label = {"y": "연간"} | {f"q{q}": f"{q}분기" for q in range(1, 5)} | {f"m{m}": f"{m}월" for m in range(1, 13)}
    return [(key, label[key], ix) for key, ix in PERIOD_IX.items()]


def vendor_variance(
    db: Session, yyyymm: int, version_type: str,
    version: str, base_version: str, lab_code: str | None, plan_version_code: str | None,
) -> VendorVarianceResult:
    """외주용역 증감을 환차 / 환차外로 나눈 표 — 화면 ovOutsAnalysis · ovOutsDetail이 쓰는 값.

    분해 식은 비용 증감분석과 **같은 함수**(variance.fx_amounts)다. 두 벌로 두면 "합계의 환차"와
    "그 합계를 이루는 행들의 환차 합"이 갈린다.

    짝이 없는 건은 한쪽이 0인 건으로 둔다(신규 · 종료) — 빼면 연구소 합계와 건들의 합이 안 맞는다.
    비교 버전에 그 연구소 상세가 아예 없으면 labs_without_base에 담아 밝힌다: 그 연구소는 증감
    열이 "당월 전액 증가"로 보이는데, 그건 실제 증감이 아니라 **비교할 자료가 없다는 뜻**이다.
    """
    cur_ym, cur_kind, cur_code, cur_label = vendor_slot(db, yyyymm, version_type, version, plan_version_code)
    base_ym, base_kind, base_code, base_label = vendor_slot(db, yyyymm, version_type, base_version, plan_version_code)

    cur_rows = vendor_month_rows(db, cur_kind, cur_ym, ym_year(yyyymm), lab_code, cur_code)
    base_rows = vendor_month_rows(db, base_kind, base_ym, ym_year(yyyymm), lab_code, base_code)
    if not cur_rows and not base_rows:
        where = f"{lab_code} 연구소의 " if lab_code else ""
        raise HTTPException(404, f"{where}{cur_label} 외주용역 데이터가 없다.")

    # 기준정보는 **보고 있는 버전 시점** 값으로 읽는다(공통 RULE) — 통화를 지금 값으로 보면 지난달
    # 보고서를 다시 띄웠을 때 환차 분해가 소급해서 달라진다.
    labs = {
        lab.lab_code: lab
        for lab in lab_views(db, yyyymm)
        if is_summable(lab)
    }
    periods = vendor_variance_periods()
    all_ix = tuple(range(12))
    # 환율은 12개월 전부 필요하다(연간 기간이 있다). 현지통화는 연구소 통화에서 모은다.
    currencies = {(lab.currency or "USD").upper() for lab in labs.values()} - {"USD", "KRW"}
    # 경영계획 쪽은 속보/실적 환율 기준이 없어 비용 증감분석과 같은 규칙(versions.fx_specs)으로 고른다.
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
                p = paired.setdefault(_item_key(row), {"category": "", "cur": [0.0] * 12, "base": [0.0] * 12})
                # Category는 당월 행 값을 쓴다 — 짝짓기 키가 아니라서 두 버전이 다를 수 있고,
                # 화면이 보여주는 건 "지금 올라온 건"의 구분이다.
                if field == "cur" or not p["category"]:
                    p["category"] = (row.category or "").strip()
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
                project=key[0], company=key[1], description=key[2], category=p["category"],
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

    둘 다 **원본(ORG)** 이다: 같은 파일로 온 두 시트가 같은 말을 하는지 보는 대사라, 담당자 조정(버전 · 조정값)이
    섞이면 파일끼리의 어긋남이 가려진다. 비용 쪽은 외주용역비(outs) 줄 + 그 줄에 붙은 추가 행(화면 비용 표의
    외주용역비와 같은 합), 파트가 있는 연구소는 파트(합계 시트 제외) 합이다. 분기 · 연간은 월 합."""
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
