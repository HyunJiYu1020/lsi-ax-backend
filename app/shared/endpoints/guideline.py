"""업무 지침 등록·조회·삭제. 전 계정 공용.

프롬프트에 넣는 쪽은 app/shared/core/guidelines.py가 맡는다.
"""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.shared.core.guidelines import (
    APPLIES_TO,
    duplicate_hint,
    read_guidelines,
    same_topic_elsewhere,
    same_topic_hint,
    similar_guidelines,
)
from app.shared.models.account import Account
from app.shared.models.generic import Guideline
from app.shared.schemas.guideline import GuidelineIn, GuidelineOut

router = APIRouter()


def _check(body_account_key: str, applies_to: str, db: Session) -> None:
    if applies_to not in APPLIES_TO:
        raise HTTPException(400, f"applies_to는 {' | '.join(APPLIES_TO)}만 가능합니다.")
    # 빈 문자열은 "전 계정 공통"이라 통과. FK가 없어서 여기가 계정 존재 확인의 유일한 방어선이다.
    if body_account_key and not db.scalar(select(Account.key).where(Account.key == body_account_key)):
        raise HTTPException(400, f"없는 계정입니다: {body_account_key!r}")


def _out(g: Guideline, replaced_text: str = "") -> GuidelineOut:
    return GuidelineOut(
        topic=g.topic, text=g.text, account_key=g.account_key, applies_to=g.applies_to,
        source=g.source, updated_at=g.updated_at, replaced_text=replaced_text,
    )


@router.get("/guidelines", response_model=list[GuidelineOut])
def list_guidelines(
    account_key: str = "", applies_to: str = "all", db: Session = Depends(get_db)
) -> list[GuidelineOut]:
    """그 계정·그 기능에 걸리는 지침 목록. 전 계정 공통 지침도 같이 내려간다."""
    _check(account_key, applies_to, db)
    return [_out(g) for g in read_guidelines(db, account_key, applies_to)]


@router.put("/guidelines", response_model=GuidelineOut)
def upsert_guideline(body: GuidelineIn, db: Session = Depends(get_db)) -> GuidelineOut:
    """지침을 등록한다. 같은 (계정·적용범위·주제)면 덮어쓰고 그 전 문장을 replaced_text로 돌려준다.

    주제가 다른데 뜻이 겹치는 지침은 409로 막고 후보를 돌려준다(confirm_new_topic=true면 통과)."""
    topic, text = body.topic.strip(), body.text.strip()
    if not topic:
        raise HTTPException(400, "topic(지침 주제)이 비어 있습니다.")
    if not text:
        raise HTTPException(400, "text(지침 문장)가 비어 있습니다. 지침을 없애려면 DELETE를 쓰세요.")
    _check(body.account_key, body.applies_to, db)

    prev = db.scalar(
        select(Guideline).where(
            Guideline.account_key == body.account_key,
            Guideline.applies_to == body.applies_to,
            Guideline.topic == topic,
        )
    )
    replaced_text = prev.text if prev and prev.text != text else ""

    # 같은 주제가 없을 때만 중복을 본다(있으면 교체다). 409인 이유: 입력이 틀린 게 아니라
    # 저장된 것과 충돌한 것이고, 사용자가 답하면 같은 입력이 그대로 통과한다.
    if prev is None and not body.confirm_new_topic:
        # 같은 주제가 다른 범위에 있으면 덮어쓰지 못하고 두 줄이 된다 — 낱말 겹침보다 확실한 중복이라 먼저 본다.
        elsewhere = same_topic_elsewhere(db, body.account_key, body.applies_to, topic)
        if elsewhere:
            raise HTTPException(409, same_topic_hint(elsewhere, topic))
        dups = similar_guidelines(db, body.account_key, body.applies_to, topic, text)
        if dups:
            raise HTTPException(409, duplicate_hint(dups, topic))

    stmt = pg_insert(Guideline).values(
        account_key=body.account_key, applies_to=body.applies_to, topic=topic,
        text=text, source=body.source,
    )
    stmt = stmt.on_conflict_do_update(
        constraint="uq_guidelines_topic",
        set_={"text": text, "source": body.source, "updated_at": func.now()},
    ).returning(Guideline)
    saved = db.scalars(stmt).one()
    db.commit()
    return _out(saved, replaced_text)


@router.delete("/guidelines")
def delete_guideline(
    topic: str, account_key: str = "", applies_to: str = "all", db: Session = Depends(get_db)
) -> dict[str, str | int]:
    """지침을 지운다 — 다음 요청부터 프롬프트에 안 들어간다."""
    _check(account_key, applies_to, db)
    deleted = db.execute(
        delete(Guideline).where(
            Guideline.account_key == account_key,
            Guideline.applies_to == applies_to,
            Guideline.topic == topic.strip(),
        )
    ).rowcount
    db.commit()
    if not deleted:
        raise HTTPException(404, f"등록된 지침이 없습니다: {topic!r}")
    return {"deleted": deleted, "topic": topic}
