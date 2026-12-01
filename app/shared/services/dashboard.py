"""전체 현황 대시보드 숫자 — 서버가 계산할 수 있는 계정만 숫자를 준다.

계정마다 편성 계산이 서버에 있어야 숫자를 낼 수 있다. 지금 서버에 계산이 있는 계정은 해외연구소뿐이고, 나머지
계정은 계산이 브라우저 화면에만 있어서 DB에 결과가 없다 — 그 계정은 linked=False로 내려 화면이 "미연동"으로
그린다(예시 숫자나 0으로 채우지 않는다: 0원과 "아직 모름"이 섞인다).

금액은 원이다. 해외연구소는 개발비(매출)을 그 달 적용 환율로 환산한 연간 합(집계 화면과 같은 함수)."""

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.shared.models.account import Account, AccountProgress, AccountStep


def _overseas(db: Session, year: int, month: int, kind: str, plan_no: str | None) -> dict:
    from app.accounts.overseas.services.aggregate import cp_quarter_amounts, lab_monthly_krw
    from app.accounts.overseas.services.versions import table_inputs

    why: dict[str, str] = {}

    def months(version: str) -> list[float | None] | None:
        try:
            inp = table_inputs(db, year, version, True, month, kind, plan_no)
        except HTTPException as e:
            why[version] = str(e.detail)
            return None
        if not inp.d:
            return None
        cp = cp_quarter_amounts(db, year, f"{year:04d}-{inp.basis_month:02d}")
        _, total = lab_monthly_krw(inp.labs, inp.pks, inp.d, inp.extras, inp.rate, cp if any(cp) else None)
        return total

    def total(m: list[float | None] | None, upto: int = 12) -> float | None:
        if m is None:
            return None
        got = [x for x in m[:upto] if x is not None]
        return sum(got) if got else None

    n_act = 0 if kind == "plan" else month if kind == "actual" else month - 1
    cur = months("cur")
    return {
        "cur": total(cur), "prev": total(months("prev")), "plan": total(months("plan")),
        "act": total(cur, n_act) if n_act else None, "prior": total(months("prior")), "n_act": n_act,
        # 숫자를 못 낸 자리(cur · prev · plan · prior)와 그 이유(환율 없음 · 데이터 없음) — 화면이 빈칸에 붙인다.
        "why": why,
    }


def dashboard(db: Session, year: int, month: int, kind: str, plan_no: str | None) -> dict:
    steps: dict[int, list[AccountStep]] = {}
    for s in db.scalars(select(AccountStep).order_by(AccountStep.step_order)):
        steps.setdefault(s.account_id, []).append(s)
    progress = {p.account_id: p.current_step_order for p in db.scalars(select(AccountProgress))}
    rows = []
    for a in db.scalars(select(Account).order_by(Account.id)):
        st = steps.get(a.id, [])
        cur_step = progress.get(a.id)
        row = {
            "key": a.key, "name": a.name, "linked": False,
            "step": cur_step, "steps": len(st),
            "step_name": next((s.tag for s in st if s.step_order == cur_step), ""),
            "cur": None, "prev": None, "plan": None, "act": None, "prior": None, "why": {},
        }
        if a.key == "overseas":
            row |= _overseas(db, year, month, kind, plan_no)
            row["linked"] = True
        rows.append(row)
    return {"year": year, "month": month, "kind": kind, "plan_no": plan_no or "", "unit": "원", "accounts": rows}
