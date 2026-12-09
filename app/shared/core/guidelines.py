"""업무 지침(guidelines) 읽기 + 프롬프트 블록 만들기.

적용 범위는 계정(전 계정 공통 + 그 계정)과 기능(all + 그 기능) 두 축이 겹쳐서 걸린다.
넓은 것 → 좁은 것 순으로 내보내 좁은 지침이 더 구체적인 지시로 읽히게 한다.
"""

import hashlib
import re
from typing import Any

from sqlalchemy import select, true
from sqlalchemy.orm import Session

from app.shared.models.generic import Guideline

# applies_to에 쓸 수 있는 값. 모델의 CheckConstraint와 같은 목록이어야 한다.
APPLIES_TO = ("all", "chat", "variance_reason", "translate")
# 사람에게 보여줄 적용 범위 이름. 승인 카드(chat.py)와 중복 확인 문구가 같은 말을 써야 한다.
SCOPE_LABELS = {
    "all": "어디서나", "chat": "대화 답변", "variance_reason": "증감사유 초안", "translate": "회신 번역"
}


def read_guidelines(db: Session, account_key: str = "", applies_to: str = "all") -> list[Guideline]:
    """그 계정·그 기능에 걸리는 지침을 넓은 것 → 좁은 것 순으로 돌려준다.

    account_key가 비어 있으면 전 계정 공통만, applies_to가 'all'이면 전 기능 공통만 준다.
    """
    account_keys = [""] if not account_key else ["", account_key]
    scopes = ["all"] if applies_to == "all" else ["all", applies_to]
    rows = db.scalars(
        select(Guideline)
        .where(Guideline.account_key.in_(account_keys), Guideline.applies_to.in_(scopes))
        .order_by(Guideline.account_key, Guideline.applies_to, Guideline.topic)
    ).all()
    # 전 계정("") → 계정별, all → 기능별 순. 사전순으로는 'all'이 'chat'보다 뒤라 다시 정렬한다.
    return sorted(rows, key=lambda g: (g.account_key != "", g.applies_to != "all", g.topic))


def guidelines_text(db: Session, account_key: str = "", applies_to: str = "all") -> str:
    """지침을 프롬프트에 넣을 블록 문자열로 만든다. 걸리는 지침이 없으면 빈 문자열.

    주제를 대괄호로 보여줘야 모델이 같은 주제의 기존 지침을 알아차리고 새로 등록하지 않는다.
    """
    rows = read_guidelines(db, account_key, applies_to)
    if not rows:
        return ""
    return "\n".join(f"- [{g.topic}] {g.text}" for g in rows)


def guide_fingerprint(db: Session, account_key: str = "", applies_to: str = "all") -> str:
    """지금 걸려 있는 지침의 지문(16자). 지침이 없으면 빈 문자열.

    번역 캐시(text_translations.guide_hash)에 쓴다 — 지침이 바뀌면 캐시가 미스가 되어 다시 번역된다.
    지침이 없을 때 빈 문자열이라 지침 없이 캐시된 행은 그대로 유효하다.
    """
    text = guidelines_text(db, account_key, applies_to)
    if not text:
        return ""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


# ---------- 같은 뜻을 다른 주제로 또 등록하는 것 막기 ----------
# topic 덮어쓰기는 주제를 조금씩 달리 말한 중복("금액 단위" → "금액 표기")을 못 막는다.

# 겹쳐도 "같은 주제"의 근거가 못 되는 낱말. 안 빼면 무관한 지침이 매번 후보로 올라온다.
STOP_WORDS = {
    "쓴다", "써라", "적는다", "적어라", "한다", "해라", "하라", "하고", "말고", "마라",
    "않는다", "없다", "있다", "된다", "같이", "함께", "반드시", "항상", "모두", "먼저",
    "그리고", "또는", "경우", "지침", "규칙",
}
# 한글 조사 — "금액은"과 "금액"이 같은 낱말로 보여야 한다. 떼고 두 글자 이상 남을 때만 뗀다.
PARTICLES = ("으로", "에서", "까지", "라고", "은", "는", "이", "가", "을", "를", "의", "에", "도", "만", "로")
# 한 번에 보여줄 후보 수 상한. 넷 다섯 개를 늘어놓으면 사용자가 고르기 더 어렵다.
MAX_DUP_CANDIDATES = 3


def _strip_particle(word: str) -> str:
    if not re.fullmatch(r"[가-힣]+", word):
        return word
    for p in PARTICLES:
        if word.endswith(p) and len(word) - len(p) >= 2:
            return word[: -len(p)]
    return word


def content_words(*texts: str) -> set[str]:
    """뜻을 담는 낱말만 남긴다. 한 글자는 버린다 — 한글 한 글자는 조사·의존명사가 대부분이다."""
    words = set()
    for text in texts:
        for raw in re.split(r"[^0-9A-Za-z가-힣]+", str(text or "").lower()):
            word = _strip_particle(raw)
            if len(word) >= 2 and word not in STOP_WORDS:
                words.add(word)
    return words


def similar_guidelines(
    db: Session, account_key: str, applies_to: str, topic: str, text: str
) -> list[Guideline]:
    """이미 있는 지침 중 "같은 주제를 다르게 말한 것"일 수 있는 후보. 없으면 빈 리스트.

    낱말 겹침으로 뜻을 단정할 수 없어 자동으로 합치거나 거절하지 않고, 사용자에게 물을 후보만 준다.
    범위는 같은 프롬프트에 실릴 수 있는 지침 전부이고, 같은 topic 행(교체)은 뺀다.
    """
    account_cond, scope_cond = _scope_conds(account_key, applies_to)
    rows = db.scalars(
        select(Guideline).where(
            account_cond, scope_cond, Guideline.topic != topic.strip()
        )
    ).all()

    new_words = content_words(topic, text)
    if not new_words:
        return []
    scored = []
    for g in rows:
        shared = new_words & content_words(g.topic, g.text)
        if shared:
            scored.append((len(shared), g))
    # 겹치는 낱말이 많은 것부터. 같으면 주제 사전순이라 같은 입력에 항상 같은 순서로 묻는다.
    scored.sort(key=lambda pair: (-pair[0], pair[1].topic))
    return [g for _, g in scored[:MAX_DUP_CANDIDATES]]


def _scope_conds(account_key: str, applies_to: str) -> tuple[Any, Any]:
    """그 지침과 같은 프롬프트에 실릴 수 있는 지침의 조건(계정 · 적용 범위)."""
    account_cond = true() if not account_key else Guideline.account_key.in_(["", account_key])
    scope_cond = true() if applies_to == "all" else Guideline.applies_to.in_(["all", applies_to])
    return account_cond, scope_cond


def current_guideline(db: Session, account_key: str, applies_to: str, topic: str) -> Guideline | None:
    """저장하면 덮어쓰게 될 지침 — 계정 · 적용 범위 · 주제가 모두 같은 행."""
    return db.scalar(
        select(Guideline).where(
            Guideline.account_key == account_key,
            Guideline.applies_to == applies_to,
            Guideline.topic == topic.strip(),
        )
    )


def same_topic_elsewhere(db: Session, account_key: str, applies_to: str, topic: str) -> list[Guideline]:
    """같은 주제인데 계정 · 적용 범위가 달라서 덮어쓰지 못하는 지침 중, 같은 프롬프트에 함께 실리는 것."""
    account_cond, scope_cond = _scope_conds(account_key, applies_to)
    rows = db.scalars(
        select(Guideline).where(account_cond, scope_cond, Guideline.topic == topic.strip())
    ).all()
    return [g for g in rows if (g.account_key, g.applies_to) != (account_key, applies_to)]


def scope_label(g: Guideline) -> str:
    """'전 계정 · 어디서나'처럼 사람이 읽는 지침 범위."""
    where = "전 계정" if not g.account_key else f"{g.account_key} 계정"
    return f"{where} · {SCOPE_LABELS.get(g.applies_to, g.applies_to)}"


def same_topic_hint(rows: list[Guideline], topic: str) -> str:
    """같은 주제를 다른 범위로 저장하려 할 때 모델에게 돌려줄 문구."""
    lines = "\n".join(f"- [{g.topic}] \"{g.text}\" ({scope_label(g)})" for g in rows)
    return (
        f"지침을 저장하지 않았다. 주제 '{topic}'의 지침이 다른 범위로 이미 있다:\n{lines}\n"
        "범위가 다르면 덮어쓰지 못하고 같은 주제 지침이 두 줄이 되어 함께 실린다. 재시도하지 말고 "
        "위 지침을 사용자에게 보여주며 물어라 — (1) 그 지침을 바꾸는 것이면 account_key · applies_to를 "
        "위 지침과 똑같이 넣어 다시 호출해라(덮어쓴다). (2) 범위를 나눠 둘 다 두는 것이면 "
        "confirm_new_topic=true로 다시 호출해라. 사용자가 답하기 전에 confirm_new_topic을 쓰면 안 된다."
    )


def duplicate_hint(candidates: list[Guideline], topic: str) -> str:
    """중복 후보를 모델에게 돌려줄 문구. 사유만 주면 모델이 그냥 재시도하므로 할 일까지 적는다."""
    lines = "\n".join(
        f"- [{g.topic}] \"{g.text}\""
        f" ({'전 계정' if not g.account_key else g.account_key + ' 계정'}"
        f" · {SCOPE_LABELS.get(g.applies_to, g.applies_to)})"
        for g in candidates
    )
    return (
        f"지침을 저장하지 않았다. 등록하려는 주제 '{topic}'과 뜻이 겹칠 수 있는 지침이 이미 있다:\n"
        f"{lines}\n"
        "같은 뜻의 지침이 두 줄로 살아 있으면 모델이 매번 다른 걸 골라서 지난주와 이번주 보고서가 "
        "달라진다. 재시도하지 말고 위 지침을 사용자에게 보여주며 물어라 — "
        "(1) 기존 지침을 바꾸는 것이면 topic을 위에 있는 주제 그대로 넣어 다시 호출해라(덮어쓴다). "
        "(2) 뜻이 다른 별개 지침이라 둘 다 필요하면 confirm_new_topic=true로 다시 호출해라. "
        "사용자가 답하기 전에 confirm_new_topic을 쓰면 안 된다 — 그러면 묻는 의미가 없다."
    )
