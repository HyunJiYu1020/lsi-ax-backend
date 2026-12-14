"""이상 감지 기준(anomaly rules) 관리 + 스캔 — 반영 전 "이거 맞나요?".

판정 규칙은 app/shared/core/anomaly.py, 기준값은 anomaly_rules에 있다. 반영을 막지 않고 알리기만 한다.
"""

from fastapi import HTTPException
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.accounts.overseas import cost_groups
from app.accounts.overseas.cost_groups import (
    GROUP_CALC,
    VARIANCE_ROWS,
    category_label,
    resolve_leaves,
)
from app.accounts.overseas.models import OverseasFormCol
from app.shared.core import anomaly
from app.shared.core.periods import ym_month, ym_year
from app.shared.models.generic import AnomalyRule, AnomalyRuleLog
from app.accounts.overseas.schemas import (
    AnomalyFinding,
    AnomalyRuleIn,
    AnomalyRuleOut,
    AnomalyScanIn,
    AnomalyScanResult,
    VarianceBasisOut,
)
from app.accounts.overseas.services.extra_rows import check_lab_pk, check_version_type, months_by_category
from app.accounts.overseas.services.labs import ACCOUNT_KEY, current_labs
from app.accounts.overseas.services.vendor import _item_key as _vendor_key, vendor_month_rows
from app.accounts.overseas.services.versions import basis_spec, load_basis, resolve_bases


# "명"으로 적혀 오는 행(인력) — 기간 합 검사의 허용값이 다르다. 단위는 VARIANCE_ROWS에서 뽑는다.
COUNT_KEYS = {k for k, _lv, unit in VARIANCE_ROWS if unit == "hc"}


def rule_rows(db: Session) -> list[AnomalyRule]:
    # anomaly_rules는 전 계정 공용 테이블이라 계정으로 걸러야 한다.
    return list(db.scalars(select(AnomalyRule).where(AnomalyRule.account_key == ACCOUNT_KEY)))


def target_label(category_key: str, col_key: str) -> str:
    """기준을 거는 대상을 읽는 말 — "전체" · "급여 행" · "12월 열" · "급여 행 · 12월 열"."""
    parts = []
    if category_key:
        parts.append(f"{category_label(category_key)} 행")
    if col_key:
        parts.append(f"{anomaly.COL_LABELS.get(col_key, col_key)} 열")
    return " · ".join(parts) or "전체"


def rule_out(key: str, r: dict, category_key: str = "", col_key: str = "") -> AnomalyRuleOut:
    """기준 한 줄. r은 그 대상에 실제로 적용되는 값이다(기본 행은 merged_rules, 조건 행은 rule_at)."""
    # desc는 지금 값이 들어간 설명 — 화면·챗봇이 따로 조립하지 않게 서버가 완성해서 준다.
    fmt = {
        "pct": f"{r['pct']:g}" if r.get("pct") is not None else "",
        # 기준값은 $로 저장하고 사람에게는 K$로 보여준다.
        "amount": "" if r.get("amount") is None
        else f"{r['amount']:g}명" if key in anomaly.COUNT_RULES
        else f"${r['amount'] / 1000:,.1f}K".replace(".0K", "K"),
        "ratio": f"{r['ratio']:g}" if r.get("ratio") is not None else "",
    }
    base = not (category_key or col_key)
    row_kind, cols = anomaly.RULE_SCOPE[key]
    return AnomalyRuleOut(
        id=r.get("id"), rule_key=key, label=r["label"], category_key=category_key, col_key=col_key,
        target=target_label(category_key, col_key), sheet=r.get("sheet", ""),
        enabled=r["enabled"], pct=r.get("pct"), amount=r.get("amount"),
        ratio=r.get("ratio"), amount_unit="명" if key in anomaly.COUNT_RULES else "$", desc=r["desc"].format(**fmt),
        row_kind=row_kind if base else "",
        col_opts=[[c, anomaly.COL_LABELS[c]] for c in cols] if base else [],
    )


def _scoped_out(merged: dict[str, dict], key: str, s: dict) -> AnomalyRuleOut:
    """조건 행 한 줄 — 그 대상의 칸에 실제로 걸리는 값으로 채워서 준다."""
    cell = next((mon for c, mon, _ in anomaly.FORM_COLUMNS if c == s["col_key"]), None)
    eff = dict(anomaly.rule_at(merged, key, s["category_key"], cell), id=s.get("id"))
    if s.get("label"):
        eff["label"] = s["label"]
    return rule_out(key, eff, s["category_key"], s["col_key"])


def rules_list(merged: dict[str, dict]) -> list[AnomalyRuleOut]:
    """검증 항목 목록 — 항목마다 기본 행, 바로 뒤에 그 항목의 조건 행(계정 순 · 열 순)."""
    order = {k: i for i, (k, _lv, _unit) in enumerate(VARIANCE_ROWS)}
    col_no = {c: mon for c, mon, _ in anomaly.FORM_COLUMNS}
    out: list[AnomalyRuleOut] = []
    for key in anomaly.RULE_KEYS:
        out.append(rule_out(key, merged[key]))
        for s in sorted(
            merged[key]["scoped"],
            key=lambda s: (order.get(s["category_key"], -1 if not s["category_key"] else len(order)), col_no.get(s["col_key"], 0)),
        ):
            out.append(_scoped_out(merged, key, s))
    return out


def rules_out(db: Session, overrides: dict | None = None) -> list[AnomalyRuleOut]:
    return rules_list(anomaly.merged_rules(rule_rows(db), overrides))


def check_target(key: str, category_key: str, col_key: str) -> None:
    """조건 행의 대상이 그 항목에 걸 수 있는 것인지 본다 — 못 거는 조건은 판정이 한 번도 타지 않는다."""
    row_kind, cols = anomaly.RULE_SCOPE[key]
    label = anomaly.DEFAULTS[key]["label"]
    if category_key:
        if not row_kind:
            raise HTTPException(status_code=400, detail=f"'{label}'은(는) 특정 행에만 걸 수 없는 항목입니다.")
        if category_key not in cost_groups.CATEGORY_LABELS or category_key == "pct":
            raise HTTPException(status_code=400, detail=f"없는 계정입니다: {category_key!r}")
        is_group = category_key in GROUP_CALC
        if row_kind == "leaf" and is_group:
            raise HTTPException(
                status_code=400,
                detail=f"'{label}'은(는) 소계·합계 행({category_label(category_key)})이 아니라 입력 계정에 겁니다.",
            )
        if row_kind == "group" and not is_group:
            raise HTTPException(
                status_code=400,
                detail=f"'{label}'은(는) 소계·합계 행에 겁니다 — {category_label(category_key)}은(는) 입력 계정입니다.",
            )
    if col_key and col_key not in cols:
        can = " · ".join(anomaly.COL_LABELS[c] for c in cols)
        raise HTTPException(
            status_code=400,
            detail=f"'{label}'은(는) {anomaly.COL_LABELS.get(col_key, col_key)} 열에 걸 수 없습니다"
            + (f"(가능: {can})." if can else " — 열을 고를 수 없는 항목입니다."),
        )


def _snap(r: dict) -> dict:
    return {k: r.get(k) for k in anomaly.RULE_VALUE_FIELDS}


def _effective(db: Session, key: str, category_key: str, col_key: str) -> dict:
    """그 대상에 지금 걸리는 값(조건 행이 없으면 더 넓은 대상의 값)."""
    merged = anomaly.merged_rules(rule_rows(db))
    cell = next((mon for c, mon, _ in anomaly.FORM_COLUMNS if c == col_key), None)
    return anomaly.rule_at(merged, key, category_key, cell)


def upsert_rule(db: Session, body: AnomalyRuleIn) -> list[AnomalyRuleOut]:
    """기준 하나를 바꾼다(보낸 항목만). reset=true면 그 기준을 기본값으로 되돌린다.

    category_key · col_key가 있으면 그 대상의 조건 행을 바꾸고, 없으면 만든다(추가).
    바꾼 내역은 anomaly_rule_logs에 before/after로 남긴다."""
    key = anomaly.RULE_ALIASES.get(body.rule_key.strip(), body.rule_key.strip())
    if key not in anomaly.RULE_KEYS:
        raise HTTPException(
            status_code=400, detail=f"없는 기준입니다: {body.rule_key!r} (가능: {', '.join(anomaly.RULE_KEYS)})"
        )
    if body.pct is not None and not (0 < body.pct <= 10000):
        raise HTTPException(status_code=400, detail="비율(pct)은 0보다 크고 10000 이하여야 합니다.")
    if body.amount is not None and body.amount < 0:
        raise HTTPException(status_code=400, detail="금액(amount)은 0 이상이어야 합니다.")
    if body.ratio is not None and body.ratio <= 1:
        raise HTTPException(status_code=400, detail="배수(ratio)는 1보다 커야 합니다.")
    cat, col = body.category_key.strip(), body.col_key.strip()
    scoped = bool(cat or col)
    if not scoped and body.label is not None:
        raise HTTPException(status_code=400, detail="기본 검증 항목의 이름은 바꿀 수 없습니다.")
    if scoped:
        check_target(key, cat, col)
        if body.reset:
            raise HTTPException(status_code=400, detail="행·열 조건은 기본값으로 되돌리는 대신 삭제합니다.")
        if body.label is not None and len(body.label.strip()) > 40:
            raise HTTPException(status_code=400, detail="항목 이름은 40자까지입니다.")
        # 그 항목이 안 쓰는 값은 조건 행에도 받지 않는다.
        d = anomaly.DEFAULTS[key]
        for field, name in (("pct", "비율"), ("amount", "금액"), ("ratio", "배수")):
            if getattr(body, field) is not None and d[field] is None:
                raise HTTPException(status_code=400, detail=f"'{d['label']}'은(는) {name} 기준을 쓰지 않는 항목입니다.")

    row = db.scalar(
        select(AnomalyRule).where(
            AnomalyRule.account_key == ACCOUNT_KEY, AnomalyRule.rule_key == key,
            AnomalyRule.category_key == cat, AnomalyRule.col_key == col,
        )
    )
    if scoped and not row and all(getattr(body, f) is None for f in anomaly.RULE_VALUE_FIELDS):
        # 값도 사용 여부도 없이 대상만 온 추가는 받지 않는다.
        raise HTTPException(
            status_code=400,
            detail="이 대상에 따로 걸 기준이 없습니다 — 기준값을 주거나, 이 대상을 검사에서 빼려면 사용을 끄세요(enabled=false).",
        )
    # 새 조건 행은 이력의 before를 비워 추가였음을 남긴다.
    before_snap = None if scoped and not row else _snap(_effective(db, key, cat, col))
    if not row:
        d = anomaly.DEFAULTS[key]
        row = AnomalyRule(account_key=ACCOUNT_KEY, rule_key=key, category_key=cat, col_key=col)
        if not scoped:
            row.label, row.description, row.sheet = d["label"], d["desc"], anomaly.RULE_SHEETS[key]
        db.add(row)
    if scoped and body.label is not None:
        row.label = body.label.strip()
    if body.reset:
        d = anomaly.DEFAULTS[key]
        row.enabled, row.pct, row.amount, row.ratio = d["enabled"], d["pct"], d["amount"], d["ratio"]
    else:
        # None은 "안 건드림"이다(NULL로 지우는 것과 구분).
        if body.enabled is not None:
            row.enabled = body.enabled
        elif row.enabled is None:
            row.enabled = True
        if body.pct is not None:
            row.pct = body.pct
        if body.amount is not None:
            row.amount = body.amount
        if body.ratio is not None:
            row.ratio = body.ratio
    db.flush()
    after_snap = _snap(_effective(db, key, cat, col))
    if before_snap != after_snap:
        db.add(
            AnomalyRuleLog(
                account_key=ACCOUNT_KEY, rule_key=key, category_key=cat, col_key=col,
                before=before_snap, after=after_snap,
                source="reset" if body.reset else (body.source or "screen")[:10], note=body.note.strip()[:200],
            )
        )
    db.commit()
    return rules_out(db)


def change_note(db: Session, body: AnomalyRuleIn) -> str | None:
    """이 요청을 저장하면 무엇이 달라지는지 한 문장(저장하지 않는다) — 챗봇이 승인받을 때 보여 준다.

    추가/변경 구분은 DB를 봐야 알아서 서버가 만든다. 읽을 수 없는 요청은 None(거절 사유는 upsert_rule이 낸다)."""
    key = anomaly.RULE_ALIASES.get(body.rule_key.strip(), body.rule_key.strip())
    cat, col = body.category_key.strip(), body.col_key.strip()
    if key not in anomaly.RULE_KEYS or (cat and cat not in cost_groups.CATEGORY_LABELS) or (col and col not in anomaly.COL_LABELS):
        return None
    scoped = bool(cat or col)
    merged = anomaly.merged_rules(rule_rows(db))
    own = next((s for s in merged[key]["scoped"] if s["category_key"] == cat and s["col_key"] == col), None)
    cell = next((mon for c, mon, _ in anomaly.FORM_COLUMNS if c == col), None)
    before = anomaly.rule_at(merged, key, cat, cell)
    after = dict(before)
    if body.reset:
        after.update({f: anomaly.DEFAULTS[key][f] for f in anomaly.RULE_VALUE_FIELDS})
    else:
        after.update({f: getattr(body, f) for f in ("pct", "amount", "ratio") if getattr(body, f) is not None})
        # 새 조건 행은 따로 끄지 않는 한 켜진 채로 생긴다(upsert_rule과 같은 규칙).
        after["enabled"] = body.enabled if body.enabled is not None else (True if scoped and not own else before["enabled"])
    old_name = (own or {}).get("label") or merged[key]["label"]
    name = (body.label or "").strip() or old_name if scoped else old_name
    who = f"{name} · {target_label(cat, col)}"
    was, now = rule_out(key, before, cat, col).desc, rule_out(key, after, cat, col).desc
    if scoped and not own:
        how = now if after["enabled"] else "이 대상은 검사하지 않음"
        return f"검증 항목을 추가합니다 — {who}: {how}. 이 대상에만 적용되고 나머지는 지금 기준 그대로입니다."
    if body.reset:
        return f"검증 항목을 기본값으로 되돌립니다 — {who}: {now}"
    if before["enabled"] and not after["enabled"]:
        return f"검증 항목을 끕니다 — {who}"
    if after["enabled"] and not before["enabled"]:
        return f"검증 항목을 켭니다 — {who}: {now}"
    if was != now:
        return f"검증 항목 기준을 바꿉니다 — {who}: {was} → {now}"
    if name != old_name:
        return f"검증 항목 이름을 바꿉니다 — {old_name} → {who}"
    return f"바뀌는 것이 없습니다 — {who}: 이미 '{now}'입니다."


def delete_note(db: Session, rule_id: int) -> str | None:
    """이 줄을 지우면 무엇이 없어지는지 한 문장(지우지 않는다) — 챗봇이 삭제 승인을 받을 때 보여 준다.
    없는 줄 · 기본 항목은 None(거절 사유는 delete_rule이 낸다)."""
    r = next((x for x in rules_out(db) if x.id == rule_id and (x.category_key or x.col_key)), None)
    if r is None:
        return None
    return f"검증 항목을 삭제합니다 — {r.label} · {r.target}: {r.desc}. 삭제하면 이 대상은 더 넓은 대상의 기준(전체 등)을 따릅니다."


def delete_rule(db: Session, rule_id: int, source: str = "screen", note: str = "") -> list[AnomalyRuleOut]:
    """조건 행 하나를 지운다. 그 대상은 다시 더 넓은 기준(행 · 열 · 전체)을 따른다.

    기본 행은 지우지 않는다(다시 켤 자리가 사라진다) — 안 쓰려면 사용을 끈다."""
    row = db.scalar(select(AnomalyRule).where(AnomalyRule.id == rule_id, AnomalyRule.account_key == ACCOUNT_KEY))
    if not row:
        raise HTTPException(status_code=404, detail="없는 기준입니다.")
    if not (row.category_key or row.col_key):
        raise HTTPException(status_code=400, detail="기본 검증 항목은 삭제할 수 없습니다 — 사용을 끄세요.")
    key, cat, col = row.rule_key, row.category_key, row.col_key
    before_snap = _snap(_effective(db, key, cat, col)) if key in anomaly.RULE_KEYS else None
    db.delete(row)
    db.add(
        AnomalyRuleLog(
            account_key=ACCOUNT_KEY, rule_key=key, category_key=cat, col_key=col,
            before=before_snap, after=None, source=(source or "screen")[:10], note=(note or "").strip()[:200],
        )
    )
    db.commit()
    return rules_out(db)


def scan_pks(db: Session, lab_pk: str, lab_wide: bool) -> list[str]:
    """검사가 읽을 자리(pk) 목록. lab_wide면 같은 연구소의 파트 전부(연구소 단위 시트와 맞대므로).
    총계 행(part_code=TOTAL)은 빼고 센다 — 넣으면 두 번 세어진다."""
    if not lab_wide:
        return [lab_pk]
    labs = current_labs(db)
    lab_code = next((lab.lab_code for lab in labs if lab.pk == lab_pk), lab_pk)
    return [
        lab.pk for lab in labs
        if lab.lab_code == lab_code and (lab.part_code or "").upper() != "TOTAL"
    ] or [lab_pk]


def _sum_by_category(parts: list[dict[str, list]]) -> dict[str, list[float]]:
    """pk별 {계정 → 월 배열} 여러 벌을 계정별로 더한다(파트 합)."""
    out: dict[str, list[float]] = {}
    for one in parts:
        for cat, months in (one or {}).items():
            acc = out.setdefault(cat, [])
            for i, v in enumerate(months or []):
                if i < len(acc):
                    acc[i] += float(v or 0)
                else:
                    acc.append(float(v or 0))
    return out


def resolved_bases(db: Session, body: AnomalyScanIn) -> dict[str, VarianceBasisOut] | None:
    """이 검사의 비교 기준(prev · prior · plan)을 증감분석과 같은 해석기로 푼다. 기준 연월을 읽을
    수 없으면 None — 지어내지 않는다."""
    ym = body.yyyymm or 0
    if not (2000 <= ym_year(ym) <= 2999 and 1 <= ym_month(ym) <= 12):
        return None
    return {b.key: b for b in resolve_bases(db, ym, body.version_type).bases}


def analysis_bases(
    db: Session, body: AnomalyScanIn, by_key: dict[str, VarianceBasisOut] | None
) -> tuple[dict[str, dict | None], list[tuple[str, str]]]:
    """증감분석 세 열(PLAN · 전실행 · 당월)을 맞대볼 본사 값 + 못 구한 것의 이유.

    비교 기준은 서버가 정한다(resolve_bases). 이쪽은 연구소 단위 시트라 파트 합으로 읽는다.
    당월 열은 같은 파일로 온 비용 시트(body.cost_vals)와 맞댄다 — 반영 전이라 DB에 아직 없다.
    """
    out: dict[str, dict | None] = {"plan": None, "prev": None, "cur": None}
    skipped: list[tuple[str, str]] = []
    if not body.analysis:
        return out, skipped
    if by_key is None:
        return out, [("analysis_prev", "증감분석 대조 — 기준 연월(yyyymm)을 읽을 수 없습니다")]
    pks = set(scan_pks(db, body.lab_pk, body.base_lab_wide))

    for key, rule_key in (("plan", "analysis_plan"), ("prev", "analysis_prev")):
        b = by_key.get(key)
        label = anomaly.DEFAULTS[rule_key]["label"]
        if b is None or not b.has_data:
            note = (b.fallback_note if b else "") or "비교할 값이 없습니다"
            skipped.append((rule_key, f"{label} — {note}"))
            continue
        # 파트가 나뉜 연구소는 계정별로 더해야 연구소 단위 시트와 같은 자리가 된다.
        loaded = load_basis(db, basis_spec(b), pks)
        out[key] = _sum_by_category([loaded.get(pk, {}) for pk in pks])

    if body.cost_vals:
        out["cur"] = {k: list(v or []) for k, v in body.cost_vals.items()}
    else:
        skipped.append((
            "analysis_cur",
            f"{anomaly.DEFAULTS['analysis_cur']['label']} — 같은 파일의 비용 시트 값이 이 검사에"
            " 함께 오지 않았습니다",
        ))
    return out, skipped


def base_months(db: Session, lab_pk: str, version_type: str, ym: int, lab_wide: bool) -> dict[str, list[float]]:
    """급변·단위 검사가 비교할 전실행 값. lab_wide면 파트를 전부 더한다(scan_pks와 같은 이유)."""
    if not lab_wide:
        return months_by_category(db, lab_pk, version_type, ym)
    pks = scan_pks(db, lab_pk, True)
    out: dict[str, list[float]] = {}
    for pk in pks:
        for cat, months in months_by_category(db, pk, version_type, ym).items():
            acc = out.setdefault(cat, [])
            for i, v in enumerate(months):
                if i < len(acc):
                    acc[i] += float(v or 0)
                else:
                    acc.append(float(v or 0))
    return out


def base_outs_rows(
    db: Session, body: AnomalyScanIn, prev: VarianceBasisOut | None, no_base: str
) -> tuple[list[dict] | None, str]:
    """외주용역 건별 대조(outs_prev)가 비교할 전실행 건 목록과, 못 구했을 때의 이유.

    외주용역은 연구소 단위로 저장되어 연구소 코드로 읽는다. 전실행에 상세가 없으면 None(전부 "신규" 방지)."""
    if prev is None or not prev.has_data:
        return None, no_base
    lab_code = next((lab.lab_code for lab in current_labs(db) if lab.pk == body.lab_pk), body.lab_pk.split(":")[0])
    rows = vendor_month_rows(
        db, prev.version_type, prev.yyyymm, ym_year(body.yyyymm), lab_code, prev.version_code or ""
    ).get(lab_code)
    if not rows:
        return None, f"전실행({prev.resolved_label})에 이 연구소 외주용역 상세가 없습니다"
    return [
        {
            "key": _vendor_key(r),
            "label": " · ".join(x for x in (r.company, r.project, r.description) if x) or "(이름 없음)",
            "months": months,
        }
        for r, months in rows
    ], ""


def form_period_cols(db: Session, yyyymm: int | None) -> set[str] | None:
    """그 달 비용 시트 양식의 기간 열 키 — 월 12개는 늘 있고, 1Q · 2Q · 3Q · 4Q · 연간은 [업로드 양식 관리]에서 뺐으면 없다.
    달을 모르면 None(양식 전부로 본다)."""
    if not yyyymm:
        return None
    ym = int(str(yyyymm)[:6])
    keys = set(db.scalars(
        select(OverseasFormCol.fixed_key).where(
            OverseasFormCol.sheet == "cost", OverseasFormCol.fixed_key.in_(("q1", "q2", "q3", "q4", "y")),
            OverseasFormCol.from_yyyymm <= ym,
            or_(OverseasFormCol.to_yyyymm.is_(None), OverseasFormCol.to_yyyymm > ym),
        )
    ))
    return {f"m{m}" for m in range(1, 13)} | keys


def scan(db: Session, body: AnomalyScanIn) -> AnomalyScanResult:
    """업로드 값(또는 이미 저장된 값)을 기준에 걸어 본다. 반영을 막지 않고 목록만 돌려준다.

    vals를 주면 그 값으로(반영 대기 파일), 안 주면 DB 저장값으로 검사한다([계정 확정] 전 재검사).
    전실행에 값이 없으면 그 검사는 건너뛰고 skipped로 알린다 — 조용히 빠지면 "이상 없음"으로 읽힌다."""
    check_lab_pk(db, body.lab_pk, allow_all=True)
    # 경영계획은 파일 값만으로 하는 검사만 한다(전실행 · 달이 없다, yyyymm은 계획 연도만 뜻한다).
    # 저장된 값으로 하는 재검사는 속보 · 실적만이다.
    plan = body.version_type == "plan"
    if not plan:
        check_version_type(body.version_type)
    elif body.vals is None and body.outs_rows is None and body.analysis is None:
        raise HTTPException(status_code=400, detail="경영계획은 업로드 파일 값으로만 검사합니다(vals가 필요합니다).")
    vals = body.vals
    if vals is None:
        vals = {} if plan else months_by_category(db, body.lab_pk, body.version_type, body.yyyymm)
    by_key = None if plan else resolved_bases(db, body)
    prev = (by_key or {}).get("prev")
    base_vals = None
    skipped: list[str] = []
    if prev is not None and prev.has_data:
        base_vals = base_months(
            db, body.lab_pk, prev.version_type, prev.yyyymm, body.base_lab_wide
        ) or None
    off = max(0, body.year_offset or 0)
    if off and base_vals:
        # 다음 해 시트는 전실행의 같은 해 값과 비교한다(아니면 모든 칸이 급변으로 걸린다).
        base_vals = {k: list(v[off * 12 : off * 12 + 12]) for k, v in base_vals.items() if any(x for x in v[off * 12 : off * 12 + 12])} or None
    # 전실행이 무엇이었는지 응답에 싣는다. 데이터가 없으면 다른 버전으로 대신하지 않는다.
    base_label = prev.resolved_label if prev is not None and prev.has_data else ""
    no_base = (
        (prev.fallback_note if prev is not None and not prev.has_data else "")
        or (f"비교할 전실행({base_label}) 값이 없습니다" if base_label else "비교할 전실행 값이 없습니다")
    )
    if plan:
        no_base = "경영계획에는 전실행이 없습니다"
    elif off and base_vals is None and base_label:
        no_base = f"전실행({base_label})에 다음 해 값이 없습니다"
    if base_vals is None:
        skipped.append(f"급변·단위(배수) — {no_base}")

    rules = anomaly.merged_rules(rule_rows(db), body.overrides)
    base_outs = None
    if body.outs_rows and rules["outs_prev"]["enabled"] and not plan:
        base_outs, why = base_outs_rows(db, body, prev, no_base)
        if base_outs is None:
            skipped.append(f"{rules['outs_prev']['label']} — {why}")
    if anomaly.any_on(rules, "actual_changed") and body.vals and not plan:
        if base_vals is None:
            skipped.append(f"{rules['actual_changed']['label']} — {no_base}")
        elif off:
            skipped.append(f"{rules['actual_changed']['label']} — 다음 해 시트에는 실적 달이 없습니다")
        elif not body.basis_month:
            skipped.append(f"{rules['actual_changed']['label']} — 기준월(basis_month)이 오지 않았습니다")
    # 증감분석 세 열의 비교 상대. 못 구한 열은 이유를 skipped로 올린다.
    abases, abase_skipped = ({}, []) if plan else analysis_bases(db, body, by_key)
    skipped += [msg for rule_key, msg in abase_skipped if anomaly.any_on(rules, rule_key)]
    findings = anomaly.detect(
        vals={k: list(v or []) for k, v in vals.items()},
        base_vals=base_vals,
        sums=body.sums,
        reasons=body.reasons,
        rules=rules,
        group_calc=GROUP_CALC,
        label_of=category_label,
        leaves_of=resolve_leaves,
        periods=body.periods,
        outs_rows=[r.model_dump() for r in body.outs_rows] if body.outs_rows else None,
        analysis=body.analysis,
        analysis_bases=abases,
        basis_month=None if off else body.basis_month,
        cols=body.cols,
        want_cols=form_period_cols(db, body.yyyymm),
        count_keys=COUNT_KEYS,
        cost_vals=body.cost_vals,
        outs_file_total=body.outs_total.model_dump() if body.outs_total else None,
        base_outs_rows=base_outs,
        sum_periods=body.sum_periods,
        avg_keys=cost_groups.PERIOD_AVG,
    )
    if not body.sums and not body.sum_periods and anomaly.any_on(rules, "sum_mismatch"):
        skipped.append("합계 불일치 — 파일에 소계·합계 행이 없습니다")
    # 열 목록은 업로드 파싱만 안다 — 저장값 재검사는 이 검사를 건너뛰고 밝힌다.
    if body.cols is None and rules["missing_column"]["enabled"]:
        skipped.append("열 누락 — 파일의 열 목록이 이 검사에 함께 오지 않았습니다")
    # 못 한 검사는 반드시 밝힌다. 문구는 아는 것("이 검사에 쓸 값이 왔는가")까지만 적는다.
    if not body.periods and not body.outs_rows and anomaly.any_on(rules, "period_mismatch"):
        skipped.append("기간 합 불일치 — 파일의 1Q~4Q·연간 칸에 값이 없습니다")
    # 증감분석 대조 세 기준 + 당월 빈칸. 쓰는 재료가 열마다 달라서 열 단위로 밝힌다.
    ANALYSIS_RULES = ("analysis_plan", "analysis_prev", "analysis_cur")
    if not body.analysis:
        # 카드마다 따로 검사하므로 비용 카드에는 증감분석 값이 없다 — "시트가 안 왔다"로 적지 않는다.
        for key in ANALYSIS_RULES + ("analysis_missing",):
            if anomaly.any_on(rules, key):
                skipped.append(f"{rules[key]['label']} — 증감분석 값이 이 검사에 함께 오지 않았습니다")
    else:
        # 값은 왔는데 그 열이 통째로 비어 있는 경우도 밝힌다.
        for key, field in zip(ANALYSIS_RULES, ("plan", "prev", "cur")):
            if not anomaly.any_on(rules, key) or abases.get(field) is None:
                continue  # 비교 상대가 없는 건 위 abase_skipped가 이미 적었다
            if not any(
                ((blocks or {}).get(b) or {}).get(field) is not None
                for blocks in body.analysis.values()
                for b in ("y", "m")
            ):
                skipped.append(f"{rules[key]['label']} — 증감분석 시트의 그 열이 비어 있습니다")
    if body.analysis and not body.basis_month and anomaly.any_on(rules, "analysis_prev"):
        # 당월 블록은 "기준월 한 칸"과 맞대므로 몇 월인지 모르면 검사할 수 없다(연간 블록만 본다).
        skipped.append("증감분석 당월 블록 대조 — 기준월(basis_month)이 오지 않았습니다")
    if (body.outs_rows or body.outs_total) and rules["outs_cost"]["enabled"]:
        if not body.outs_total:
            skipped.append(f"{rules['outs_cost']['label']} — 외주용역 시트에 Total 줄이 없습니다")
        elif not (body.cost_vals or {}).get("outs"):
            skipped.append(f"{rules['outs_cost']['label']} — 같은 파일 비용 시트의 외주용역비가 이 검사에 함께 오지 않았습니다")
    if base_vals is None and anomaly.any_on(rules, "new_category"):
        skipped.append(f"{rules['new_category']['label']} — {no_base}")
    counts: dict[str, int] = {}
    for f in findings:
        counts[f["rule"]] = counts.get(f["rule"], 0) + 1
    return AnomalyScanResult(
        lab_pk=body.lab_pk,
        findings=[AnomalyFinding(**f) for f in findings],
        counts=counts,
        rules=rules_list(rules),
        skipped=skipped,
        base_label=base_label,
    )
