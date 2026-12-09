"""증감사유 업로드 시트 저장 — 연구소×버전×항목×구간 키로 upsert(누적).

전용 API와 `PUT /overseas/state`가 같은 함수를 부른다.
외주용역·CP와 달리 전체 교체가 아니라 보낸 것만 누적 반영한다 — 다른 항목의 사유가 사라지면 안 된다.
"""

import asyncio

from fastapi import BackgroundTasks, HTTPException
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.shared.core.plan_lock import plan_year_closed
from app.db.session import SessionLocal
from app.accounts.overseas.models import OverseasReasonRow
from app.accounts.overseas.schemas import ReasonRow
from app.accounts.overseas.services.labs import ACCOUNT_KEY
from app.accounts.overseas.services.variance import cache_translation
from app.accounts.overseas.services.versions import row_version_key
from app.shared.core.guidelines import guide_fingerprint, guidelines_text
from app.shared.core.reason_translate import engine_label, normalize, resolve_provider, translate_batch
from app.shared.core.values import source_hash
from app.shared.models.generic import TextTranslation

# 업로드가 덮어쓰는 칸(키 열 제외).
_SET_COLS = (
    "mon_label", "plan_value", "prev_value", "cur_value", "diff_plan", "diff_prev",
    "remark_plan", "remark_prev", "prev_label", "cur_label", "source_file", "extra",
)


def resolve_row_keys(db: Session, rows: list, default_yyyymm: int, label: str) -> dict[int, tuple[int, str]]:
    """행마다 저장 자리 (yyyymm, version_code). 속보·실적은 (그 달, ''), 경영계획은 (계획 연도*100+1, 차수)다
    (versions.row_version_key). 행에 기준월이 없으면 default_yyyymm을 쓰고, 둘 다 없으면 400.
    외주용역도 같은 함수를 쓴다 — 두 시트가 같은 버전에 붙어야 한다."""
    out: dict[int, tuple[int, str]] = {}
    seen: dict[tuple[str, str, int], tuple[int, str]] = {}
    for r in rows:
        ym = r.yyyymm or default_yyyymm
        if not ym:
            raise HTTPException(status_code=400, detail=f"{label} 행에 기준월(yyyymm)이 없다.")
        # 업로드 행은 차수를 반드시 밝혀야 한다 — ★ 차수로 채우면 다른 차수 회신이 ★ 자리를 덮는다.
        if r.version_type == "plan" and not r.version_code:
            raise HTTPException(status_code=400, detail=f"경영계획 {label} 행에 차수(version_code)가 없다.")
        k = (r.version_type, r.version_code, ym)
        if k not in seen:
            seen[k] = row_version_key(db, r.version_type, r.version_code, ym)
        out[id(r)] = seen[k]
    return out


def upsert_reason_rows(
    db: Session, rows: list[ReasonRow], known_lab_codes: set[str], default_yyyymm: int = 0
) -> int:
    """보낸 행을 키로 upsert한다. 반영된 행 수를 돌려준다.

    default_yyyymm은 행에 기준월이 없을 때 채울 값이다 — 둘 다 없으면 400.
    commit은 호출부가 한다(다른 쓰기와 한 트랜잭션으로 묶는다).
    """
    unknown = {r.lab_code for r in rows if r.lab_code not in known_lab_codes}
    if unknown:
        raise HTTPException(status_code=400, detail=f"알 수 없는 연구소 코드(증감사유): {sorted(unknown)}")

    key_of = resolve_row_keys(db, rows, default_yyyymm, "증감사유")
    # 마감된 연도의 경영계획 자리는 막지 않고 건너뛴다 — 화면이 모든 자리를 같이 다시 보낸다.
    rows = [r for r in rows if not (r.version_type == "plan" and plan_year_closed(key_of[id(r)][0] // 100))]

    # 같은 키가 두 번 들어오면 마지막 값이 이긴다(한 문장 안 중복 키는 ON CONFLICT가 거부한다).
    # 키에 version_type은 넣지 않고(자리마다 한 벌씩 늘어난다) version_code는 넣는다(차수 구분).
    dedup: dict[tuple, ReasonRow] = {
        (r.lab_code, *key_of[id(r)], r.category_key, r.block): r for r in rows
    }
    if not dedup:
        return 0

    stmt = pg_insert(OverseasReasonRow).values(
        [
            {
                "lab_code": r.lab_code, "version_type": r.version_type,
                "yyyymm": key_of[id(r)][0], "version_code": key_of[id(r)][1],
                "category_key": r.category_key, "block": r.block,
                "mon_label": r.mon_label, "plan_value": r.plan_value, "prev_value": r.prev_value,
                "cur_value": r.cur_value, "diff_plan": r.diff_plan, "diff_prev": r.diff_prev,
                "remark_plan": r.remark_plan, "remark_prev": r.remark_prev, "prev_label": r.prev_label,
                "cur_label": r.cur_label, "source_file": r.source_file, "extra": r.extra,
            }
            for r in dedup.values()
        ]
    )
    db.execute(
        stmt.on_conflict_do_update(
            index_elements=["lab_code", "yyyymm", "version_code", "category_key", "block", "scenario_code"],
            # uploaded_at도 갱신한다 — 덮어쓴 시각이 맞는 값이고, state_token이 이 값으로 변화를 알아챈다.
            set_={**{k: getattr(stmt.excluded, k) for k in _SET_COLS}, "uploaded_at": func.now()},
        )
    )
    return len(dedup)

# ---------- 업로드 시점 번역 ----------
# 업로드할 때 한 번 번역해 DB에 넣어 두면 조회는 늘 같은 값을 읽는다.
# 실패해도 업로드를 막지 않는다 — 조회 때 POST /overseas/reason-translate가 같은 캐시로 다시 시도한다.
MAX_PREWARM = 120


def reason_texts(rows: list[ReasonRow]) -> list[str]:
    """업로드된 증감사유 행에서 번역할 원문만 골라 중복 없이 모은다.

    정규화해서 모은다 — 공백만 다른 같은 문장을 한 번만 번역한다(캐시 키와 같은 규칙).
    """
    seen: dict[str, None] = {}
    for r in rows:
        for raw in (r.remark_plan, r.remark_prev):
            t = normalize(raw or "")
            if t:
                seen.setdefault(t, None)
    return list(seen)[:MAX_PREWARM]


async def prewarm_reason_translations(db: Session, rows: list[ReasonRow], provider: str | None = None) -> dict:
    """업로드된 증감사유를 번역해 캐시(text_translations)에 넣는다. 돌려주는 값은 집계뿐이다.

    이미 같은 지침으로 번역해 둔 원문은 건너뛴다(재업로드가 흔하다).
    """
    texts = reason_texts(rows)
    out = {"total": len(texts), "cached": 0, "translated": 0, "error": ""}
    if not texts:
        return out

    gh = guide_fingerprint(db, ACCOUNT_KEY, "translate")
    have = {
        r.source_hash
        for r in db.scalars(
            select(TextTranslation).where(
                TextTranslation.source_hash.in_([source_hash(t) for t in texts]),
                TextTranslation.guide_hash == gh,
                TextTranslation.ko_text != "",
            )
        )
    }
    todo = [t for t in texts if source_hash(t) not in have]
    out["cached"] = len(texts) - len(todo)
    if not todo:
        return out

    # provider를 먼저 확정한다 — engine_label은 확정된 공급자 이름만 받는다(None이면 KeyError).
    try:
        prov = resolve_provider(provider)
        result = await translate_batch(todo, prov, guidelines=guidelines_text(db, ACCOUNT_KEY, "translate"))
    except HTTPException as e:
        # 번역만 못 하고 업로드는 그대로 끝낸다. 조회 때 다시 시도한다.
        out["error"] = str(e.detail)
        return out

    label = engine_label(prov)
    for text, ko in zip(todo, result):
        if not ko:
            continue
        cache_translation(db, text, ko, label, gh)
        out["translated"] += 1
    return out


def prewarm_in_background(background: BackgroundTasks, rows: list[ReasonRow]) -> None:
    """번역을 응답 **뒤에** 돌리도록 예약한다. 저장은 기다리지 않는다.

    PUT /overseas/state는 모든 저장이 지나가는 길이라 번역을 기다리게 하지 않는다.
    요청 세션은 응답과 함께 닫히므로 자기 세션을 새로 연다. 예외는 삼킨다(저장은 이미 끝났다).
    """
    if not rows:
        return
    texts = reason_texts(rows)
    if not texts:
        return

    def run() -> None:
        db = SessionLocal()
        try:
            asyncio.run(prewarm_reason_translations(db, rows))
        except Exception:
            pass
        finally:
            db.close()

    background.add_task(run)
