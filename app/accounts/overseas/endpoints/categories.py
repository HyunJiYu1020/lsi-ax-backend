"""[업로드 양식 관리] — 업로드 양식에 들어가는 비용 계정(공통코드 OVERSEAS_CATEGORY)을 고치고 더한다.

여러 줄을 한 트랜잭션으로 저장한다 — 줄마다 따로 저장하면 실패 시 반쯤 바뀐 양식이 남는다.

규칙:
- 이름 · 영문명 · 사용 여부는 공통코드에 하나만 둔다(모든 달 공통).
- 상위 계정 · 순서는 달별 이력(overseas_category_revisions)이다. 저장은 지금 편성 중인 달부터 적용된다 —
  지난달 계층 · 소계는 바뀌지 않는다. 앞 달과 같은 값이면 그 달 이력을 남기지 않는다.
- 상위로 고를 수 있는 건 이미 하위가 있는 계정(소계)이거나 최상위다. 하위 없는 계정 밑에 붙이면 금액을
  받던 그 계정이 소계로 바뀌어 저장된 금액이 계산에서 빠진다. 자기 자신 · 자기 하위 밑으로는 못 옮긴다.
- 옮긴 뒤 하위가 하나도 안 남는 소계가 생기면 막는다 — 소계가 금액 칸으로 바뀐다.
- 인원(hc) · 개발비 합계(A)는 옮길 수 없다 — 표의 뼈대다.
- [행 삭제](removed)는 지금 편성 중인 달부터 계정을 뺀다 — 그 달 이력에 is_removed를 남기고, 지난달 계층 · 값은 그대로다.
  사용 중지(is_active)는 모든 달에서 숨긴다(저장된 금액은 그대로 남는다). 뺀 계정 · 사용 중지한 계정은 다시 넣을 수 있다.
- 분기 · 연간 집계 방식(period_agg: sum | avg)은 계정마다 하나, 모든 달 공통이다(overseas_category_settings).
- 사용 중인 하위 계정이 남아 있는 소계는 사용 중지할 수 없다 — 하위 행이 붙을 곳을 잃는다.
- 이름 · 영문명은 사용 중인 계정끼리 겹치면 안 된다 — 업로드가 이름으로도 행을 찾기 때문이다.
"""

import re

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.accounts.overseas import cost_groups
from app.accounts.overseas.models import OverseasCategoryRevision, OverseasCategorySetting
from app.accounts.overseas.schemas import CategoryEditIn, CategoryOut, CategoryUsageOut, SheetNameIn
from app.accounts.overseas.services.labs import ACCOUNT_KEY, current_basis_yyyymm, edit_month
from app.db.session import get_db
from app.shared.core.enums import CodeGroup
from app.shared.models.common import CostEntry, CostEntryDetail
from app.shared.models.system import CommonCode
from app.shared.schemas.system import CommonCodeOut

router = APIRouter()

GROUP = CodeGroup.OVERSEAS_CATEGORY.value
# 화면 · 서버가 계산으로 만드는 행이라 공통코드에 없다(cost_groups._SCREEN_ONLY_ROWS). 새 코드로 쓰면 그 행과 겹친다.
SCREEN_ONLY = {"tot", "B", "pct"}
CODE_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,39}$")


def _norm(s: str | None) -> str:
    return re.sub(r"\s+", "", (s or "")).lower()


FIXED = {"hc", "A"}
# 지울 수 없는 행 — 개발비(매출) · 개발비 · 인건비 · MARK UP · %(인건비는 인건비율 · 인당 단가 계산이 쓴다).
# 하위가 있는 소계를 지울 때는 화면이 하위를 상위로 올려 같이 보낸다(남은 하위가 있으면 막는다).
NO_DELETE = {"tot", "A", "labor", "B", "pct"}
SHEET_GROUP = CodeGroup.OVERSEAS_SHEET_TYPE.value
# 엑셀 시트 이름 규칙 — 31자까지, 이 글자들은 못 쓴다.
SHEET_BAD = re.compile(r"[\[\]:*?/\\]")


# 약자를 만들 때 빼는 말 — 거의 모든 Cost Element에 붙어서 약자를 가르지 못한다.
_ABBR_SKIP = {"exp", "expense", "expenses", "cost", "costs", "of", "for", "the", "and", "only", "etc"}


def _auto_code(description: str | None, taken: set[str]) -> str:
    """새 계정 코드 — Cost Element(영문)로 약자를 만든다. 한 단어면 앞 5글자, 여러 단어면 머리글자.
    taken(소문자)에 이미 있으면 뒤에 2, 3 … 을 붙인다."""
    words = [w for w in re.findall(r"[a-z0-9]+", (description or "").lower()) if w not in _ABBR_SKIP]
    base = (words[0][:5] if len(words) == 1 else "".join(w[0] for w in words)[:6]) if words else ""
    if len(base) < 2 and words:
        base = words[0][:4]
    if not base or not base[0].isalpha():
        base = "acct" + base
    code, n = base, 1
    while code.lower() in taken:
        n += 1
        code = f"{base}{n}"
    return code


def _out(r: dict) -> CategoryOut:
    return CategoryOut(
        group_code=GROUP, code=r["code"], name=r["name"], parent_code=r["parent_code"],
        sort_order=r["sort_order"] or 0, is_active=r["is_active"], description=r["description"],
        period_agg=r.get("period_agg") or "sum", removed=bool(r.get("removed")),
    )


def _month_rows(db: Session, ym: int, include_removed: bool = False) -> list[CategoryOut]:
    return [_out(r) for r in cost_groups.rows_at(db, ym, include_removed)]


@router.get("/overseas/categories", response_model=list[CategoryOut])
def list_categories(
    as_of: int | None = None, include_removed: bool = False, db: Session = Depends(get_db)
) -> list[CategoryOut]:
    """그 달(as_of, 없으면 지금 편성 중인 달)의 계정 목록 — 상위 계정 · 순서가 그 달 값이다. 사용 중지 계정도 준다.
    include_removed면 그 달부터 뺀 계정도 removed=True로 같이 준다([업로드 양식 관리]의 다시 넣기 후보)."""
    return _month_rows(db, as_of or current_basis_yyyymm(db), include_removed)


@router.get("/overseas/categories/usage", response_model=list[CategoryUsageOut])
def category_usage(db: Session = Depends(get_db)) -> list[CategoryUsageOut]:
    """계정별로 원본에 금액이 있는 달 · 연구소 수. 추가 행(label이 있는 행)은 계정이 아니라 뺀다."""
    rows = db.execute(
        select(CostEntry.category_code, CostEntry.yyyymm, CostEntry.scope_code)
        .join(CostEntryDetail, CostEntryDetail.cost_entry_id == CostEntry.id)
        .where(
            CostEntry.account_key == ACCOUNT_KEY,
            CostEntry.label.is_(None),
            CostEntryDetail.period_type == "MONTH",
            CostEntryDetail.amount != 0,
        )
        .group_by(CostEntry.category_code, CostEntry.yyyymm, CostEntry.scope_code)
    ).all()
    months: dict[str, set[int]] = {}
    labs: dict[str, set[str]] = {}
    for code, ym, scope in rows:
        months.setdefault(code, set()).add(int(ym))
        labs.setdefault(code, set()).add(str(scope).split(":")[0])
    return [CategoryUsageOut(code=c, months=sorted(months[c]), labs=len(labs[c])) for c in sorted(months)]


@router.put("/overseas/categories", response_model=list[CategoryOut])
def save_categories(body: list[CategoryEditIn], db: Session = Depends(get_db)) -> list[CategoryOut]:
    ym = edit_month(db)
    have = {r.code: r for r in db.scalars(select(CommonCode).where(CommonCode.group_code == GROUP))}
    now = {r["code"]: r for r in cost_groups.rows_at(db, ym, include_removed=True)}
    errs: list[str] = []

    custom_codes = set(
        db.scalars(
            select(func.distinct(CostEntry.category_code)).where(
                CostEntry.account_key == ACCOUNT_KEY, CostEntry.label.is_not(None)
            )
        )
    )
    # 새 계정은 코드를 화면에 받지 않는다 — 여기서 약자를 만든다. 공통코드 · 계산 행 · 연구소 추가 행 · 이번에 들어온
    # 코드와 겹치지 않게 고른다(겹치는 코드는 다른 계정의 값과 섞인다).
    taken = {c.lower() for c in (set(have) | SCREEN_ONLY | custom_codes | {b.code for b in body if b.code})}
    for b in body:
        if b.is_new and not b.code.strip():
            b.code = _auto_code(b.description, taken)
            taken.add(b.code.lower())
    seen: set[str] = set()
    for b in body:
        if b.code in seen:
            errs.append(f"코드 {b.code}가 두 번 들어왔습니다.")
        seen.add(b.code)
        if not b.name.strip():
            errs.append(f"{b.code}: 한글명이 비어 있습니다.")
        if b.is_new:
            if not CODE_RE.match(b.code):
                errs.append(f"{b.code or '(빈 코드)'}: 코드는 영문자로 시작하고 영문 · 숫자 · _만 40자까지 쓸 수 있습니다.")
            elif b.code in have or b.code.lower() in {c.lower() for c in have}:
                errs.append(f"{b.code}: 이미 있는 코드입니다.")
            elif b.code in SCREEN_ONLY:
                errs.append(f"{b.code}: 계산 행이 쓰는 코드라 쓸 수 없습니다.")
            elif b.code in custom_codes:
                errs.append(f"{b.code}: 연구소가 추가한 행이 이미 쓰는 코드입니다.")
        elif b.code not in now:
            errs.append(f"{b.code}: 없는 계정입니다.")
    if errs:
        raise HTTPException(status_code=400, detail=errs)

    # 저장 뒤 모습을 만들어 놓고 검사한다 — 같은 요청 안에서 소계 중지와 하위 중지를 같이 보낼 수 있다.
    after: dict[str, dict] = {c: dict(r) for c, r in now.items()}
    has_kids_before = {r["parent_code"] for r in now.values() if r["parent_code"] and r["is_active"]}
    name_of = lambda c: (after.get(c) or {}).get("name") or c
    for b in body:
        parent = (b.parent_code or None)
        old = now.get(b.code)
        after[b.code] = dict(
            code=b.code, name=b.name.strip(), description=(b.description or "").strip() or None,
            parent_code=parent, sort_order=b.sort_order, is_active=b.is_active, removed=b.removed,
        )
        if b.removed and b.code in NO_DELETE:
            errs.append(f"{name_of(b.code)}: 삭제할 수 없는 행입니다.")
        # 뺐던 계정을 다시 넣는 것도 새로 넣는 것과 같다 — 고른 상위가 지금 살아 있는 소계여야 한다.
        moved = b.is_new or parent != old["parent_code"] or (bool(old.get("removed")) and not b.removed)
        if not moved or b.removed:
            continue
        if not b.is_new and b.code in FIXED:
            errs.append(f"{name_of(b.code)}: 표의 뼈대 행이라 상위 계정을 바꿀 수 없습니다.")
        elif parent and (parent not in now or not now[parent]["is_active"]):
            errs.append(f"{name_of(b.code)}: 상위 계정 {parent}가 없거나 사용 중지된 계정입니다.")
        elif parent and parent not in has_kids_before:
            errs.append(f"{name_of(b.code)}: 상위 계정은 소계(하위가 있는 계정)만 고를 수 있습니다.")

    # 자기 자신 · 자기 하위 밑으로 옮기면 고리가 생긴다.
    for c in after:
        p, guard = after[c]["parent_code"], 0
        while p and guard < 20:
            if p == c:
                errs.append(f"{name_of(c)}: 자기 자신이나 자기 하위 계정 밑으로는 옮길 수 없습니다.")
                break
            p, guard = (after.get(p) or {}).get("parent_code"), guard + 1

    live = {c: v for c, v in after.items() if v["is_active"] and not v.get("removed")}
    for c, v in after.items():
        if c not in live and any(x["parent_code"] == c for x in live.values()):
            what = "삭제" if v.get("removed") else "사용 중지"
            errs.append(f"{v['name']}: 사용 중인 하위 계정이 있어 {what}할 수 없습니다.")
    # 하위를 다 옮겨 빈 소계는 막는다(금액 칸으로 바뀐다). 하위를 지워서 빈 경우는 금액 행으로 쓰겠다는 뜻이라 둔다.
    for g in sorted(has_kids_before):
        kid_removed = any(now[c]["parent_code"] == g and after[c].get("removed") for c in now)
        if g in live and not kid_removed and not any(x["parent_code"] == g for x in live.values()):
            errs.append(f"{name_of(g)}: 하위 계정이 하나도 남지 않습니다 — 소계에는 하위가 하나 이상 있어야 합니다.")
    for field, label in (("name", "한글명"), ("description", "영문명")):
        by: dict[str, list[str]] = {}
        for c, v in live.items():
            k = _norm(v[field])
            if k:
                by.setdefault(k, []).append(c)
        for k, codes in by.items():
            if len(codes) > 1:
                errs.append(f"{label} ‘{live[codes[0]][field]}’이 {', '.join(sorted(codes))}에 겹칩니다.")
    if errs:
        raise HTTPException(status_code=400, detail=list(dict.fromkeys(errs)))

    # 이 달 바로 앞까지의 값 — 같으면 이 달 이력을 남기지 않는다(지웠다 되돌린 경우 포함).
    before: dict[str, tuple] = {}
    for r in db.scalars(
        select(OverseasCategoryRevision).where(OverseasCategoryRevision.yyyymm < ym)
        .order_by(OverseasCategoryRevision.code, OverseasCategoryRevision.yyyymm)
    ):
        before[r.code] = (r.parent_code, r.sort_order, bool(r.is_removed))
    this = {r.code: r for r in db.scalars(select(OverseasCategoryRevision).where(OverseasCategoryRevision.yyyymm == ym))}

    settings = {s.code: s for s in db.scalars(select(OverseasCategorySetting))}
    for b in body:
        v = after[b.code]
        r = have.get(b.code)
        if r is None:
            r = CommonCode(group_code=GROUP, code=b.code, parent_code=None, sort_order=b.sort_order)
            db.add(r)
        r.name, r.description, r.is_active = v["name"], v["description"], v["is_active"]
        want = (v["parent_code"], v["sort_order"], bool(v["removed"]))
        rev = this.get(b.code)
        if before.get(b.code) == want:
            if rev is not None:
                db.delete(rev)
        elif rev is None:
            db.add(OverseasCategoryRevision(code=b.code, yyyymm=ym, parent_code=want[0], sort_order=want[1], is_removed=want[2]))
        else:
            rev.parent_code, rev.sort_order, rev.is_removed = want
        agg = b.period_agg or ("sum" if b.is_new else None)
        if agg:
            st = settings.get(b.code)
            if st is None:
                db.add(OverseasCategorySetting(code=b.code, period_agg=agg))
            else:
                st.period_agg = agg
    db.commit()
    cost_groups.load_period_agg(db)
    cost_groups.reload_from_db(db)
    return _month_rows(db, ym, include_removed=True)


@router.put("/overseas/sheet-names", response_model=list[CommonCodeOut])
def save_sheet_names(body: list[SheetNameIn], db: Session = Depends(get_db)) -> list[CommonCodeOut]:
    """양식 시트명 · 사용 여부 — 시트 종류 공통코드의 description · is_active에 둔다. 다음에 받는 양식부터 반영된다.
    사용 안 함은 양식에서만 빼는 것이라 이미 올린 값은 지우지 않는다. 비용 시트는 계산의 바탕이라 끌 수 없다."""
    have = {r.code: r for r in db.scalars(select(CommonCode).where(CommonCode.group_code == SHEET_GROUP))}
    errs: list[str] = []
    after = {c: (r.description or "") for c, r in have.items()}
    live = {c: r.is_active for c, r in have.items()}
    for b in body:
        n = b.sheet_name.strip()
        if b.code not in have:
            errs.append(f"{b.code}: 없는 시트 종류입니다.")
            continue
        if b.is_active is not None:
            if b.code == "cost" and not b.is_active:
                errs.append(f"{have[b.code].name}: 비용 시트는 계산의 바탕이라 사용 안 함으로 바꿀 수 없습니다.")
            else:
                live[b.code] = b.is_active
        if not n:
            errs.append(f"{have[b.code].name}: 시트명이 비어 있습니다.")
        elif len(n) > 31:
            errs.append(f"{have[b.code].name}: 엑셀 시트명은 31자까지입니다.")
        elif SHEET_BAD.search(n):
            errs.append(f"{have[b.code].name}: 시트명에 [ ] : * ? / \\ 는 쓸 수 없습니다.")
        else:
            after[b.code] = n
    by: dict[str, list[str]] = {}
    for c, n in after.items():
        if n and live[c]:
            by.setdefault(n.lower(), []).append(have[c].name)
    errs += [f"시트명 ‘{k}’이 {', '.join(v)}에 겹칩니다." for k, v in by.items() if len(v) > 1]
    if errs:
        raise HTTPException(status_code=400, detail=errs)
    for c, r in have.items():
        r.description = after[c]
        r.is_active = live[c]
    db.commit()
    return [
        CommonCodeOut(group_code=SHEET_GROUP, code=r.code, name=r.name, parent_code=None, sort_order=r.sort_order,
                      is_active=r.is_active, description=r.description)
        for r in sorted(have.values(), key=lambda r: r.sort_order)
    ]
